# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""One open question per problem.

A problem can be advised more than once — a second opinion, a re-decide after
a new model ships, the same photograph sent twice — and each advice used to
add its own follow-up. They came due on the same day and asked the same
question about the same disease, so the home screen stacked identical cards
and answering one left the others sitting there. Found on the demonstration
rice field, which had two for problem 121 and five in all.

`escalate()` had guarded against exactly this for cases since it was written.
Scheduling a follow-up had not.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app import clock
from app import services
from app.db import Base, SessionLocal, engine
from app.kb import get_kb
from app.models import Case, FollowUp, Farm, Problem

SOWN = clock.today() - timedelta(days=60)


@pytest.fixture()
def db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as s:
        yield s


def _problem(db) -> Problem:
    farm = Farm(farmer_name="Sunita", crop="rice", sowing_date=SOWN, district="Bhandara",
                lat=21.17, lon=79.65, area_acres=2, is_demo=True)
    db.add(farm)
    db.flush()
    problem = Problem(farm_id=farm.id, status="open", target="rice_blast")
    db.add(problem)
    db.flush()
    return problem


def _open_followups(db, problem) -> list[FollowUp]:
    return list(db.scalars(
        select(FollowUp).where(FollowUp.problem_id == problem.id, FollowUp.response.is_(None))
    ))


def test_advising_the_same_problem_twice_asks_one_question(db):
    problem = _problem(db)

    first = services._schedule_followup(db, problem)
    second = services._schedule_followup(db, problem)

    assert first.id == second.id
    assert len(_open_followups(db, problem)) == 1


def test_an_answered_follow_up_does_not_block_the_next_round(db):
    """What `respond_followup` relies on when the answer is "the same".

    The response is set before the next one is asked for, so the open-question
    guard has to be about open questions, not about any question ever asked.
    """
    problem = _problem(db)
    first = services._schedule_followup(db, problem)
    first.response = "same"
    db.flush()

    second = services._schedule_followup(db, problem)

    assert second.id != first.id
    assert len(_open_followups(db, problem)) == 1


def test_two_problems_on_one_farm_each_keep_their_own_question(db):
    """The guard is per problem, not per farm — two diseases, two questions."""
    one = _problem(db)
    two = Problem(farm_id=one.farm_id, status="open", target="rice_brown_spot")
    db.add(two)
    db.flush()

    a = services._schedule_followup(db, one)
    b = services._schedule_followup(db, two)

    assert a.id != b.id
    assert len(_open_followups(db, one)) == 1
    assert len(_open_followups(db, two)) == 1


def test_the_question_that_is_kept_is_the_one_already_due(db):
    """Returning the existing row keeps its due date.

    Handing back a later date each time something re-advised would walk the
    question into the future and it would never be asked.
    """
    problem = _problem(db)
    first = services._schedule_followup(db, problem, today=date(2026, 1, 1))

    again = services._schedule_followup(db, problem, today=date(2026, 6, 1))

    assert again.id == first.id
    assert again.due_on == first.due_on


def test_the_duplicates_the_old_behaviour_left_are_cleared_on_boot(db):
    """`db._dedupe_open_followups`, against the shape really found.

    Problem 121 on the demonstration rice field had two unanswered follow-ups
    and problem 67 on another farm had two more. The earliest survives, since
    it carries the due date the farmer was promised.
    """
    from app import db as dbmod

    problem = _problem(db)
    keep = FollowUp(problem_id=problem.id, due_on=date(2026, 10, 28))
    dupe = FollowUp(problem_id=problem.id, due_on=date(2026, 11, 4))
    answered = FollowUp(problem_id=problem.id, due_on=date(2026, 10, 1), response="same")
    db.add_all([answered, keep, dupe])
    db.commit()

    dbmod._dedupe_open_followups(db.get_bind())
    db.expire_all()

    left = _open_followups(db, problem)
    assert [f.id for f in left] == [keep.id]
    assert left[0].due_on == date(2026, 10, 28)
    # The record of what was asked and answered is not ours to delete.
    assert db.get(FollowUp, answered.id) is not None


def test_dedupe_is_safe_to_run_twice(db):
    """It runs on every boot."""
    from app import db as dbmod

    problem = _problem(db)
    db.add_all([FollowUp(problem_id=problem.id, due_on=date(2026, 10, 28)),
                FollowUp(problem_id=problem.id, due_on=date(2026, 11, 4))])
    db.commit()

    dbmod._dedupe_open_followups(db.get_bind())
    dbmod._dedupe_open_followups(db.get_bind())
    db.expire_all()

    assert len(_open_followups(db, problem)) == 1


def test_a_reminder_that_reached_no_phone_is_tried_again(monkeypatch):
    """Marked as reminded whatever the push did, one failure lost the question."""
    from datetime import date, datetime, timedelta

    from app import notify
    from app.db import Base, SessionLocal, engine
    from app.kb import get_kb
    from app.models import Farm, FollowUp, Problem

    now = datetime(2026, 9, 15, 10, 0)
    results = [{"sent": 0, "removed": 0, "failed": 1}, {"sent": 1, "removed": 0, "failed": 0}]
    monkeypatch.setattr(notify, "push", lambda *a, **k: results.pop(0))
    with SessionLocal() as db:
        Base.metadata.create_all(bind=engine)
        farm = Farm(farmer_name="x", crop="rice", sowing_date=date(2026, 8, 1), district="Bhandara",
                    lat=21.17, lon=79.65, area_acres=1)
        db.add(farm)
        db.flush()
        problem = Problem(farm_id=farm.id, status="open", target="rice_blast")
        db.add(problem)
        db.flush()
        fu = FollowUp(problem_id=problem.id, due_on=now.date() - timedelta(days=1))
        db.add(fu)
        db.flush()
        assert notify.followup_reminders(db, get_kb(), farm, now) == 0 and fu.reminded_at is None
        assert notify.followup_reminders(db, get_kb(), farm, now + timedelta(minutes=30)) == 1
        assert fu.reminded_at is not None
        db.rollback()


# --- several photos of one disease are one question -------------------------
#
# Every photo opens a problem of its own. Seven photos of false smut on one
# rice field put seven identical cards on the farmer's home screen.

def _photos(db, n: int, target: str | None = "rice_false_smut", farm: Farm | None = None) -> list[FollowUp]:
    farm = farm or _problem(db).farm
    out = []
    for i in range(n):
        p = Problem(farm_id=farm.id, status="open", target=target)
        db.add(p)
        db.flush()
        f = FollowUp(problem_id=p.id, due_on=clock.today() - timedelta(days=n - i))
        db.add(f)
        db.flush()
        out.append(f)
    return out


def test_many_photos_of_one_disease_are_asked_about_once(db):
    fus = _photos(db, 7)
    farm = db.get(Problem, fus[0].problem_id).farm
    other = _photos(db, 2, "rice_sheath_blight", farm)
    unnamed = _photos(db, 2, None, farm)

    asked = services.ask_once(db, fus + other + unnamed)

    # The newest photo speaks for its disease; what nobody has named is never merged.
    assert {f.id for f, _ in asked} == {fus[-1].id, other[-1].id, *(f.id for f in unnamed)}
    assert services.ask_once(db, []) == []


def test_the_same_disease_on_two_fields_is_two_questions(db):
    assert len(services.ask_once(db, _photos(db, 1) + _photos(db, 1))) == 2


def test_better_settles_every_photo_of_that_disease_and_nothing_else(db):
    fus = _photos(db, 3)
    farm = db.get(Problem, fus[0].problem_id).farm
    other = _photos(db, 1, "rice_sheath_blight", farm)[0]
    db.add(Case(problem_id=fus[0].problem_id, reason="LOW_CONFIDENCE", status="open"))
    db.flush()

    services.respond_followup(db, get_kb(), fus[-1], "improved", "en")

    left = db.scalars(select(FollowUp).where(FollowUp.response.is_(None))).all()
    assert [f.id for f in left] == [other.id]
    # The record an expert is still working on is theirs to close.
    assert [db.get(Problem, p).status for p in
            [f.problem_id for f in db.scalars(select(FollowUp).order_by(FollowUp.id)).all()]] == ["resolved", "open"]
    named = db.scalars(select(Problem).where(Problem.target == "rice_false_smut").order_by(Problem.id)).all()
    assert [p.status for p in named] == ["open", "resolved", "resolved"]


def test_the_same_twice_reaches_an_expert_across_two_photos(db):
    """The second "same" may be said about a newer photo; it still means eight
    days of a treatment that does nothing."""
    first = _photos(db, 1)[0]
    farm = db.get(Problem, first.problem_id).farm
    assert "case" not in services.respond_followup(db, get_kb(), first, "no_change", "en")

    newer = _photos(db, 1, farm=farm)[0]
    assert "case" in services.respond_followup(db, get_kb(), newer, "no_change", "en")


def test_the_office_rings_a_silent_farmer_once_for_one_disease(db):
    from app import office

    for f in _photos(db, 5):
        f.due_on = clock.today() - timedelta(days=6)
    db.commit()

    out = office.followup_outcomes(db, get_kb(), demo=True, officer=None)

    assert out["totals"]["due"] == 1 and out["totals"]["silent"] == 1


def test_one_reminder_for_one_disease(db, monkeypatch):
    from app import notify

    monkeypatch.setattr(notify, "quiet", lambda now: False)
    monkeypatch.setattr(notify, "push", lambda *a, **k: {"sent": 1})
    monkeypatch.setattr(notify, "delivered", lambda r: True)
    fus = _photos(db, 4)
    farm = db.get(Problem, fus[0].problem_id).farm

    assert notify.followup_reminders(db, get_kb(), farm, clock.now()) == 1
    assert notify.followup_reminders(db, get_kb(), farm, clock.now()) == 0
