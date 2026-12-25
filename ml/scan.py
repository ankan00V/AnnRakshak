# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""One pass of the deployed model over every photo the photo checks are
measured on, kept so each check can be fitted and reported without running the
model again.

Three kinds of photo, kept apart because they answer different questions:

  tune     the validation splits (split.json val + extra_val). Every bar the
           app applies — the per-class gate, the familiarity threshold, the
           other-plant check, the blur bar — is fitted on these and nothing else.
  report   the test splits (test + extra_test, and field_test: farmers' photos
           an expert confirmed, from farms never trained on). Never used to
           choose a number; every figure the README and the model card quote
           comes from here.
  ood      plants that are not our crops (data/raw/ood_plants: beans, weeds,
           PlantVillage's other crops). Half of each set is fitted on, the other
           half reported on; see ml/build_familiarity.py.

For one tune and report photo in five (ml/damage.py, chosen by path so every
model meets the same ones) the same photo is also read blurred (Gaussian, 2, 4
and 6 px at 640 px) and JPEG-damaged (quality 10): the photos a cheap phone
takes in a hurry, which the blur bar and the deploy checks are measured
against.

What is stored per photo is what the app itself computes from it
(vision.open_image, vegetation_fraction, photo_sharpness, hue_spread,
Classifier.read), so
a check replayed from this file decides exactly as the server would.

    .venv/bin/python ml/scan.py            -> ml/reports/scan.npz  (gitignored)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
_tmp = tempfile.mkdtemp(prefix="annrakshak-scan-")
os.environ.update({"ANNRAKSHAK_DATA_DIR": _tmp, "ANNRAKSHAK_DB_URL": f"sqlite:///{_tmp}/scan.db",
                   "ANNRAKSHAK_WATCH": "off", "REDIS_URL": ""})
os.environ.pop("ANNRAKSHAK_VISION", None)  # the real model, not the stub
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "ml"))

import torch  # noqa: E402
from PIL import Image  # noqa: E402

from app.engine import vision  # noqa: E402
from app.engine.model import Classifier  # noqa: E402
from damage import VARIANTS, damaged, in_sample  # noqa: E402
from holdout import source_of, target_of  # noqa: E402

ART = ROOT / "ml" / "artifacts"
OOD = ROOT / "data" / "raw" / "ood_plants"
OUT = ROOT / "ml" / "reports" / "scan.npz"
BATCH = 32


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="photos per part, for a quick look")
    args = ap.parse_args()
    meta = json.loads((ART / "meta.json").read_text())
    split = json.loads((ART / "split.json").read_text())
    c2t = meta["class_to_target"]
    clf = Classifier(ART, meta)
    # The forward pass on the laptop's GPU when there is one: the features
    # agree with the server's CPU to about 1e-5 and the pass takes minutes,
    # not hours. Everything after the forward pass runs on the CPU as served.
    if torch.backends.mps.is_available():
        clf.model.to("mps")

    rows: list[tuple[str, str]] = []  # (path relative to ROOT, part)
    for part, keys in (("tune", ("val", "extra_val")), ("report", ("test", "extra_test", "field_test"))):
        paths = [p for k in keys for p in split.get(k, [])]
        rows += [(p, part) for p in (paths[: args.limit] if args.limit else paths)]
    ood = sorted(p for p in OOD.glob("*/*") if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
    rows += [(str(p.relative_to(ROOT)), "ood") for p in (ood[: args.limit] if args.limit else ood)]

    damaged_of = {i: VARIANTS for i, (path, part) in enumerate(rows) if part != "ood" and in_sample(path)}

    out: dict[str, list] = {k: [] for k in ("path", "part", "source", "folder", "truth", "variant", "base",
                                            "top", "conf", "fam", "feat", "sharp", "veg", "hue")}
    t0 = time.time()
    queue: list[tuple[int, str, Image.Image]] = []

    def flush() -> None:
        readings = clf.read([im for _, _, im in queue])
        for (i, variant, im), r in zip(queue, readings):
            path, part = rows[i]
            folder = Path(path).parent.name
            out["path"].append(path)
            out["part"].append(part)
            out["source"].append(source_of(path))
            out["folder"].append(folder)
            out["truth"].append("" if part == "ood" else (target_of(folder, c2t) or ""))
            out["variant"].append(variant)
            out["base"].append(i)
            out["top"].append([t for t, _ in r.preds] + [""] * (3 - len(r.preds)))
            out["conf"].append([c for _, c in r.preds] + [0.0] * (3 - len(r.preds)))
            out["fam"].append(np.nan if r.familiarity is None else r.familiarity)
            out["feat"].append(r.feature.numpy().astype(np.float16))
            out["sharp"].append(vision.photo_sharpness(im))
            out["veg"].append(vision.vegetation_fraction(im))
            out["hue"].append(vision.hue_spread(im))
        queue.clear()

    for i, (path, _) in enumerate(rows):
        img = vision.open_image((ROOT / path).read_bytes())
        queue.append((i, "", img))
        for v in damaged_of.get(i, []):
            queue.append((i, v, damaged(img, v)))
        if len(queue) >= BATCH:
            flush()
        if i % 500 == 0:
            print(f"  {i}/{len(rows)}  {time.time() - t0:.0f}s", flush=True)
    if queue:
        flush()

    OUT.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        OUT, model_version=np.array(clf.version),
        **{k: np.array(v) for k, v in out.items() if k not in ("feat",)},
        feat=np.stack(out["feat"]))
    print(f"wrote {OUT.relative_to(ROOT)}: {len(out['path'])} readings in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
