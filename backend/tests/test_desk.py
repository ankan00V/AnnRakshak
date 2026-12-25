# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""An officer is told when a case lands on their desk, and the desk's clock
runs in office hours: a case escalated in the evening does not move on in the
night, and its holder hears an hour before it does."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select
from starlette.responses import Response

from app import auth, desk, mailer, notify, services
from app.db import SessionLocal
from app.kb import get_kb
from app.models import Case, OfficerPushSubscription, User
from tests.test_api import _officers, client, diagnose  # noqa: F401  (fixture)

MONDAY = datetime(2026, 12, 14)
"""A Monday. Sunday is the office's day off (config.OFFICE_DAYS_OFF)."""
ENDPOINT = "https://fcm.googleapis.com/fcm/send/officer-browser"


def at(day: datetime, hour: int, minute: int = 0) -> datetime:
    return day.replace(hour=hour, minute=minute)


def test_eight_office_hours_skip_the_night_and_the_sunday():
    assert services.office_deadline(at(MONDAY, 10), 8) == at(MONDAY, 18)
    # Half an hour on Monday evening, seven and a half on Tuesday.
    assert services.office_deadline(at(MONDAY, 17, 30), 8) == at(MONDAY + timedelta(days=1), 16, 30)
    # Escalated at night: the clock starts when the office opens.
    assert services.office_deadline(at(MONDAY, 23), 8) == at(MONDAY + timedelta(days=1), 17)
    # One hour on Saturday, none on Sunday, seven on Monday.
    saturday = MONDAY - timedelta(days=2)
    assert services.office_deadline(at(saturday, 17), 8) == at(MONDAY, 16)


def test_office_time_between_counts_only_the_open_hours():
    assert services.office_time_between(at(MONDAY, 17), at(MONDAY + timedelta(days=1), 10)) == timedelta(hours=2)
    assert services.office_time_between(at(MONDAY, 12), at(MONDAY, 11)) == timedelta()


@pytest.fixture()
def clock(monkeypatch):
    """The office clock, set by the test."""
    now = {"t": at(MONDAY, 11)}
    monkeypatch.setattr(services, "office_now", lambda: now["t"])
    return now


@pytest.fixture()
def sent(monkeypatch):
    """Every email and every push, instead of sending them."""
    out = {"mail": [], "push": []}
    monkeypatch.setattr(mailer, "send", lambda to, subject, text, html, **_: out["mail"].append(
        {"to": to, "subject": subject, "text": text}) or ("sent", None))
    monkeypatch.setattr(notify, "webpush", lambda sub, data, **kw: out["push"].append(
        {"endpoint": sub["endpoint"], "data": data, "urgency": kw["headers"]["Urgency"]}))
    return out


def _browser(user_id: int) -> None:
    with SessionLocal() as db:
        db.add(OfficerPushSubscription(user_id=user_id, endpoint=f"{ENDPOINT}-{user_id}",
                                       p256dh="p" * 40, auth="a" * 16))
        db.commit()


def test_the_officer_a_case_lands_on_is_emailed_and_pushed_at_once(client, clock, sent):
    ids = _officers(1)
    _browser(ids[0])
    case = diagnose(client, 1, "unsure")["case"]
    assert case["assigned_to"] == ids[0]
    assert [m["to"] for m in sent["mail"]] == ["officer1@kvk.test"]
    assert "New case for you" in sent["mail"][0]["subject"]
    assert "Answer by tomorrow 10:00 (8 office hours)" in sent["mail"][0]["text"]
    assert f"/officer/queue?case={case['id']}" in sent["mail"][0]["text"]
    assert len(sent["push"]) == 1 and sent["push"][0]["endpoint"].startswith(ENDPOINT)


def test_a_case_escalated_in_the_evening_does_not_move_in_the_night(client, clock, sent):
    _officers(2)
    clock["t"] = at(MONDAY, 17, 30)
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    assert sent["push"] == [], "no phone notification once the office has closed: the email waits for morning"
    assert len(sent["mail"]) == 1
    with SessionLocal() as db:
        due = db.get(Case, case_id).response_due_at
        assert due == at(MONDAY + timedelta(days=1), 16, 30)
        for hour in (21, 2, 6):
            night = at(MONDAY + timedelta(days=1 if hour < 12 else 0), hour)
            assert services.sweep_overdue_cases(db, kb=get_kb(), now=night)["moved"] == 0


def test_the_holder_is_warned_once_an_office_hour_before_it_moves(client, clock, sent):
    ids = _officers(2)
    for uid in ids:
        _browser(uid)
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    sent["mail"].clear()
    sent["push"].clear()
    tuesday = MONDAY + timedelta(days=1)
    with SessionLocal() as db:
        holder = db.get(Case, case_id).assigned_to
        # Seven office hours on Monday from 11:00, the eighth on Tuesday.
        assert db.get(Case, case_id).response_due_at == at(tuesday, 10)
        sweep = lambda t: services.sweep_overdue_cases(db, kb=get_kb(), now=t)  # noqa: E731
        assert sweep(at(MONDAY, 17, 30))["warned"] == 0, "an hour and a half of office time is still left"
        assert sweep(at(tuesday, 8, 30))["warned"] == 0, "not at home before the office opens"
        assert sweep(at(tuesday, 9, 15))["warned"] == 1
        assert sweep(at(tuesday, 9, 45))["warned"] == 0, "once per deadline"
    assert len(sent["mail"]) == 1 and "moves on today 10:00" in sent["mail"][0]["subject"]
    assert [p["urgency"] for p in sent["push"]] == ["high"]
    assert sent["push"][0]["endpoint"] == f"{ENDPOINT}-{holder}"


def test_the_desk_a_case_is_handed_to_hears_why(client, clock, sent):
    _officers(2)
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    sent["mail"].clear()
    with SessionLocal() as db:
        case = db.get(Case, case_id)
        first = case.assigned_to
        late = case.response_due_at + timedelta(minutes=1)
        assert services.sweep_overdue_cases(db, kb=get_kb(), now=late)["moved"] == 1
        second = db.get(Case, case_id).assigned_to
        assert second != first
        to = db.get(User, second).email
    assert [m["to"] for m in sent["mail"]] == [to]
    assert "moved to you" in sent["mail"][0]["subject"]
    assert "ran out of time" in sent["mail"][0]["text"]


def test_a_rolled_back_assignment_tells_nobody(client, clock, sent):
    _officers(1)
    diagnose(client, 1, "unsure")
    sent["mail"].clear()
    with SessionLocal() as db:
        case = db.scalar(select(Case))
        services.reassign_case(db, case, None)
        db.rollback()
        db.commit()
    assert sent["mail"] == []


def test_a_demo_officer_is_not_emailed(client, clock, sent):
    """A demo account's address belongs to nobody."""
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    with SessionLocal() as db:
        u = User(role="expert", name="Demo", email="demo-officer@annrakshak.test", is_demo=True)
        db.add(u)
        db.flush()
        db.get(Case, case_id).assigned_to = u.id
        out = desk.send(db, case_id, u.id, "assigned", at(MONDAY, 11))
    assert out["email"] is None and sent["mail"] == []


def _sign_in(client, user_id: int) -> None:
    with SessionLocal() as db:
        r = Response()
        auth.start_session(db, db.get(User, user_id), r, "test")
        db.commit()
    name, value = r.headers["set-cookie"].split(";")[0].split("=", 1)
    client.cookies.set(name, value)


def test_an_officer_turns_case_alerts_on_for_a_browser(client, clock, sent):
    me, other = _officers(2)
    keys = {"p256dh": "p" * 40, "auth": "a" * 16}
    assert client.post("/api/cases/push/subscribe", json={"endpoint": ENDPOINT, "keys": keys}).status_code == 401
    _sign_in(client, me)
    bad = client.post("/api/cases/push/subscribe", json={"endpoint": "https://10.0.0.5/x", "keys": keys})
    assert bad.status_code == 422, "the server only posts to a browser's own push service"
    assert client.post("/api/cases/push/subscribe", json={"endpoint": ENDPOINT, "keys": keys}).status_code == 201
    assert client.post("/api/cases/push/status", json={"endpoint": ENDPOINT}).json() == {"on": True}
    assert client.post("/api/cases/push/test").json()["sent"] == 1
    _sign_in(client, other)
    assert client.post("/api/cases/push/status", json={"endpoint": ENDPOINT}).json() == {"on": False}
    _sign_in(client, me)
    client.post("/api/cases/push/unsubscribe", json={"endpoint": ENDPOINT})
    assert client.post("/api/cases/push/status", json={"endpoint": ENDPOINT}).json() == {"on": False}


def test_a_colleague_cannot_take_over_a_browser_by_its_endpoint(client, clock, sent):
    """Subscribing with an endpoint another officer holds moved it to the
    caller, whoever they were: a colleague's case alerts then went to a
    browser of the caller's choosing, and the owner heard nothing. Only the
    browser itself, with the keys it made the subscription with, may hand it
    on (a shared office computer); and the same for turning it off."""
    me, other = _officers(2)
    keys = {"p256dh": "p" * 40, "auth": "a" * 16}
    _sign_in(client, me)
    assert client.post("/api/cases/push/subscribe", json={"endpoint": ENDPOINT, "keys": keys}).status_code == 201

    def holder() -> int:
        with SessionLocal() as db:
            return db.scalar(select(OfficerPushSubscription.user_id).where(
                OfficerPushSubscription.endpoint == ENDPOINT))

    _sign_in(client, other)
    theirs = {"p256dh": "q" * 40, "auth": "b" * 16}
    assert client.post("/api/cases/push/subscribe", json={"endpoint": ENDPOINT, "keys": theirs}).status_code == 404
    assert client.post("/api/cases/push/unsubscribe", json={"endpoint": ENDPOINT}).status_code == 404
    assert client.post("/api/cases/push/unsubscribe",
                       json={"endpoint": ENDPOINT, "keys": theirs}).status_code == 404
    assert holder() == me, "refused: still the owner's"

    _sign_in(client, me)                                          # the owner may subscribe again
    assert client.post("/api/cases/push/subscribe", json={"endpoint": ENDPOINT, "keys": keys}).status_code == 201
    assert holder() == me

    _sign_in(client, other)                                       # the same browser, the next officer
    assert client.post("/api/cases/push/subscribe", json={"endpoint": ENDPOINT, "keys": keys}).status_code == 201
    assert holder() == other
    _sign_in(client, me)
    assert client.post("/api/cases/push/unsubscribe", json={"endpoint": ENDPOINT, "keys": keys}).status_code == 200
    assert holder() is None, "and that browser may turn it off for whoever holds it"
