# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Fit the photo checks that run before the model is trusted, and say what they cost.

Three numbers decide whether a photo is read at all (backend/app/engine/
vision.refusal), and each is fitted here on the validation photos alone —
never on the test photos the published figures come from:

  familiarity   how near a photo must be to the training photos to be read
                (ml/artifacts/familiarity.json "threshold")
  other plants  how much nearer a bank of photos of other plants a photo may
                be than our crops before it is turned away as a weed, a bean
                or a tomato (ml/artifacts/other_plants.{json,_bank.npy})
  blur          how sharp a photo must be to be read (config.BLUR_BAR)
  hue spread    how many colours an unfamiliar green photo must hold to be
                queued for an expert as a plant rather than sent back as
                cloth, a wall or a screen (config.MIN_HUE_SPREAD)

Each is set by how many genuine validation photos it may turn away, and then
measured on what it was for: photos of plants that are none of our four crops
(data/raw/ood_plants — beans, Australian weeds, PlantVillage's other crops),
and the test photos blurred and JPEG-damaged as a hurried phone would
(ml/damage.py). Familiarity alone let about a quarter of the other plants
through to disease advice; nothing at all stopped a blurred photo.

The other-plant bank is built from half of each non-crop set (ml/replay.
ood_half); the other half is never seen and is where its numbers come from. A
kind of plant absent from the bank is measured too, by leaving each set out in
turn — those numbers are worse, and are printed and recorded as they are.

    .venv/bin/python ml/scan.py                 # once per model
    .venv/bin/python ml/fit_photo_checks.py     # fit, write, report
"""

from __future__ import annotations

import json
import os
import sys
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
os.environ.pop("ANNRAKSHAK_VISION", None)
sys.path.insert(0, str(ROOT / "ml"))

import replay  # noqa: E402  sets up the app's environment
import torch  # noqa: E402
from PIL import Image  # noqa: E402

from app.engine import vision  # noqa: E402
from app.engine.model import Classifier, knn_similarity  # noqa: E402
from app.kb import get_kb  # noqa: E402

ART = ROOT / "ml" / "artifacts"
CONFIG = ROOT / "backend" / "app" / "config.py"
K = 5

FAMILIAR_REJECT = 0.02
"""Share of genuine validation photos the familiarity check may find
unfamiliar. Those go to an expert, not back to the farmer (a plant photo is
never told it is not a crop), so this costs an expert's look, not a refusal.
At 1% the bar sat in a long low tail (0.57) and a third more of the plants
absent from the other-plant bank reached advice; at 2% it is 0.65."""

OTHER_REJECT = 0.01
"""Share of genuine validation photos the other-plant check may turn away."""

BLUR_REJECT = 0.01
"""Share of genuine (undamaged) validation photos the blur bar may turn away."""

HUE_REJECT = 0.01
"""Share of genuine validation photos with less hue spread than the bar. Only
an unfamiliar photo is ever judged on it, so a genuine photo pays for it only
if it is also unfamiliar."""


def screens(s: replay.Scan):
    """The fitted values, from validation photos and the fitting half of the
    non-crop sets only."""
    tune = (s.part == "tune") & (s.variant == "")
    fam = s.fam[tune]
    familiar = float(np.quantile(fam, FAMILIAR_REJECT))
    hue_floor = round(float(np.quantile(s.hue[tune], HUE_REJECT)), 2)
    bank_mask = replay.is_ood_fit(s)
    bank = torch.from_numpy(s.feat[bank_mask].astype(np.float32))
    feats = torch.from_numpy(s.feat[tune].astype(np.float32))
    other = np.array([knn_similarity(bank, f, K) for f in feats]) - fam
    margin = float(np.quantile(other, 1 - OTHER_REJECT))
    sharp = np.sort(s.sharp[tune])
    blur_bar = float(sharp[int(np.floor(BLUR_REJECT * len(sharp)))])
    return familiar, hue_floor, bank_mask, margin, round(blur_bar, 1)


class Before:
    """The checks as they were: familiarity at its old bar, nothing else."""

    screens_ready = True

    def __init__(self, threshold: float):
        self.threshold = threshold

    def is_familiar(self, fam):
        return fam is not None and fam >= self.threshold

    def other_plant(self, feat, fam):
        return False


def outcome_shares(s: replay.Scan, model, kb, mask: np.ndarray, as_before: bool = False) -> dict:
    """replay.summary over the masked readings; as_before replays the checks
    as they were before there was a blur bar or a hue-spread floor."""
    sharp, hue = s.sharp, s.hue
    if as_before:
        s.sharp, s.hue = np.full_like(sharp, np.inf), np.full_like(hue, np.inf)
    try:
        return replay.summary(s, replay.decide_all(model, kb, s, mask))
    finally:
        s.sharp, s.hue = sharp, hue


def leave_one_set_out(s: replay.Scan, kb, familiar: float) -> dict:
    """Each non-crop set judged by a bank built from the other two: what the
    check does for a kind of plant it has never seen."""
    out = {}
    tune = (s.part == "tune") & (s.variant == "")
    feats = torch.from_numpy(s.feat.astype(np.float32))
    for held in sorted({str(x) for x in s.source[s.part == "ood"]}):
        bank = feats[replay.is_ood_fit(s) & (s.source != held)]
        other = np.array([knn_similarity(bank, feats[i], K) for i in np.nonzero(tune)[0]]) - s.fam[tune]
        probe = _Screens(familiar, bank, float(np.quantile(other, 1 - OTHER_REJECT)))
        out[held] = outcome_shares(s, probe, kb, (s.part == "ood") & (s.source == held) & (s.variant == ""))
    return out


class _Screens(Before):
    def __init__(self, familiar, bank, margin):
        super().__init__(familiar)
        self.bank, self.margin = bank, margin

    def other_plant(self, feat, fam):
        return fam is None or knn_similarity(self.bank, feat, K) - fam > self.margin


def green_things(clf: Classifier) -> dict[str, dict]:
    """Green that is not a plant — cloth, a painted wall, a phone screen —
    through the real model and the fitted checks. These used to reach the
    expert queue as "unfamiliar crop photos"."""
    rng = np.random.default_rng(0)
    h = w = 480
    shapes = {
        "solid green": np.broadcast_to(np.array([40, 160, 60], dtype=np.uint8), (h, w, 3)),
        "green gradient wall": np.stack([np.full((h, w), 40), np.tile(np.linspace(90, 220, w), (h, 1)),
                                         np.full((h, w), 60)], -1),
        "green noise": np.array([40, 160, 60]) + rng.normal(0, 40, (h, w, 3)),
        "green woven cloth": np.array([40, 150, 60]) + 45 * np.sign(np.sin(np.arange(w) / 2))[None, :, None]
        * np.sign(np.sin(np.arange(h) / 2))[:, None, None],
    }
    out = {}
    for name, arr in shapes.items():
        im = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
        look = clf.look(im, with_heatmap=False)
        why = vision.refusal(clf, vision.vegetation_fraction(im), vision.photo_sharpness(im), vision.hue_spread(im),
                             look.feature, look.familiarity)
        out[name] = {"familiarity": round(look.familiarity, 4), "hue_spread": round(vision.hue_spread(im), 2),
                     "refusal": why}
    return out


def write_blur_bar(bar: float, caught: dict[str, float], genuine_test: float) -> None:
    s = CONFIG.read_text()
    start = s.index("BLUR_BAR = ")
    end = s.index("MIN_HUE_SPREAD = ")
    shares = ", ".join(f"{v} {100 * x:.0f}%" for v, x in caught.items())
    body = (f'BLUR_BAR = {bar}\n"""Below this sharpness (variance of the Laplacian at vision.SHARP_WORK px) a\n'
            "photo is too blurred to read, and the farmer is asked to hold steady and take\n"
            f"it again (BLURRY). Fitted by ml/fit_photo_checks.py ({date.today()}) to turn away\n"
            f"{100 * BLUR_REJECT:.0f}% of genuine validation photos. On the test photos it turns away\n"
            f"{100 * genuine_test:.1f}% of genuine ones and, of the same photos damaged as a hurried\n"
            f"phone would: {shares}.\n"
            "Light blur (2 px) mostly passes: the model still reads it about as well, and\n"
            'the gate\'s own bars handle the rest."""\n\n')
    CONFIG.write_text(s[:start] + body + s[end:])


def write_hue_floor(floor: float, genuine_test: float) -> None:
    s = CONFIG.read_text()
    start = s.index("MIN_HUE_SPREAD = ")
    end = s.index("TARGET_GATE = {")
    body = (f'MIN_HUE_SPREAD = {floor}\n"""A photo the model finds unfamiliar goes to an expert only if it looks like\n'
            "a plant: plenty of plant colour (CLEARLY_VEGETATION) and more than one colour\n"
            "in it. Green cloth, a painted wall or a phone screen showing green is one hue\n"
            "from edge to edge; a field photo, however strange, has yellowing, veins,\n"
            "lesions, soil and sky. Below this circular spread of hue (vision.hue_spread)\n"
            "an unfamiliar photo is sent back instead of queued for a person. Fitted by\n"
            f"ml/fit_photo_checks.py ({date.today()}) below all but {100 * HUE_REJECT:.0f}% of genuine validation\n"
            f"photos ({100 * genuine_test:.1f}% of test photos); a genuine photo meets it only if it is also\n"
            'unfamiliar."""\n\n')
    CONFIG.write_text(s[:start] + body + s[end:])


def main() -> None:
    s = replay.load()
    meta = json.loads((ART / "meta.json").read_text())
    if s.model_version != meta["model_version"]:
        sys.exit(f"ml/reports/scan.npz is of {s.model_version}, not the deployed model: run ml/scan.py")
    kb = get_kb()
    fam_cfg = json.loads((ART / "familiarity.json").read_text())
    old_threshold = float(fam_cfg["previous_threshold"] if "previous_threshold" in fam_cfg else fam_cfg["threshold"])

    familiar, hue_floor, bank_mask, margin, blur_bar = screens(s)
    test = (s.part == "report") & (s.variant == "")
    ood_report = replay.is_ood_report(s)

    fam_cfg |= {"threshold": round(familiar, 4), "previous_threshold": round(old_threshold, 4),
                "fitted_on": "validation photos (split.json val + extra_val)", "fitted": str(date.today()),
                "rejects_genuine_pct": round(100 * FAMILIAR_REJECT, 1),
                "test_unfamiliar_pct": round(100 * float(np.mean(s.fam[test] < familiar)), 2)}
    fam_cfg.pop("bank_sha256", None)  # recorded again by ml/model_release.py pack
    (ART / "familiarity.json").write_text(json.dumps(fam_cfg, indent=1) + "\n")
    np.save(ART / "other_plants_bank.npy", s.feat[bank_mask].astype(np.float16))
    other_cfg = {"model_version": s.model_version, "k": K, "margin": round(margin, 4),
                 "bank_size": int(bank_mask.sum()),
                 "bank_from": "half of each set in data/raw/ood_plants (ml/replay.ood_half == 'fit')",
                 "fitted_on": "validation photos (split.json val + extra_val)", "fitted": str(date.today()),
                 "rejects_genuine_pct": round(100 * OTHER_REJECT, 1)}
    (ART / "other_plants.json").write_text(json.dumps(other_cfg, indent=1) + "\n")

    clf = Classifier(ART, meta)  # the written screens, loaded as the server loads them
    _with_hue(hue_floor)
    before = Before(old_threshold)
    print(f"model: {s.model_version}")
    print(f"familiarity bar {old_threshold:.4f} -> {familiar:.4f}; other-plant margin {margin:.4f} over a bank "
          f"of {int(bank_mask.sum())}; hue spread floor {hue_floor}; blur bar {blur_bar}\n")

    rows = {
        "other plants, held-out half": (ood_report, False),
        "genuine test photos": (test, False),
    }
    result: dict = {}
    for label, (mask, _) in rows.items():
        b = outcome_shares(s, before, kb, mask, as_before=True)
        # The blur bar is the config's until it is rewritten below; replay with the fitted one.
        a = outcome_shares(s, _with_blur(clf, blur_bar), kb, mask)
        result[label] = {"before": b, "after": a}
        print(f"{label} ({b['n']}): advised {b['advise']} -> {a['advise']}, retake {b['retake']} -> "
              f"{a['retake']}, expert {b['escalate']} -> {a['escalate']}")
        if label.startswith("genuine"):
            print(f"  right when advised: {b['right']}/{b['advise']} -> {a['right']}/{a['advise']}")
    loso = leave_one_set_out(s, kb, familiar)
    print("\na kind of plant absent from the bank (built from the other two sets):")
    for held, v in loso.items():
        print(f"  {held}: advised {v['advise']} of {v['n']}, turned away {v['retake']}")

    damaged = {}
    caught = {}
    for variant in ("blur2", "blur4", "blur6", "jpeg10"):
        m = (s.part == "report") & (s.variant == variant)
        b = outcome_shares(s, before, kb, m, as_before=True)
        a = outcome_shares(s, _with_blur(clf, blur_bar), kb, m)
        damaged[variant] = {"before": b, "after": a}
        caught[variant] = float(np.mean(s.sharp[m] < blur_bar))
        print(f"{variant}: advised {b['advise']} (right {b['right']}) -> {a['advise']} (right {a['right']}), "
              f"blurry {a['reasons'].get('BLURRY', 0)} of {a['n']}")
    green = green_things(clf)
    print("\ngreen that is not a plant:", json.dumps(green))

    other_cfg["measured"] = {
        "other_plants_held_out_half": result["other plants, held-out half"]["after"],
        "other_plants_before": result["other plants, held-out half"]["before"],
        "absent_from_bank": loso,
        "genuine_test_photos": result["genuine test photos"]["after"],
        "genuine_test_photos_before": result["genuine test photos"]["before"],
        "damaged_test_photos": damaged,
        "green_non_plants": green,
    }
    (ART / "other_plants.json").write_text(json.dumps(other_cfg, indent=1) + "\n")
    write_hue_floor(hue_floor, float(np.mean(s.hue[test] < hue_floor)))
    write_blur_bar(blur_bar, {v: caught[v] for v in ("blur4", "blur6", "blur2", "jpeg10")},
                   float(np.mean(s.sharp[test] < blur_bar)))
    print("\nwrote ml/artifacts/familiarity.json, other_plants.json, other_plants_bank.npy, config.BLUR_BAR "
          "and config.MIN_HUE_SPREAD")


def _with_blur(clf: Classifier, bar: float):
    """The fitted classifier, judged with the fitted blur bar before
    config.py is rewritten (vision.refusal reads config.BLUR_BAR)."""
    vision.BLUR_BAR = bar
    return clf


def _with_hue(floor: float) -> None:
    vision.MIN_HUE_SPREAD = floor


if __name__ == "__main__":
    main()
