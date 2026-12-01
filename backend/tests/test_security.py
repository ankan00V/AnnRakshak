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
