# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""What an officer may read, and what waits until the work is theirs.

A verified officer may read a case nobody has taken yet, wherever in the state
it is, so that somebody takes it. These pin down what that does not include:
the staff's own phone numbers, the farmer's, and a key that writes into the
farmer's field."""
# ruff: noqa: F811  (the sign-in fixtures are imported from test_auth and used as arguments)

import threading
import time
from datetime import timedelta

from sqlalchemy import select

from app import clock
from app import cache, config, limits, office, sms
from app.db import SessionLocal
from app.models import Case, Confirmation, ExpertProfile, Farm, FollowUp, OfficerAction, Problem, User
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
                        lon=79.6, sowing_date=clock.today() - timedelta(days=40))
            db.add(farm)
            db.flush()
            p = Problem(farm_id=farm.id, status="open", target="rice_blast")
            db.add(p)
            db.flush()
            db.add(FollowUp(problem_id=p.id, due_on=clock.today() - timedelta(days=5)))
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


def _unnamed_case(district: str, note: str, officer: int) -> int:
    cid = _case(district=district, assigned_to=officer)
    with SessionLocal() as db:
        case = db.get(Case, cid)
        case.status = "resolved"
        db.add(Confirmation(problem_id=case.problem_id, case_id=cid, verdict="corrected", final_label="other",
                            expert_name="Dr. Far Away", notes=note))
        db.commit()
    return cid


def test_what_the_model_cannot_name_is_read_in_words_only_for_the_fields_an_officer_may_open(client, mail):
    """Any verified officer read every officer's notes, names and case numbers
    in the state here, on fields each of those is refused one at a time."""
    from app import darpan
    from app.kb import get_kb

    me = _expert(client, mail, verified=True)
    far = _officer("Far", "far@dao.test", districts=["Pune"])
    here = _unnamed_case("Bhandara", "Zinc, not blast", me)
    for _ in range(2):
        _unnamed_case("Pune", "Ramu sprayed 2 ml monocrotophos", far)
    r = client.get("/api/officials/gaps")
    out = r.json()
    assert out["total"] == 3 and [(g["case_id"], g["note"]) for g in out["rows"]] == [(here, "Zinc, not blast")]
    assert out["elsewhere"] == [{"district": "Pune", "crop": "rice", "cases": 2}]
    assert out["for_training"] == 0   # "something else" is no class to train
    assert "monocrotophos" not in r.text
    with SessionLocal() as db:
        lines = darpan.gaps_counted(db, get_kb(), demo=False, args={}, officer=db.get(User, me), text="")["lines"]
        fixed = " ".join(darpan._gaps(db, get_kb(), demo=False, args={}, officer=db.get(User, me), text="")["lines"])
    assert lines[1:] == ["· Pune · rice: 2", "· Bhandara · rice: 1"]
    assert "Zinc" in fixed and "monocrotophos" not in fixed and "Pune · rice: 2" in fixed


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


# --------------------------------------------------------------------------
# The farmer's number
# --------------------------------------------------------------------------

NUMBER = "+919812345678"


def _looks() -> list[tuple[int, int]]:
    """Who has been shown a farmer's number, and for which field."""
    with SessionLocal() as db:
        return [(a.actor_id, a.subject_id) for a in db.scalars(
            select(OfficerAction).where(OfficerAction.action == office.SEE_PHONE).order_by(OfficerAction.id))]


def test_a_case_nobody_has_taken_is_read_without_the_farmers_number(client, mail):
    """Any verified officer in the state may read an unplaced case, and the
    farmer's own phone number came with it, unrecorded."""
    me = _expert(client, mail, verified=True)
    cid = _case(phone=NUMBER, district="Pune")
    farm_id = _farm_of(cid)
    for r in (client.get(f"/api/cases/{cid}"), client.get(f"/api/officials/farms/{farm_id}")):
        assert r.status_code == 200 and NUMBER not in r.text
        assert r.json()["farm"]["phone"] is None and r.json()["farm"]["phone_held"] == "take_case"
    assert _looks() == []

    assert client.post(f"/api/cases/{cid}/take").status_code == 200
    farm = client.get(f"/api/cases/{cid}").json()["farm"]
    assert farm["phone"] == NUMBER and farm["phone_held"] is None
    assert client.get(f"/api/officials/farms/{farm_id}").json()["farm"]["phone"] == NUMBER
    assert _looks() == [(me, farm_id)] * 2, "a line each time it is handed out"
    with SessionLocal() as db:
        assert NUMBER not in str([a.detail for a in db.scalars(select(OfficerAction))])


def test_a_supervisor_sees_the_number_only_where_they_answer_for_the_district(client, mail):
    me = _expert(client, mail, verified=True, supervisor=True)
    colleague = _officer("Colleague", "colleague@dao.test", districts=["Bhandara", "Pune"])
    here, far = (_case(phone=NUMBER, district=d, assigned_to=colleague) for d in ("Bhandara", "Pune"))
    assert client.get(f"/api/cases/{here}").json()["farm"]["phone"] == NUMBER
    elsewhere = client.get(f"/api/cases/{far}").json()["farm"]
    assert elsewhere["phone"] is None and elsewhere["phone_held"] == "not_yours"
    assert _looks() == [(me, _farm_of(here))]


def test_looking_twice_does_not_push_decisions_off_the_offices_record(client, mail):
    me = _expert(client, mail, verified=True, supervisor=True)
    cid = _case(phone=NUMBER, assigned_to=me)
    for _ in range(3):
        client.get(f"/api/cases/{cid}")
    assert len(_looks()) == 3, "every look is kept"
    assert [a["action"] for a in client.get("/api/officials/actions").json()].count(office.SEE_PHONE) == 1


def test_an_officer_does_not_read_the_farmers_email_settings(client, mail):
    farmer_signup(client, mail)
    farm_id = client.get("/api/auth/me").json()["farm_ids"][0]
    assert client.get(f"/api/farms/{farm_id}/contact").status_code == 200
    client.post("/api/auth/logout")
    _expert(client, mail, verified=True, supervisor=True)
    assert client.get(f"/api/farms/{farm_id}").status_code == 200, "the field itself is theirs to open"
    assert client.get(f"/api/farms/{farm_id}/contact").status_code == 404


# --------------------------------------------------------------------------
# Keys to a field's trap or probe
# --------------------------------------------------------------------------

def _add(client, farm_id: int, label="North trap"):
    return client.post(f"/api/farms/{farm_id}/devices", json={"label": label, "kind": "trap"})


def _hello(client, token: str) -> int:
    return client.get("/api/device/hello", headers={"Authorization": f"Bearer {token}"}).status_code


def _record_of(action: str) -> list[OfficerAction]:
    with SessionLocal() as db:
        return list(db.scalars(select(OfficerAction).where(OfficerAction.action == action)))


def test_reading_a_case_nobody_has_taken_does_not_give_a_key_to_the_field(client, mail):
    """A key never expired, and any verified officer in the state could make
    one through a case nobody had taken yet."""
    me = _expert(client, mail, verified=True)
    cid = _case(district="Pune")
    farm_id = _farm_of(cid)
    assert client.get(f"/api/farms/{farm_id}/devices").status_code == 200
    assert client.get(f"/api/officials/farms/{farm_id}").json()["may_add_device"] is False
    assert _add(client, farm_id).status_code == 403
    client.post(f"/api/cases/{cid}/take")
    assert client.get(f"/api/officials/farms/{farm_id}").json()["may_add_device"] is True
    made = _add(client, farm_id)
    assert made.status_code == 201 and _hello(client, made.json()["token"]) == 200
    assert [(a.actor_id, a.subject_id) for a in _record_of("add_device")] == [(me, farm_id)]


def _mine_with_a_key(client, mail) -> tuple[int, int, int, str]:
    """An officer, the case on their desk, its field, and a key they gave it."""
    me = _expert(client, mail, verified=True)
    cid = _case(assigned_to=me)
    farm_id = _farm_of(cid)
    return me, cid, farm_id, _add(client, farm_id).json()["token"]


def _ended(client, farm_id: int, token: str) -> None:
    assert _hello(client, token) == 401
    with SessionLocal() as db:
        from app import devices
        assert [d.revoked_at is not None for d in devices.list_for_farm(db, farm_id)] == [True]
    (line,) = _record_of("device_ended")
    assert line.subject_id == farm_id and line.detail["added_by"] == "New Officer"


def test_an_officers_key_ends_when_the_case_is_answered(client, mail):
    _, cid, farm_id, token = _mine_with_a_key(client, mail)
    r = client.post(f"/api/cases/{cid}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_brown_spot", "expert_name": "x"})
    assert r.status_code == 200, r.text
    _ended(client, farm_id, token)


def test_an_officers_key_waits_with_the_case_for_a_laboratory(client, mail):
    _, cid, _, token = _mine_with_a_key(client, mail)
    assert client.post(f"/api/cases/{cid}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_brown_spot", "expert_name": "x",
        "referred_to_lab": True}).status_code == 200
    assert _hello(client, token) == 200


def test_an_officers_key_ends_when_the_case_moves_and_does_not_come_back(client, mail):
    me, cid, farm_id, token = _mine_with_a_key(client, mail)
    colleague = _officer("Colleague", "colleague@dao.test")
    with SessionLocal() as db:
        db.get(Case, cid).assigned_to = colleague
        db.commit()
    _ended(client, farm_id, token)
    with SessionLocal() as db:
        db.get(Case, cid).assigned_to = me
        db.commit()
    assert _hello(client, token) == 401


def test_an_officers_key_ends_with_their_badge(client, mail):
    me, _, farm_id, token = _mine_with_a_key(client, mail)
    with SessionLocal() as db:
        office.set_verified(db, me, False)
    _ended(client, farm_id, token)


def test_a_supervisors_key_lasts_while_they_cover_the_district(client, mail):
    me = _expert(client, mail, verified=True, supervisor=True)
    farm_id = _farm_of(_case())
    token = _add(client, farm_id).json()["token"]
    assert _hello(client, token) == 200
    _set(me, districts=["Pune"])
    _ended(client, farm_id, token)


def test_the_farmer_sees_who_added_a_device_and_stops_any_and_an_officer_only_their_own(client, mail):
    farmer_signup(client, mail)
    farm_id = client.get("/api/auth/me").json()["farm_ids"][0]
    own = _add(client, farm_id, "My trap").json()
    assert own["yours"] and own["may_stop"] and not own["by_officer"]
    client.post("/api/auth/logout")

    me = _expert(client, mail, verified=True)
    with SessionLocal() as db:
        p = Problem(farm_id=farm_id, status="open", target="rice_blast")
        db.add(p)
        db.flush()
        db.add(Case(problem_id=p.id, status="open", reason="BELOW_GATE", assigned_to=me))
        db.commit()
    first, second = (_add(client, farm_id, x).json() for x in ("Officer trap", "Officer probe"))
    listed = {d["label"]: (d["yours"], d["may_stop"]) for d in client.get(f"/api/farms/{farm_id}/devices").json()}
    assert listed == {"My trap": (False, False), "Officer trap": (True, True), "Officer probe": (True, True)}
    assert client.post(f"/api/farms/{farm_id}/devices/{own['id']}/revoke").status_code == 403
    assert _hello(client, own["token"]) == 200
    assert client.post(f"/api/farms/{farm_id}/devices/{first['id']}/revoke").json()["revoked"]
    client.post("/api/auth/logout")

    login(client, mail, "ramesh@example.com")
    rows = {d["label"]: d for d in client.get(f"/api/farms/{farm_id}/devices").json()}
    probe = rows["Officer probe"]
    assert probe["added_by"] == "New Officer" and probe["by_officer"] and not probe["yours"] and probe["may_stop"]
    assert client.post(f"/api/farms/{farm_id}/devices/{second['id']}/revoke").status_code == 200
    assert _hello(client, second["token"]) == 401
    # The office's record holds the officer's keys, and not the farmer's own.
    assert client.post(f"/api/farms/{farm_id}/devices/{own['id']}/revoke").status_code == 200
    assert [(a.actor_id, a.detail["stopped_by"]) for a in _record_of("stop_device")] == [
        (me, "officer"), (None, "farmer")]


# --------------------------------------------------------------------------
# Ending an officer's work in one district
# --------------------------------------------------------------------------

def _remove(client, uid: int, district: str):
    return client.post(f"/api/officials/officers/{uid}/districts/remove", json={"district": district})


def test_a_supervisor_ends_an_officers_work_in_their_district_after_another_was_added(client, mail):
    """Taking the badge back needs every district the officer holds, so a
    second supervisor adding one of theirs left the first with nobody's
    permission to stop a bad officer but the server's shell."""
    officer = _expert(client, mail, verified=True)
    here, there = _case(assigned_to=officer), _case(assigned_to=officer, district="Pune")
    token = _add(client, _farm_of(here)).json()["token"]
    kept = _add(client, _farm_of(there)).json()["token"]
    # Supervisor B, in Pune, puts the officer there too.
    other = _expert(client, mail, verified=True, supervisor=True, email="b@dao.test", phone="9000000002")
    _set(other, districts=["Pune"])
    assert client.post("/api/officials/officers/districts",
                       json={"email": "new.officer@kvk.org.in", "districts": ["Pune"]}).status_code == 200
    # Supervisor A, in Bhandara.
    me = _expert(client, mail, verified=True, supervisor=True, email="a@dao.test", phone="9000000003")
    row = next(o for o in client.get("/api/officials/officers/roster").json() if o["user_id"] == officer)
    assert (row["may_change"], row["may_remove"]) == (False, ["Bhandara"])
    assert client.post(f"/api/officials/officers/{officer}/verify", json={"verified": False}).status_code == 403

    assert _remove(client, officer, "Pune").status_code == 403          # not A's to decide
    r = _remove(client, officer, "Bhandara")
    assert r.status_code == 200, r.text
    assert (r.json()["districts"], r.json()["verified"], r.json()["released"]) == (["Pune"], True, 1)
    with SessionLocal() as db:
        assert db.get(ExpertProfile, officer).districts == ["Pune"]
        assert db.get(Case, here).assigned_to is None and db.get(Case, there).assigned_to == officer
    assert _hello(client, token) == 401 and _hello(client, kept) == 200
    (line,) = _record_of("remove_district")
    assert (line.actor_id, line.subject_id, line.detail) == (
        me, officer, {"name": "New Officer", "districts": ["Bhandara"], "released": 1})
    assert _record_of("device_ended")                                   # said when it happened, not at next use
    assert officer not in [o["user_id"] for o in client.get("/api/officials/officers/roster").json()]
    assert _remove(client, officer, "Bhandara").status_code == 404      # already done


def test_an_officers_last_district_takes_the_badge_and_the_rank(client, mail):
    me = _expert(client, mail, verified=True, supervisor=True)
    last = _officer("Last", "last@dao.test", supervisor=True)
    cid = _case(assigned_to=last)
    assert _remove(client, me, "Bhandara").status_code == 403           # nobody decides about themselves
    r = _remove(client, last, "Bhandara")
    assert r.status_code == 200 and (r.json()["districts"], r.json()["verified"]) == ([], False)
    with SessionLocal() as db:
        p = db.get(ExpertProfile, last)
        assert (p.verified, p.supervisor) == (False, False)
        assert db.get(Case, cid).assigned_to is None
    assert _record_of("unverify_officer") and _record_of("remove_district")
    # Back among the sign-ups this supervisor decides on, so a mistake can be put right.
    assert last in [o["user_id"] for o in client.get("/api/officials/officers/pending").json()]


def test_only_a_real_supervisor_takes_a_district_away(client, mail):
    officer = _officer("Two", "two@dao.test", districts=["Bhandara", "Pune"])
    _expert(client, mail, verified=True)
    assert _remove(client, officer, "Bhandara").status_code == 403
    client.post("/api/auth/demo", json={"role": "expert"})
    assert _remove(client, officer, "Bhandara").json()["detail"]["code"] == "demo_read_only"
    with SessionLocal() as db:
        assert db.get(ExpertProfile, officer).districts == ["Bhandara", "Pune"]


def test_a_district_taken_away_does_not_come_back_with_one_added_at_the_same_moment(client, mail, monkeypatch):
    """The districts are one value on the record: read, changed and written by
    two supervisors together, the later write put the first one's back."""
    officer = _officer("Two", "two@dao.test", districts=["Bhandara", "Nagpur"])
    a, b = _officer("A", "a@dao.test", supervisor=True), _officer("B", "b@dao.test", districts=["Pune"], supervisor=True)
    real = office.record
    monkeypatch.setattr(office, "record", lambda *x, **k: (time.sleep(0.05), real(*x, **k)))

    def remove():
        with SessionLocal() as db:
            office.remove_district(db, officer, "Bhandara", by=db.get(User, a))

    def add():
        with SessionLocal() as db:
            office.grant_districts(db, "two@dao.test", ["Pune"], by=db.get(User, b))

    jobs = iter([remove, add])
    _at_once(2, lambda: next(jobs)())
    with SessionLocal() as db:
        assert db.get(ExpertProfile, officer).districts == ["Nagpur", "Pune"]
