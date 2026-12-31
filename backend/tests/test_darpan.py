# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Darpan answers an officer about their district, from the district's own rows.

Krishi is the farmers' helper and is not touched by any of this.
"""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import clock
from app import cache, darpan, geo, office
from app.db import Base, SessionLocal, engine
from app.kb import get_kb
from app.main import app
from app.models import Alert, Case, ExpertProfile, Farm, Problem, User

SOWN = clock.today() - timedelta(days=60)


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(geo, "locate", lambda state, district, village=None, **_: {"lat": 21.17, "lon": 79.65})
    cache._counts.clear()
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        with SessionLocal() as db:
            for district, n in (("Bhandara", 3), ("Gondia", 2)):
                for i in range(n):
                    db.add(Farm(farmer_name=f"Sunita {district}{i}", crop="rice", sowing_date=SOWN,
                                district=district, lat=21.17, lon=79.65, area_acres=2, is_demo=True,
                                village="Sakoli"))
            db.commit()
        yield c


def _officer(demo=True):
    """The signed-in officer; made once and reused, like a real account."""
    with SessionLocal() as db:
        found = db.scalar(select(User).where(User.email == "kale@kvk.test"))
        if found:
            return found
        u = User(role="expert", name="Dr. Kale", email="kale@kvk.test", is_demo=demo)
        db.add(u)
        db.flush()
        db.add(ExpertProfile(user_id=u.id, designation="kvk_scientist", organisation="KVK",
                             employee_id="E1", qualification="phd", experience_years=9,
                             districts=["Bhandara"], crops=["rice"], specialities=[], languages=["en"],
                             verified=True, supervisor=True))
        db.commit()
        return db.get(User, u.id)


def _case(district="Bhandara", hours_old=2):
    with SessionLocal() as db:
        farm = db.scalar(select(Farm).where(Farm.district == district))
        p = Problem(farm_id=farm.id, status="open")
        db.add(p)
        db.flush()
        db.add(Case(problem_id=p.id, status="open", reason="BELOW_FLOOR",
                    created_at=clock.now() - timedelta(hours=hours_old)))
        db.commit()


def ask(text, demo=True):
    with SessionLocal() as db:
        return darpan.answer(db, get_kb(), text=text, demo=demo, officer=_officer())


def test_the_rain_answer_does_not_say_the_risk_rules_read_the_normal(client):
    """They read each field's weather; the IMD normal is a yardstick shown
    beside it. Darpan told officers the opposite."""
    with SessionLocal() as db:
        said = " ".join(darpan._rainfall(db, get_kb(), demo=False, args={}, officer=None, text="")["lines"])
    assert "1901–2015 monsoon normal" in said and "read the weather at each field, not this" in said


def test_it_answers_the_queue_from_the_real_rows(client):
    _case(hours_old=2)
    _case(hours_old=40)
    out = ask("how is the queue")
    assert out["intent"] == "queue"
    assert "2 open cases" in out["lines"][0]
    assert "1 past the 24-hour mark" in " ".join(out["lines"])
    assert any(g["to"] == "/officer/queue?overdue=1" for g in out["go"])


def test_a_district_by_name_is_understood(client):
    _case("Bhandara")
    out = ask("how is bhandara doing")
    assert out["intent"] == "district"
    assert out["lines"][0].startswith("Bhandara: 3 farms monitored, 1 case open")
    assert any("Bhandara" in g["to"] for g in out["go"])


def test_it_says_what_is_building_and_offers_the_advisory(client):
    with SessionLocal() as db:
        farm = db.scalar(select(Farm))
        db.add(Alert(farm_id=farm.id, target="rice_brown_spot", trigger="weather", level="high",
                     reason={"en": "x"}, tasks={"en": ["look"]}, issued_on=clock.today()))
        db.commit()
    out = ask("what is building this week")
    assert out["intent"] == "building"
    assert any("Brown spot" in line for line in out["lines"])
    assert any("advisories?target=rice_brown_spot" in g["to"] for g in out["go"])


def test_it_says_who_is_carrying_what(client):
    """The intent that shipped broken because no test asked it anything."""
    _case()
    out = ask("who is free")
    assert out["intent"] == "officers"
    assert out["lines"]
    assert any(g["to"] == "/officer/officers" for g in out["go"])


def test_every_intent_answers_without_falling_over(client):
    """One question per intent, so a wrong module name cannot ship again."""
    _case()
    for question, expected in [
        ("how is the queue", "queue"),
        ("how is bhandara doing", "district"),
        ("what is building", "building"),
        ("advisories issued", "advisories"),
        ("who has the most cases", "officers"),
        ("how accurate is the model", "model"),
        ("what can the model not name", "gaps"),
        ("what should i order", "inputs"),
        ("how is the rain", "rainfall"),
        ("find sunita", "farm"),
        ("what can you do", "help"),
    ]:
        out = ask(question)
        assert out["intent"] == expected, (question, out["intent"])
        assert out["lines"] and all(isinstance(line, str) for line in out["lines"])
        assert all({"label", "to"} <= set(g) for g in out["go"])


def test_it_reports_whether_an_advisory_was_acted_on(client):
    officer = _officer()
    with SessionLocal() as db:
        office.issue(db, get_kb(), target="rice_brown_spot", crop="rice", districts=["Bhandara"],
                     kind="advisory", level="high", note=None, officer=officer, demo=True)
        db.commit()
    out = ask("did anyone check the advisory")
    assert out["intent"] == "advisories"
    assert "nobody has checked yet" in " ".join(out["lines"])


def test_it_finds_a_farmer_and_links_to_the_field(client):
    out = ask("find sunita")
    assert out["intent"] == "farm"
    assert any(g["to"].startswith("/officer/farm/") for g in out["go"])


def test_it_refuses_what_it_cannot_answer_instead_of_guessing(client, monkeypatch):
    monkeypatch.setattr(darpan.llm, "enabled", lambda: False)
    out = ask("what is the price of urea in nagpur")
    assert out["intent"] == "unknown"
    assert "only answer from this district's own records" in out["lines"][0]


def test_darpan_is_for_officers_only(client, monkeypatch):
    """A farmer never reaches it, signed in or not. (Krishi stays theirs.)"""
    from app import config
    monkeypatch.setattr(config, "AUTH_ENFORCE", True)
    assert client.get("/api/darpan/hello").status_code in (401, 403)
    assert client.post("/api/darpan/ask", json={"text": "how is the queue"}).status_code in (401, 403)
    assert client.get("/api/krishi/hello").status_code == 200   # the farmers' helper is untouched


def test_demo_and_real_districts_are_answered_separately(client):
    _case("Bhandara")
    with SessionLocal() as db:                       # a real farm with its own case
        farm = Farm(farmer_name="Real", crop="rice", sowing_date=SOWN, district="Latur",
                    lat=18.4, lon=76.5, area_acres=2, is_demo=False)
        db.add(farm)
        db.flush()
        p = Problem(farm_id=farm.id, status="open")
        db.add(p)
        db.flush()
        db.add(Case(problem_id=p.id, status="open", reason="BELOW_FLOOR", created_at=clock.now()))
        db.commit()
    # The officer covers Bhandara, so the demo case is in their own first line and
    # the real one — in Latur, which they do not cover — is counted as elsewhere.
    assert "1 open case" in ask("how is the queue", demo=True)["lines"][0]
    real = ask("how is the queue", demo=False)
    assert "In Bhandara: 0 open cases" in real["lines"][0]
    assert "1 more open case outside your districts" in " ".join(real["lines"])


def test_a_question_that_is_only_filler_still_routes(client):
    """"what can you do" is what, can, you and do — every one a stop word.

    Scoring strips filler, so this question emptied out, scored against nothing
    and fell through to the model. That worked wherever there was an API key and
    answered "unknown" everywhere else: CI, an offline laptop, a rate-limited
    morning. It is also the first question a new officer asks. An example phrase
    now routes to its own intent before any scoring, and without a network call.
    """
    from app import llm

    seen = []
    real = llm.enabled
    llm.enabled = lambda: (seen.append(1), False)[1]  # the model must not be asked
    try:
        for question, want in (("what can you do", "help"), ("help", "help"),
                               ("who are you", "help"), ("monsoon", "rainfall")):
            assert ask(question)["intent"] == want, question
    finally:
        llm.enabled = real
    assert not seen, "routed through the model for a phrase it already knows"


def test_the_queue_is_scoped_to_the_officers_own_districts(client):
    """An officer covering Bhandara should not have to read Gondia's backlog to
    find their own — but nothing may disappear either."""
    _case("Bhandara")
    _case("Gondia")
    out = ask("how is the queue")
    assert out["lines"][0].startswith("In Bhandara: 1 open case")
    assert "1 more open case outside your districts" in " ".join(out["lines"])


def test_an_officer_can_ask_what_is_on_their_own_desk(client):
    _case("Bhandara", hours_old=40)
    me = _officer()
    with SessionLocal() as db:
        case = db.scalar(select(Case))
        case.assigned_to = me.id
        db.commit()
    out = ask("what is on my desk")
    assert out["intent"] == "mine"
    said = " ".join(out["lines"])
    assert "1 case on your desk" in said
    assert "past the 24-hour mark" in said
    assert any(g["to"] == "/officer/queue?scope=mine" for g in out["go"])


def test_the_briefing_covers_the_queue_what_is_building_and_advisories(client):
    _case("Bhandara")
    out = ask("brief me")
    assert out["intent"] == "brief"
    said = " ".join(out["lines"])
    assert "In Bhandara" in said and "1 case open" in said
    assert "Building:" in said or "Nothing is building" in said


def test_the_greeting_knows_the_officer_and_the_standing_numbers(client):
    _case("Bhandara")
    with SessionLocal() as db:
        out = darpan.hello(db, _officer(), demo=True)
    assert "Kale" in out["greeting"] and "Bhandara" in out["greeting"]
    assert "1 case open" in out["greeting"]
    assert any(s["text"] == "brief me" for s in out["suggestions"])
    # a supervisor is offered the one question only they can act on
    assert any("verif" in s["text"] for s in out["suggestions"])


def test_it_says_which_way_the_numbers_are_going(client):
    _case("Bhandara")
    out = ask("is it getting worse than last week")
    assert out["intent"] == "trend"
    said = " ".join(out["lines"])
    assert "Cases:" in said and "this week" in said


def test_officer_performance_needs_a_resolved_case_before_it_claims_anything(client):
    out = ask("how are my officers doing")
    assert out["intent"] == "performance"
    assert "nothing to measure" in " ".join(out["lines"])


def test_darpan_does_not_read_the_roster_to_an_ordinary_officer(client):
    """"Who is free" is the district's staffing. An officer who is not a
    supervisor is told about their own desk instead."""
    _case("Bhandara")
    me = _officer()
    with SessionLocal() as db:
        db.get(ExpertProfile, me.id).supervisor = False
        db.commit()
    out = ask("who is free")
    assert out["intent"] == "officers"
    said = " ".join(out["lines"])
    assert "desk" in said or "assigned to you" in said
    assert "carrying the most" not in said

    with SessionLocal() as db:          # a supervisor still gets the roster
        db.get(ExpertProfile, me.id).supervisor = True
        db.commit()
    assert "Every desk is clear." in " ".join(ask("who is free")["lines"]) or \
        "carrying the most" in " ".join(ask("who is free")["lines"])


def test_it_says_whether_the_advice_worked_and_who_never_answered(client):
    from app import darpan
    from app.models import FollowUp

    with SessionLocal() as db:
        farms = db.scalars(select(Farm)).all()
        for farm, answer, ago in zip(farms, ["improved", "improved", "no_change", None, None], [4, 5, 4, 6, 1]):
            p = Problem(farm_id=farm.id, status="open", target="rice_blast")
            db.add(p)
            db.flush()
            db.add(FollowUp(problem_id=p.id, due_on=clock.today() - timedelta(days=ago), response=answer))
        db.commit()
        out = office.followup_outcomes(db, get_kb(), demo=True, officer=_officer())
        assert out["totals"] == {"due": 5, "answered": 3, "improved": 2, "no_change": 1, "got_worse": 0,
                                 "not_tried": 0, "silent": 1}
        assert [r["days_overdue"] for r in out["silent"]] == [6]  # due yesterday is not silent yet
        said = darpan.answer(db, get_kb(), text="did the advice work", demo=True, officer=_officer())
        assert said["intent"] == "followups"
        assert "2 better" in said["lines"][0] and "Worth a call" in said["lines"][-1]
