# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The first real supervisor of a district, appointed from the server's shell.

Production never lets an officer's sign-up verify itself, and only a verified
supervisor covering a district may verify an officer in it. On a new database
nobody is that supervisor, so every officer sign-up stayed pending for ever.
`python -m app.admin make-supervisor` is the way in: narrow, on the record, and
of no use once a district has its supervisor.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app import admin, config
from app.db import SessionLocal
from app.models import ExpertProfile, OfficerAction
from test_auth import _colleague, _expert, client, farmer_signup, login, mail  # noqa: F401  fixtures

OFFICER = "new.officer@kvk.org.in"


@pytest.fixture()
def production(client, monkeypatch):  # noqa: F811
    """A real deployment: no sign-up verifies itself."""
    monkeypatch.setattr(config, "EXPERT_AUTO_VERIFY", False)
    return client


def _profile(user_id: int) -> ExpertProfile:
    with SessionLocal() as db:
        return db.get(ExpertProfile, user_id)


def _appoint(email=OFFICER, districts=None, apply=True):
    with SessionLocal() as db:
        return admin.make_supervisor(db, email, districts, apply=apply, operator="ops@server")


def test_without_apply_nothing_is_written(production, mail):  # noqa: F811
    uid = _expert(production, mail, verified=False)
    plan = _appoint(apply=False)
    assert plan["applied"] is False and plan["districts"] == ["Bhandara"]
    assert "Smt. A. Deshmukh" in plan["reporting"], "the operator checks the reporting officer first"
    p = _profile(uid)
    assert (p.verified, p.supervisor) == (False, False)
    with SessionLocal() as db:
        assert db.scalars(select(OfficerAction)).all() == []


def test_the_appointment_is_made_and_recorded_together(production, mail):  # noqa: F811
    uid = _expert(production, mail, verified=False)
    done = _appoint()
    assert done["applied"] is True
    p = _profile(uid)
    assert (p.verified, p.supervisor, p.districts) == (True, True, ["Bhandara"])
    with SessionLocal() as db:
        line = db.scalars(select(OfficerAction).where(OfficerAction.action == "appoint_supervisor")).one()
    assert line.subject_id == uid and line.is_demo is False
    assert line.detail["operator"] == "ops@server" and line.detail["districts"] == ["Bhandara"]
    assert line.detail["was"] == {"verified": False, "supervisor": False, "districts": ["Bhandara"]}


def test_the_new_supervisor_can_then_let_the_next_officer_in(production, mail):  # noqa: F811
    """The point of it: the expert-validation loop works on a real database."""
    _expert(production, mail, verified=False)
    _appoint()
    production.post("/api/auth/logout")
    assert login(production, mail, OFFICER, role="expert").status_code == 200
    second = _colleague()
    r = production.post(f"/api/officials/officers/{second}/verify", json={"verified": True})
    assert r.status_code == 200, r.text
    assert _profile(second).verified is True


def test_a_district_with_a_supervisor_is_not_bootstrapped_again(production, mail):  # noqa: F811
    """After the first, officers are verified in the console, where the office sees it."""
    _expert(production, mail, verified=False)
    _appoint()
    second = _colleague()
    with pytest.raises(admin.Refused, match="already have a supervisor"):
        _appoint("second@kvk.org.in")
    assert _profile(second).supervisor is False


def test_the_demo_officer_is_not_a_supervisor_of_anything_real(production, mail):  # noqa: F811
    """seed.py's demo officer supervises the showcase. It must not count as a
    district's supervisor, or the bootstrap would refuse every real district."""
    demo = _colleague(name="Demo expert", email="officer.demo@krishi.test", demo=True)
    with SessionLocal() as db:
        p = db.get(ExpertProfile, demo)
        p.verified, p.supervisor = True, True
        db.commit()
    _expert(production, mail, verified=False)
    assert _appoint()["applied"] is True
    with pytest.raises(admin.Refused, match="demo account"):
        _appoint("officer.demo@krishi.test")


@pytest.mark.parametrize("email,why", [
    ("nobody@kvk.org.in", "signs up first"),
    ("ramesh@example.com", "farmer's account"),
])
def test_only_an_officer_who_signed_up_can_be_appointed(production, mail, email, why):  # noqa: F811
    farmer_signup(production, mail)
    with pytest.raises(admin.Refused, match=why):
        _appoint(email)


def test_districts_are_the_governments_spelling(production, mail):  # noqa: F811
    uid = _expert(production, mail, verified=False)
    with pytest.raises(admin.Refused, match="Bandhara"):
        _appoint(districts=["Bandhara"])
    assert _profile(uid).verified is False
    assert _appoint(districts=["Gondia", "Bhandara"])["districts"] == ["Bhandara", "Gondia"]
    assert _profile(uid).districts == ["Bhandara", "Gondia"]


def test_the_command_line(production, mail, capsys):  # noqa: F811
    uid = _expert(production, mail, verified=False)
    assert admin.main(["make-supervisor", "--email", OFFICER]) == 0
    assert "re-run with --apply" in capsys.readouterr().out
    assert _profile(uid).verified is False
    assert admin.main(["make-supervisor", "--email", OFFICER.upper(), "--apply"]) == 0
    assert "Appointed" in capsys.readouterr().out
    assert _profile(uid).supervisor is True
    assert admin.main(["make-supervisor", "--email", "nobody@kvk.org.in", "--apply"]) == 1
    assert "Refused" in capsys.readouterr().err


def test_one_push_key_for_every_container(capsys):
    """The line it prints is one the app reads back into the same key."""
    from py_vapid import Vapid02

    assert admin.main(["vapid-key"]) == 0
    line = capsys.readouterr().out.strip()
    assert line.startswith('VAPID_PRIVATE_KEY="-----BEGIN') and "\n" not in line
    pem = line.split("=", 1)[1].strip('"').replace("\\n", "\n")
    assert Vapid02.from_pem(pem.encode()).public_key is not None


def test_closing_an_officers_account_takes_their_details_and_keeps_their_answers(production, mail):  # noqa: F811
    """An officer who asked for erasure was sent to somebody with no way to do it."""
    from app.models import User, UserSession

    uid = _expert(production, mail, verified=False)
    _appoint()
    with SessionLocal() as db:
        plan = admin.close_officer(db, OFFICER)
        assert plan["applied"] is False and db.get(User, uid).email == OFFICER, "shown first, nothing written"
        assert admin.close_officer(db, OFFICER, apply=True, operator="ops@server")["applied"] is True
    with SessionLocal() as db:
        user = db.get(User, uid)
        assert (user.email, user.phone, user.name) == (None, None, "(erased)")
        assert db.get(ExpertProfile, uid) is None
        assert db.scalars(select(UserSession).where(UserSession.user_id == uid)).all() == []
        line = db.scalars(select(OfficerAction).where(OfficerAction.action == "close_officer")).one()
        assert line.subject_id == uid and OFFICER not in str(line.detail)
    assert production.get("/api/auth/me").status_code == 401
    with SessionLocal() as db, pytest.raises(admin.Refused):
        admin.close_officer(db, OFFICER, apply=True)
