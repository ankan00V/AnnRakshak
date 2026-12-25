# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The farmer → Doubt Doctor → expert → spread loop over HTTP, with the
network stubbed so tests never depend on a weather API being up."""

import io
from collections import Counter
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import func, select

from app import cache, clock, config, geo, services
from app.db import Base, SessionLocal, engine
from app.engine import phenology
from app.engine.weather import Day, Window
from app import kb as kb_module
from app.main import app
from app.models import Advisory, Alert, Case, Diagnosis, Farm, OfficerAction, Problem, Season, User
from tests.photos import leaf_jpeg


def _leaf_jpeg() -> bytes:
    return leaf_jpeg()


def _grey_jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (320, 240), (128, 128, 128)).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture()
def client(monkeypatch):
    humid = Window([Day(clock.today() - timedelta(6 - i), 92, 23, 30, 6.0) for i in range(7)], "test", None)
    monkeypatch.setattr(services, "fetch_window", lambda lat, lon: humid)
    monkeypatch.setattr(services, "fetch_month_rain", lambda lat, lon: None)
    # Place lookups stay offline: every district is at Bhandara's headquarters,
    # and any point reverse-geocodes to Kapurthala, Punjab.
    monkeypatch.setattr(geo, "locate", lambda state, district, village=None, **_: {"lat": 21.168, "lon": 79.649})
    monkeypatch.setattr(geo, "reverse", lambda lat, lon, **k: {"state": "Punjab", "district": "Kapurthala",
                                                              "village": "Phagwara"})
    cache._counts.clear()  # rate-limit windows are process-wide; don't bill the next test
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        with SessionLocal() as db:
            sown = clock.today() - timedelta(days=60)
            for lat, lon in [(21.17, 79.65), (21.18, 79.66), (21.60, 79.90)]:  # two near, one far
                db.add(Farm(farmer_name="t", crop="rice", sowing_date=sown, district="Bhandara",
                            lat=lat, lon=lon, area_acres=2))
            db.add(Farm(farmer_name="t", crop="cotton", sowing_date=sown, district="Yavatmal",
                        lat=20.39, lon=78.12, area_acres=2))
            db.commit()
        yield c


def diagnose(c, farm_id, scenario, img=None):
    return c.post(f"/api/farms/{farm_id}/diagnose",
                  files={"image": ("x.jpg", img or _leaf_jpeg(), "image/jpeg")},
                  data={"lang": "en", "demo_scenario": scenario}).json()


def _officers(n=5, district="Bhandara", verified=True):
    """n verified officers covering one district."""
    from app.models import ExpertProfile, User
    ids = []
    with SessionLocal() as db:
        for i in range(n):
            u = User(role="expert", name=f"Officer {i + 1}", email=f"officer{i + 1}@kvk.test")
            db.add(u)
            db.flush()
            db.add(ExpertProfile(user_id=u.id, designation="kvk_scientist", organisation="KVK",
                                 employee_id=f"E{i}", qualification="msc_agri", experience_years=5,
                                 districts=[district], crops=["rice"], specialities=["plant_pathology"],
                                 languages=["en"], verified=verified))
            ids.append(u.id)
        db.commit()
    return ids


def test_cases_spread_across_the_districts_officers(client):
    """Five officers, five escalations: nobody is handed a second while another
    is still empty."""
    ids = _officers(5)
    for _ in range(5):
        r = diagnose(client, 1, "unsure")
        assert r["gate"]["outcome"] == "escalate"
    with SessionLocal() as db:
        from app.models import Case
        holding = Counter(c.assigned_to for c in db.scalars(select(Case)).all())
    assert set(holding) == set(ids) and set(holding.values()) == {1}


def test_next_case_goes_to_the_officer_holding_least(client):
    ids = _officers(5)
    first = diagnose(client, 1, "unsure")  # a real problem to hang the load on
    with SessionLocal() as db:
        from app.models import Case
        problem_id = db.get(Case, first["case"]["id"]).problem_id
        # 4, 6, 8, 2, 5 open cases, as if the morning had already happened.
        for uid, load in zip(ids, [4, 6, 8, 2, 5], strict=True):
            held = db.scalar(select(func.count(Case.id)).where(
                Case.assigned_to == uid, Case.status == "open")) or 0
            for _ in range(load - held):
                db.add(Case(problem_id=problem_id, reason="BELOW_FLOOR", status="open",
                            assigned_to=uid, assigned_at=clock.now()))
        db.commit()
    r = diagnose(client, 1, "unsure")
    with SessionLocal() as db:
        from app.models import Case
        case = db.get(Case, r["case"]["id"])
        assert case.assigned_to == ids[3]  # the one holding 2


def test_a_case_in_a_district_with_no_officer_stays_in_everyones_queue(client):
    _officers(2, district="Nagpur")  # nobody covers Bhandara...
    r = diagnose(client, 1, "unsure")
    with SessionLocal() as db:
        from app.models import Case
        # ...so it still gets routed rather than stranded: the fallback is every officer.
        assert db.get(Case, r["case"]["id"]).assigned_to is not None


def test_unverified_officers_are_never_given_cases(client):
    _officers(3, verified=False)
    r = diagnose(client, 1, "unsure")
    with SessionLocal() as db:
        from app.models import Case
        assert db.get(Case, r["case"]["id"]).assigned_to is None


def test_supervisor_can_route_a_backlog_and_see_the_load(client):
    """Cases raised before any officer existed are not stranded: the office
    presses route once and they land on the freest desks."""
    for _ in range(4):
        diagnose(client, 1, "unsure")
    before = client.get("/api/officials/workload").json()
    assert before["unassigned"] == 4 and before["officers"] == []

    ids = _officers(2)
    routed = client.post("/api/officials/cases/route").json()
    assert routed == {"considered": 4, "assigned": 4}

    after = client.get("/api/officials/workload").json()
    assert after["unassigned"] == 0 and after["open_total"] == 4
    assert sorted(o["open_cases"] for o in after["officers"]) == [2, 2]  # split evenly
    assert {o["user_id"] for o in after["officers"]} == set(ids)
    assert all(o["oldest_wait_hours"] is not None for o in after["officers"])


def test_a_case_can_be_placed_by_name_when_there_is_nobody_to_be(client):
    """These flows run with sign-in off, where there is no officer to be and so
    no supervisor to check. Who may place a case by name when sign-in is on is
    held in test_auth.py."""
    ids = _officers(3)
    r = diagnose(client, 1, "unsure")
    case_id = r["case"]["id"]
    out = client.post(f"/api/cases/{case_id}/reassign", json={"to_user_id": ids[2]}).json()
    assert out["assigned_to"] == ids[2]
    assert client.get(f"/api/cases/{case_id}").json()["case"]["assigned_to"] == ids[2]


def test_handing_a_case_on_without_a_name_finds_the_freest_officer(client):
    ids = _officers(2)
    first = diagnose(client, 1, "unsure")["case"]["id"]
    second = diagnose(client, 1, "unsure")["case"]["id"]
    # Both officers now hold one. Handing the first on must not give it back to
    # its current holder while the other is equally free.
    holder = client.get(f"/api/cases/{first}").json()["case"]["assigned_to"]
    out = client.post(f"/api/cases/{first}/reassign", json={}).json()
    assert out["assigned_to"] in ids and out["assigned_to"] != holder
    assert client.get(f"/api/cases/{second}").json()["case"]["assigned_to"] is not None


def test_the_only_officer_in_a_district_keeps_a_case_handed_on(client):
    """Nobody else to give it to: better the same desk than nobody's."""
    ids = _officers(1)
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    assert client.post(f"/api/cases/{case_id}/reassign", json={}).json()["assigned_to"] == ids[0]


def test_a_resolved_case_cannot_be_handed_on(client):
    _officers(2)
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_brown_spot", "expert_name": "Dr. Kale"})
    assert client.post(f"/api/cases/{case_id}/reassign", json={}).status_code == 409


def test_a_supervisor_cannot_admit_an_officer_into_districts_they_do_not_hold(client):
    """Overlap is not authority. A supervisor covering one district admitting an
    officer whose post claims three would be handing out reach into two they do
    not hold — and with the rank, the power to admit others there too."""
    import pytest

    from app import office
    from app.models import ExpertProfile, User

    with SessionLocal() as db:
        boss = User(role="expert", name="Boss", email="boss@kvk.test")
        hand = User(role="expert", name="Newcomer", email="new@kvk.test")
        db.add_all([boss, hand])
        db.flush()
        db.add(ExpertProfile(user_id=boss.id, designation="kvk_scientist", organisation="KVK",
                             employee_id="B1", qualification="phd", experience_years=9,
                             districts=["Bhandara"], crops=["rice"], specialities=["plant_pathology"],
                             languages=["en"], verified=True, supervisor=True))
        db.add(ExpertProfile(user_id=hand.id, designation="agri_officer", organisation="DoA",
                             employee_id="N1", qualification="msc_agri", experience_years=2,
                             districts=["Bhandara", "Nagpur"], crops=["rice"],
                             specialities=["entomology"], languages=["en"], verified=False))
        db.commit()
        boss_id, hand_id = boss.id, hand.id

    with SessionLocal() as db:
        with pytest.raises(PermissionError) as e:
            office.set_verified(db, hand_id, True, supervisor=True, by=db.get(User, boss_id))
        assert "Nagpur" in str(e.value)


def test_taking_the_badge_back_takes_the_rank_with_it(client):
    """Otherwise an officer sent away and later let back in picks the rank up
    again on the way, which nobody asked for and nobody would see happen."""
    from app import office
    from app.models import ExpertProfile, User

    with SessionLocal() as db:
        boss = User(role="expert", name="Boss2", email="boss2@kvk.test")
        them = User(role="expert", name="OnLeave", email="leave@kvk.test")
        db.add_all([boss, them])
        db.flush()
        for u, sup in ((boss, True), (them, True)):
            db.add(ExpertProfile(user_id=u.id, designation="kvk_scientist", organisation="KVK",
                                 employee_id=f"X{u.id}", qualification="phd", experience_years=9,
                                 districts=["Bhandara"], crops=["rice"],
                                 specialities=["plant_pathology"], languages=["en"],
                                 verified=True, supervisor=sup))
        db.commit()
        boss_id, them_id = boss.id, them.id

    with SessionLocal() as db:
        office.set_verified(db, them_id, False, by=db.get(User, boss_id))
    with SessionLocal() as db:
        assert db.get(ExpertProfile, them_id).supervisor is False


def test_an_advisory_is_confined_to_the_districts_an_officer_covers(monkeypatch):
    """An advisory is a message to every farm of a crop in a district. Nothing
    compared the list in the request against the patch the officer was verified
    for — and an empty list meant everywhere, not everywhere-of-mine."""
    import pytest
    from fastapi import HTTPException

    from app.routers import officials as o

    monkeypatch.setattr(config, "AUTH_ENFORCE", True)
    monkeypatch.setattr(o, "_me", lambda request, db: object())
    monkeypatch.setattr(o, "_mine", lambda request, db: ["Bhandara", "Nagpur"])

    assert o._within_reach(None, None, ["Bhandara"]) == ["Bhandara"]
    assert o._within_reach(None, None, []) == ["Bhandara", "Nagpur"]   # mine, not everywhere

    with pytest.raises(HTTPException) as e:
        o._within_reach(None, None, ["Latur"])
    assert e.value.status_code == 403 and "Latur" in e.value.detail

    # An officer with no districts has no patch to address, which is not the
    # same as having all of them.
    monkeypatch.setattr(o, "_mine", lambda request, db: [])
    with pytest.raises(HTTPException) as e:
        o._within_reach(None, None, [])
    assert e.value.status_code == 403


def test_the_verdict_reaches_the_farmer_who_asked_for_it(client, monkeypatch):
    """propagate() warns the farms around this one and excludes the origin by
    design, which left the farmer who actually sent the photograph as the only
    party the answer never reached: they had to reopen the app and find their
    own way into History to learn that somebody had replied."""
    from app import notify

    sent, pushed = [], []
    monkeypatch.setattr(notify.broker, "publish", lambda fid, ev: sent.append((fid, ev)) or 1)
    monkeypatch.setattr(notify, "push", lambda db, fid, payload, **kw: pushed.append((fid, payload)) or {
        "sent": 1, "removed": 0, "failed": 0})

    _officers(2)
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_brown_spot", "expert_name": "Dr. Kale"})

    assert sent, "no open tab was told the expert had answered"
    # The neighbours' outbreak alerts follow it now (services.resolve_case),
    # so the verdict is looked for rather than taken as the last event.
    farm_id, event = next((f, e) for f, e in sent if e["type"] == "verdict")
    assert farm_id == 1
    assert event["url"].startswith("/app/history/"), "the farmer must land on the verdict itself"
    assert event["title"] and event["body"]
    assert any(fid == 1 for fid, _ in pushed), "no phone notification for the farmer who asked"


def test_a_verdict_of_nothing_found_still_reaches_the_farmer(client, monkeypatch):
    from app import notify

    sent = []
    monkeypatch.setattr(notify.broker, "publish", lambda fid, ev: sent.append(ev) or 1)
    monkeypatch.setattr(notify, "push", lambda db, fid, payload, **kw: {"sent": 0, "removed": 0, "failed": 0})
    _officers(2)
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "healthy", "expert_name": "Dr. Kale"})
    assert sent and sent[-1]["type"] == "verdict"


def test_a_failed_push_does_not_undo_a_committed_verdict(client, monkeypatch):
    """A dead push endpoint is not a failed verdict."""
    from app import notify

    monkeypatch.setattr(notify, "verdict_reached",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("push is down")))
    _officers(2)
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    r = client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_brown_spot", "expert_name": "Dr. Kale"})
    assert r.status_code == 200 and r.json()["final_label"] == "rice_brown_spot"


def test_the_wait_a_farmer_is_quoted_is_their_own_queue(client):
    """Position and ETA were counted over every open case in the database, so a
    farmer in one district was told to wait behind cases whose officers will
    never see theirs — and the count crossed the demo line in both directions.
    Cases route on the district and that line, so the queue is the one those
    two define."""
    from app.models import Farm

    with SessionLocal() as db:
        here = db.get(Farm, 1)
        here.is_demo = False
        # A field of the same crop in another district, and a demo field in
        # this one. Neither is a case this farmer waits behind.
        for district, is_demo in (("Nagpur", False), (here.district, True)):
            db.add(Farm(farmer_name="Elsewhere", phone=f"9100{district[:3]}{int(is_demo)}",
                        lang="en", crop=here.crop, sowing_date=here.sowing_date,
                        date_basis=here.date_basis, state=here.state, district=district,
                        village="V", lat=here.lat, lon=here.lon, area_acres=1.0,
                        is_demo=is_demo, status="growing"))
        db.commit()
        other_ids = [f.id for f in db.query(Farm).filter(Farm.farmer_name == "Elsewhere").all()]

    # One escalated case on each of the two neighbours, then one of our own.
    for fid in other_ids:
        diagnose(client, fid, "unsure")
    mine = diagnose(client, 1, "unsure")["case"]

    assert mine["queue_position"] == 1, (
        "a farmer was told to wait behind cases in another district, or across the demo line")


def test_the_farmer_is_told_the_desks_deadline_not_a_number_of_minutes(client, monkeypatch):
    """It said "about 20 minutes" — queue position times twenty — at any hour,
    while the desk had eight office hours. The farmer is told when the expert
    has to answer by, and a case nobody has taken says so."""
    from app import clock

    _officers(1)
    case = diagnose(client, 1, "unsure")["case"]
    assert "eta_minutes" not in case
    due = datetime.fromisoformat(case["respond_by"])
    expected = services.office_deadline(services.office_now(), config.CASE_RESPONSE_HOURS)
    assert abs(expected - due) <= timedelta(minutes=1)
    assert due > clock.now()

    from app import krishi
    brief = {"respond_by": "2026-12-15T10:00:00", "queue_position": 1}
    monkeypatch.setattr(services, "office_now", lambda: datetime(2026, 12, 14, 17, 0))
    assert krishi._case_waiting(brief, "Blast", "en") == "Blast: with an expert, who answers by tomorrow 10:00."
    assert "उद्या 10:00" in krishi._case_waiting(brief, "करपा", "mr")
    assert "number 1 in the queue" in krishi._case_waiting(brief | {"respond_by": None}, "Blast", "en")


def test_a_spread_warning_does_not_cross_the_demo_line_or_reach_a_cleared_field(client):
    """propagate() warns every farm of the crop within the radius. Without the
    two lines the rest of the app keeps, a real case warned the demonstration
    fields the next visitor walks into (and a demo case warned real farmers) —
    and a field whose crop is already off was told to go and inspect it."""
    from app.models import Alert, Farm

    with SessionLocal() as db:
        origin = db.get(Farm, 1)   # a real field, so it can be diagnosed on
        # A demonstration field and a harvested one, both next door, same crop.
        made = {}
        for tag, is_demo, status in (("demo", True, "growing"), ("off", False, "harvested")):
            f = Farm(farmer_name=f"Neighbour {tag}", phone=f"90000000{len(made)}", lang="en",
                     crop=origin.crop, sowing_date=origin.sowing_date, date_basis=origin.date_basis,
                     state=origin.state, district=origin.district, village=origin.village,
                     lat=origin.lat, lon=origin.lon, area_acres=1.0,
                     is_demo=is_demo, status=status)
            db.add(f)
            db.flush()
            made[tag] = f.id
        db.commit()
        before = {a.id for a in db.query(Alert).all()}

    _officers(2)
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_brown_spot", "expert_name": "Dr. Kale"})

    with SessionLocal() as db:
        fresh = [a for a in db.query(Alert).all() if a.id not in before and a.trigger == "spread"]
        warned = {a.farm_id for a in fresh}
    assert made["demo"] not in warned, "a real case warned a demonstration field"
    assert made["off"] not in warned, "a field whose crop is already off was told to inspect it"


def test_a_healthy_verdict_is_shown_to_the_farmer_not_left_as_a_dash(client):
    """"healthy" and "something else" are not knowledge-base labels, so
    resolving a case to one clears problem.target — which left the farmer's own
    history showing a dash. "Your crop is fine" is the most reassuring thing
    this app can say and it was the one verdict rendered as nothing."""
    _officers(2)
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "healthy", "expert_name": "Dr. Kale"})

    home = client.get("/api/farms/1/home?lang=en").json()
    rows = [p for p in home["problems"] if p["target"] is None]
    assert rows, "the resolved problem should be in the farmer's history"
    assert rows[0]["name"], "the farmer is shown a dash where the verdict should be"
    assert "healthy" in rows[0]["name"].lower()


def test_expert_can_record_a_healthy_plant(client):
    """The model saw a disease; the officer looked and the crop is fine."""
    _officers(2)
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    out = client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "healthy", "expert_name": "Dr. Kale"}).json()
    assert out["final_label"] == "healthy"
    assert out["verdict"] == "corrected"      # the model put forward a disease and was wrong
    assert out["spread_alerts"] == 0          # nobody is warned about a healthy field
    assert out["followup"] is None            # and there is nothing to follow up


def test_expert_can_record_something_the_app_cannot_name(client):
    _officers(2)
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    out = client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "corrected", "final_label": "other", "expert_name": "Dr. Kale",
        "notes": "Zinc deficiency — interveinal chlorosis on the older leaves."}).json()
    assert out["final_label"] == "other" and out["spread_alerts"] == 0
    # No authored advisory exists for it, so the app offers none.
    assert out["followup"] is None


def test_something_else_must_be_named(client):
    _officers(2)
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    r = client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "corrected", "final_label": "other", "expert_name": "Dr. Kale"})
    assert r.status_code == 422 and "note" in r.json()["detail"]


def test_a_sentinel_verdict_teaches_the_prior_nothing(client):
    """'Healthy' is not a label the model can be nudged towards."""
    from app.models import LabelPrior
    _officers(2)
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "healthy", "expert_name": "Dr. Kale"})
    with SessionLocal() as db:
        rows = db.scalars(select(LabelPrior)).all()
        assert all(r.target not in ("healthy", "other") for r in rows)
        assert all(r.confirmed == 0 for r in rows)  # only the model's own guess was marked wrong


def test_an_officer_can_ask_the_farmer_for_a_new_photo(client, monkeypatch):
    """How a case the re-read marks "not a crop photo" is closed: by a person,
    who asks the farmer for another photo in their own language. Closing it
    without a word made the farmer's request vanish from their screens."""
    from app import notify
    from app.models import Confirmation, LabelPrior
    told = []
    real = notify.verdict_reached
    monkeypatch.setattr(notify, "verdict_reached",
                        lambda *a, **k: told.append(k.get("new_photo")) or real(*a, **k))
    _officers(2)
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    out = client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "corrected", "final_label": "new_photo", "expert_name": "Dr. Kale"}).json()

    assert out["final_label"] == "new_photo" and out["spread_alerts"] == 0 and out["followup"] is None
    assert told == [True]
    with SessionLocal() as db:
        # Nobody could tell from that photo: the model is neither right nor wrong.
        assert db.scalars(select(LabelPrior)).all() == []
        assert db.scalars(select(Confirmation.taught_prior)).all() == [False]
    from app.db import init_db
    init_db()
    with SessionLocal() as db:
        assert db.scalars(select(LabelPrior)).all() == []
    summary = client.get("/api/officials/summary").json()["totals"]
    assert (summary["confirmed"], summary["corrected"], summary["field_accuracy"]) == (0, 0, None)
    rows = [p for p in client.get("/api/farms/1/home?lang=hi").json()["problems"] if p["target"] is None]
    assert rows and rows[0]["name"] == "कृपया दूसरी फ़ोटो लें"


def test_the_farmer_is_asked_for_a_new_photo_in_their_language(client, monkeypatch):
    from app import notify
    from app.kb import get_kb
    from app.models import Farm
    sent = []
    monkeypatch.setattr(notify, "push", lambda db, farm_id, payload: sent.append(payload) or {})
    monkeypatch.setattr(notify, "text_farm", lambda db, farm, **k: sent.append(k) or None)
    with SessionLocal() as db:
        farm = db.get(Farm, 1)
        farm.lang = "mr"
        db.commit()
        notify.verdict_reached(db, get_kb(), farm, 1, None, new_photo=True)
    said = str(sent)
    assert "पानाचा जवळून फोटो" in said                  # asked for a close photo, in Marathi
    assert "काही आढळले नाही" not in said                 # not told nothing was found
    assert "verdict:1:new_photo" in said


def test_the_queue_narrows_the_way_an_officer_narrows_it(client):
    """District, crop, search and 'past the SLA' are how a queue becomes work."""
    _officers(2)
    for _ in range(2):
        diagnose(client, 1, "unsure")          # farm 1: rice, Bhandara
    diagnose(client, 4, "unsure")              # farm 4: cotton, Yavatmal

    def ids(**q):
        return {c["id"] for c in client.get("/api/cases", params={"status": "open", **q}).json()}

    everything = ids()
    assert len(everything) == 3
    assert len(ids(district="Bhandara")) == 2
    assert len(ids(crop="cotton")) == 1
    assert ids(district="Bhandara") | ids(district="Yavatmal") == everything
    assert ids(q_text="Yavatmal") == ids(district="Yavatmal")
    assert ids(overdue=True) == set()          # nothing has been waiting a day yet


def test_a_morning_of_triage_moves_in_one_press(client):
    ids = _officers(3)
    cases = [diagnose(client, 1, "unsure")["case"]["id"] for _ in range(4)]
    with SessionLocal() as db:
        from app.models import Case
        for c in db.scalars(select(Case)).all():      # pile them all on one desk
            c.assigned_to = ids[0]
        db.commit()

    out = client.post("/api/cases/bulk/assign", json={"case_ids": cases, "to_user_id": None}).json()
    assert out == {"moved": 4, "skipped": 0}
    with SessionLocal() as db:
        from app.models import Case
        holders = Counter(db.get(Case, cid).assigned_to for cid in cases)
    assert max(holders.values()) <= 2 and len(holders) >= 2   # spread, not stacked


def test_stub_is_always_labelled(client):
    r = diagnose(client, 1, "clear")
    assert r["is_stub"] is True and r["model_version"] == "stub-0"


def test_no_advisory_outside_advise(client):
    for scenario in ("torn", "unsure"):
        r = diagnose(client, 1, scenario)
        assert r["gate"]["outcome"] != "advise"
        assert "advisory" not in r


def test_clarify_cant_tell_escalates_and_lands_in_bundle(client):
    r = diagnose(client, 1, "torn")
    assert r["gate"]["outcome"] == "clarify"
    out = client.post(f"/api/problems/{r['problem_id']}/clarify",
                      json={"cue_id": r["clarify"]["cue_id"], "answer": "unknown"}).json()
    assert out["outcome"] == "escalate" and "advisory" not in out
    bundle = client.get(f"/api/cases/{out['case']['id']}").json()
    assert bundle["doubt_doctor"][0]["answer"] == "unknown"
    assert bundle["photos"] and bundle["model"]["hypotheses"]


def test_clarify_yes_resolves_to_advice(client):
    r = diagnose(client, 1, "torn")
    out = client.post(f"/api/problems/{r['problem_id']}/clarify",
                      json={"cue_id": r["clarify"]["cue_id"], "answer": "yes"}).json()
    assert out["outcome"] == "advise" and out["advisory"]["ladder"][-1]["tier"] == "chemical"
    assert out["followup"]["id"]


def test_a_doubt_doctor_answer_is_to_the_question_asked_and_only_once(client):
    """The probe that found it: on a rice problem, the maize cue
    turcicum_vs_maydis_length moved the diagnosis to a maize disease with
    maize spray advice, and a second answer stacked a second advisory. The
    answer must be to the question this photo asked, once."""
    r = diagnose(client, 1, "torn")
    pid, asked = r["problem_id"], r["clarify"]["cue_id"]
    url = f"/api/problems/{pid}/clarify"

    wrong = client.post(url, json={"cue_id": "turcicum_vs_maydis_length", "answer": "yes"})
    assert wrong.status_code == 409, wrong.text
    assert client.post(url, json={"cue_id": "no_such_cue", "answer": "yes"}).status_code == 422

    first = client.post(url, json={"cue_id": asked, "answer": "yes"})
    assert first.status_code == 200 and first.json()["resolved_target"].startswith("rice_")
    again = client.post(url, json={"cue_id": asked, "answer": "no"})
    assert again.status_code == 409, "a second answer re-decided the problem"
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Advisory).where(Advisory.problem_id == pid)) == 1
        assert db.get(Problem, pid).target == first.json()["resolved_target"]

    # A photo that asked nothing takes no answer at all.
    clear = diagnose(client, 1, "clear")
    assert client.post(f"/api/problems/{clear['problem_id']}/clarify",
                       json={"cue_id": asked, "answer": "yes"}).status_code == 409


def test_a_doubt_doctor_answer_never_moves_a_field_to_another_crop(client, monkeypatch):
    """Belt and braces for a cue that pairs across crops: the field's crop
    wins, and an expert looks instead of another crop's spray being shown."""
    r = diagnose(client, 1, "torn")
    kb = kb_for_tests()
    cue = next(c for c in kb.cues if c["id"] == r["clarify"]["cue_id"])
    monkeypatch.setattr(services.doubt, "resolve", lambda c, a: "maize_turcicum_leaf_blight")
    out = client.post(f"/api/problems/{r['problem_id']}/clarify", json={"cue_id": cue["id"], "answer": "yes"})
    assert out.status_code == 200 and out.json()["outcome"] == "escalate"
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Advisory)
                         .where(Advisory.problem_id == r["problem_id"])) == 0


def test_expert_confirmation_spreads_only_within_radius(client):
    r = diagnose(client, 1, "unsure")
    case_id = r["case"]["id"]
    out = client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_sheath_blight", "expert_name": "KVK"}).json()
    assert out["spread_alerts"] == 1  # farm 2 is ~1.5 km away, farm 3 is ~50 km away
    with SessionLocal() as db:
        spread = db.scalars(select(Alert).where(Alert.trigger == "spread")).all()
        assert [a.farm_id for a in spread] == [2]
    again = client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_sheath_blight", "expert_name": "KVK"})
    assert again.status_code == 409


def test_unconfirmed_advice_does_not_spread(client):
    diagnose(client, 1, "clear")
    with SessionLocal() as db:
        assert not db.scalars(select(Alert).where(Alert.trigger == "spread")).all()


def test_correction_feeds_prior_and_accuracy(client):
    r = diagnose(client, 1, "unsure")
    client.post(f"/api/cases/{r['case']['id']}/resolve", json={
        "verdict": "corrected", "final_label": "rice_false_smut", "expert_name": "KVK"})
    s = client.get("/api/officials/summary").json()
    assert s["totals"]["corrected"] == 1 and s["totals"]["field_accuracy"] == 0.0
    assert s["accuracy_by_label"][0]["model_label"] == "rice_sheath_blight"


def _demo_case_in(district: str = "Bhandara") -> int:
    """An open case on a shared demo farm in a real district, as the seeded
    walkthrough has them. Built directly: a demo account cannot diagnose."""
    from app.models import Diagnosis
    with SessionLocal() as db:
        demo = Farm(farmer_name="Demo Sunita", crop="rice", sowing_date=clock.today() - timedelta(days=60),
                    district=district, lat=21.17, lon=79.65, area_acres=2, is_demo=True)
        db.add(demo)
        db.flush()
        problem = Problem(farm_id=demo.id, status="open")
        db.add(problem)
        db.flush()
        db.add(Diagnosis(problem_id=problem.id, topk=[{"target": "rice_sheath_blight", "confidence": 0.5}],
                         gate_outcome="escalate", gate_reason="BELOW_GATE", confidence=0.5,
                         model_version="test", is_stub=False))
        case = Case(problem_id=problem.id, status="open", reason="BELOW_GATE")
        db.add(case)
        db.commit()
        return case.id


def test_a_demo_verdict_leaves_the_real_districts_prior_alone(client):
    """Demo farms sit in real districts and the prior is keyed by district. A
    judge confirming a walkthrough case in Bhandara used to move what every
    real Bhandara farmer was diagnosed with."""
    from app.kb import get_kb
    from app.models import LabelPrior
    case_id = _demo_case_in()
    with SessionLocal() as db:
        services.resolve_case(db, get_kb(), db.get(Case, case_id), verdict="corrected",
                              final_label="rice_false_smut", expert_name="A judge",
                              notes=None, referred_to_lab=False)
        assert db.scalars(select(LabelPrior)).all() == []
        assert services.prior_counts(db, "Bhandara", "rice") == {}


def _legacy_demo_verdict(case_id: int) -> None:
    """What the old resolve_case left behind for a demo verdict: a Confirmation
    from before `taught_prior` existed, and its counts in the prior."""
    from app.models import Confirmation, LabelPrior
    with SessionLocal() as db:
        case = db.get(Case, case_id)
        db.add(Confirmation(case_id=case.id, problem_id=case.problem_id, verdict="corrected",
                            model_label="rice_sheath_blight", final_label="rice_false_smut",
                            expert_name="A judge", taught_prior=None))
        case.status = "resolved"
        for target, field in (("rice_false_smut", "confirmed"), ("rice_sheath_blight", "corrected")):
            row = db.get(LabelPrior, ("Bhandara", "rice", target)) or LabelPrior(
                district="Bhandara", crop="rice", target=target, confirmed=0, corrected=0)
            db.add(row)
            setattr(row, field, getattr(row, field) + 1)
        db.commit()


def test_a_restart_takes_the_demo_verdicts_back_out_of_the_prior(client):
    """Databases that learnt from demo verdicts before the line was drawn have
    exactly those counts taken back at boot, once, and nothing else."""
    from app.db import init_db
    real_case = diagnose(client, 1, "unsure")["case"]["id"]
    client.post(f"/api/cases/{real_case}/resolve", json={
        "verdict": "corrected", "final_label": "rice_false_smut", "expert_name": "KVK"})
    _legacy_demo_verdict(_demo_case_in())
    with SessionLocal() as db:
        assert services.prior_counts(db, "Bhandara", "rice") == {
            "rice_false_smut": (2, 0), "rice_sheath_blight": (0, 2)}

    init_db()
    init_db()  # a second boot takes nothing more out

    with SessionLocal() as db:
        assert services.prior_counts(db, "Bhandara", "rice") == {
            "rice_false_smut": (1, 0), "rice_sheath_blight": (0, 1)}


def test_a_restart_keeps_a_real_verdict_after_the_field_moves_on(client):
    """The prior is keyed by the crop and district a verdict was given for. A
    farmer sowing another crop next season, or correcting the field's district,
    must not take an expert's earlier word out of it at the next deploy."""
    from app.db import init_db
    from app.kb import get_kb
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "corrected", "final_label": "rice_false_smut", "expert_name": "KVK"})
    with SessionLocal() as db:
        before = services.prior_counts(db, "Bhandara", "rice")
        assert before == {"rice_false_smut": (1, 0), "rice_sheath_blight": (0, 1)}
        farm = db.get(Farm, 1)
        services.sow_again(db, get_kb(), farm, crop="cotton", sowing_date=clock.today())
        farm.district = "Nagpur"
        db.commit()

    init_db()

    with SessionLocal() as db:
        assert services.prior_counts(db, "Bhandara", "rice") == before


def test_a_restart_takes_out_a_demo_verdict_under_the_crop_it_was_given_for(client):
    """A demo field sown again since its verdict was given loses that verdict
    from the crop it was growing then, not from the one it grows now."""
    from app.db import init_db
    from app.kb import get_kb
    from app.models import LabelPrior
    case_id = _demo_case_in()
    _legacy_demo_verdict(case_id)
    with SessionLocal() as db:
        farm = db.get(Problem, db.get(Case, case_id).problem_id).farm
        services.sow_again(db, get_kb(), farm, crop="cotton", sowing_date=clock.today())
        # A row a subtraction under today's crop would wrongly reach.
        db.add(LabelPrior(district="Bhandara", crop="cotton", target="rice_false_smut", confirmed=4, corrected=0))
        db.commit()

    init_db()

    with SessionLocal() as db:
        assert services.prior_counts(db, "Bhandara", "rice") == {}
        assert services.prior_counts(db, "Bhandara", "cotton") == {"rice_false_smut": (4, 0)}


def test_the_summary_counts_one_side_of_the_demo_line(client):
    """The dashboard's headline and the queue below it must agree. The summary
    used to read every farm, so a demo case was counted for a real district."""
    diagnose(client, 1, "unsure")                       # a real farm's case
    with SessionLocal() as db:
        demo = Farm(farmer_name="demo", crop="rice", sowing_date=clock.today() - timedelta(days=60),
                    district="Bhandara", lat=21.17, lon=79.65, area_acres=2, is_demo=True)
        db.add(demo)
        db.commit()
        demo_id = demo.id
    diagnose(client, demo_id, "unsure")                 # and a demo farm's case

    s = client.get("/api/officials/summary").json()     # signed out: the real side
    assert s["includes_demo_data"] is False
    assert s["totals"]["farms"] == 4 and s["totals"]["open_cases"] == 1


def test_the_summary_counts_what_each_farmer_was_told_once(client):
    """A photo attached to an escalation has no model reading, and an earlier
    re-read of the queue added another reading on the same problem. Neither is
    a second diagnosis, and a re-read that found the model confident is not a
    farmer advised directly."""
    r = diagnose(client, 1, "unsure")
    before = client.get("/api/officials/summary").json()
    with SessionLocal() as db:
        db.add(Diagnosis(problem_id=r["problem_id"], image_path=None, topk=[], gate_outcome="escalate",
                         gate_reason="FOLLOWUP_WORSE", confidence=0.0, model_version="none", is_stub=False))
        db.add(Diagnosis(problem_id=r["problem_id"], image_path=None, topk=[], gate_outcome="advise",
                         gate_reason="ABOVE_GATE", confidence=0.95, model_version="later-model", is_stub=False))
        db.commit()
    after = client.get("/api/officials/summary").json()
    assert after["totals"]["diagnoses"] == before["totals"]["diagnoses"]
    assert after["gate_outcomes"] == before["gate_outcomes"]


def test_the_map_and_the_sweep_stay_on_one_side_of_the_demo_line(client):
    """A pin carries a farmer's name and their field's coordinates, and the
    sweep writes alerts. Neither may cross between demo and real."""
    diagnose(client, 1, "unsure")                       # a real farm's problem
    with SessionLocal() as db:
        demo = Farm(farmer_name="Demo Sunita", crop="rice", sowing_date=clock.today() - timedelta(days=60),
                    district="Bhandara", lat=21.17, lon=79.65, area_acres=2, is_demo=True)
        db.add(demo)
        db.commit()
        demo_id = demo.id
    diagnose(client, demo_id, "unsure")

    # Signed out is the real side: the demo farmer must not appear on the map,
    # in its pins or in the alert layer that carries the same coordinates.
    spots = client.get("/api/officials/hotspots").json()
    names = [p["farmer_name"] for p in spots["points"]]
    assert names and "Demo Sunita" not in names
    with SessionLocal() as db:
        demo_farm = db.get(Farm, demo_id)
        assert all(a["lat"] != demo_farm.lat or a["lon"] != demo_farm.lon
                   for a in spots["active_alerts"])

    before = _alert_count()
    sweep(client)
    assert _alert_count() >= before                     # it may issue for real farms
    with SessionLocal() as db:                          # but never for the demo one
        assert not db.scalars(select(Alert).where(Alert.farm_id == demo_id)).all()


def sweep(client, timeout_s: float = 60) -> dict:
    """Start the district risk sweep and wait for it to finish, as the console
    does: the request answers at once and the work runs behind it."""
    import time

    started = client.post("/api/officials/risk/run-all")
    assert started.status_code == 202, started.text
    job = started.json()
    end = time.monotonic() + timeout_s
    while job["status"] == "running":
        assert time.monotonic() < end, "the sweep did not finish"
        time.sleep(0.05)
        job = client.get(f"/api/officials/risk/run-all/{job['id']}").json()
    return job


def test_risk_sweep_answers_at_once_and_reports_its_progress(client):
    """It ran every farm inside the request, so a district of a few hundred
    farms timed the request out and the button stopped with nothing said."""
    job = sweep(client)
    assert job["status"] == "done"
    assert job["done"] == job["farms"] and job["farms"] > 0
    assert job["failed"] == 0 and job["finished_at"]
    assert client.get("/api/officials/risk/run-all/nosuchjob").status_code == 404


def test_one_farm_failing_does_not_stop_the_sweep(client, monkeypatch):
    from app import services

    real = services.run_risk
    calls = {"n": 0}

    def flaky(db, kb, farm, *a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("weather source down")
        return real(db, kb, farm, *a, **k)

    monkeypatch.setattr(services, "run_risk", flaky)
    job = sweep(client)
    assert job["status"] == "done" and job["failed"] == 1 and job["done"] == job["farms"]


def _alert_count() -> int:
    with SessionLocal() as db:
        return len(db.scalars(select(Alert)).all())


def test_non_crop_photo_asks_retake_without_case(client):
    r = diagnose(client, 1, "clear", img=_grey_jpeg())
    assert r["gate"]["outcome"] == "retake" and "case" not in r


def test_crop_without_photo_model_goes_to_expert(client, monkeypatch):
    """A crop the app cannot check from a photo goes straight to an expert —
    whichever crops ship with a model on the day."""
    from app.kb import get_kb

    monkeypatch.setitem(get_kb().crops["cotton"], "photo_diagnosis", False)
    r = diagnose(client, 4, "clear")
    assert r["gate"]["reason"] == "CROP_NOT_SUPPORTED" and r["case"]["id"]


def test_risk_run_is_idempotent_and_every_alert_has_tasks(client):
    first = client.post("/api/farms/1/risk/run").json()
    second = client.post("/api/farms/1/risk/run").json()
    assert first["issued"] and not second["issued"]
    for a in client.get("/api/farms/1/alerts?lang=mr").json():
        assert len(a["tasks"]) >= 2 and a["reason"]


@pytest.mark.parametrize("tasks", [{"en": []}, {}, {"mr": ["फक्त मराठी"]}])
def test_alert_without_tasks_is_refused_by_the_database(client, tasks):
    """By the rule written for it, and not by something else wrong with the
    row: any error passed here once, so the rule could have gone unnoticed.
    The same row with a task is taken, which is what proves it was the task."""
    from sqlalchemy.exc import IntegrityError

    def alert(tasks: dict) -> Alert:
        return Alert(farm_id=1, target="rice_brown_spot", trigger="weather", level="low",
                     reason={"en": "x"}, tasks=tasks, issued_on=clock.today() - timedelta(days=400))

    with SessionLocal() as db:
        db.add(alert(tasks))
        with pytest.raises(IntegrityError, match="ck_alert_has_task"):
            db.commit()
        db.rollback()
        db.add(alert({"en": ["Look under ten leaves"]}))
        db.commit()


def test_followup_got_worse_escalates(client):
    r = diagnose(client, 1, "clear")
    # The farmer says it got worse, and sends what they saw with it: this is
    # the evidence the district office used to receive none of.
    out = client.post(f"/api/followups/{r['followup']['id']}",
                      data={"response": "got_worse", "note": "Spots have spread to the top leaves."},
                      files={"image": ("worse.jpg", _leaf_jpeg(), "image/jpeg")}).json()
    assert out["case"]["reason"] == "FOLLOWUP_WORSE"


def test_healthy_label_gets_a_localized_name():
    from app.engine.gate import Prediction
    from app.kb import get_kb

    kb = get_kb()
    assert services._pred_view(kb, Prediction("maize_healthy", 0.04), "en")["name"] == "Healthy Maize"
    assert services._pred_view(kb, Prediction("rice_healthy", 0.04), "mr")["name"].startswith("निरोगी")


def test_expert_bundle_carries_icar_referral(client):
    r = diagnose(client, 1, "clear")  # stub: rice bacterial leaf blight above the gate
    esc = client.post(f"/api/problems/{r['problem_id']}/escalate").json()
    bundle = client.get(f"/api/cases/{esc['case']['id']}").json()
    ids = [x["id"] for x in bundle["icar_referral"]]
    assert "nrri_clcc" in ids and "nrri_ricexpert" in ids  # target-linked first, then crop-level
    assert ids.index("nrri_clcc") < ids.index("nrri_ricexpert")


def test_outlook_lists_icar_inputs_to_stock(client):
    sweep(client)
    rows = client.get("/api/officials/outlook").json()
    assert rows
    for row in rows:
        assert all(x["type"] in ("biocontrol", "variety", "monitoring") for x in row["icar_inputs"])
    assert any(row["icar_inputs"] for row in rows)


def test_sarvam_key_pool_benches_an_exhausted_key_and_fails_over():
    from app.voice import KeyPool, VoiceUnavailable

    class Err(Exception):
        def __init__(self, code):
            self.status_code = code

    pool = KeyPool(["k1", "k2", "k3"])
    pool._client = lambda i: i  # the "client" is just the key index
    used = []

    def call(i):
        used.append(i)
        if i == 0:
            raise Err(402)  # out of credits
        return f"ok{i}"

    assert pool.call(call) == "ok1" and used == [0, 1]
    assert pool.status() == {"keys": 3, "benched": 1}
    used.clear()
    for _ in range(3):
        pool.call(call)
    assert 0 not in used  # benched key is skipped while others work

    with pytest.raises(ValueError):  # a bad request is not the key's fault: raised, nothing benched
        pool.call(lambda i: (_ for _ in ()).throw(ValueError("bad input")))
    assert pool.status()["benched"] == 1

    rate = KeyPool(["a"])
    rate._client = lambda i: i
    with pytest.raises(VoiceUnavailable):
        rate.call(lambda i: (_ for _ in ()).throw(Err(429)))


def test_rate_limit_counts_per_window_without_redis():
    from fastapi import HTTPException

    from app import cache
    from app.limits import limit

    for _ in range(3):
        limit("unit-test-key", 3, 60)
    with pytest.raises(HTTPException) as e:
        limit("unit-test-key", 3, 60)
    assert e.value.status_code == 429 and e.value.headers["Retry-After"] == "60"
    assert cache.leader("watch", 60)  # no Redis: this process is its own leader
    assert not cache.publish(1, {"type": "notice"})  # no Redis: caller delivers locally


def test_result_reopens_in_another_language(client):
    """Switching language on the result screen re-renders it from what was stored."""
    r = client.post("/api/farms/1/diagnose", files={"image": ("x.jpg", _leaf_jpeg(), "image/jpeg")},
                    data={"lang": "hi", "demo_scenario": "clear"}).json()
    assert r["gate"]["outcome"] == "advise"
    en = client.get(f"/api/problems/{r['problem_id']}/result?lang=en").json()
    assert en["gate"] | {"alternatives": None} == r["gate"] | {"alternatives": None}
    assert [a["id"] for a in en["gate"]["alternatives"]] == [a["id"] for a in r["gate"]["alternatives"]]
    assert en["advisory"]["target"] == r["advisory"]["target"] and en["advisory"]["name"] != r["advisory"]["name"]
    assert en["advisory"]["name"].isascii() and en["followup"] == r["followup"]


def test_result_reopens_as_things_stand_now(client):
    r = diagnose(client, 1, "torn")
    first = client.get(f"/api/problems/{r['problem_id']}/result?lang=mr").json()
    assert first["gate"]["outcome"] == "clarify" and first["clarify"]["cue_id"] == r["clarify"]["cue_id"]
    client.post(f"/api/problems/{r['problem_id']}/clarify", json={"cue_id": r["clarify"]["cue_id"], "answer": "yes"})
    after = client.get(f"/api/problems/{r['problem_id']}/result?lang=mr").json()
    assert after["gate"]["outcome"] == "advise" and after["advisory"]["ladder"]
    client.post(f"/api/problems/{r['problem_id']}/escalate?lang=mr")
    asked = client.get(f"/api/problems/{r['problem_id']}/result?lang=en").json()
    assert asked["gate"]["outcome"] == "escalate" and asked["case"]["id"]


def test_field_location_is_recorded_and_used(client):
    """Weather, the spray window and the 5 km outbreak radius are all read at
    the field's spot, so the app tracks whether it has a real one."""
    before = client.get("/api/farms/1?lang=en").json()
    assert before["location_source"] == "district"  # seeded from the district headquarters
    after = client.patch("/api/farms/1", json={"lat": 21.1809, "lon": 79.6612}).json()
    assert after["location_source"] == "gps" and (after["lat"], after["lon"]) == (21.1809, 79.6612)
    with SessionLocal() as db:
        farm = db.get(Farm, 1)
        assert farm.agro_polygon_id is None  # the satellite field polygon is redrawn there
    assert client.patch("/api/farms/1", json={"lang": "mr"}).json()["location_source"] == "gps"


def test_a_far_away_phone_fix_needs_the_farmer_to_confirm_it(client):
    """A laptop in Punjab once moved Bhandara farms 1,100 km: a fix far from the
    district is refused until the farmer confirms, and then the district follows."""
    r = client.patch("/api/farms/1", json={"lat": 31.25, "lon": 75.70})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "far_from_district"
    assert r.json()["detail"]["km"] > 1000
    assert client.get("/api/farms/1?lang=en").json()["lat"] == 21.17  # unchanged
    ok = client.patch("/api/farms/1", json={"lat": 31.25, "lon": 75.70, "confirm_far": True}).json()
    assert (ok["lat"], ok["district"], ok["location_source"]) == (31.25, "Kapurthala", "gps")


def test_a_demo_farm_never_moves_to_the_viewers_location(client):
    """Whoever opened the shared demo is not standing in that field.

    The refusal now comes from the write gate rather than from the location
    code: changing a shared demo field's language or its spot is editing what
    the next visitor walks into, so it is refused the same way sowing and
    harvesting on it are, with the one code the app already understands."""
    with SessionLocal() as db:
        farm = db.get(Farm, 2)
        farm.is_demo, farm.user_id = True, None   # shared: belongs to nobody
        before = (farm.lat, farm.lon)
        db.commit()
    r = client.patch("/api/farms/2", json={"lat": 21.181, "lon": 79.661})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "demo_read_only"
    with SessionLocal() as db:
        assert (db.get(Farm, 2).lat, db.get(Farm, 2).lon) == before


def test_a_field_is_not_relanguaged_or_relocated_by_somebody_else(client, monkeypatch):
    """Reading a farm is not writing to it. An officer may open any field in
    their district; that must not let them move it to another one, or switch
    the language its owner is written to in."""
    monkeypatch.setattr(config, "AUTH_ENFORCE", True)
    with SessionLocal() as db:
        farm = db.get(Farm, 2)
        farm.is_demo, farm.lang = False, "mr"   # a real field, with a holder
        db.commit()
    # 401 from the router's own gate, 403/404 from the farm's: refused either
    # way, and the field is untouched. Which of the two answers first is not
    # the point — that neither lets the write through is.
    assert client.patch("/api/farms/2", json={"lang": "ta"}).status_code in (401, 403, 404)
    with SessionLocal() as db:
        assert db.get(Farm, 2).lang == "mr"


# --------------------------------------------------------------------------
# Voice providers: Bhashini first, Sarvam behind it
# --------------------------------------------------------------------------

def _float_wav(seconds=0.1, rate=16000):
    import struct
    import numpy as np
    x = (np.sin(np.linspace(0, 50, int(seconds * rate))) * 0.5).astype("<f4").tobytes()
    fmt = struct.pack("<HHIIHH", 3, 1, rate, rate * 4, 4, 32)
    body = b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", len(x)) + x
    return b"RIFF" + struct.pack("<I", len(body)) + body


def test_bhashini_float_speech_becomes_pcm_every_browser_plays():
    import io, wave
    from app import bhashini
    with wave.open(io.BytesIO(bhashini.pcm16(_float_wav()))) as w:  # the wave module rejects float WAV
        assert (w.getsampwidth(), w.getframerate(), w.getnchannels()) == (2, 16000, 1)


def test_voice_falls_back_to_sarvam_when_bhashini_fails(monkeypatch):
    from app import bhashini, voice
    monkeypatch.setattr(bhashini, "enabled", lambda: True)
    monkeypatch.setattr(voice.pool, "keys", ["k"])
    def broken(*a, **k):
        raise bhashini.BhashiniError("down")
    monkeypatch.setattr(bhashini, "translate", broken)
    monkeypatch.setattr(voice, "_sarvam_translate", lambda t, s, g: "सरवम")
    assert voice.translate("hello", "en", "hi") == "सरवम"


def test_voice_prefers_bhashini_and_never_calls_sarvam_when_it_works(monkeypatch):
    from app import bhashini, voice
    monkeypatch.setattr(bhashini, "enabled", lambda: True)
    monkeypatch.setattr(voice.pool, "keys", ["k"])
    monkeypatch.setattr(bhashini, "translate", lambda t, s, g: "भाषिणी")
    def must_not_run(*a, **k):
        raise AssertionError("Sarvam was called although Bhashini answered")
    monkeypatch.setattr(voice, "_sarvam_translate", must_not_run)
    assert voice.translate("hello", "en", "hi") == "भाषिणी"


def test_a_translation_that_loses_its_number_is_asked_of_the_next_provider(monkeypatch):
    """Bhashini writes the marker out in Bengali letters: an answer, not an
    error, so 81 Bengali lines stayed English with a working Sarvam behind it."""
    from app import bhashini, i18n, voice
    monkeypatch.setattr(bhashini, "enabled", lambda: True)
    monkeypatch.setattr(voice.pool, "keys", ["k"])
    monkeypatch.setattr(bhashini, "translate", lambda t, s, g: "এক্সএক্সএক্সএক্স দিন আগে")
    monkeypatch.setattr(voice, "_sarvam_translate", lambda t, s, g: "XX0XX দিন আগে")
    assert i18n.machine_translate("{n} days ago", "bn") == "{n} দিন আগে"
    # both of them losing it leaves the English, never a line without its number
    monkeypatch.setattr(voice, "_sarvam_translate", lambda t, s, g: "দিন আগে")
    assert i18n.machine_translate("{n} days ago", "bn") is None


def test_no_voice_provider_is_a_clear_503(monkeypatch):
    from app import bhashini, voice
    monkeypatch.setattr(bhashini, "enabled", lambda: False)
    monkeypatch.setattr(voice.pool, "keys", [])
    with pytest.raises(voice.VoiceUnavailable):
        voice.translate("hello", "en", "hi")


def test_a_language_bhashini_just_failed_on_is_skipped_for_a_while(monkeypatch):
    import httpx
    from app import bhashini
    monkeypatch.setattr(bhashini, "BHASHINI_INFERENCE_KEY", "test-key")
    calls = []
    def slow(*a, **k):
        calls.append(1)
        raise httpx.ReadTimeout("hung")
    monkeypatch.setattr(bhashini.httpx, "post", slow)
    for _ in range(3):
        with pytest.raises(bhashini.BhashiniError):
            bhashini.tts("ନମସ୍କାର", "gu")
    assert len(calls) == 1  # one farmer waited; the next two were not made to


def test_bhashini_is_asked_for_odia_by_its_iso_code(monkeypatch):
    from app import bhashini
    assert bhashini._code("od") == "or" and bhashini._code("hi") == "hi"


def test_the_spray_verdict_never_waits_on_the_ai_note(client, monkeypatch):
    """The verified answer comes back without touching the model; the AI note is
    a separate call. A slow model once dropped notes at random by timing out
    inside the verdict request."""
    from app import llm
    monkeypatch.setattr(llm, "enabled", lambda: True)
    def must_not_run(*a, **k):
        raise AssertionError("the verdict called the model")
    monkeypatch.setattr(llm, "suggest", must_not_run)
    v = client.post("/api/labelcheck", json={"farm_id": 1, "product": "water", "lang": "en"}).json()
    assert v["tone"] == "unknown" and v["note_available"] is True and "suggestion" not in v


def test_the_ai_note_is_only_for_what_we_have_no_record_of(client, monkeypatch):
    from app import llm
    monkeypatch.setattr(llm, "suggest", lambda *a, **k: "Water is just water. It does not treat this.")
    known = client.post("/api/labelcheck/note", json={"farm_id": 1, "product": "mancozeb", "lang": "en"}).json()
    assert known["suggestion"] is None  # a registered product gets the verified answer only
    unknown = client.post("/api/labelcheck/note", json={"farm_id": 1, "product": "water", "lang": "en"}).json()
    assert unknown["suggestion"].startswith("Water is just water")


def test_a_home_preparation_the_card_leaves_out_is_named_not_unknown(client, monkeypatch):
    """Neem oil on rice blast, whose card does not give it, was headed "I don't
    know this product" over a message naming it as made at home, and an AI
    note was offered for something the knowledge base does know."""
    from app import llm
    monkeypatch.setattr(llm, "enabled", lambda: True)
    monkeypatch.setattr(llm, "suggest", lambda *a, **k: "Neem oil is many things.")
    body = {"farm_id": 1, "product": "neem oil", "target": "rice_blast", "lang": "en"}
    v = client.post("/api/labelcheck", json=body).json()
    assert v["code"] == "HOMEMADE_NOT_LISTED" and v["tone"] == "unknown" and v["is_veto"]
    assert v["title"] == "Made at home, not on this card" and v["note_available"] is False
    assert client.post("/api/labelcheck/note", json=body).json()["suggestion"] is None
    mr = client.post("/api/labelcheck", json=body | {"lang": "mr"}).json()
    assert mr["title"] == "घरी बनवलेले, या सल्ल्यात नाही"


def test_the_ai_note_is_written_in_english_then_translated(client, monkeypatch):
    """The model writes English (fast, and what the safety guard reads); the
    farmer's language comes from the translator. A failed translation shows the
    English rather than no note."""
    from app import cache, llm, voice
    asked: list[str] = []
    monkeypatch.setattr(llm, "suggest", lambda product, crop, problem, lang, **k: asked.append(lang) or "Salt is not a pesticide.")
    monkeypatch.setattr(voice, "translate", lambda text, s, t: f"[{t}] {text}")
    monkeypatch.setattr(cache, "get_json", lambda key: None)
    monkeypatch.setattr(cache, "set_json", lambda *a, **k: None)
    hi = client.post("/api/labelcheck/note", json={"farm_id": 1, "product": "salt", "lang": "hi"}).json()
    assert hi["suggestion"] == "[hi] Salt is not a pesticide." and asked == ["en"]

    def down(*a):
        raise RuntimeError("translator down")
    monkeypatch.setattr(voice, "translate", down)
    ta = client.post("/api/labelcheck/note", json={"farm_id": 1, "product": "salt", "lang": "ta"}).json()
    assert ta["suggestion"] == "Salt is not a pesticide."


def _alert(farm_id, target, level, days_ago, trigger="weather"):
    """An alert the database will accept: it insists every alert carries at
    least one English task, and that one farm sees one target per trigger
    per day."""
    return Alert(farm_id=farm_id, target=target, trigger=trigger, level=level,
                 reason={"en": "humid week"}, tasks={"en": ["Walk the field"]},
                 issued_on=clock.today() - timedelta(days=days_ago))


def _alert_on(farm_id: int, target: str) -> int:
    with SessionLocal() as db:
        a = _alert(farm_id, target, "high", 0)
        db.add(a)
        db.commit()
        return a.id


def _open_cases(farm_id: int) -> tuple[int, int]:
    with SessionLocal() as db:
        problems = db.scalar(select(func.count()).select_from(Problem).where(Problem.farm_id == farm_id))
        cases = db.scalar(select(func.count()).select_from(Case).join(Problem, Case.problem_id == Problem.id)
                          .where(Problem.farm_id == farm_id))
    return problems, cases


def test_i_found_it_on_an_inspection_pest_opens_one_case_however_often_it_is_tapped(client):
    """The probe: two taps of "I found it" on pink bollworm opened two problems
    and two expert cases. The first answer stands; a repeat gets its result."""
    aid = _alert_on(4, "cotton_pink_bollworm")
    first = client.post(f"/api/alerts/{aid}/outcome", data={"outcome": "found", "note": "rosette flowers"})
    assert first.status_code == 200, first.text
    assert first.json()["case"]["id"] and first.json()["problem_id"]
    assert _open_cases(4) == (1, 1)

    for again in ("found", "nothing_found", "snoozed"):
        r = client.post(f"/api/alerts/{aid}/outcome", data={"outcome": again})
        assert r.status_code == 200, r.text
        assert r.json()["outcome"] == "found", f"{again} changed what was found"
        assert r.json()["case"]["id"] == first.json()["case"]["id"]
        assert r.json()["problem_id"] == first.json()["problem_id"]
    assert _open_cases(4) == (1, 1), "a repeat tap opened another case"


def test_i_found_it_on_a_photo_diagnosable_problem_opens_nothing_and_stays_found(client):
    """A diagnosable pest goes to the camera instead; the answer is recorded
    once and no case is opened behind the farmer's back."""
    aid = _alert_on(1, "rice_blast")
    for _ in range(2):
        r = client.post(f"/api/alerts/{aid}/outcome", data={"outcome": "found"})
        assert r.status_code == 200 and r.json() == {"alert_id": aid, "outcome": "found"}
    assert _open_cases(1) == (0, 0)


def test_remind_me_later_is_the_one_answer_that_can_change(client):
    aid = _alert_on(4, "cotton_whitefly")
    assert client.post(f"/api/alerts/{aid}/outcome", data={"outcome": "snoozed"}).json()["outcome"] == "snoozed"
    r = client.post(f"/api/alerts/{aid}/outcome", data={"outcome": "nothing_found"})
    assert r.json()["outcome"] == "nothing_found"
    assert client.post(f"/api/alerts/{aid}/outcome", data={"outcome": "found"}).json()["outcome"] == "nothing_found"
    assert _open_cases(4) == (0, 0)
    assert client.post("/api/alerts/99999/outcome", data={"outcome": "found"}).status_code == 404


def test_the_picker_says_which_field_is_in_trouble(client):
    """A farmer with several fields should not have to open each one to find
    the one the app is worried about."""
    with SessionLocal() as db:
        db.add_all([
            _alert(1, "rice_blast", "medium", 2),
            _alert(1, "rice_bacterial_leaf_blight", "high", 4),
            _alert(2, "rice_blast", "high", 40),   # real once, not "right now"
        ])
        db.commit()

    farms = {f["id"]: f for f in client.get("/api/farms").json()}
    assert farms[1]["alert"]["level"] == "high", "the worst of the week wins, not the most recent"
    assert farms[1]["alert"]["name"], "named in the farmer's language, not as a target id"
    assert farms[2]["alert"] is None, "six weeks old is not what stands against it today"
    assert farms[3]["alert"] is None


def test_an_alert_nobody_answered_closes_after_a_day(client):
    """An alert is "go and look now". One from ten days ago is not a task any
    more, and a list that only grows teaches a farmer to stop reading it."""
    with SessionLocal() as db:
        db.add_all([
            _alert(1, "rice_blast", "high", 10),                  # ten days, never answered
            _alert(1, "rice_hispa", "medium", 2),                 # two days, snoozed
            _alert(1, "rice_brown_spot", "low", 1),               # yesterday: still open
            _alert(1, "rice_bacterial_leaf_blight", "high", 0),   # today
            _alert(1, "rice_sheath_blight", "medium", 5),         # answered: stays answered
        ])
        db.commit()
        db.query(Alert).filter(Alert.target == "rice_hispa").update({"outcome": "snoozed"})
        db.query(Alert).filter(Alert.target == "rice_sheath_blight").update({"outcome": "nothing_found"})
        db.commit()

    home = client.get("/api/farms/1/home").json()
    assert {a["target"] for a in home["alerts"]} == {"rice_brown_spot", "rice_bacterial_leaf_blight"}
    listed = {a["target"]: a["outcome"] for a in client.get("/api/farms/1/alerts").json()}
    assert "rice_blast" not in listed and "rice_hispa" not in listed, "expired alerts leave the farmer's list"
    assert listed["rice_sheath_blight"] == "nothing_found", "an answer is history the farmer keeps"

    with SessionLocal() as db:
        closed = {a.target: a.outcome for a in db.query(Alert).all()}
    # Kept, and kept as what it was: nobody checked. Not "nothing found".
    assert closed["rice_blast"] == closed["rice_hispa"] == "expired"
    assert closed["rice_brown_spot"] is None
    # A farmer who rings the office can still give the answer afterwards.
    with SessionLocal() as db:
        aid = db.query(Alert).filter(Alert.target == "rice_blast").one().id
    assert client.post(f"/api/alerts/{aid}/outcome", data={"outcome": "nothing_found"}).status_code == 200


def test_the_watcher_closes_unanswered_alerts_on_every_farm(client):
    """The farmer may not open the app at all; the sweep closes them anyway, so
    no reminder goes out about a warning from last week."""
    with SessionLocal() as db:
        db.add_all([_alert(i, "rice_blast", "high", 3) for i in (1, 2, 3)] + [_alert(1, "rice_hispa", "low", 0)])
        db.commit()
        assert services.expire_stale_alerts(db) == 3
        assert services.expire_stale_alerts(db) == 0, "closing twice changes nothing"
        assert db.query(Alert).filter(Alert.target == "rice_hispa").one().outcome is None


def test_the_picker_reads_the_alerts_once_however_many_fields(client):
    """This runs on every landing; it must not walk the farms one at a time."""
    from sqlalchemy import event

    from app.db import engine as eng

    with SessionLocal() as db:
        db.add_all([_alert(i, "rice_blast", "low", 1) for i in (1, 2, 3)])
        db.commit()

    reads = []

    def count(conn, cursor, statement, *a):
        if "FROM alert" in statement:
            reads.append(statement)

    event.listen(eng, "before_cursor_execute", count)
    try:
        client.get("/api/farms")
    finally:
        event.remove(eng, "before_cursor_execute", count)
    assert len(reads) == 1, f"one read for the whole list, got {len(reads)}"


def test_the_farm_list_predicts_each_harvest_once_and_counts_seasons_in_one_read(client, monkeypatch):
    """Each harvest prediction reads the field's weather series off disk, and
    the list asked for it three times a field; the season counts loaded every
    field's history one field at a time."""
    from sqlalchemy import event

    from app.db import engine as eng

    with SessionLocal() as db:
        for fid in (1, 2, 3):
            db.add(Season(farm_id=fid, season_no=1, crop="rice", sowing_date=clock.today() - timedelta(days=200),
                          harvested_on=clock.today() - timedelta(days=80)))
        db.commit()
    predicted = []
    real = phenology.predict
    monkeypatch.setattr(phenology, "predict", lambda kb, farm, **k: predicted.append(farm.id) or real(kb, farm, **k))
    reads = []

    def count(conn, cursor, statement, *a):
        if "FROM season" in statement:
            reads.append(statement)

    event.listen(eng, "before_cursor_execute", count)
    try:
        farms = client.get("/api/farms").json()
    finally:
        event.remove(eng, "before_cursor_execute", count)
    assert sorted(predicted) == [f["id"] for f in farms], f"one prediction per field, got {predicted}"
    assert len(reads) == 1, f"one read of the seasons for the whole list, got {len(reads)}"
    assert [f["seasons"] for f in farms] == [1, 1, 1, 0]

    # In pages, so an expert's "every field" is not one response.
    page = client.get("/api/farms?limit=2&offset=1").json()
    assert [f["id"] for f in page] == [farms[1]["id"], farms[2]["id"]]


def test_a_case_nobody_answers_moves_to_the_next_desk_on_its_own(client):
    """The district promises a farmer 24 hours; one desk gets eight of them.
    Past that the case moves without anyone having to chase it."""

    from app.kb import get_kb

    ids = _officers(3)
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    with SessionLocal() as db:
        case = db.get(Case, case_id)
        first = case.assigned_to
        assert first in ids
        assert case.response_due_at is not None, "assignment must start a clock"
        # Nothing is due yet, so nothing moves.
        assert services.sweep_overdue_cases(db, kb=get_kb())["moved"] == 0

        case.response_due_at = services.office_now() - timedelta(minutes=1)
        db.commit()
        assert services.sweep_overdue_cases(db, kb=get_kb())["moved"] == 1

    with SessionLocal() as db:
        case = db.get(Case, case_id)
        assert case.assigned_to != first, "it must not go back to the desk that let it lapse"
        assert case.handovers == 1 and first in (case.passed_over or [])
        assert case.response_due_at > services.office_now()  # the new desk gets its own clock
        moved = db.scalar(select(OfficerAction).where(OfficerAction.action == "auto_handover"))
        assert moved is not None and moved.detail["from_user_id"] == first


def test_a_case_stops_circulating_once_everyone_has_had_it(client):
    """A case nobody will answer is a staffing problem. Passing it round for
    ever is how that stays invisible, so the passing stops and it waits."""

    from app.config import MAX_CASE_HANDOVERS
    from app.kb import get_kb

    _officers(2)
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    for _ in range(MAX_CASE_HANDOVERS + 2):
        with SessionLocal() as db:
            case = db.get(Case, case_id)
            case.response_due_at = services.office_now() - timedelta(minutes=1)
            db.commit()
            services.sweep_overdue_cases(db, kb=get_kb())
    with SessionLocal() as db:
        assert db.get(Case, case_id).handovers <= MAX_CASE_HANDOVERS


def kb_for_tests():
    from app.kb import get_kb
    return get_kb()


def test_a_field_outlives_its_crop(client):
    """A farm row is the field, not the sowing. The season closes, the row
    stays, and sowing again is a new season on the same field — which is the
    whole point: a farmer growing rice a second year should not end up with
    two rice farms in their list."""
    before = len(client.get("/api/farms").json())

    r = client.post("/api/farms/1/harvest", json={"note": "cut on time"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "fallow" and r.json()["harvested_on"]

    with SessionLocal() as db:
        farm = db.get(Farm, 1)
        assert farm.status == "fallow"
        assert [s.crop for s in farm.seasons] == ["rice"]

    r = client.post("/api/farms/1/sow", json={"crop": "rice", "sowing_date": clock.today().isoformat()})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "growing" and r.json()["das"] == 0

    assert len(client.get("/api/farms").json()) == before, "the field was not cloned"
    with SessionLocal() as db:
        assert len(db.get(Farm, 1).seasons) == 1, "the finished season is kept as history"


def test_a_second_harvested_tap_adds_no_season(client):
    """The probe: two "harvested" taps made seasons [(1, cotton), (2, cotton)]
    and moved season_no to 3 — a season that never grew. The second tap
    changes nothing and answers with the field as it stands."""
    first = client.post("/api/farms/4/harvest", json={"harvested_on": clock.today().isoformat()})
    again = client.post("/api/farms/4/harvest", json={})
    assert first.status_code == again.status_code == 200
    assert again.json()["status"] == "fallow"
    assert again.json()["harvested_on"] == first.json()["harvested_on"]
    with SessionLocal() as db:
        farm = db.get(Farm, 4)
        assert [(s.season_no, s.crop) for s in farm.seasons] == [(1, "cotton")]
        assert farm.season_no == 2


def test_trap_counts_are_this_seasons_and_never_from_the_future(client):
    """Last season's moths are not this crop's, however recent the date, and
    a count dated tomorrow is refused rather than scored."""
    ahead = client.post("/api/farms/4/traps", json={"target": "cotton_pink_bollworm", "count": 40,
                                                    "recorded_on": (clock.today() + timedelta(days=1)).isoformat()})
    assert ahead.status_code == 422
    for i in range(3):
        on = (clock.today() - timedelta(days=i)).isoformat()
        r = client.post("/api/farms/4/traps", json={"target": "cotton_pink_bollworm", "count": 40, "recorded_on": on})
        assert r.status_code == 201
    with SessionLocal() as db:
        out = services.run_risk(db, kb_for_tests(), db.get(Farm, 4))
    assert any(f["trigger"] == "trap" for f in out["fired"]), out

    client.post("/api/farms/4/harvest", json={})
    client.post("/api/farms/4/sow", json={"crop": "cotton", "sowing_date": clock.today().isoformat()})
    with SessionLocal() as db:
        farm = db.get(Farm, 4)
        kb = kb_for_tests()
        scores = services.risk_scores(db, kb, farm, clock.today(), services.fetch_window(0, 0))
    assert not any(s.trigger == "trap" for s in scores), "last season's trap counts warned the new crop"


def test_a_fallow_field_is_not_warned_about(client, monkeypatch):
    """The risk engine must leave a field alone once the crop is off it."""
    client.post("/api/farms/2/harvest", json={})
    with SessionLocal() as db:
        out = services.run_risk(db, kb_for_tests(), db.get(Farm, 2))
    assert out["issued"] == [] and out["why"] == "field is fallow"


def test_a_harvested_field_stops_counting_days(client):
    """The complaint this exists for: a field that was cut in November was
    still gaining a day every morning, so by spring the app called it 260 days
    old and read a maturing stage off a bare plot. The clock stops at the
    harvest and stays stopped."""
    on = clock.today() - timedelta(days=30)
    r = client.post("/api/farms/1/harvest", json={"harvested_on": on.isoformat()})
    assert r.status_code == 200, r.text
    frozen = r.json()["das"]

    with SessionLocal() as db:
        farm = db.get(Farm, 1)
        later = services.farm_view(kb_for_tests(), farm, "en", today=clock.today() + timedelta(days=45))
    assert later["das"] == frozen, "a fallow field kept ageing"
    assert frozen == (on - date.fromisoformat(client.get("/api/farms/1").json()["sowing_date"])).days

    # Sowing again starts the next season's clock from zero.
    client.post("/api/farms/1/sow", json={"crop": "rice", "sowing_date": clock.today().isoformat()})
    assert client.get("/api/farms/1").json()["das"] == 0


def test_a_field_nobody_closes_stops_at_the_end_of_its_season(client):
    """The half a button cannot fix. A farmer who never presses anything had a
    field gaining a day every morning for ever: sown in June, and by the next
    summer "380 days old" and still reading a maturity stage off bare ground,
    with the risk engine still scoring blast on it.

    Nothing here is pressed. The clock stops at the crop's own season end, the
    engine stops with it, and the field says it wants closing."""
    with SessionLocal() as db:
        farm = db.get(Farm, 1)
        farm.sowing_date = clock.today() - timedelta(days=380)
        farm.date_basis = "sown"
        db.commit()

    f = client.get("/api/farms/1").json()
    end = kb_for_tests().season_ends("rice")
    assert f["das"] == end, f"days ran past the season to {f['das']}"
    assert f["season_over"] is True
    assert f["status"] == "dormant", "nothing was pressed; the field had to settle itself"

    # And the listing persists it, so a district's totals stop counting it.
    client.get("/api/farms")
    with SessionLocal() as db:
        assert db.get(Farm, 1).status == "dormant"

    with SessionLocal() as db:
        out = services.run_risk(db, kb_for_tests(), db.get(Farm, 1))
    assert out["issued"] == [] and out["why"] == "season is over"


def test_a_crop_that_is_still_standing_keeps_its_warnings(client):
    """The danger in stopping a clock automatically. A season end read off a
    crop calendar is a generalisation, and a field that genuinely runs past it
    must not have its disease warnings switched off on the strength of one —
    that would trade a wrong number for a missed outbreak. The farmer says the
    crop is still there, and the field goes back to work."""
    kb = kb_for_tests()
    with SessionLocal() as db:
        farm = db.get(Farm, 1)
        farm.sowing_date = clock.today() - timedelta(
            days=kb.season_ends("rice") + phenology.HARVEST_GRACE_DAYS + 5)
        farm.date_basis = "sown"
        db.commit()
    assert client.get("/api/farms/1").json()["season_over"] is True

    f = client.post("/api/farms/1/standing").json()
    assert f["status"] == "growing" and f["season_over"] is False
    with SessionLocal() as db:
        out = services.run_risk(db, kb, db.get(Farm, 1))
    assert out.get("why") != "season is over", "a standing crop was left unscored"

    # Held open, not for ever: it asks again a month later.
    later = clock.today() + timedelta(days=services.STILL_STANDING_DAYS + 1)
    with SessionLocal() as db:
        assert services.farm_view(kb, db.get(Farm, 1), "en", today=later)["season_over"] is True


def test_sowing_again_after_a_field_went_quiet_keeps_one_row(client):
    """The clone problem, from the state a farmer actually arrives in: they
    stopped opening the app, the field went dormant on its own, and months
    later they sow it again. Still one row, and the season that lapsed is
    recorded as ending at its season end rather than on the day of the new
    sowing."""
    kb = kb_for_tests()
    before = len(client.get("/api/farms").json())
    with SessionLocal() as db:
        farm = db.get(Farm, 1)
        farm.sowing_date = clock.today() - timedelta(days=300)
        farm.date_basis = "sown"
        db.commit()
        # The lapsed season is recorded as ending at the harvest we predicted,
        # not at the grace deadline that followed it.
        end = services.expected_harvest(kb, farm).on
    client.get("/api/farms")  # the listing settles it

    r = client.post("/api/farms/1/sow", json={"crop": "rice", "sowing_date": clock.today().isoformat()})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "growing" and r.json()["das"] == 0
    assert len(client.get("/api/farms").json()) == before, "the field was cloned"
    with SessionLocal() as db:
        seasons = db.get(Farm, 1).seasons
        assert [s.harvested_on for s in seasons] == [end], "the lapsed season got the wrong end date"


def test_an_escalated_alert_reaches_the_officer_with_evidence(client):
    """The report: a farmer says the crop got worse, and the district office
    opens a case with a blank frame and one line of generated text. Nobody can
    act on that. The farmer is the only person who has stood in the field, so
    what they send is the whole of the evidence."""
    r = client.post("/api/farms/1/diagnose", files={"image": ("x.jpg", _leaf_jpeg(), "image/jpeg")},
                    data={"demo_scenario": "clear"}).json()
    fid = r["followup"]["id"]
    out = client.post(f"/api/followups/{fid}",
                      data={"response": "got_worse", "note": "Spots have spread to the top leaves."},
                      files={"image": ("worse.jpg", _leaf_jpeg(), "image/jpeg")}).json()

    with SessionLocal() as db:
        bundle = services.case_bundle(db, kb_for_tests(), db.get(Case, out["case"]["id"]))

    assert len(bundle["photos"]) >= 2, "the photo the farmer sent with the escalation is missing"
    assert any("spread to the top leaves" in o["answer"] for o in bundle["farmer_report"]), \
        "the officer cannot read what the farmer actually said"


def test_an_escalation_without_a_photo_says_so(client):
    """A farmer who cannot photograph it still gets to report it — and the
    case says there is no photograph rather than showing an empty frame."""
    r = client.post("/api/farms/1/diagnose", files={"image": ("x.jpg", _leaf_jpeg(), "image/jpeg")},
                    data={"demo_scenario": "clear"}).json()
    out = client.post(f"/api/followups/{r['followup']['id']}", data={"response": "got_worse"}).json()

    with SessionLocal() as db:
        bundle = services.case_bundle(db, kb_for_tests(), db.get(Case, out["case"]["id"]))
    assert any("without a photograph" in o["answer"] for o in bundle["farmer_report"])
    assert bundle["photos"] == [] or len(bundle["photos"]) == 1


def test_a_new_season_does_not_inherit_the_last_one(client):
    """The report that forced this: harvest a field, sow it again, and the
    same old alerts, the same old problems and the same unanswered follow-ups
    were all still sitting there. The field had not started a new season — it
    had been closed and reopened wearing the last crop's clothes.

    Nothing is deleted. It stops being this season's business."""
    from app.models import Alert, FollowUp, Problem, TrapReading

    with SessionLocal() as db:
        farm = db.get(Farm, 1)
        assert farm.season_no == 1
        problem = Problem(farm_id=farm.id, status="open", target="rice_blast")
        db.add(problem)
        db.flush()
        db.add_all([
            Alert(farm_id=farm.id, target="rice_blast", trigger="weather", level="high",
                  issued_on=clock.today(), reason={}, tasks={"en": ["Walk the field and look at ten plants."]}),
            FollowUp(problem_id=problem.id, due_on=clock.today()),
            TrapReading(farm_id=farm.id, target="rice_stem_borer", trap_type="pheromone",
                        count=9, recorded_on=clock.today()),
        ])
        db.commit()
        # The stamp is automatic: nothing above mentioned a season.
        assert db.get(Alert, 1).season_no == 1

    live = client.get("/api/farms/1/home").json()
    assert live["alerts"] and live["problems"] and live["followups_due"], "the fixture did not take"

    client.post("/api/farms/1/harvest", json={})

    closed = client.get("/api/farms/1/home").json()
    assert closed["alerts"] == [], "a harvested field was still warning about its old crop"
    assert closed["problems"] == [], "last season's problems were still live"
    assert closed["followups_due"] == [], "a question was still being asked about a crop that is gone"
    assert client.get("/api/farms/1/alerts").json() == []

    client.post("/api/farms/1/sow", json={"crop": "rice", "sowing_date": clock.today().isoformat()})

    fresh = client.get("/api/farms/1/home").json()
    assert fresh["farm"]["status"] == "growing" and fresh["farm"]["das"] == 0
    assert fresh["alerts"] == [] and fresh["problems"] == [] and fresh["followups_due"] == []
    assert client.get("/api/farms/1/alerts").json() == []
    assert client.get("/api/farms/1/traps").json() == []

    # Kept, not destroyed: the field's history is the point of the field.
    with SessionLocal() as db:
        assert db.get(Farm, 1).season_no == 2
        assert db.scalars(select(Alert).where(Alert.farm_id == 1)).all(), "history was deleted"
        assert [s.season_no for s in db.get(Farm, 1).seasons] == [1]
        assert db.scalars(select(FollowUp)).all() == [], "an unanswerable follow-up was left pending"


def test_a_harvested_field_leaves_the_officers_work(client):
    """The officer side of the same bug. A district's live screens — the
    hotspot map, the alerts still waiting on a farmer, the week's outlook, the
    count of fields being watched — were all reading every row a farm had ever
    had. So a field cut last week went on pulling scouts to it, and the case
    it raised sat in somebody's queue being routed and chased for a plant
    nobody can go and look at.

    The history stays. It stops being this week's work."""
    from app.models import Alert

    client.post("/api/auth/demo", json={"role": "farmer"})   # creates the demo farmer
    with SessionLocal() as db:
        # The officer dashboard shows a demo officer the demo side of the data.
        # Owned, because a shared demo field is nobody's to harvest — this one
        # belongs to the farmer doing the harvesting.
        farm = db.get(Farm, 1)
        farm.is_demo = True
        farm.user_id = db.scalar(select(User.id).where(User.role == "farmer", User.is_demo.is_(True)))
        assert farm.user_id, "fixture: no demo farmer to own the field"
        db.add(Alert(farm_id=1, target="rice_blast", trigger="weather", level="high",
                     reason={"en": "humid week"}, tasks={"en": ["Walk the field"]},
                     issued_on=clock.today()))
        db.commit()
    client.post("/api/farms/1/diagnose", files={"image": ("x.jpg", _leaf_jpeg(), "image/jpeg")},
                data={"demo_scenario": "unsure"})          # opens a case for an officer
    # The officer in their own browser: a second demo farmer sign-in would clear
    # this field off the shared account, which is not what is being tested.
    office = TestClient(app)
    office.post("/api/auth/demo", json={"role": "expert"})

    before = office.get("/api/officials/summary").json()["totals"]
    hot = office.get("/api/officials/hotspots").json()
    assert before["farms"] >= 1 and hot["active_alerts"], "fixture: nothing live to lose"
    open_before = before["open_cases"]

    assert client.post("/api/farms/1/harvest", json={}).status_code == 200

    after = office.get("/api/officials/summary").json()["totals"]
    hot = office.get("/api/officials/hotspots").json()
    assert after["farms"] == before["farms"] - 1, "a harvested field was still counted as watched"
    assert after["farms_registered"] == before["farms_registered"], "the field itself was lost"
    assert all(a["district"] != "Bhandara" or a["target"] != "rice_blast"
               for a in hot["active_alerts"]), "a cut field was still calling for an inspection"
    assert not any(p["status"] == "awaiting_expert" and p.get("farm_id") == 1
                   for p in hot["points"]), "a closed season still showed as a hotspot"
    assert after["open_cases"] < open_before, "an officer kept a case for a field with no crop"

    # The record is kept: this is history, not a deletion.
    assert after["diagnoses"] == before["diagnoses"]


def test_a_season_end_is_well_past_the_usual_harvest(client):
    """A standing crop must never be cut off early. Every crop's season end
    sits past the day its last stage begins, with room for a late or staggered
    picking — cotton is picked over months."""
    kb = kb_for_tests()
    for crop, c in kb.crops.items():
        assert kb.season_ends(crop) > c["stages"][-1]["das"][0], crop


def test_a_farmer_can_delete_a_field_and_its_history(client):
    """The escape hatch for the copies a farmer made before they knew about
    sowing again. It takes the field's own rows with it and leaves every other
    field alone."""
    before = {f["id"] for f in client.get("/api/farms").json()}
    client.post("/api/farms/1/diagnose", files={"image": ("x.jpg", _leaf_jpeg(), "image/jpeg")},
                 data={"demo_scenario": "clear"})

    r = client.delete("/api/farms/1")
    assert r.status_code == 204, r.text

    after = {f["id"] for f in client.get("/api/farms").json()}
    assert after == before - {1}
    assert client.get("/api/farms/1").status_code == 404
    with SessionLocal() as db:
        assert db.get(Farm, 1) is None
        assert db.scalars(select(Problem).where(Problem.farm_id == 1)).all() == []
        assert db.scalars(select(Season).where(Season.farm_id == 1)).all() == []
        assert db.get(Farm, 2) is not None, "a neighbour's field was taken too"


def _training_copy(diagnosis_id: int, kept_id: int) -> tuple:
    """A training export holding a copy of this diagnosis's photo and one other,
    laid out the way ml/export_confirmed.py writes it."""
    import csv
    folder = config.CONFIRMED_EXPORT_DIR / "rice_blast"
    folder.mkdir(parents=True, exist_ok=True)
    mine, theirs = folder / f"c7_d{diagnosis_id}.jpg", folder / f"c8_d{kept_id}.jpg"
    for p in (mine, theirs):
        p.write_bytes(_leaf_jpeg())
    with config.CONFIRMED_MANIFEST.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["path", "district"])
        w.writeheader()
        w.writerows([{"path": str(mine), "district": "Bhandara"}, {"path": str(theirs), "district": "Latur"}])
    return mine, theirs


def test_deleting_a_field_deletes_its_photographs_too(client):
    """The rows went and the files stayed, with nothing left that named them —
    so not even erasing the account later could find them again. The copies
    the training export took are the farmer's photographs as well."""
    from app.config import UPLOAD_DIR
    mine = diagnose(client, 1, "clear")
    other = diagnose(client, 2, "clear")
    photo = UPLOAD_DIR / mine["image_url"].removeprefix("/media/")
    neighbour = UPLOAD_DIR / other["image_url"].removeprefix("/media/")
    copy, kept = _training_copy(mine["diagnosis_id"], other["diagnosis_id"])
    assert photo.exists() and copy.exists()

    assert client.delete("/api/farms/1").status_code == 204

    assert not photo.exists() and not copy.exists()
    assert neighbour.exists() and kept.exists(), "a neighbour's photographs went too"
    manifest = config.CONFIRMED_MANIFEST.read_text()
    assert f"d{mine['diagnosis_id']}.jpg" not in manifest and "Latur" in manifest


def test_a_harvest_cannot_predate_the_sowing(client):
    r = client.post("/api/farms/1/harvest", json={"harvested_on": "2020-01-01"})
    assert r.status_code == 422


def _pixel_bomb(w: int = 10_000, h: int = 10_000) -> bytes:
    """A tiny PNG that claims an enormous canvas.

    Sixty-nine bytes on the wire, a hundred megapixels once decoded, which is
    three hundred megabytes of memory per request. Pillow only warns at its own
    limit and decodes anyway, so nothing stops this but reading the header."""
    import struct
    import zlib

    buf = io.BytesIO()
    Image.new("RGB", (1, 1), (10, 120, 40)).save(buf, "PNG")
    raw = bytearray(buf.getvalue())
    i = raw.index(b"IHDR")
    raw[i + 4:i + 12] = struct.pack(">II", w, h)
    raw[i + 17:i + 21] = struct.pack(">I", zlib.crc32(bytes(raw[i:i + 17])) & 0xFFFFFFFF)
    return bytes(raw)


def test_a_photograph_is_refused_before_it_is_expanded(client):
    """A picture is checked by its header, not by decoding it and finding out."""
    r = client.post("/api/farms/1/diagnose", files={"image": ("bomb.png", _pixel_bomb(), "image/png")},
                    data={"lang": "en"})
    assert r.status_code == 422
    # A code the app shows in the farmer's language, and the sentence for anyone else.
    assert r.json()["detail"]["code"] == "image_unreadable"
    assert "could not read" in r.json()["detail"]["message"]


def test_an_oversized_upload_is_refused_without_being_held(client, monkeypatch):
    """The cap is enforced while the body arrives, not after it has all been
    read into memory — otherwise "too large" costs the memory it refuses."""
    from app.routers import farmer as farmer_router

    monkeypatch.setattr(farmer_router, "MAX_UPLOAD_BYTES", 64 * 1024)
    big = _leaf_jpeg() + b"\0" * (200 * 1024)
    r = client.post("/api/farms/1/diagnose", files={"image": ("big.jpg", big, "image/jpeg")},
                    data={"lang": "en"})
    assert r.status_code == 413
    assert r.json()["detail"]["code"] == "image_too_large"


def test_a_field_check_can_show_a_real_photo_of_the_problem(client):
    """A farmer told to look for rice hispa should see one, not only its name:
    the photo kb/reference_photos.json names, from a set whose licence allows
    it. Nothing outside data/processed can be reached by this route."""
    from pathlib import Path

    from app.config import BACKEND_DIR

    from app.kb import get_kb

    ref = get_kb().reference_photos.get("rice_hispa")
    have = ref and (Path(BACKEND_DIR).parent / "data" / "processed" / ref["path"]).is_file()
    r = client.get("/api/kb/photo/rice_hispa", follow_redirects=False)
    if have:
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and len(r.content) > 1000
    else:
        assert r.status_code == 404
    # Cotton wilt has no leaf photo that shows it: the screen draws its icon.
    assert client.get("/api/kb/photo/cotton_wilt").status_code == 404
    for bad in ["..%2F..%2Fetc", "rice_blast/../../x", "not_a_target", "RICE_BLAST", "a" * 80]:
        assert client.get(f"/api/kb/photo/{bad}", follow_redirects=False).status_code == 404, bad


def test_a_photo_sent_twice_from_the_outbox_is_diagnosed_once(client):
    """A photo kept on the phone for lack of signal is sent when the signal
    comes back. If that send arrived but its answer was lost, the phone sends
    it again with the same reference: the farmer must get the same answer back,
    not a second problem — and an officer not a second case for one leaf."""
    ref = "6f1c2d3e-4b5a-4c7d-8e9f-a0b1c2d3e4f5"
    send = lambda: client.post("/api/farms/1/diagnose",
                               files={"image": ("x.jpg", _leaf_jpeg(), "image/jpeg")},
                               data={"lang": "en", "demo_scenario": "clear", "client_ref": ref})
    with SessionLocal() as db:
        before = db.scalar(select(func.count()).select_from(Problem).where(Problem.farm_id == 1))
    first = send()
    again = send()
    assert first.status_code == again.status_code == 200
    assert again.json()["problem_id"] == first.json()["problem_id"]
    with SessionLocal() as db:
        after = db.scalar(select(func.count()).select_from(Problem).where(Problem.farm_id == 1))
    assert after == before + 1, "the same photo opened two problems"

    # Another photo is another problem, and a malformed reference is refused.
    other = client.post("/api/farms/1/diagnose", files={"image": ("x.jpg", _leaf_jpeg(), "image/jpeg")},
                        data={"lang": "en", "demo_scenario": "clear", "client_ref": "a-different-photo-01"})
    assert other.json()["problem_id"] != first.json()["problem_id"]
    bad = client.post("/api/farms/1/diagnose", files={"image": ("x.jpg", _leaf_jpeg(), "image/jpeg")},
                      data={"lang": "en", "client_ref": "../../etc"})
    assert bad.status_code == 422


def test_two_sends_of_one_photo_in_flight_together_open_one_problem(client, monkeypatch):
    """The race the look-up alone could not stop: two sends of the same photo
    both find nothing and both insert. The database refuses the second, and
    the second send is answered with the first one's result."""
    from app.routers import farmer as farmer_router

    ref = "race-0000-1111-2222"
    first = client.post("/api/farms/1/diagnose", files={"image": ("x.jpg", _leaf_jpeg(), "image/jpeg")},
                        data={"demo_scenario": "clear", "client_ref": ref}).json()
    real = farmer_router._photo_seen
    calls = []

    def blind_once(*a, **k):  # the second send looks before the first has committed
        calls.append(1)
        return None if len(calls) == 1 else real(*a, **k)

    monkeypatch.setattr(farmer_router, "_photo_seen", blind_once)
    with SessionLocal() as db:
        before = db.scalar(select(func.count()).select_from(Problem))
    again = client.post("/api/farms/1/diagnose", files={"image": ("x.jpg", _leaf_jpeg(), "image/jpeg")},
                        data={"demo_scenario": "clear", "client_ref": ref})
    assert again.status_code == 200, again.text
    assert again.json()["problem_id"] == first["problem_id"]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Problem)) == before, "the race opened a second problem"
        assert db.scalar(select(func.count()).select_from(Diagnosis)
                         .where(Diagnosis.problem_id == first["problem_id"])) == 1


def test_an_older_database_gets_one_problem_per_photo_reference(client):
    """The migration: duplicates the old race left behind keep their rows, the
    earliest keeps the phone's name, and the database refuses the next one."""
    from sqlalchemy import inspect as sa_inspect, text
    from sqlalchemy.exc import IntegrityError

    from app.db import init_db

    with engine.begin() as conn:
        conn.execute(text("DROP INDEX uq_problem_farm_client_ref"))
        for _ in range(3):
            conn.execute(text("INSERT INTO problem (farm_id, season_no, status, severity, client_ref, opened_at) "
                              "VALUES (1, 1, 'open', 'medium', 'dup-ref-00000', CURRENT_TIMESTAMP)"))
    init_db()
    assert any(ix["name"] == "uq_problem_farm_client_ref" and ix["unique"]
               for ix in sa_inspect(engine).get_indexes("problem"))
    with SessionLocal() as db:
        rows = db.scalars(select(Problem).where(Problem.farm_id == 1).order_by(Problem.id)).all()
        refs = [p.client_ref for p in rows]
        assert refs.count("dup-ref-00000") == 1 and len(rows) == 3
        assert rows[0].client_ref == "dup-ref-00000"
        db.add(Problem(farm_id=1, client_ref="dup-ref-00000"))
        with pytest.raises(IntegrityError):
            db.flush()
    init_db()  # a second boot changes nothing


def test_a_photo_is_diagnosed_off_the_event_loop(client, monkeypatch):
    """The model, the re-encode and the database writes ran on the event loop,
    so one photo stalled every other request on the server. They must run in
    a worker thread, where there is no running loop."""
    import asyncio

    real = services.diagnose
    seen = {}

    def spy(*a, **k):
        try:
            asyncio.get_running_loop()
            seen["on_loop"] = True
        except RuntimeError:
            seen["on_loop"] = False
        return real(*a, **k)

    monkeypatch.setattr(services, "diagnose", spy)
    r = client.post("/api/farms/1/diagnose", files={"image": ("x.jpg", _leaf_jpeg(), "image/jpeg")},
                    data={"demo_scenario": "clear"})
    assert r.status_code == 200 and seen == {"on_loop": False}


def test_the_pesticide_baseline_runs_to_the_latest_dppqs_year(client):
    """MoSPI's series stops at 2023-24; the DPPQS Statistical Database carries
    it on. The officer sees one series, the years the two share agree, demand
    stays apart from use, and the partial 2025-26 pesticide-wise year is left
    out of the trends."""
    client.post("/api/auth/demo", json={"role": "expert"})
    p = client.get("/api/officials/pesticides", params={"state": "Maharashtra"}).json()
    assert p["available"] and p["state"] == "Maharashtra"
    years = [y for y, _ in p["chemical"]]
    assert years == sorted(years) and len(years) == len(set(years)), "one series, no repeated year"
    assert years[0] <= "2016-17" and years[-1] >= "2025-26", "MoSPI's early years joined to DPPQS's latest"
    assert dict(map(tuple, p["chemical"]))["2023-24"] == 8719, "the shared year disagrees between sources"
    assert p["rank"] and p["states_ranked"] > 20 and 0 < p["latest_share_pct"] < 100
    d = p["demand"]
    assert d["projected"]["year"] == "2026-27" and d["projected"]["chemical"] > 0
    assert "formulation" in d["unit"], "demand must say it is counted in formulation"
    s = p["sprayed"]
    assert {g["id"] for g in s["groups"]} >= {"i", "f", "h"}
    assert all(y != "2025-26" for g in s["groups"] for y, _ in g["series"]), "a partial year in a trend"
    assert len(s["top"]) == 6 and all(t["group"] != "Bio-pesticides" for t in s["top"])


def test_the_farmer_picks_the_problem_a_spray_is_checked_against(client):
    """Not only the last photo: any problem of this field's crop can be picked,
    and the verdict follows the pick. One of another crop is refused, and
    "none" checks the product against the crop alone."""
    crop = client.get("/api/farms/1/home?lang=en").json()["farm"]["crop"]
    assert crop == "rice", "this test needs the rice demo field"
    ask = {"farm_id": 1, "product": "tricyclazole", "lang": "en"}
    blast = client.post("/api/labelcheck", json=ask | {"target": "rice_blast"}).json()
    assert blast["target"] == "rice_blast" and blast["tone"] == "ok"
    borer = client.post("/api/labelcheck", json=ask | {"target": "rice_yellow_stem_borer"}).json()
    assert borer["target"] == "rice_yellow_stem_borer" and borer["tone"] == "stop"  # a fungicide on an insect
    assert client.post("/api/labelcheck", json=ask | {"target": "maize_common_rust"}).status_code == 422
    assert client.post("/api/labelcheck", json=ask | {"target": "rice_nothing_like_it"}).status_code == 422
    assert client.post("/api/labelcheck", json=ask | {"target": "none"}).json()["target"] is None


def test_startup_waits_for_a_database_that_is_not_reachable_yet(monkeypatch):
    """At login the network comes up after the server: the database host did
    not resolve, startup failed, and the app hung on every screen."""
    import asyncio

    from sqlalchemy.exc import OperationalError

    from app import main

    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise OperationalError("connect", {}, Exception("failed to resolve host"))

    monkeypatch.setattr(main, "init_db", flaky)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(main.asyncio, "sleep", lambda s: real_sleep(0))
    asyncio.run(main._init_db_when_reachable())
    assert len(calls) == 3


def test_a_line_written_with_sign_in_off_goes_on_the_side_of_what_it_touched(client):
    """With sign-in off there is no officer to read the side of the demo line
    from. The office's record of who did what then takes the side of the case
    or the alert acted on: a demo field's snooze or inspection is the demo
    line's business, and no real supervisor's log shows it.

    The field is a demo visitor's own, not a shared showcase field: those are
    read by every visitor and written by none, an inspection included."""
    case_id = diagnose(client, 1, "unsure")["case"]["id"]   # before the field goes read-only
    with SessionLocal() as db:
        visitor = User(role="farmer", name="Demo visitor", is_demo=True)
        db.add(visitor)
        db.flush()
        farm = db.get(Farm, 1)
        farm.is_demo, farm.user_id = True, visitor.id
        db.add(Alert(farm_id=farm.id, target="rice_blast", trigger="weather", level="high",
                     reason={"en": "x"}, tasks={"en": ["y"]}, issued_on=clock.today()))
        db.commit()
        alert_id = db.scalar(select(Alert.id).where(Alert.farm_id == farm.id))

    assert client.post(f"/api/cases/{case_id}/snooze", json={"hours": 2}).status_code == 200
    assert client.post(f"/api/officials/alerts/{alert_id}/outcome", json={"outcome": "found"}).status_code == 200

    with SessionLocal() as db:
        lines = {a.action: a.is_demo for a in db.scalars(select(OfficerAction)).all()}
    assert lines == {"snooze": True, "record_inspection": True}


def test_a_rice_stem_borer_trap_count_over_the_weekly_level_raises_an_alert(client):
    """Rice farmers set the pheromone traps their advice tells them to and
    typed in the catch; with no trap rule for any rice pest, nothing happened.
    The IPM package's level is 25 moths per trap per week."""
    r = client.post("/api/farms/1/traps", json={"target": "rice_yellow_stem_borer", "count": 40,
                                                 "traps": 2, "nights": 1})
    assert r.status_code == 201
    assert not any(f["trigger"] == "trap" for f in r.json()["fired"]), "20 a trap is under 25 a week"
    r = client.post("/api/farms/1/traps", json={"target": "rice_yellow_stem_borer", "count": 12,
                                                 "traps": 2, "nights": 1,
                                                 "recorded_on": (clock.today() - timedelta(days=1)).isoformat()})
    fired = [f for f in r.json()["fired"] if f["trigger"] == "trap"]
    assert fired and fired[0]["target"] == "rice_yellow_stem_borer" and fired[0]["level"] == "high"
    alerts = client.get("/api/farms/1/alerts").json()
    assert any(a["target"] == "rice_yellow_stem_borer" and a["trigger"] == "trap" for a in alerts)
    view = next(t for t in client.get("/api/kb/targets", params={"crop": "rice", "lang": "en"}).json()
                if t["id"] == "rice_yellow_stem_borer")
    assert view["trap"] == {"per": "week", "etl": 25}


def test_the_trap_form_is_told_how_many_nights_a_nightly_level_needs(client):
    """The bollworm rules fire after three nights in a row at or above eight
    moths a trap, not after one. The form showed only the level, said a catch
    that reaches it alerts, and then answered one bad night with "Recorded".
    The view now carries the run, and one night at the level still raises
    nothing, as the label says."""
    view = next(t for t in client.get("/api/kb/targets", params={"crop": "cotton", "lang": "en"}).json()
                if t["id"] == "cotton_pink_bollworm")
    assert view["trap"] == {"per": "night", "etl": 8, "nights": 3}
    r = client.post("/api/farms/4/traps", json={"target": "cotton_pink_bollworm", "count": 30,
                                                 "traps": 3, "nights": 1})
    assert r.status_code == 201
    assert not any(f["trigger"] == "trap" for f in r.json()["fired"]), "one night of three"
    for back in (1, 2):
        r = client.post("/api/farms/4/traps", json={
            "target": "cotton_pink_bollworm", "count": 30, "traps": 3, "nights": 1,
            "recorded_on": (clock.today() - timedelta(days=back)).isoformat()})
    assert any(f["trigger"] == "trap" and f["target"] == "cotton_pink_bollworm" for f in r.json()["fired"])


def test_the_model_card_shows_every_crop_measured_not_the_icar_photos_alone(client, monkeypatch, tmp_path):
    """The card headlined 97% from 126 ICAR photos of rice and maize and let it
    stand for cotton and soybean, which it never measured. It now passes on
    ml/evaluate.py's record: every crop, the count and interval behind each
    rate, the classes still learning, and whether the photo screens are on."""
    import json

    from app.engine import vision

    tally = {"n": 891, "advise": 791, "right": 778, "precision": 0.9836, "precision_ci": [0.9721, 0.9904]}
    meta = {"model_version": "m-1", "classes": ["cotton_wilt"], "test": {"accuracy": 0.889},
            "benchmark": [{"model": "old", "accuracy": 0.897}], "benchmark_note": "not a score of this model",
            "deploy_checks": [{"check": "x", "passed": True, "value": "1"}],
            "measured": {"by_crop": {"cotton": tally}, "overall": tally, "learning": {"maize_aphid": 7},
                         "per_class": {"cotton_wilt": {"n": 891}}}}
    (tmp_path / "meta.json").write_text(json.dumps(meta))
    monkeypatch.setattr(vision, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(vision, "model_status", lambda: {"is_stub": False, "model_version": "m-1",
                                                         "familiarity_enabled": True,
                                                         "other_plant_check_enabled": False})
    card = client.get("/api/officials/model").json()
    assert card["measured"]["by_crop"]["cotton"]["precision_ci"] == [0.9721, 0.9904]
    assert card["measured"]["learning"] == {"maize_aphid": 7} and "per_class" not in card["measured"]
    assert card["benchmark_note"] == "not a score of this model" and card["deploy_checks"] == 1
    assert card["photo_checks"] == {"familiarity_enabled": True, "other_plant_check_enabled": False}


def test_the_model_card_names_a_class_answered_alone_that_fell_short_on_test(client, monkeypatch, tmp_path):
    """Rice sheath blight's bar was chosen on validation photos and it was then
    right 61 of 71 times it answered on test: the pooled 97% hid that."""
    import json

    from app.engine import vision

    meta = {"model_version": "m-1", "classes": ["rice_sheath_blight"],
            "measured": {"by_crop": {}, "learning": {"maize_aphid": 7},
                         "per_class": {"rice_sheath_blight": {"n": 84, "advised": 71, "right": 61, "learning": False},
                                       "rice_hispa": {"n": 200, "advised": 196, "right": 190, "learning": False},
                                       "maize_aphid": {"n": 7, "advised": 1, "right": 0, "learning": True},
                                       "rice_healthy": {"n": 50, "advised": 0, "right": 0, "learning": False}}}}
    (tmp_path / "meta.json").write_text(json.dumps(meta))
    monkeypatch.setattr(vision, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(vision, "model_status", lambda: {"is_stub": False, "model_version": "m-1",
                                                         "familiarity_enabled": True,
                                                         "other_plant_check_enabled": True})
    card = client.get("/api/officials/model").json()
    assert card["measured"]["below_target"] == {"rice_sheath_blight": {"advised": 71, "right": 61}}


def test_something_else_is_never_told_as_nothing_was_found(client, monkeypatch):
    """"Other" is an expert who found a problem the app has no name for. It went
    out as "nothing was found on your crop": a false all-clear."""
    from app import notify
    from app.kb import get_kb
    from app.models import Farm

    sent = []
    monkeypatch.setattr(notify, "push", lambda db, farm_id, payload: sent.append(payload) or {})
    monkeypatch.setattr(notify, "text_farm", lambda db, farm, **k: sent.append(k) or None)
    _officers(2)
    case_id = diagnose(client, 1, "unsure")["case"]["id"]
    client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "corrected", "final_label": "other", "expert_name": "Dr. Kale", "notes": "Zinc deficiency."})
    said = str(sent)
    assert "something else" in said and "Nothing was found" not in said
    assert sent[-1]["template"] == "verdict_other" and sent[-1]["ref"].endswith(":other")
    with SessionLocal() as db:
        text, template, _ = notify.verdict_sms(get_kb(), db.get(Farm, 1), None)
    assert template == "verdict_none" and "Nothing was found" in text   # a healthy crop still hears that


def test_two_answers_that_arrive_together_leave_one_advice(client):
    """Both read "not answered yet" and each left its own advisory."""
    from concurrent.futures import ThreadPoolExecutor

    from app.models import Advisory

    r = diagnose(client, 1, "torn")
    body = {"cue_id": r["clarify"]["cue_id"], "answer": "yes"}
    with ThreadPoolExecutor(4) as pool:
        codes = sorted(pool.map(lambda _: client.post(f"/api/problems/{r['problem_id']}/clarify", json=body).status_code,
                                range(4)))
    assert codes[0] == 200 and all(c in (409, 422) for c in codes[1:]), codes
    with SessionLocal() as db:
        assert len(db.scalars(select(Advisory).where(Advisory.problem_id == r["problem_id"])).all()) == 1


def test_a_sweep_that_died_with_its_server_does_not_block_the_next_one(client):
    """Kept as "running" in Redis for six hours, a dead sweep was handed back
    to everyone who pressed the button."""
    from datetime import UTC, timedelta

    from app import cache
    from app.routers import officials

    old = (datetime.now(UTC) - timedelta(minutes=30)).isoformat()
    dead = {"id": "deadsweep", "status": "running", "farms": 9, "done": 3, "failed": 0, "alerts_issued": 0,
            "weather_sources": {}, "error": None, "started_at": old, "updated_at": old, "finished_at": None}
    cache.set_json(officials._sweep_key("deadsweep"), dead, 600)
    for side in (0, 1):
        cache.set_json(f"sweep:running:{side}", "deadsweep", 600)
    assert client.get("/api/officials/risk/run-all/deadsweep").json()["status"] == "failed"
    assert sweep(client)["id"] != "deadsweep"


def test_a_farmer_says_the_field_was_watered_and_can_take_it_back(client):
    from app.models import Farm

    assert client.post("/api/farms/1/watered", json={}).json()["watered_on"]
    with SessionLocal() as db:
        assert db.get(Farm, 1).irrigated_on is not None
    assert client.post("/api/farms/1/watered", json={"undo": True}).json() == {"watered_on": None}


def test_a_rain_only_reading_keeps_what_the_sensor_gave_that_day(client):
    """The farmer types today's rain; the blank boxes must not erase the
    humidity and temperatures a sensor already sent for the same day."""
    today = clock.today().isoformat()
    assert client.post("/api/farms/1/sensor", json=[{"on": today, "rh_max": 94, "t_min": 21, "t_max": 30}]).status_code == 201
    assert client.post("/api/farms/1/sensor", json=[{"on": today, "rain_mm": 12, "rh_max": None, "t_min": None,
                                                      "t_max": None}]).status_code == 201
    got = client.get("/api/farms/1/sensor").json()
    assert got == [{"on": today, "rain_mm": 12, "t_min": 21, "t_max": 30, "rh_max": 94}]
    tomorrow = (clock.today() + timedelta(days=1)).isoformat()
    assert client.post("/api/farms/1/sensor", json=[{"on": tomorrow, "rain_mm": 5}]).status_code == 422


# --- alerts that close by themselves, beside everything else that reads them ---

def _old_alert(db, **over):
    a = Alert(**({"farm_id": 1, "target": "rice_blast", "trigger": "weather", "level": "high",
                  "reason": {"en": "humid week"}, "tasks": {"en": ["Walk the field"]},
                  "issued_on": clock.today() - timedelta(days=3)} | over))
    db.add(a)
    db.flush()
    return a.id


def test_an_alert_closed_without_an_answer_still_takes_one_later(client):
    """A farmer who rings on the third day has still walked the field."""
    with SessionLocal() as db:
        aid = _old_alert(db)
        db.commit()
    assert aid not in [a["id"] for a in client.get("/api/farms/1/alerts").json()]
    with SessionLocal() as db:
        assert db.get(Alert, aid).outcome == "expired"
        out = services.record_alert_outcome(db, kb_module.get_kb(), db.get(Alert, aid), "nothing_found", "en")
        assert out["outcome"] == "nothing_found"


def test_a_closed_alert_is_still_evidence_and_is_taken_back_with_a_wrong_verdict(client):
    """Nobody answering is not the all-clear: the office goes on counting the
    warning. But when the verdict that raised it is corrected, it goes."""
    from app import office

    with SessionLocal() as db:
        problem = Problem(farm_id=1, target="rice_blast", severity="high")
        db.add(problem)
        db.flush()
        case = Case(problem_id=problem.id, status="resolved", reason="BELOW_GATE")
        db.add(case)
        db.flush()
        aid = _old_alert(db, trigger="spread", source_case_id=case.id, outcome="expired")
        farm = db.get(Farm, 1)
        farm.status = "growing"
        db.flush()
        counted = select(Alert.id).join(Farm, Farm.id == Alert.farm_id).where(Alert.id == aid, *office.signal())
        assert db.scalar(counted) == aid
        services._withdraw_spread(db, kb_module.get_kb(), case.id, "rice_blast")
        assert db.get(Alert, aid).outcome == "withdrawn" and db.scalar(counted) is None
        db.rollback()


def test_the_district_table_counts_the_warnings_the_map_shows(client):
    """A warning that closes with no answer is still a warning on the officer's
    side. The table dropped it and the map beside it did not. Last season's and
    last week's are on neither."""
    def both():
        table = client.get("/api/officials/summary").json()["by_district"]
        pins = client.get("/api/officials/hotspots").json()["active_alerts"]
        return sum(d.get("active_high_alerts", 0) for d in table), sum(a["level"] == "high" for a in pins)

    with SessionLocal() as db:
        old = _alert(1, "rice_false_smut", "high", 2)
        old.season_no = 99
        checked = _alert(1, "rice_sheath_blight", "high", 1)
        checked.outcome = "nothing_found"
        db.add_all([_alert(1, "rice_blast", "high", n) for n in range(5)]
                   + [_alert(1, "rice_hispa", "high", 20), _alert(1, "rice_brown_spot", "low", 0), old, checked])
        db.commit()
    assert both() == (5, 5)
    with SessionLocal() as db:
        assert services.expire_stale_alerts(db)
    assert both() == (5, 5)


def test_the_trap_list_says_which_device_counted(client):
    """The chart needs it: a device sending a night again corrects itself."""
    assert client.post("/api/farms/1/traps", json={"target": "rice_yellow_stem_borer", "count": 3,
                                                   "trap_type": "pheromone"}).status_code == 201
    assert client.get("/api/farms/1/traps").json()[0]["device_id"] is None
