# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Re-read the open queue with the model that is actually deployed.

A case is a request for an expert's time, made by the model that was live when
the photo arrived. Deploy a new model and those requests stay exactly as they
were: the queue carries decisions the current model would not make, and an
officer spends their morning on them. When v9 shipped, 27 of the 28 open cases
had been decided by a model two generations old, and the queue read as a wall
of CROP_MISMATCH that the live model does not produce for those photos --
three of them were a photograph of a person, which the current model rejects
outright as not a crop photo.

This re-runs each stored photo through the live pipeline -- the same classify,
prior and gate that `services.diagnose` uses, in the same order -- and puts the
reading in front of the officer on the case itself, while the original reading
stays on the record untouched.

It only ever re-reads a case the model opened. A case a person opened -- the
farmer pressing "ask an expert", a follow-up saying the crop got worse after
spraying, an alert check that found the pest, a live walk judged over many
frames -- is a person's request, and a new model has nothing to say about it.
Those are left exactly as they are, reason and all.

What it does with a reading is deliberately narrow, and never final:

  retake    the photo is not a crop photo at all. The case says so, with
            "ask for a new photo" already chosen in the console, for an
            officer to close in one press; the farmer is then asked for
            another photo in their language (services.NEW_PHOTO_VERDICT).
            It is not closed here.
            Closing it here made the farmer's request vanish from their own
            screens with nobody having looked and nothing said.
  escalate  still an expert's call. Keep the case and update its reason, so the
            officer reads why it is in front of them now rather than why it was
            in September.
  advise /  the model is confident now, but no farmer is standing here to
  clarify   receive advice or answer a clarifying question, and an advisory
            schedules a follow-up and notifies them. The case is marked
            MODEL_NOW_CONFIDENT, which the console puts first with the model's
            answer already chosen, for an officer to confirm in one press.

Every photograph of the problem is read, not only the newest: a farmer who
sent three leaves sent three pieces of evidence. One photo that is still an
expert's call keeps the case one. The model is only "now confident" when every
crop photo it can read names the same problem; photos that disagree are put to
the officer as PHOTOS_DISAGREE. Photos that are not crop photos at all count
for nothing either way, unless none of them is a crop photo.

The reading itself goes on the case (Case.model_note), not into another
Diagnosis row. A Diagnosis is what the farmer was told -- their screens show
the newest, and the office's counts count them -- and a re-read is only a
suggestion until a person acts on it. Case.reason becomes the officer's
from the first pass, so the reason the case was opened -- the words the farmer
was shown -- is kept on the note, and their screens go on reading that
(services.opened_reason).

A case it cannot read (every photo gone, or a crop with no photo model) keeps
its decision, but the note says the deployed model looked, so it is not counted
as waiting for a re-read until another model ships.

Nothing here invents a verdict: no case is closed, no advisory is composed, no
label prior is taught, no farmer is messaged. Those all belong to a human
pressing a button.

When to run it: after every model deploy (README, "When a new model ships").
A supervisor's workload panel counts the open cases the deployed model has not
read and re-reads them in one press (POST /api/officials/cases/reread); from a
shell it is this module.

Dry run by default. `python -m app.redecide` prints what would change;
`python -m app.redecide --apply` writes it.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from time import monotonic

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app import cache, office, services
from app.config import UPLOAD_DIR
from app.db import SessionLocal
from app.engine import gate, prior, vision
from app.kb import KB, get_kb
from app.models import Case, Diagnosis, Farm, Problem, User
from app import clock

RETAKE_SUGGESTED = "retake_suggested"
REASON_UPDATED = "reason_updated"
NOW_CONFIDENT = "now_confident"
UNCHANGED = "unchanged"
SKIPPED = "skipped"

NOW_CONFIDENT_REASON = "MODEL_NOW_CONFIDENT"
"""The reason a case carries once the live model would have answered it."""
DISAGREE_REASON = "PHOTOS_DISAGREE"
"""The live model is sure of each photo, but not of the same problem in each."""

MODEL_REASONS = frozenset({
    # Why engine/gate.py sends a photo to a person (and the model's own
    # out-of-scope readings, engine/vision.py)...
    "CROP_MISMATCH", "BELOW_FLOOR", "AMBIGUOUS_NO_CUE", "BELOW_GATE", "LAB_CLASS_BELOW_GATE",
    "HEALTHY_BELOW_GATE",
    "NOT_PHOTO_DIAGNOSABLE", "NO_KB_ENTRY", "OUT_OF_SCOPE", "UNFAMILIAR_PHOTO", "NOT_A_CROP_PHOTO",
    # ...a class scored on too few test photos to answer alone (a newer model
    # may have been scored on enough), and photos no screened model read: the
    # screens were missing or the weights failed to load...
    "FEW_TEST_PHOTOS", "PHOTO_CHECKS_MISSING",
    # ...a crop that had no photo model when the photo came (it may have one now)...
    "CROP_NOT_SUPPORTED",
    # ...and what an earlier pass of this module left on a case.
    NOW_CONFIDENT_REASON, DISAGREE_REASON,
})
"""The reasons a model gave. Only a case opened for one of these is re-read.

An allow-list, not a list of the human ones, so that a reason added tomorrow
for a person's request is left alone until somebody decides otherwise."""


@dataclass
class Reread:
    """One case, as it was and as the live model reads it."""

    case_id: int
    problem_id: int
    was: str
    """The gate reason the case was opened with."""
    now: str
    """The gate reason the live model gives, or why it could not be read."""
    action: str
    old_model: str
    new_model: str | None = None


def _read_by_a_model():
    """A clause: the row is a model's decision on the case, not a photo the
    farmer added to it later ("it got worse", an answer to the officer). Those
    carry no reading, and taking one for the newest reading counted the case as
    read by an older model. A crop with no photo model is a decision."""
    return or_(Diagnosis.model_version != "none", Diagnosis.gate_reason == "CROP_NOT_SUPPORTED")


def _newest_diagnosis(db: Session, problem_id: int) -> Diagnosis | None:
    return db.scalars(
        select(Diagnosis).where(Diagnosis.problem_id == problem_id, _read_by_a_model())
        .order_by(Diagnosis.id.desc())
    ).first()


def _photos(db: Session, problem_id: int) -> list[Diagnosis]:
    """Each photograph of the problem once, oldest first, that is still on disk.

    A follow-up photo a farmer attached is evidence too (it carries no model
    reading of its own); a file an earlier pass already read is not counted
    twice. A photo of the whole field, sent because an officer asked for one,
    is not a leaf and is not read as one."""
    seen: set[str] = set()
    out = []
    for d in db.scalars(select(Diagnosis).where(Diagnosis.problem_id == problem_id).order_by(Diagnosis.id)).all():
        if d.gate_reason == "ANSWERED_FIELD_VIEW":  # app.talk.LEAF_PHOTOS
            continue
        if d.image_path and d.image_path not in seen and (UPLOAD_DIR / d.image_path).exists():
            seen.add(d.image_path)
            out.append(d)
    return out


def _read(db: Session, kb: KB, farm: Farm, diag: Diagnosis) -> tuple[gate.TopK, gate.GateDecision]:
    """One photo through the live pipeline, as `services.diagnose` reads it."""
    raw = vision.classify((UPLOAD_DIR / diag.image_path).read_bytes(), farm.crop)
    topk = prior.apply_prior(raw, services.prior_counts(db, farm.district, farm.crop))
    return topk, gate.decide(
        topk,
        farm_crop=farm.crop,
        tier_of=lambda t: kb.targets.get(t, {}).get("tier"),
        has_advisory=lambda t: t in kb.advisories,
        cue_for=kb.cue_for,
    )


def _top(decision: gate.GateDecision) -> str | None:
    return decision.alternatives[0].target if decision.alternatives else None


def _verdict(readings: list[tuple[gate.TopK, gate.GateDecision]]) -> tuple[str, str, gate.TopK, gate.GateDecision]:
    """What the photos say together: (action, case reason, and the reading
    that stands for them). `readings` is oldest first.

    Cautious on purpose. Nothing here is final, but MODEL_NOW_CONFIDENT puts
    the case first with an answer already chosen for a one-press confirm, so it
    is offered only when every crop photo agrees."""
    newest_first = readings[::-1]
    unsure = [r for r in newest_first if r[1].outcome == "escalate"]
    if unsure:
        return "", unsure[0][1].reason, *unsure[0]
    sure = [r for r in newest_first if r[1].outcome in ("advise", "clarify")]
    if not sure:  # not one crop photo among them
        return RETAKE_SUGGESTED, newest_first[0][1].reason, *newest_first[0]
    if len({_top(d) for _, d in sure}) > 1:
        return "", DISAGREE_REASON, *sure[0]
    best = max(sure, key=lambda r: r[1].confidence)
    return NOW_CONFIDENT, NOW_CONFIDENT_REASON, *best


def _read_with(case: Case, opened_by: str | None) -> str | None:
    """The model that last read this case's photo: an earlier pass of this
    module, if there was one, else the one whose reading opened it
    (`opened_by`, the newest diagnosis's model_version)."""
    return (case.model_note or {}).get("model_version") or opened_by


def _newest_version():
    """The model_version of a case's newest diagnosis, as a column of the
    query that lists the cases: one round trip for the whole queue instead of
    one per case, which against a remote database is most of the cost."""
    return (select(Diagnosis.model_version).where(Diagnosis.problem_id == Case.problem_id, _read_by_a_model())
            .order_by(Diagnosis.id.desc()).limit(1).correlate(Case).scalar_subquery())


def stale(db: Session, model_version: str, *, demo: bool | None = None) -> list[Case]:
    """Open cases a model opened, whose photo was last read by another model.

    The supervisor's workload panel counts these on every load."""
    q = (select(Case, _newest_version()).join(Problem, Problem.id == Case.problem_id)
         .join(Farm, Farm.id == Problem.farm_id)
         .where(Case.status == "open", Case.reason.in_(MODEL_REASONS)).order_by(Case.id))
    if demo is not None:
        q = q.where(Farm.is_demo.is_(demo))
    return [case for case, opened_by in db.execute(q).all()
            if opened_by is not None and _read_with(case, opened_by) != model_version]


def _still_stale(db: Session, case: Case, model_version: str) -> bool:
    """The case as it is now, not as the list read it: an officer may have
    answered it, or another pass re-read it, since."""
    db.refresh(case)
    diag = _newest_diagnosis(db, case.problem_id)
    return (case.status == "open" and case.reason in MODEL_REASONS and diag is not None
            and _read_with(case, diag.model_version) != model_version)


def _mark_skipped(db: Session, case: Case, farm: Farm, why: str, *, live: str, opened: str,
                  by: User | None) -> None:
    """Say on the case that the deployed model looked and could not read it.

    Without this the case stayed "decided by an older model" for ever: every
    press of the supervisor's re-read went over it again, reported it read,
    and the count of cases waiting for a re-read never came down -- which,
    after an erasure or a photo that never synced, is most offices.

    The note carries no outcome, because there is no reading to put in front
    of an officer (services._live_reading shows none). An earlier pass's
    reading is dropped with it: the console presents a reading as the deployed
    model's, and this one is not. For the same reason a case an earlier pass
    marked "now confident" or "photos disagree" goes back to why it was opened
    -- those words describe a reading that is no longer on it."""
    case.model_note = {"model_version": live, "skipped": why, "at": clock.now().isoformat(),
                       "opened_reason": opened}
    was = case.reason
    if was in (NOW_CONFIDENT_REASON, DISAGREE_REASON):
        case.reason = opened
    office.record(db, actor=by, demo=farm.is_demo, action="redecide", subject="case", subject_id=case.id,
                  detail={"was": was, "now": case.reason, "skipped": why, "to_model": live, "action": SKIPPED})


CASE_HOLD_S = 300
"""How long a pass that died mid-case keeps others off it. Far longer than
reading one case's photos takes; a pass that finishes lets go at once."""


def redecide(db: Session, kb: KB, *, apply: bool = False, demo: bool | None = None,
             limit: int | None = None, budget_s: float | None = None,
             by: User | None = None) -> list[Reread]:
    """Re-read every stale open case. Writes only when `apply` is true.

    `limit` caps how many cases one call reads and `budget_s` how long it
    keeps starting new ones; the rest stay stale for the next call. `by` is
    the supervisor who pressed for it, named on each line of the office's
    record; None from a shell, where the record says "system".

    Applied, each case is held while it is read (cache.hold) and committed on
    its own. A second press, or another instance, while this one is still
    reading passes over the cases it holds instead of reading them again and
    writing a second note and a second line in the record; and a request the
    browser gave up on keeps every case it finished."""
    status = vision.model_status()
    if status["is_stub"]:
        raise RuntimeError("no real model is loaded; a stub must not re-decide a real queue")
    live = status["model_version"]

    started = monotonic()
    results: list[Reread] = []
    for case in stale(db, live, demo=demo):
        if limit is not None and len(results) >= limit:
            break
        if budget_s is not None and monotonic() - started >= budget_s:
            break
        if not apply:
            results.append(_reread(db, kb, case, live, apply=False, by=by))
            continue
        key = f"redecide:case:{case.id}"
        token = cache.hold(key, CASE_HOLD_S)
        if token is None:
            continue  # another pass is reading it right now
        try:
            if _still_stale(db, case, live):
                results.append(_reread(db, kb, case, live, apply=True, by=by))
                db.commit()
        finally:
            cache.let_go(key, token)
    return results


def _reread(db: Session, kb: KB, case: Case, live: str, *, apply: bool, by: User | None) -> Reread:
    """Read one case's photos with the live model; write the note when `apply`."""
    problem = db.get(Problem, case.problem_id)
    farm = db.get(Farm, problem.farm_id)
    old = _newest_diagnosis(db, problem.id)
    was = case.reason  # read before anything below can change it
    opened = services.opened_reason(db, case)
    photos = _photos(db, problem.id)

    # The photo is the evidence. Without it the old decision is all there
    # is, and it stays as it was.
    why_not = "photo missing" if not photos else None
    if why_not is None and not kb.crops[farm.crop]["photo_diagnosis"]:
        # `services.diagnose` refuses before the classifier for these, and
        # so must this: a crop the model was never taught would otherwise
        # be given a reading here that the live app would never produce.
        # (The reverse does get re-read -- a crop that has since become
        # diagnosable is exactly the drift this pass exists for.)
        why_not = "crop not photo-diagnosable"
    if why_not is not None:
        if apply:
            _mark_skipped(db, case, farm, why_not, live=live, opened=opened, by=by)
        return Reread(case.id, problem.id, was, why_not, SKIPPED, old.model_version if old else "?")

    action, reason, topk, decision = _verdict([_read(db, kb, farm, d) for d in photos])
    if not action:  # still an expert's call
        action = REASON_UPDATED if reason != was else UNCHANGED
    split = reason == DISAGREE_REASON
    now = DISAGREE_REASON if split else decision.reason
    row = Reread(case.id, problem.id, was, now, action, old.model_version, topk.model_version)
    if not apply:
        return row

    top = topk.predictions[0] if topk.predictions else None
    case.model_note = {
        # Photos that disagree are an expert's call, and no one of their
        # answers is put forward as the model's.
        "outcome": "escalate" if split else decision.outcome, "reason": now,
        "target": None if split else (top.target if top else None),
        "confidence": round(float(decision.confidence), 4),
        "model_version": topk.model_version, "from_model": old.model_version,
        "photos": len(photos), "at": clock.now().isoformat(),
        # What the farmer was told when it went to a person. case.reason
        # becomes the officer's from here on, and their screens keep this.
        "opened_reason": opened,
    }
    # The case's due time (response_due_at) is left as it is, now-confident
    # or not: the farmer has been waiting since their photo came, and a new
    # model reading it again does not make that wait start over.
    case.reason = reason
    office.record(db, actor=by, demo=farm.is_demo, action="redecide", subject="case", subject_id=case.id,
                  detail={"was": was, "now": now, "outcome": case.model_note["outcome"], "photos": len(photos),
                          "from_model": old.model_version, "to_model": topk.model_version,
                          "action": action})
    return row


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--apply", action="store_true", help="write the changes (default: show them only)")
    ap.add_argument("--demo", choices=("yes", "no"), default="no",
                    help="the demo farms, or the real ones (default: real). One side at a time, "
                         "so a run reports on one office")
    ap.add_argument("--limit", type=int, help="stop after this many cases")
    args = ap.parse_args()

    demo = args.demo == "yes"
    with SessionLocal() as db:
        rows = redecide(db, get_kb(), apply=args.apply, demo=demo, limit=args.limit)

    if not rows:
        print("Every open case was decided by the model that is deployed.")
        return
    width = max(len(r.was) for r in rows)
    for r in rows:
        print(f"  case {r.case_id:<5} {r.was:<{width}} -> {r.now:<22} {r.action}")
    tally: dict[str, int] = {}
    for r in rows:
        tally[r.action] = tally.get(r.action, 0) + 1
    print(f"\n{len(rows)} stale case{'' if len(rows) == 1 else 's'}: "
          + ", ".join(f"{n} {a}" for a, n in sorted(tally.items())))
    if not args.apply:
        print("Nothing was written. Re-run with --apply.")


if __name__ == "__main__":
    main()
