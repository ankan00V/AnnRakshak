# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""What a candidate model must show before it replaces the deployed one.

The checks used to be two ICAR numbers plus one bar per class the deployed
model did not know. Every class it already knew went unchecked, so a retrain
that hurt cotton or soybean would have deployed on its own; and the ICAR check
compared accuracy on about 110 advised photos against a one-point margin, where
one photo is 0.9 points — a real improvement was refused over two photos.

Now every class and every crop is compared with the deployed model on the same
held-out photos, and "worse" means worse beyond what the photo counts can
explain: a one-sided test at ALPHA, not a fixed margin. "The same photos" is
meant literally: ml/train.py scores the deployed weights on the candidate's own
test split (train.score_deployed) and hands those figures in as the baseline.
They used to be read from what the deployed model recorded on its own, older
split, which a quarter of its photos' near-twins had leaked into, so a model
could be refused or passed for the photos rather than for itself. A crop with no check at
all cannot be deployed for (ml/deploy_candidate.py), and the photos a cheap
phone takes in a hurry (ml/damage.py) are compared too.

Each check is (name, passed, value) as train.py has always recorded them; the
name starts with the crop it guards ("cotton_wilt ...", "cotton: ...") or with
"ICAR", which is how deploy_candidate.py knows which crop a failure blocks.
"""

from __future__ import annotations

import math

ALPHA = 0.05
"""One-sided significance for the headline numbers: refused only when it is
less than one chance in twenty that a model as good as the deployed one would
have scored this low on these photos."""

ALPHA_PER_CLASS = 0.01
"""Stricter per class: forty-odd classes are compared at once, and at 0.05 two
of them would fail by chance on every run."""

MIN_N = 20
"""Below this many photos a recall or a precision is not compared at all, and
the check says so: on 7 photos one mistake is fourteen points."""

NEW_CLASS_RECALL = 0.70
"""A class the deployed model did not know has nothing to be compared with; it
must reach this recall on its held-out photos (or with the backdrop swapped,
for lab photos) before it is served."""

MIN_SWAP_ROWS = 10


def _phi(z: float) -> float:
    return 0.5 * math.erfc(-z / math.sqrt(2))


def p_worse(k_new: int, n_new: int, k_old: int, n_old: int) -> float:
    """One-sided p-value that the candidate's rate is below the deployed one's:
    a pooled two-proportion z-test. Small when the candidate is plainly worse,
    near 1 when it is better."""
    if not n_new or not n_old:
        return 1.0
    pooled = (k_new + k_old) / (n_new + n_old)
    se = math.sqrt(pooled * (1 - pooled) * (1 / n_new + 1 / n_old))
    if se == 0:
        return 1.0 if k_new / n_new >= k_old / n_old else 0.0
    return _phi((k_new / n_new - k_old / n_old) / se)


def not_worse(name: str, k_new: int, n_new: int, k_old: int, n_old: int, alpha: float) -> tuple[str, bool, str]:
    """One comparison, as a recorded check."""
    if n_new < MIN_N or n_old < MIN_N:
        return (f"{name} not worse than deployed", True,
                f"too few photos to compare ({n_new} vs {n_old}, fewer than {MIN_N})")
    p = p_worse(k_new, n_new, k_old, n_old)
    return (f"{name} not worse than deployed", p >= alpha,
            f"{k_new / n_new:.3f} (n={n_new}) vs {k_old / n_old:.3f} (n={n_old}), one-sided p={p:.3f}")


def counts(rate: float | None, n: int) -> tuple[int, int]:
    """(right, n) from a recorded rate and count."""
    return (round((rate or 0.0) * n), n)


def icar_checks(test: dict, gate: dict, prev: dict) -> list[tuple[str, bool, str]]:
    """The ICAR field photos, the same 126 for every model: top-1, and
    accuracy when the gate advises."""
    n = test.get("n") or gate["n"]
    out = [not_worse("ICAR test top-1", *counts(test["accuracy"], n),
                     *counts(prev["test"]["accuracy"], prev["gate_on_test"]["n"]), ALPHA)]
    advised_new = round(gate["n"] * gate["advise_pct"] / 100)
    pg = prev["gate_on_test"]
    advised_old = round(pg["n"] * pg["advise_pct"] / 100)
    out.append(not_worse("ICAR accuracy-when-advised", *counts(gate["accuracy_when_advised"], advised_new),
                         *counts(pg["accuracy_when_advised"], advised_old), ALPHA))
    return out


def class_checks(per_class: dict, prev_per_class: dict, new_classes: list[str], swapped: dict) -> list:
    """Every class: the ones the deployed model knew are compared with it on
    held-out recall; a new one must reach NEW_CLASS_RECALL on its own."""
    out = []
    for c, v in sorted(per_class.items()):
        if c in new_classes:
            sw = swapped.get(c, {})
            if sw.get("n", 0) >= MIN_SWAP_ROWS:  # lab-backdrop photos: judge the leaf, not the backdrop
                r = sw["recall"]
                out.append((f"{c} recall after background swap >= {NEW_CLASS_RECALL:.2f}", r >= NEW_CLASS_RECALL,
                            f"{r:.3f} (n={sw['n']})"))
            else:
                r = v["recall"]
                out.append((f"{c} recall on held-out photos >= {NEW_CLASS_RECALL:.2f}", r >= NEW_CLASS_RECALL,
                            f"{r:.3f} (n={v['n']})"))
        elif c in prev_per_class:
            old = prev_per_class[c]
            out.append(not_worse(f"{c} held-out recall", *counts(v["recall"], v["n"]),
                                 *counts(old["recall"], old["n"]), ALPHA_PER_CLASS))
    return out


def crop_checks(by_crop: dict, prev_by_crop: dict | None, label: str = "accuracy-when-advised") -> list:
    """Per crop, how often the gate's direct answers are right, against the
    deployed model's on the same photos. by_crop: {crop: {"advised": n,
    "right": k}}. A crop the deployed model has no figure for (no test photo
    of a class it knows) is recorded, not compared."""
    out = []
    for crop, v in sorted(by_crop.items()):
        old = (prev_by_crop or {}).get(crop)
        if old is None:
            rate = v["right"] / v["advised"] if v["advised"] else 0.0
            out.append((f"{crop}: {label} recorded", True,
                        f"{rate:.3f} (n={v['advised']}); the deployed model has no figure to compare"))
            continue
        out.append(not_worse(f"{crop}: {label}", v["right"], v["advised"], old["right"], old["advised"], ALPHA))
    return out


BASELINE_CHECK = "deployed model scored on this candidate's test photos"


def build(icar: tuple[dict, dict] | None, prev_meta: dict | None, per_class: dict, swapped: dict,
          new_classes: list[str], by_crop: dict, damaged_by_crop: dict, baseline: dict | None = None,
          why_no_baseline: str = "not measured") -> list[tuple[str, bool, str]]:
    """Every deploy check for one candidate, in the order the report lists them.

    baseline: the deployed model on this candidate's test photos
    ({"per_class", "gate_by_crop", "gate_damaged_by_crop"}), by_crop and
    damaged_by_crop the candidate on those same photos. With a deployed model
    and no baseline nothing is compared and the candidate is refused: figures
    from another set of photos are not a comparison."""
    if not prev_meta:
        return [(f"{c} recall on held-out photos >= {NEW_CLASS_RECALL:.2f}", v["recall"] >= NEW_CLASS_RECALL,
                 f"{v['recall']:.3f} (n={v['n']})") for c, v in sorted(per_class.items())]
    checks = icar_checks(*icar, prev_meta) if icar else []
    if baseline is None:
        return [*checks, (BASELINE_CHECK, False, why_no_baseline)]
    checks += class_checks(per_class, baseline.get("per_class", {}), new_classes, swapped)
    checks += crop_checks(by_crop, baseline.get("gate_by_crop"))
    checks += crop_checks(damaged_by_crop, baseline.get("gate_damaged_by_crop"),
                          "accuracy-when-advised on blurred and JPEG-damaged photos")
    return checks


OTHER_PLANT_ADVISE_MAX = 0.05
"""The most of the held-out other-plant photos (data/raw/ood_plants, the half
the other-plant check was not built from) a deployed model may give disease
advice on. Before that check existed it was about one in four: a weed called
cotton wilt, with the spray ladder."""


def other_plant_check(measured: dict | None) -> tuple[str, bool, str]:
    """A model's photo checks, judged on photos of plants that are none of our
    crops: ml/fit_photo_checks.py's count for the held-out half. A model whose
    checks were never measured there fails it — nothing shows a weed is not
    advised on."""
    name = f"advice on at most {OTHER_PLANT_ADVISE_MAX:.0%} of photos of other plants"
    held = (measured or {}).get("other_plants_held_out_half")
    if not held or not held.get("n"):
        return (name, False, "not measured: run ml/fit_photo_checks.py")
    rate = held["advise"] / held["n"]
    return (name, rate <= OTHER_PLANT_ADVISE_MAX, f"{held['advise']} of {held['n']} ({rate:.1%})")


ICAR_CROPS = ("rice", "maize")
"""The crops the ICAR field photos are of: an ICAR check guards these two."""


def crops_without_checks(checks: list[dict], crops: list[str]) -> list[str]:
    """Crops none of whose checks actually measured anything — no comparison
    and no bar, or only "too few photos to compare". Deploying for one of
    those would be deploying on no evidence."""
    def measured(c: dict) -> bool:
        return "too few photos to compare" not in str(c.get("value", "")) and not c["check"].endswith("recorded")

    def guards(c: dict, crop: str) -> bool:
        name = c["check"]
        return (name.startswith(crop + "_") or name.startswith(crop + ":")
                or (name.startswith("ICAR") and crop in ICAR_CROPS))

    return [crop for crop in crops if not any(guards(c, crop) for c in checks if measured(c))]
