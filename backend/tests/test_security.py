"""Holes found in the security review, each pinned shut.

Every test here failed against the code before its fix. They sit together so
that the next person to loosen one of these rules finds out which promise to a
farmer they are breaking, in that promise's own words.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import SessionLocal
from app.main import app
from app.models import Case, ExpertProfile, Farm, Problem, User
from tests.test_auth import (_expert, client, expert_signup, farmer_signup, mail)  # noqa: F401  (fixtures)

SOWN = date.today() - timedelta(days=40)


def _real_farm(name="Ramesh Patil", district="Bhandara", lat=21.38123, lon=79.73456, case_for=None,
               unplaced=False) -> int:
    """A real farmer's field, with a case on it when asked: on an officer's
    desk (`case_for`), or not yet placed with anyone (`unplaced`)."""
    with SessionLocal() as db:
        farm = Farm(farmer_name=name, crop="rice", sowing_date=SOWN, district=district, village="Mohadi",
                    lat=lat, lon=lon, area_acres=2, is_demo=False)
        db.add(farm)
        db.flush()
        if case_for is not None or unplaced:
            p = Problem(farm_id=farm.id, status="open", target="rice_blast")
            db.add(p)
            db.flush()
            db.add(Case(problem_id=p.id, status="open", reason="BELOW_FLOOR", created_at=datetime.now(),
                        assigned_to=case_for))
        db.commit()
        return farm.id


# --------------------------------------------------------------------------
# F01: the farm list is the farm's own door, read as a list
# --------------------------------------------------------------------------

def test_an_unverified_officer_lists_no_farms(client, mail):
    _expert(client, mail, verified=False)
    _real_farm()
    r = client.get("/api/farms")
    assert r.status_code == 200 and r.json() == []


def test_the_demo_officer_lists_no_real_farm(client):
    real = _real_farm()
    assert client.post("/api/auth/demo", json={"role": "expert"}).status_code == 200
    ids = [f["id"] for f in client.get("/api/farms").json()]
    assert real not in ids
    assert all(f["farmer_name"] != "Ramesh Patil" for f in client.get("/api/farms").json())


def test_an_officer_lists_the_farms_behind_their_own_desk_only(client, mail):
    uid = _expert(client, mail, verified=True, supervisor=False)
    mine = _real_farm("Mine", case_for=uid)
    open_case = _real_farm("Nobody's yet", unplaced=True)
    stranger = _real_farm("Stranger")
    ids = {f["id"] for f in client.get("/api/farms").json()}
    assert ids == {mine, open_case}
    assert stranger not in ids and 1 not in ids          # nor the fixture's demo field


def test_a_supervisor_lists_their_side_of_the_demo_line(client, mail):
    _expert(client, mail, verified=True, supervisor=True)
    real = _real_farm()
    ids = {f["id"] for f in client.get("/api/farms").json()}
    assert real in ids and 1 not in ids


# --------------------------------------------------------------------------
# F05: the spray check reads its farm from the body, and still asks the rule
# --------------------------------------------------------------------------

def test_an_unverified_officer_cannot_read_a_farms_diagnosis_through_the_spray_check(client, mail):
    _expert(client, mail, verified=False)
    farm = _real_farm(unplaced=True)
    body = {"farm_id": farm, "product": "Tricyclazole"}
    assert client.post("/api/labelcheck", json=body).status_code == 403
    assert client.post("/api/labelcheck/note", json=body).status_code == 403


def test_the_demo_officer_cannot_spray_check_a_real_field(client):
    farm = _real_farm(unplaced=True)
    client.post("/api/auth/demo", json={"role": "expert"})
    assert client.post("/api/labelcheck", json={"farm_id": farm, "product": "Tricyclazole"}).status_code == 403


def test_an_officer_with_the_case_may_still_spray_check(client, mail):
    uid = _expert(client, mail, verified=True, supervisor=False)
    farm = _real_farm(case_for=uid)
    r = client.post("/api/labelcheck", json={"farm_id": farm, "product": "Tricyclazole"})
    assert r.status_code == 200 and r.json()["target"] == "rice_blast"


# --------------------------------------------------------------------------
# F14: the shared demo accounts are read, not written
# --------------------------------------------------------------------------

def test_a_demo_visitor_cannot_rename_the_demo_farmer_for_the_next(client):
    client.post("/api/auth/demo", json={"role": "farmer"})
    r = client.patch("/api/auth/me/profile", json={"name": "Visitor One", "village": "MyVillage"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "demo_read_only"
    for pref in ({"email_pref": "off"}, {"sms_pref": "off"}, {"total_land_acres": 3}):
        assert client.patch("/api/auth/me/profile", json=pref).status_code == 403
    with TestClient(app) as judge:
        me = judge.post("/api/auth/demo", json={"role": "farmer"}).json()
        assert me["name"] == "Demo farmer" and me["profile"]["village"] == "Demo"


def test_a_demo_visitor_may_still_switch_the_language(client):
    client.post("/api/auth/demo", json={"role": "farmer"})
    r = client.patch("/api/auth/me/profile", json={"lang": "mr"})
    assert r.status_code == 200 and r.json()["lang"] == "mr"


def test_a_demo_visitor_cannot_put_an_email_on_the_demo_account(client, mail):
    client.post("/api/auth/demo", json={"role": "farmer"})
    r = client.post("/api/auth/me/email", json={"email": "visitor.one@example.com"})
    assert r.status_code == 403 and not mail
    r = client.post("/api/auth/me/email/verify", json={"challenge_id": "x" * 20, "code": "123456"})
    assert r.status_code == 403
    with SessionLocal() as db:
        demo = db.scalar(select(User).where(User.email == "demo-farmer@annrakshak.local"))
        assert demo is not None and demo.pending_email is None


def test_the_demo_officer_cannot_rewrite_their_shared_record(client):
    client.post("/api/auth/demo", json={"role": "expert"})
    assert client.patch("/api/auth/me/profile", json={"organisation": "Anything at all"}).status_code == 403
    assert client.patch("/api/auth/me/profile", json={"districts": ["Bhandara"]}).status_code == 403


def test_a_demo_already_written_on_is_put_back(client):
    """A demo account written to before the rule held is restored on the next press."""
    client.post("/api/auth/demo", json={"role": "farmer"})
    with SessionLocal() as db:
        demo = db.scalar(select(User).where(User.email == "demo-farmer@annrakshak.local"))
        demo.name, demo.pending_email = "Something rude", "x@example.com"
        db.commit()
    me = client.post("/api/auth/demo", json={"role": "farmer"}).json()
    assert me["name"] == "Demo farmer" and me["pending_email"] is None
