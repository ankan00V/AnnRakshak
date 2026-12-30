# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""How photos are divided between training and testing, and what that says.

Kept apart from ml/train.py (which needs torch, scikit-learn and matplotlib)
so the rules that decide what a held-out number means can be read and tested
on their own.
"""

from __future__ import annotations

import hashlib
import json
import random
import sys
from collections import Counter
from pathlib import Path

import numpy as np

from holdout import source_of

NEAR_DUPLICATE_BITS = 8
"""dHash Hamming distance at or under which two photos are treated as the same
shot. The ingest scripts drop pairs within 3-5 bits; between that and 10 bits
27-50% of one source's held-out photos had a training photo (the same leaf a
second later, the same field the same morning). At 8 bits a group holds those
and not merely two leaves of one disease."""


ROOT = Path(__file__).resolve().parents[1]


def dhash_of(path: str | Path) -> str:
    """A photo's 64-bit difference hash, as the ingest scripts store it
    (data/ingest_more.dhash): 9x8 grey, each pixel brighter than its left
    neighbour or not."""
    from PIL import Image  # noqa: PLC0415  only when a manifest lacks the column

    with Image.open(ROOT / path) as im:
        g = np.asarray(im.convert("L").resize((9, 8), Image.BILINEAR), dtype=np.int16)
    bits = (g[:, 1:] > g[:, :-1]).flatten()
    return f"{int(''.join('1' if b else '0' for b in bits), 2):016x}"


def with_dhash(rows: list[dict]) -> list[dict]:
    """Every row with a dHash. Two manifests were written before the ingest
    scripts kept one (extra_images.csv, icar_images.csv), and a row without
    one used to stand alone — so the crop_diseases set, the largest rice and
    maize source, was still cut photo by photo. Computed from the photo
    itself when missing; a photo that cannot be read keeps standing alone."""
    for r in rows:
        if not r.get("dhash"):
            try:
                r["dhash"] = dhash_of(r["path"])
            except OSError:
                pass
    return rows


def _dhash_bits(rows: list[dict]) -> np.ndarray:
    """Each row's 64-bit dHash as 8 bytes, for counting differing bits."""
    return np.array([np.frombuffer(bytes.fromhex(r["dhash"].rjust(16, "0")), dtype=np.uint8) for r in rows])


def near_duplicate_groups(rows: list[dict], bits: int = NEAR_DUPLICATE_BITS) -> list[list[dict]]:
    """Rows joined whenever two photos are within `bits` of each other, and
    transitively (union-find): a burst of shots of one leaf is one group
    however it chains. Rows without a dHash stand alone."""
    hashed = [i for i, r in enumerate(rows) if r.get("dhash")]
    parent = list(range(len(rows)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    if hashed:
        h = _dhash_bits([rows[i] for i in hashed])
        for a in range(len(hashed)):  # one row against every later one, vectorised
            if a + 1 == len(hashed):
                break
            diff = np.unpackbits(h[a] ^ h[a + 1:], axis=1).sum(axis=1)
            for b in np.nonzero(diff <= bits)[0]:
                ra, rb = root(hashed[a]), root(hashed[a + 1 + int(b)])
                if ra != rb:
                    parent[rb] = ra
    groups: dict[int, list[dict]] = {}
    for i, r in enumerate(rows):
        groups.setdefault(root(i), []).append(r)
    return list(groups.values())


def split_groups(groups: list[list[dict]], rng: random.Random, shares=(0.70, 0.15),
                 trained: frozenset[str] | set[str] = frozenset()) -> tuple[list, list, list]:
    """Whole groups to train, val and test in a seeded order, filling each
    share of the photos in turn: a near-duplicate never sits on both sides.

    `trained` is every photo the starting weights already learnt (the deployed
    model's extra_train, see trained_paths). A group holding one of them goes
    to train before anything is shuffled: a warm-started run continues from
    weights that have seen those photos, and the deployed model they are
    compared with has too, so neither the photo nor its near-twin may be
    scored as held out. The rest fill what is left of each share; when the
    pinned groups alone pass the training share, val and test split the rest
    evenly as before."""
    def key(g):
        return min(r.get("sha1") or r["dhash"] + r["path"] for r in g)

    pinned = [g for g in groups if any(r["path"] in trained for r in g)]
    free = sorted((g for g in groups if not any(r["path"] in trained for r in g)), key=key)
    rng.shuffle(free)
    n = sum(len(g) for g in groups)
    out: tuple[list, list, list] = ([], [], [])
    for g in sorted(pinned, key=key):
        out[0].extend(g)
    done = len(out[0])
    to_train = max(shares[0] * n, done)
    to_val = to_train + (n - to_train) * shares[1] / (1 - shares[0])
    for g in free:
        k = 0 if done < to_train else 1 if done < to_val else 2
        out[k].extend(g)
        done += len(g)
    return out


def split_by_class(rows: list[dict], known: set[str], cap_new: dict, cap_existing: dict,
                   trained: frozenset[str] | set[str] = frozenset(), seed: int = 42) -> tuple[list, list, list]:
    """One manifest's rows split per class by near-duplicate group (seeded),
    then capped. A class in `known` (one the ICAR set already covers) gets the
    smaller cap so ICAR's field photos keep their weight. A photo the starting
    weights trained on is never cut into val or test (split_groups); if the
    cap leaves it out of train it is simply not used."""
    rng = random.Random(seed)
    by_class: dict[str, list] = {}
    for r in rows:
        by_class.setdefault(r["train_class"], []).append(r)
    out: dict[str, list] = {"train": [], "val": [], "test": []}
    for cls, items in sorted(by_class.items()):
        parts = split_groups(near_duplicate_groups(with_dhash(items)), rng, trained=trained)
        caps = cap_existing if cls in known else cap_new
        for split, part in zip(("train", "val", "test"), parts):
            out[split] += part[: caps[split]]
    return out["train"], out["val"], out["test"]


FIELD_TEST_EVERY = 3
"""One farm in this many sends its expert-confirmed photos to the field test
instead of to training."""


def field_of(row: dict) -> str:
    """The farm a confirmed photo came from (ml/export_confirmed.py's farm_id);
    for an export written before it kept one, the case (c<id>_d<id>.jpg)."""
    return row.get("farm_id") or Path(row["path"]).stem.split("_")[0]


def field_test_split(rows: list[dict], every: int = FIELD_TEST_EVERY,
                     trained: frozenset[str] | set[str] = frozenset()) -> tuple[list[dict], list[dict]]:
    """Farmers' photos an expert labelled, as (train, field test).

    Every other test photo comes from a public dataset; none is a Maharashtra
    farmer's phone in a Maharashtra field, which is what the app is for. These
    are. A whole farm goes one way — chosen by a hash of the farm, not a
    shuffle, so a farm stays on its side as confirmations accumulate run after
    run — and the test is fields the model never trained on. A near-duplicate
    group that reaches a test farm goes to the test with it: the same leaf
    photographed from two farms' accounts must not be learnt and then scored.
    A group holding a photo the starting weights already trained on (`trained`)
    stays in training whatever its farm, for the same reason."""
    def tested(r: dict) -> bool:
        return int(hashlib.sha1(field_of(r).encode()).hexdigest(), 16) % every == 0

    train: list[dict] = []
    test: list[dict] = []
    for g in near_duplicate_groups(with_dhash(rows)):
        learnt = any(r["path"] in trained for r in g)
        (test if not learnt and any(tested(r) for r in g) else train).extend(g)
    return train, test


def near_twins(test: list[dict], train: list[dict], bits: int = NEAR_DUPLICATE_BITS) -> set[str]:
    """The test photos (by path) with a training photo within `bits`."""
    train_bits = _dhash_bits([r for r in train if r.get("dhash")])
    if not len(train_bits):
        return set()
    return {r["path"] for r in test if r.get("dhash")
            and (np.unpackbits(_dhash_bits([r])[0] ^ train_bits, axis=1).sum(axis=1) <= bits).any()}


def near_duplicate_share(test: list[dict], train: list[dict], bits: int = NEAR_DUPLICATE_BITS) -> dict[str, dict]:
    """Per source, how many test photos have a training photo within `bits`:
    how much of a held-out figure is the model recognising a photo it has
    nearly seen. Zero for a split made by split_groups; the deployed model's
    split predates it, and this says by how much its figures flatter it."""
    twins = near_twins(test, train, bits)
    out: dict[str, dict] = {}
    for r in test:
        if not r.get("dhash"):
            continue
        v = out.setdefault(source_of(r["path"]), {"n": 0, "near": 0})
        v["n"] += 1
        v["near"] += r["path"] in twins
    return dict(sorted(out.items()))


def hold_out_source(source: str, tr: list, va: list, te: list) -> tuple[list, list, list]:
    """Leave one source out: every photo from it leaves training and
    validation and becomes the test set, so the test is photos from cameras,
    fields and seasons the model never saw — the nearest thing on disk to a
    farmer's phone. A run like this is a measurement, never a deployment."""
    def theirs(r):
        return source_of(r["path"]) == source or r.get("source") == source

    held = [r for r in tr + va + te if theirs(r)]
    if not held:
        sys.exit(f"--hold-out-source {source}: no photos from that source in this run")
    return [r for r in tr if not theirs(r)], [r for r in va if not theirs(r)], held


TRAINED_KEYS = ("train", "extra_train")
"""The keys of a split.json whose photos that model learnt from. Val only
chose the epoch and the temperature, so a val photo may be tested."""


def trained_paths(*split_files: Path) -> frozenset[str]:
    """Every photo the models these split files describe trained on. Missing
    files add nothing: a first run starts from ImageNet and has seen none."""
    out: set[str] = set()
    for f in split_files:
        if f.exists():
            sp = json.loads(f.read_text())
            for k in TRAINED_KEYS:
                out.update(sp.get(k, []))
    return frozenset(out)


def in_sample(test: list[dict], trained: frozenset[str] | set[str]) -> list[str]:
    """Test photos the starting weights already trained on."""
    return sorted(r["path"] for r in test if r["path"] in trained)


def refuse_in_sample(test: list[dict], trained: frozenset[str] | set[str], start: str) -> None:
    """Stop a run whose test would score photos its starting weights learnt.
    split_by_class and field_test_split keep those photos in training, so this
    fires only if a split was cut some other way: better no numbers than
    in-sample ones published as held out."""
    leaked = in_sample(test, trained)
    if leaked:
        sys.exit(f"{len(leaked)} test photo(s) were trained on by {start} (first: {leaked[0]}); "
                 "the figures would be in-sample. Start from ImageNet weights or keep the deployed split.")


def held_out_conflict(hold_out_source: str | None, warm_start: bool, from_candidate: bool,
                      checkpoint: dict | None = None) -> str | None:
    """Why a leave-one-source-out run cannot start from these weights, or None.

    The deployed model and a candidate both trained on that source, so a run
    that continues them is tested on photos it has learnt, and its "never saw
    this source" figure would be false while being published as one. A
    checkpoint (--resume, --score-only; `checkpoint` is its provenance, {} for
    one written before it kept any) may be continued only if it is itself a
    run that left this same source out from ImageNet weights."""
    if not hold_out_source:
        return None
    started = [flag for flag, on in (("--warm-start", warm_start), ("--from-candidate", from_candidate)) if on]
    if checkpoint is not None and checkpoint != {"start": "imagenet", "hold_out_source": hold_out_source}:
        started.append("a checkpoint that is not a run leaving it out from ImageNet weights")
    if not started:
        return None
    return (f"--hold-out-source {hold_out_source} cannot be combined with {' or '.join(started)}: those weights "
            f"trained on {hold_out_source}, so its photos would not be unseen. Start from ImageNet weights.")


def dataset_description(rows: list[dict]) -> str:
    """What the model was trained on, from the rows themselves: photos per
    crop and the sources they came from. Written by hand, this line still
    described a two-crop model two retrains after cotton and soybean arrived."""
    by_crop: dict[str, Counter] = {}
    for r in rows:
        by_crop.setdefault(r["crop"], Counter())[source_of(r["path"])] += 1
    parts = []
    for crop, src in sorted(by_crop.items()):
        listed = ", ".join(f"{s} {n:,}" for s, n in src.most_common())
        parts.append(f"{crop} {sum(src.values()):,} photos ({listed})")
    return ("; ".join(parts) + ". Sources are data/processed folders, described in data/DATASETS.md; "
            "lab-backdrop photos are trained with background randomisation.")
