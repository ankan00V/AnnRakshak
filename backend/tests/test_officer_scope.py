"""What an officer may read, and what waits until the work is theirs.

A verified officer may read a case nobody has taken yet, wherever in the state
it is, so that somebody takes it. These pin down what that does not include:
the staff's own phone numbers, the farmer's, and a key that writes into the
farmer's field."""
# ruff: noqa: F811  (the sign-in fixtures are imported from test_auth and used as arguments)

import threading
import time
from datetime import date, timedelta

from sqlalchemy import select

from app import cache, config, limits, office, sms
from app.db import SessionLocal
from app.models import Case, ExpertProfile, Farm, FollowUp, OfficerAction, Problem
from tests.test_auth import _expert, client, farmer_signup, login, mail  # noqa: F401  (fixtures)
from tests.test_officer_desk import _case, _officer


def _farm_of(case_id: int) -> int:
    with SessionLocal() as db:
        return db.get(Problem, db.get(Case, case_id).problem_id).farm_id


def _set(uid: int, **profile) -> None:
    with SessionLocal() as db:
        p = db.get(ExpertProfile, uid)
        for k, v in profile.items():
            setattr(p, k, v)
        db.commit()


# --------------------------------------------------------------------------
# The office's lists
# --------------------------------------------------------------------------

def test_a_supervisors_lists_stop_at_the_districts_they_answer_for(client, mail):
    """The door into a farm was narrowed to a supervisor's own districts, and
    the lists kept a copy of the old rule: the fields to ring and the texts
    still named every farmer in the state."""
    _expert(client, mail, verified=True, supervisor=True)
    with SessionLocal() as db:
        for name, district in (("Here", "Bhandara"), ("Elsewhere", "Pune")):
            farm = Farm(farmer_name=name, village=f"{name}gaon", crop="rice", district=district, lat=21.1,
                        lon=79.6, sowing_date=date.today() - timedelta(days=40))
            db.add(farm)
            db.flush()
            p = Problem(farm_id=farm.id, status="open", target="rice_blast")
            db.add(p)
            db.flush()
            db.add(FollowUp(problem_id=p.id, due_on=date.today() - timedelta(days=5)))
            sms.record(db, farm_id=farm.id, number="+919800000001", direction="out", kind="warning",
                       status="sent", body=f"AnnRakshak: blast weather at {name}gaon")
        db.commit()
    outcomes = client.get("/api/officials/followups").json()
    assert [f["farmer"] for f in outcomes["silent"]] == ["Here"] and outcomes["totals"]["silent"] == 2
    assert [t["farmer"] for t in client.get("/api/officials/sms").json()["items"]] == ["Here"]


def test_the_staff_list_leaves_out_officers_of_other_districts(client, mail):
    """Every verified officer's own phone and email went to any supervisor in
    the state. One shared district is enough to be on the list; changing an
    officer still takes covering all of theirs."""
    me = _expert(client, mail, verified=True, supervisor=True)
    beside = _officer("Beside", "beside@dao.test", districts=["Bhandara", "Pune"])
    here = _officer("Here", "here@dao.test")
    _officer("Far", "far@dao.test", districts=["Pune"])
    r = client.get("/api/officials/officers/roster")
    assert "far@dao.test" not in r.text
    rows = {o["user_id"]: o["may_change"] for o in r.json()}
    assert rows == {me: False, beside: False, here: True}
    assert client.get("/api/officials/officers/roster", params={"district": "Pune"}).json()[0]["user_id"] == beside
    _set(me, districts=[])
    assert [o["user_id"] for o in client.get("/api/officials/officers/roster").json()] == [me]


# --------------------------------------------------------------------------
# How many advisories an hour
# --------------------------------------------------------------------------

def _at_once(n: int, work) -> list:
    """Run `work` in n threads that all start together; what each returned."""
    start, out = threading.Barrier(n), [None] * n

    def one(i: int) -> None:
        start.wait()
        out[i] = work()

    threads = [threading.Thread(target=one, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


def test_advisories_sent_together_cannot_pass_the_hourly_limit(client, mail, monkeypatch):
    """The allowance was read first and counted after the send, so requests
    made at the same moment all read the same room."""
    cache._counts.clear()
    monkeypatch.setattr(config, "MAX_ADVISORIES_PER_OFFICER_PER_HOUR", 2)
    _expert(client, mail, verified=True)
    sent = []

    def slow_issue(*_a, **_k):
        sent.append(1)
        time.sleep(0.2)   # thousands of farms take a moment, and that moment is the race
        return {"sent": 1, "alert_ids": []}

    monkeypatch.setattr(office, "issue", slow_issue)
    body = {"target": "rice_leaf_folder", "crop": "rice", "districts": ["Bhandara"]}
    codes = _at_once(6, lambda: client.post("/api/officials/advisories", json=body).status_code)
    assert sorted(codes) == [200, 200, 429, 429, 429, 429] and len(sent) == 2


def test_a_send_that_fails_gives_its_turn_back(client, mail, monkeypatch):
    cache._counts.clear()
    monkeypatch.setattr(config, "MAX_ADVISORIES_PER_OFFICER_PER_HOUR", 1)
    _expert(client, mail, verified=True)
    body = {"target": "rice_leaf_folder", "crop": "rice", "districts": ["Pune"]}
    for _ in range(3):   # not this officer's district: refused, and nothing used
        assert client.post("/api/officials/advisories", json=body).status_code == 403
    monkeypatch.setattr(office, "issue", lambda *a, **k: {"sent": 1, "alert_ids": []})
    body["districts"] = ["Bhandara"]
    assert client.post("/api/officials/advisories", json=body).status_code == 200
    assert client.post("/api/officials/advisories", json=body).status_code == 429


def test_turns_are_counted_one_at_a_time():
    """In process memory the count was read and written in two steps."""
    cache._counts.clear()

    def turn():
        try:
            return limits.reserve("t", 5, 3600)
        except limits.HTTPException:
            return None

    for _ in range(20):
        cache._counts.clear()
        taken = [x for x in _at_once(16, turn) if x]
        assert len(taken) == 5
    limits.refund(taken[0])
    assert turn() and turn() is None
