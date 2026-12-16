"""How photos are divided between training and testing, and what that says.

Kept apart from ml/train.py (which needs torch, scikit-learn and matplotlib)
so the rules that decide what a held-out number means can be read and tested
on their own.
"""

from __future__ import annotations

import hashlib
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


def split_groups(groups: list[list[dict]], rng: random.Random, shares=(0.70, 0.15)) -> tuple[list, list, list]:
    """Whole groups to train, val and test in a seeded order, filling each
    share of the photos in turn: a near-duplicate never sits on both sides."""
    groups = sorted(groups, key=lambda g: min(r.get("sha1") or r["dhash"] + r["path"] for r in g))
    rng.shuffle(groups)
    n = sum(len(g) for g in groups)
    out: tuple[list, list, list] = ([], [], [])
    done = 0
    for g in groups:
        k = 0 if done < shares[0] * n else 1 if done < (shares[0] + shares[1]) * n else 2
        out[k].extend(g)
        done += len(g)
    return out


FIELD_TEST_EVERY = 3
"""One farm in this many sends its expert-confirmed photos to the field test
instead of to training."""


def field_of(row: dict) -> str:
    """The farm a confirmed photo came from (ml/export_confirmed.py's farm_id);
    for an export written before it kept one, the case (c<id>_d<id>.jpg)."""
    return row.get("farm_id") or Path(row["path"]).stem.split("_")[0]


def field_test_split(rows: list[dict], every: int = FIELD_TEST_EVERY) -> tuple[list[dict], list[dict]]:
    """Farmers' photos an expert labelled, as (train, field test).

    Every other test photo comes from a public dataset; none is a Maharashtra
    farmer's phone in a Maharashtra field, which is what the app is for. These
    are. A whole farm goes one way — chosen by a hash of the farm, not a
    shuffle, so a farm stays on its side as confirmations accumulate run after
    run — and the test is fields the model never trained on. A near-duplicate
    group that reaches a test farm goes to the test with it: the same leaf
    photographed from two farms' accounts must not be learnt and then scored."""
    def tested(r: dict) -> bool:
        return int(hashlib.sha1(field_of(r).encode()).hexdigest(), 16) % every == 0

    train: list[dict] = []
    test: list[dict] = []
    for g in near_duplicate_groups(with_dhash(rows)):
        (test if any(tested(r) for r in g) else train).extend(g)
    return train, test


def near_duplicate_share(test: list[dict], train: list[dict], bits: int = NEAR_DUPLICATE_BITS) -> dict[str, dict]:
    """Per source, how many test photos have a training photo within `bits`:
    how much of a held-out figure is the model recognising a photo it has
    nearly seen. Zero for a split made by split_groups; the deployed model's
    split predates it, and this says by how much its figures flatter it."""
    train_bits = _dhash_bits([r for r in train if r.get("dhash")])
    out: dict[str, dict] = {}
    for r in test:
        if not r.get("dhash"):
            continue
        v = out.setdefault(source_of(r["path"]), {"n": 0, "near": 0})
        v["n"] += 1
        if len(train_bits):
            diff = np.unpackbits(_dhash_bits([r])[0] ^ train_bits, axis=1).sum(axis=1)
            v["near"] += bool((diff <= bits).any())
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
