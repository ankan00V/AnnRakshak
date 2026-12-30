# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The confidence gate. Every diagnosis passes through `decide()` and gets
exactly one outcome: advise, clarify (Doubt Doctor) or escalate (expert).

It is plain code comparing numbers to constants — the "never give a confident
wrong answer" promise is something you can point at, not a hope in a prompt.

Order matters:
  1. not a crop photo, too blurry to read,
     or a plant that is none of our crops → retake
     unlike the photos it learnt from     → escalate
     not our crop                         → escalate
  2. top-1 below FLOOR                    → escalate
  3. top-1 and top-2 within MARGIN        → clarify if a cue separates them,
                                            else escalate
  4. clear but below GATE                 → escalate
     a lab-trained class below its own     → clarify if a cue separates it from
     higher bar (config.TARGET_GATE)          the runner-up, else escalate
     a class scored on too few held-out    → clarify if a cue separates it from
     photos (config.FEW_TEST_PHOTOS)          the runner-up, else escalate
     "healthy" has the highest bar of all   → escalate, never "all is well"
     (config.HEALTHY_GATE)
  5. top-1 is inspection-tier             → escalate (a photo can't settle it)
  6. no advisory in the knowledge base    → escalate
  7. a class no bar makes reliable        → clarify with the cue for the class it
     (config.CONFIRM_LOOKALIKE)               is most often mistaken for
  8. otherwise                            → advise

Ambiguity (3) is checked before the absolute gate (4): 0.52 vs 0.44 is worth a
question even though neither clears the gate, while 0.66 vs 0.10 is clear but
not confident enough, and goes to a human.

Every bar is judged against the model's own evidence. The learnt district
prior (engine/prior.py) may reorder close guesses and may make the gate more
careful, but it can never carry a confidence up across a bar or widen a gap
into a clear call: history is not evidence about this photo.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from app.config import FEW_TEST_PHOTOS, FLOOR, GATE, MARGIN, TARGET_PRECISION, gate_for, lookalike_for

Outcome = Literal["advise", "clarify", "escalate", "retake"]
"""'retake' is only for a photo nobody could answer from — an expert's time is
the scarcest thing in the system and should not be spent on a blurry shoe."""

RETAKE_REASONS = frozenset({"NOT_A_CROP_PHOTO", "BLURRY", "OTHER_PLANT"})
"""Out-of-scope reasons the farmer can fix with another photo, and should be
told so: not a crop at all, too blurred to read, or a plant that is none of
the four crops (a weed, a bean, a tomato). Every other out-of-scope photo is
a crop photo the model cannot read, and goes to an expert."""


@dataclass(frozen=True)
class Prediction:
    target: str
    confidence: float


@dataclass(frozen=True)
class TopK:
    predictions: list[Prediction]
    """Descending by confidence, at least two entries."""
    model_version: str
    is_stub: bool
    out_of_scope: bool = False
    oos_reason: str | None = None
    heatmap: dict | None = None
    prior_bias: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class GateDecision:
    outcome: Outcome
    reason: str
    confidence: float
    threshold: float
    alternatives: list[Prediction]
    cue_id: str | None = None


def crop_of(target: str) -> str:
    return target.split("_", 1)[0]


def short_of_target(per_class: dict[str, dict]) -> dict[str, dict[str, int]]:
    """Classes the app answers on its own that were right less often than
    TARGET_PRECISION on the test photos, with the count behind each:
    {class: {"advised": n, "right": k}}. per_class is ml/evaluate.py's
    measured.per_class. Each bar was chosen on validation photos, so a class
    can miss on test; the pooled figure hides that, this names it. Classes
    still learning are left out: they are never answered on their own."""
    return {t: {"advised": v["advised"], "right": v["right"]} for t, v in sorted(per_class.items())
            if v.get("advised") and not v.get("learning") and v["right"] / v["advised"] < TARGET_PRECISION}


def is_healthy(target: str) -> bool:
    return target.endswith("_healthy")


def threshold_of(reason: str, top_target: str | None) -> float:
    """The bar a stored decision was judged against, from its reason — so a
    past result can be shown again (in another language) with the same meter."""
    if reason == "BELOW_FLOOR":
        return FLOOR
    if reason in ("AMBIGUOUS", "AMBIGUOUS_NO_CUE"):
        return MARGIN
    if reason in ("LAB_CLASS_CONFIRM", "LAB_CLASS_BELOW_GATE", "LOOKALIKE_CONFIRM") and top_target:
        return gate_for(top_target)
    if reason in ("FEW_TEST_PHOTOS", "FEW_TEST_PHOTOS_CONFIRM", "HEALTHY", "HEALTHY_BELOW_GATE") and top_target:
        return gate_for(top_target)
    if reason == "CROP_NOT_SUPPORTED":
        return 0.0
    return GATE


def clarify_cue(reason: str, top1: str, top2: str, cue_for: Callable[[str, str], dict | None]) -> dict | None:
    """The field question a clarify decision asks. Two close guesses are told
    apart from each other, and so is a class below its own bar from the
    runner-up. Above its bar, a class no bar makes reliable is told apart from
    the class it is usually mistaken for. Shared with services.result_view,
    which shows a stored result again and has only its reason and guesses."""
    if reason in ("AMBIGUOUS", "LAB_CLASS_CONFIRM", "FEW_TEST_PHOTOS_CONFIRM"):
        return cue_for(top1, top2)
    if reason == "LOOKALIKE_CONFIRM":
        partner = lookalike_for(top1)
        return cue_for(top1, partner) if partner else None
    return None


def unbiased(topk: TopK, p: Prediction) -> float:
    """What the model itself said, before the district prior's nudge."""
    return p.confidence - topk.prior_bias.get(p.target, 0.0)


def evidence(topk: TopK, p: Prediction) -> float:
    """The confidence a bar is judged against: the model's own for this photo,
    or lower, never higher. A district's history that favours a label is
    taken off again here, so it can rank close guesses but cannot lift a
    label over FLOOR, GATE or its own bar; history against a label is kept,
    so it can only make the gate more careful."""
    return min(p.confidence, unbiased(topk, p))


def decide(
    topk: TopK,
    *,
    farm_crop: str,
    tier_of: Callable[[str], str | None],
    has_advisory: Callable[[str], bool],
    cue_for: Callable[[str, str], dict | None],
) -> GateDecision:
    preds = topk.predictions
    # No reading at all happens only to a refused photo (vision._unread: the
    # model failed to load), which is decided below before any label is used.
    top1 = preds[0] if preds else Prediction("", 0.0)
    top2 = preds[1] if len(preds) > 1 else Prediction(top1.target, 0.0)
    alts = list(preds)
    # Ranked as the prior left them; judged on the photo's own evidence.
    c1 = evidence(topk, top1)
    gap = min(top1.confidence - top2.confidence, unbiased(topk, top1) - unbiased(topk, top2))

    def out(outcome: Outcome, reason: str, threshold: float, cue_id: str | None = None):
        return GateDecision(outcome, reason, c1, threshold, alts, cue_id)

    if topk.out_of_scope:
        if topk.oos_reason in RETAKE_REASONS:
            return out("retake", topk.oos_reason, GATE)
        return out("escalate", topk.oos_reason or "OUT_OF_SCOPE", GATE)
    if not preds:
        raise ValueError("a photo with no reading must be refused, not judged")

    if crop_of(top1.target) != farm_crop:
        return out("escalate", "CROP_MISMATCH", GATE)

    if c1 < FLOOR:
        return out("escalate", "BELOW_FLOOR", FLOOR)

    if gap < MARGIN:
        cue = cue_for(top1.target, top2.target)
        if cue is None:
            return out("escalate", "AMBIGUOUS_NO_CUE", MARGIN)
        return out("clarify", "AMBIGUOUS", MARGIN, cue["id"])

    if c1 < GATE:
        return out("escalate", "BELOW_GATE", GATE)

    bar = gate_for(top1.target)
    if is_healthy(top1.target) and c1 < bar:
        # A sick plant called healthy is the miss nobody comes back from: an
        # expert looks, rather than the farmer being told all is well.
        return out("escalate", "HEALTHY_BELOW_GATE", bar)
    if c1 < bar:  # a lab-trained class, between the global gate and its own
        cue = clarify_cue("LAB_CLASS_CONFIRM", top1.target, top2.target, cue_for)
        if cue is not None:
            return out("clarify", "LAB_CLASS_CONFIRM", bar, cue["id"])
        return out("escalate", "LAB_CLASS_BELOW_GATE", bar)

    if top1.target in FEW_TEST_PHOTOS:  # right on every photo it was scored on, but too few to know
        cue = clarify_cue("FEW_TEST_PHOTOS_CONFIRM", top1.target, top2.target, cue_for)
        if cue is not None:
            return out("clarify", "FEW_TEST_PHOTOS_CONFIRM", bar, cue["id"])
        return out("escalate", "FEW_TEST_PHOTOS", bar)

    if is_healthy(top1.target):
        return out("advise", "HEALTHY", bar)

    if tier_of(top1.target) != "diagnosable":
        return out("escalate", "NOT_PHOTO_DIAGNOSABLE", GATE)

    if not has_advisory(top1.target):
        return out("escalate", "NO_KB_ENTRY", GATE)

    cue = clarify_cue("LOOKALIKE_CONFIRM", top1.target, top2.target, cue_for)
    if cue is not None:
        return out("clarify", "LOOKALIKE_CONFIRM", bar, cue["id"])

    return out("advise", "ABOVE_GATE", GATE)
