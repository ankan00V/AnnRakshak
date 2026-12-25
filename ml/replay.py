# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The app's decision on every photo in ml/reports/scan.npz, without the model.

ml/scan.py stores what the server computes from each held-out photo before any
decision: the plant-colour share, the sharpness, the familiarity, the pooled
features and the top three guesses. This replays the server's own decision
over them — vision.refusal for the photo checks, then gate.decide with the
knowledge base's callbacks exactly as services.diagnose calls it — so a bar can
be tried, fitted and reported on thousands of photos in seconds, and what is
reported is what the server would have said.
"""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if "app" not in sys.modules:  # a script on its own: a throwaway data dir, the real model
    _tmp = tempfile.mkdtemp(prefix="annrakshak-replay-")
    os.environ.setdefault("ANNRAKSHAK_DATA_DIR", _tmp)
    os.environ.setdefault("ANNRAKSHAK_DB_URL", f"sqlite:///{_tmp}/replay.db")
    os.environ.setdefault("ANNRAKSHAK_WATCH", "off")
    os.environ.setdefault("REDIS_URL", "")
sys.path.insert(0, str(ROOT / "backend"))

import torch  # noqa: E402

from app.engine import vision  # noqa: E402
from app.engine.gate import Prediction, TopK, crop_of, decide  # noqa: E402

SCAN = ROOT / "ml" / "reports" / "scan.npz"


@dataclass
class Scan:
    """One row per reading: a held-out photo, or a damaged copy of one."""

    path: np.ndarray
    part: np.ndarray       # tune | report | ood
    source: np.ndarray
    truth: np.ndarray      # advisory target, "" for ood
    variant: np.ndarray    # "" for the photo itself, else ml/damage.py's name
    top: np.ndarray        # (n, 3) targets
    conf: np.ndarray       # (n, 3)
    fam: np.ndarray
    feat: np.ndarray       # (n, d) float16, unit length
    sharp: np.ndarray
    veg: np.ndarray
    hue: np.ndarray
    model_version: str

    def __len__(self) -> int:
        return len(self.path)


def load(path: Path = SCAN) -> Scan:
    d = np.load(path)
    return Scan(**{k: d[k] for k in ("path", "part", "source", "truth", "variant", "top", "conf", "fam",
                                     "feat", "sharp", "veg", "hue")}, model_version=str(d["model_version"]))


def ood_half(path: str) -> str:
    """Which half of a non-crop photo set a photo is in: 'fit' (the other-plant
    screen is built from it) or 'report' (it is measured on). By path, so the
    halves never change between runs."""
    return "fit" if int(hashlib.sha1(path.encode()).hexdigest()[:8], 16) % 2 == 0 else "report"


def is_ood_report(s: Scan) -> np.ndarray:
    return np.array([p == "ood" and ood_half(path) == "report" for p, path in zip(s.part, s.path)])


def is_ood_fit(s: Scan) -> np.ndarray:
    return np.array([p == "ood" and ood_half(path) == "fit" for p, path in zip(s.part, s.path)])


def crop_target(t: str) -> str:
    return crop_of(t)


@dataclass(frozen=True)
class Decision:
    outcome: str
    reason: str
    top: str


def decide_one(model, kb, s: Scan, i: int, farm_crop: str | None = None) -> Decision:
    """What the server says about reading i. farm_crop defaults to the
    photo's own crop, or for a photo of another plant to the crop of the
    model's first guess — the farm that guess would be advised on, the worst
    case for the farmer."""
    preds = [(t, float(c)) for t, c in zip(s.top[i], s.conf[i]) if t]
    feat = torch.from_numpy(s.feat[i].astype(np.float32))
    fam = None if np.isnan(s.fam[i]) else float(s.fam[i])
    topk = TopK([Prediction(t, c) for t, c in preds], s.model_version, is_stub=False)
    why = vision.refusal(model, float(s.veg[i]), float(s.sharp[i]), float(s.hue[i]), feat, fam)
    if why is not None:
        topk = TopK(topk.predictions, topk.model_version, False, out_of_scope=True, oos_reason=why)
    crop = farm_crop or (crop_of(s.truth[i]) if s.truth[i] else crop_of(preds[0][0]))
    d = decide(topk, farm_crop=crop, tier_of=lambda t: kb.targets.get(t, {}).get("tier"),
               has_advisory=lambda t: t in kb.advisories, cue_for=kb.cue_for)
    return Decision(d.outcome, d.reason, preds[0][0])


def decide_all(model, kb, s: Scan, mask: np.ndarray) -> list[tuple[int, Decision]]:
    return [(int(i), decide_one(model, kb, s, int(i))) for i in np.nonzero(mask)[0]]


def summary(s: Scan, decided: list[tuple[int, Decision]]) -> dict:
    """Outcome shares, and how often a direct answer named the right target."""
    n = len(decided)
    out = Counter(d.outcome for _, d in decided)
    advised = [(i, d) for i, d in decided if d.outcome == "advise"]
    right = sum(1 for i, d in advised if s.truth[i] and d.top == s.truth[i])
    return {"n": n, **{k: out.get(k, 0) for k in ("advise", "clarify", "escalate", "retake")},
            "right": right, "reasons": dict(Counter(d.reason for _, d in decided).most_common())}


def simulate(rows: list[tuple[list[tuple[str, float]], str, str]], model_targets=None) -> dict:
    """The gate alone over ranked guesses, as a training run scores a model:
    no photo checks (a candidate has no screens yet), and every class the
    model was trained on treated as photo-diagnosable even where the knowledge
    base still lists it for inspection. rows: (top three (target, confidence),
    farm crop, true target). ml/train.py scores a candidate and the deployed
    model with this on the same photos, and ml/evaluate.py the deployed model's
    record, so every per-crop figure is counted the same way."""
    from app.kb import get_kb  # noqa: PLC0415

    kb = get_kb()
    covered = set(model_targets or ())

    def tier_of(t):
        return "diagnosable" if t in covered else kb.targets.get(t, {}).get("tier")

    out = Counter()
    advised = correct_advised = clarified = pair_has_truth = 0
    for ranked, crop, truth in rows:
        d = decide(TopK([Prediction(t, c) for t, c in ranked], "eval", False), farm_crop=crop,
                   tier_of=tier_of, has_advisory=lambda t: t in kb.advisories, cue_for=kb.cue_for)
        out[d.outcome] += 1
        if d.outcome == "advise":
            advised += 1
            correct_advised += ranked[0][0] == truth
        elif d.outcome == "clarify":
            clarified += 1
            pair_has_truth += truth in (ranked[0][0], ranked[1][0] if len(ranked) > 1 else None)
    n = max(1, len(rows))
    return {
        "n": len(rows),
        "advise_pct": round(100 * out["advise"] / n, 1),
        "clarify_pct": round(100 * out["clarify"] / n, 1),
        "escalate_pct": round(100 * out["escalate"] / n, 1),
        "accuracy_when_advised": round(correct_advised / advised, 4) if advised else None,
        "clarify_pair_contains_truth": round(pair_has_truth / clarified, 4) if clarified else None,
        "advised": advised, "right": correct_advised,
    }


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """95% Wilson interval for k of n: honest at the edges, where 7 of 7 is
    not 100% but somewhere above 0.65."""
    if not n:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return (round(max(0.0, c - h), 4), round(min(1.0, c + h), 4))
