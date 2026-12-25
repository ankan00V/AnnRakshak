# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""An officer's desk: placing, taking and moving cases, the verdict and its
amendment, the audit sample of the model's own advice, and what each screen
counts."""
# ruff: noqa: F811  (the sign-in fixtures are imported from test_auth and used as arguments)

import time
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from app import office, services
from app.db import SessionLocal
from app.kb import get_kb
from app.models import (Alert, Case, Confirmation, Diagnosis, ExpertProfile, Farm, FollowUp, LabelPrior,
                        OfficerAction, Problem, User)
from tests.test_auth import _expert, client, mail  # noqa: F401  (fixtures)


def _officer(name: str, email: str, *, demo: bool = False, verified: bool = True,
             specialities: list[str] | None = None, districts: list[str] | None = None,
             supervisor: bool = False) -> int:
    with SessionLocal() as db:
        u = User(role="expert", name=name, email=email, is_demo=demo)
        db.add(u)
        db.flush()
        db.add(ExpertProfile(user_id=u.id, designation="agri_officer", organisation="DAO",
                             employee_id=email, qualification="bsc_agri", experience_years=4,
                             districts=districts or ["Bhandara"], crops=["rice"],
                             specialities=specialities or [], languages=["mr"],
                             verified=verified, supervisor=supervisor))
        db.commit()
        return u.id


def _case(*, target: str | None = "rice_brown_spot", top: str = "rice_brown_spot", reason="BELOW_GATE",
          lat=21.17, lon=79.65, district="Bhandara", phone: str | None = None, gps: bool = False,
          assigned_to: int | None = None, created: datetime | None = None) -> int:
    with SessionLocal() as db:
        farm = Farm(farmer_name="Real farmer", crop="rice", district=district, phone=phone,
                    sowing_date=date.today() - timedelta(days=50), lat=lat, lon=lon,
                    location_source="gps" if gps else "district")
        db.add(farm)
        db.flush()
        p = Problem(farm_id=farm.id, target=target, status="open")
        db.add(p)
        db.flush()
        db.add(Diagnosis(problem_id=p.id, topk=[{"target": top, "confidence": 0.5}],
                         gate_outcome="escalate", gate_reason=reason, confidence=0.5,
                         model_version="test", is_stub=True))
        c = Case(problem_id=p.id, status="open", reason=reason, assigned_to=assigned_to,
                 created_at=created or datetime.now())
        db.add(c)
        db.commit()
        return c.id


def _resolve(client, cid, label="rice_brown_spot", **extra):
    return client.post(f"/api/cases/{cid}/resolve", json={
        "verdict": "confirmed", "final_label": label, "expert_name": "x", **extra})


# --------------------------------------------------------------------------
# Placing a case
# --------------------------------------------------------------------------

def test_a_case_placed_by_name_starts_a_fresh_clock(client, mail):
    """It kept the old due time, so an overdue case rescued onto a colleague's
    desk arrived late and was swept off them half an hour later."""
    _expert(client, mail, verified=True, supervisor=True)
    other = _officer("Colleague", "c@kvk.test")
    cid = _case()
    with SessionLocal() as db:
        db.get(Case, cid).response_due_at = datetime.now() - timedelta(hours=3)
        db.commit()
    r = client.post(f"/api/cases/{cid}/reassign", json={"to_user_id": other})
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        c = db.get(Case, cid)
        assert c.assigned_to == other
        assert c.response_due_at > datetime.now() + timedelta(hours=services.CASE_RESPONSE_HOURS - 1)


def test_a_case_cannot_be_placed_on_an_unverified_or_demo_desk(client, mail):
    _expert(client, mail, verified=True, supervisor=True)
    pending = _officer("Not let in", "p@kvk.test", verified=False)
    showcase = _officer("Showcase", "d@kvk.test", demo=True)
    with SessionLocal() as db:
        farmer = User(role="farmer", name="F", phone="+919999999999")
        db.add(farmer)
        db.commit()
        farmer_id = farmer.id
    cid = _case()
    for uid in (pending, showcase, farmer_id, 99999):
        r = client.post(f"/api/cases/{cid}/reassign", json={"to_user_id": uid})
        assert r.status_code == 400, (uid, r.text)
    # A selection is refused as a whole, not moved case by case to nowhere.
    assert client.post("/api/cases/bulk/assign",
                       json={"case_ids": [cid], "to_user_id": pending}).status_code == 400
    with SessionLocal() as db:
        assert db.get(Case, cid).assigned_to not in (pending, showcase, farmer_id)


def test_bulk_assign_skips_a_case_it_cannot_move_and_moves_the_rest(client, mail):
    _expert(client, mail, verified=True, supervisor=True)
    other = _officer("Colleague", "c@kvk.test")
    first, second = _case(), _case()
    with SessionLocal() as db:
        db.get(Case, second).status = "resolved"
        db.commit()
    out = client.post("/api/cases/bulk/assign",
                      json={"case_ids": [first, second], "to_user_id": other}).json()
    assert out == {"moved": 1, "skipped": 1}


def test_an_officer_can_take_an_unplaced_case_but_not_a_colleagues(client, mail):
    me = _expert(client, mail, verified=True)
    other = _officer("Colleague", "c@kvk.test")
    free, theirs = _case(), _case(assigned_to=other)
    r = client.post(f"/api/cases/{free}/take")
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        c = db.get(Case, free)
        assert c.assigned_to == me and c.response_due_at > datetime.now()
        assert db.scalar(select(OfficerAction.action).where(OfficerAction.subject_id == free)) == "take"
    # A colleague's case is not on this officer's queue at all, and is not moved.
    assert client.post(f"/api/cases/{theirs}/take").status_code in (403, 404)
    with SessionLocal() as db:
        assert db.get(Case, theirs).assigned_to == other
    with SessionLocal() as db:
        db.get(Case, free).status = "resolved"
        db.commit()
    assert client.post(f"/api/cases/{free}/take").status_code == 409


def test_a_pest_goes_to_an_entomologist_the_first_time_it_is_routed(client, mail):
    """Speciality applied only when the overdue sweep moved a case, never when
    it was first opened — the only routing most cases get. A case the model
    was unsure of has no settled target; its first guess says which desk
    should look first."""
    _officer("Pathologist", "path@kvk.test", specialities=["plant_pathology"])
    bugs = _officer("Entomologist", "ento@kvk.test", specialities=["entomology"])
    cid = _case(target=None, top="rice_yellow_stem_borer")
    with SessionLocal() as db:
        case = db.get(Case, cid)
        assert services.assign_case(db, case, db.get(Problem, case.problem_id).farm) == bugs


def test_counts_and_the_queue_agree_and_stay_on_my_desk(client, mail):
    """The badge counted every open case in the state while the queue showed
    the officer's own desk and the unplaced ones."""
    me = _expert(client, mail, verified=True)
    other = _officer("Colleague", "c@kvk.test")
    _case(assigned_to=me)
    _case()
    _case(assigned_to=other)
    _case(assigned_to=other, created=datetime.now() - timedelta(hours=40))
    counts = client.get("/api/cases/counts").json()
    listed = client.get("/api/cases?status=open").json()
    assert counts["open"] == len(listed) == 2
    assert counts["overdue"] == 0 and counts["mine"] == 1 and counts["unassigned"] == 1
    with SessionLocal() as db:
        work = office.worklist(db, get_kb(), demo=False, viewer=db.get(User, me))
    assert work["open_count"] == 2 and work["overdue_count"] == 0


def test_a_set_aside_case_is_not_counted_as_overdue(client, mail):
    me = _expert(client, mail, verified=True, supervisor=True)
    cid = _case(assigned_to=me, created=datetime.now() - timedelta(hours=40))
    with SessionLocal() as db:
        db.get(Case, cid).snoozed_until = datetime.now() + timedelta(hours=5)
        db.commit()
        work = office.worklist(db, get_kb(), demo=False, viewer=db.get(User, me))
    assert work["overdue_count"] == 0 and work["overdue_snoozed"] == 1
    counts = client.get("/api/cases/counts").json()
    assert counts["overdue"] == 0 and counts["overdue_snoozed"] == 1 and counts["snoozed"] == 1


def test_the_case_and_the_dossier_carry_the_farmers_number(client, mail):
    me = _expert(client, mail, verified=True, supervisor=True)
    cid = _case(phone="+919812345678", assigned_to=me)
    bundle = client.get(f"/api/cases/{cid}").json()
    assert bundle["farm"]["phone"] == "+919812345678"
    dossier = client.get(f"/api/officials/farms/{bundle['farm']['id']}").json()
    assert dossier["farm"]["phone"] == "+919812345678"
    assert dossier["cases"][0]["id"] == cid


# --------------------------------------------------------------------------
# The verdict
# --------------------------------------------------------------------------

def test_a_case_takes_one_verdict(client, mail):
    _expert(client, mail, verified=True)
    cid = _case()
    assert _resolve(client, cid).status_code == 200
    assert _resolve(client, cid).status_code == 409
    with SessionLocal() as db:
        assert len(db.scalars(select(Confirmation).where(Confirmation.case_id == cid)).all()) == 1
        assert db.get(LabelPrior, ("Bhandara", "rice", "rice_brown_spot")).confirmed == 1


def test_the_prior_counts_are_added_in_the_database(client, mail):
    """Read, add one, write back: two verdicts at once both read 4 and both
    wrote 5. And a count taken back never goes below nothing."""
    with SessionLocal() as db:
        for _ in range(3):
            services.bump_prior(db, "Bhandara", "rice", "rice_blast", "confirmed")
        services.bump_prior(db, "Bhandara", "rice", "rice_blast", "confirmed", by=-5)
        services.bump_prior(db, "Bhandara", "rice", "rice_blast", "confirmed", by=2)
        db.commit()
        assert db.get(LabelPrior, ("Bhandara", "rice", "rice_blast")).confirmed == 2


def test_a_resolved_case_reads_back_its_verdict(client, mail):
    _expert(client, mail, verified=True)
    cid = _case()
    _resolve(client, cid, notes="Seen on the lower leaves.")
    verdict = client.get(f"/api/cases/{cid}").json()["verdict"]
    assert verdict["final_label"] == "rice_brown_spot" and verdict["final_name"] == "Brown spot"
    assert verdict["notes"] == "Seen on the lower leaves." and verdict["amended_at"] is None


def test_a_supervisor_can_amend_a_verdict_and_the_old_one_is_taken_back(client, mail):
    """There was no way to take a wrong verdict back. Its warnings stayed on
    the neighbours' screens and its count stayed in the prior."""
    boss = _expert(client, mail, verified=True, supervisor=True)
    cid = _case(gps=True)
    with SessionLocal() as db:
        db.add(Farm(farmer_name="Neighbour", crop="rice", district="Bhandara", lat=21.175, lon=79.65,
                    location_source="gps", sowing_date=date.today() - timedelta(days=50)))
        db.commit()
    assert _resolve(client, cid).json()["spread_alerts"] >= 1
    r = client.post(f"/api/cases/{cid}/amend", json={"final_label": "rice_blast",
                                                     "reason": "the lab says blast"})
    assert r.status_code == 200, r.text
    assert r.json()["withdrawn_alerts"] >= 1
    with SessionLocal() as db:
        old = db.scalars(select(Alert).where(Alert.source_case_id == cid,
                                             Alert.target == "rice_brown_spot")).all()
        assert old and all(a.outcome == "withdrawn" for a in old)
        spot = db.get(LabelPrior, ("Bhandara", "rice", "rice_brown_spot"))
        assert (spot.confirmed, spot.corrected) == (0, 1)   # the model said brown spot; it was blast
        assert db.get(LabelPrior, ("Bhandara", "rice", "rice_blast")).confirmed == 1
        conf = db.scalar(select(Confirmation).where(Confirmation.case_id == cid))
        assert conf.final_label == "rice_blast" and conf.amended_at is not None
        assert conf.expert_user_id == boss
        act = db.scalar(select(OfficerAction).where(OfficerAction.action == "amend_verdict"))
        assert act.detail["before"]["final_label"] == "rice_brown_spot"
        assert act.detail["reason"] == "the lab says blast"
    # Only a resolved case, and only with a reason.
    open_case = _case()
    assert client.post(f"/api/cases/{open_case}/amend", json={"final_label": "rice_blast",
                                                              "reason": "why"}).status_code == 409
    assert client.post(f"/api/cases/{cid}/amend", json={"final_label": "rice_blast",
                                                        "reason": ""}).status_code == 422


def test_amending_is_a_supervisors_decision(client, mail):
    _expert(client, mail, verified=True)
    cid = _case()
    _resolve(client, cid)
    assert client.post(f"/api/cases/{cid}/amend", json={"final_label": "rice_blast",
                                                        "reason": "x" * 5}).status_code == 403


def test_a_healthy_verdict_is_never_drawn_as_an_outbreak(client, mail):
    """It was: a confirmed pin with a spread ring on the exact field an expert
    had called fine."""
    _expert(client, mail, verified=True, supervisor=True)
    healthy, other, sick, audit = _case(), _case(), _case(), _case(reason=services.AI_AUDIT)
    _resolve(client, healthy, label="healthy")
    _resolve(client, other, label="other", notes="Something new on the leaf sheath.")
    _resolve(client, sick)
    spots = client.get("/api/officials/hotspots").json()
    by_id = {p["problem_id"]: p for p in spots["points"]}
    with SessionLocal() as db:
        pid = {cid: db.get(Case, cid).problem_id for cid in (healthy, other, sick, audit)}
    assert pid[healthy] not in by_id
    assert by_id[pid[other]]["status"] == "other" and by_id[pid[other]]["target"] is None
    assert by_id[pid[sick]]["status"] == "confirmed"
    # An audit of the model's own advice is not a farmer waiting on an expert.
    assert pid[audit] not in by_id or by_id[pid[audit]]["status"] != "awaiting_expert"


@pytest.mark.parametrize("verdict", services.SPECIAL_VERDICTS)
def test_no_verdict_but_a_disease_is_drawn_as_a_confirmed_outbreak(client, mail, verdict):
    """Every "confirmed" pin draws a 5 km spread ring. Asking a farmer for a
    clearer photo drew one, as "healthy" had before it: each new sentinel was
    a confirmed disease until somebody remembered the map."""
    _expert(client, mail, verified=True, supervisor=True)
    cid = _case()
    assert _resolve(client, cid, label=verdict, notes="Too dark to say, or something new.").status_code == 200
    points = client.get("/api/officials/hotspots").json()["points"]
    assert [p for p in points if p["status"] == "confirmed"] == []
    # Only "something else" is a problem on the ground, so only it is a pin at all.
    assert [p["status"] for p in points] == (["other"] if verdict == services.OTHER_VERDICT else [])


def _advised(cid: int, *, answered: bool = False) -> int:
    """The case's problem as the model leaves it once it has advised: a question
    now due on the treatment and, when asked, an earlier one already answered.
    Returns the farm."""
    with SessionLocal() as db:
        p = db.get(Problem, db.get(Case, cid).problem_id)
        if answered:
            db.add(FollowUp(problem_id=p.id, due_on=date.today() - timedelta(days=5), response="no_change"))
        db.add(FollowUp(problem_id=p.id, due_on=date.today()))
        db.commit()
        return p.farm_id


@pytest.mark.parametrize("verdict", services.SPECIAL_VERDICTS)
def test_a_verdict_that_withdraws_the_advice_withdraws_the_question_about_it(client, mail, verdict):
    """An audit answered "healthy" left the model's follow-up behind, and four
    days on Home asked how the treatment of "Crop is healthy" had gone."""
    _expert(client, mail, verified=True, supervisor=True)
    cid = _case(reason=services.AI_AUDIT)
    farm = _advised(cid, answered=True)
    assert len(client.get(f"/api/farms/{farm}/home").json()["followups_due"]) == 1
    assert _resolve(client, cid, label=verdict, notes="Not what the model said.").status_code == 200
    assert client.get(f"/api/farms/{farm}/home").json()["followups_due"] == []
    with SessionLocal() as db:
        assert db.scalars(select(FollowUp.response)).all() == ["no_change"]   # what the farmer said stays


@pytest.mark.parametrize("verdict", services.SPECIAL_VERDICTS)
def test_amending_a_verdict_to_no_disease_withdraws_the_question_too(client, mail, verdict):
    _expert(client, mail, verified=True, supervisor=True)
    cid = _case()
    assert _resolve(client, cid).json()["followup"] is not None
    with SessionLocal() as db:
        db.scalar(select(FollowUp)).due_on = date.today()
        farm = db.scalar(select(Farm.id).where(Farm.farmer_name == "Real farmer"))
        db.commit()
    assert len(client.get(f"/api/farms/{farm}/home").json()["followups_due"]) == 1
    r = client.post(f"/api/cases/{cid}/amend", json={
        "final_label": verdict, "notes": "Looked again.", "reason": "seen in the field"})
    assert r.status_code == 200, r.text
    assert client.get(f"/api/farms/{farm}/home").json()["followups_due"] == []


def test_the_map_narrows_to_a_crop_a_problem_and_a_period(client, mail):
    _expert(client, mail, verified=True, supervisor=True)
    cid = _case()
    _resolve(client, cid)
    assert client.get("/api/officials/hotspots?target=rice_brown_spot").json()["points"]
    assert client.get("/api/officials/hotspots?target=rice_blast").json()["points"] == []
    assert client.get("/api/officials/hotspots?crop=cotton").json()["points"] == []
    with SessionLocal() as db:
        db.get(Problem, db.get(Case, cid).problem_id).opened_at = datetime.now() - timedelta(days=10)
        db.commit()
    assert client.get("/api/officials/hotspots?days=7").json()["points"] == []
    assert client.get("/api/officials/hotspots?days=14").json()["points"]


def test_a_spread_warning_says_how_far_only_when_both_fields_were_measured():
    """'0.0 km from you' read as a fault, and a distance between two district
    centres is not a distance between fields."""
    from app.engine.risk import spread_reason

    close = spread_reason("Blast", "rice", 0.04)
    assert "less than a kilometre" in close["en"]
    assert "2.3 km" in spread_reason("Blast", "rice", 2.27)["en"]
    assert "km" not in spread_reason("Blast", "rice", 2.27, measured=False)["en"]
    for lang in ("hi", "mr"):
        assert "0.0" not in close[lang]


# --------------------------------------------------------------------------
# The audit sample
# --------------------------------------------------------------------------

def test_a_sample_of_the_models_own_advice_goes_to_a_person_unseen_by_the_farmer(client, mail, monkeypatch):
    """Nobody checked advice the model gave on its own, so nobody could say how
    often it was right where farmers met it."""
    officer = _officer("Officer", "o@kvk.test")
    monkeypatch.setattr(services, "AI_AUDIT_RATE", 0.05)
    monkeypatch.setattr(services, "AI_AUDIT_RATE_UNPROVEN", 0.10)
    monkeypatch.setattr(services, "_audit_draw", lambda: 0.01)
    with SessionLocal() as db:
        farm = Farm(farmer_name="F", crop="rice", district="Bhandara", lat=21.17, lon=79.65,
                    sowing_date=date.today() - timedelta(days=50))
        db.add(farm)
        db.flush()
        p = Problem(farm_id=farm.id, target="rice_brown_spot", status="open")
        db.add(p)
        db.flush()
        case = services.maybe_audit(db, farm, p, "rice_brown_spot")
        db.commit()
        assert case is not None and case.reason == services.AI_AUDIT and case.assigned_to == officer
        assert case.response_due_at > datetime.now() + timedelta(hours=services.CASE_RESPONSE_HOURS + 1)
        # A second draw on the same problem does not open another.
        assert services.maybe_audit(db, farm, p, "rice_brown_spot") is None
        view = services.problem_views(db, get_kb(), [p], "en")[0]
        assert not view.get("case"), view.get("case")
        assert services._queue_position(db, case) == 0


def test_the_sample_is_larger_where_the_model_is_unproven(client, mail, monkeypatch):
    monkeypatch.setattr(services, "AI_AUDIT_RATE", 0.05)
    monkeypatch.setattr(services, "AI_AUDIT_RATE_UNPROVEN", 0.10)
    with SessionLocal() as db:
        farm = Farm(farmer_name="F", crop="rice", district="Bhandara", lat=21.17, lon=79.65,
                    sowing_date=date.today() - timedelta(days=50))
        db.add(farm)
        db.commit()
        assert services.audit_rate(db, farm, "rice_blast") == 0.10
        db.add(LabelPrior(district="Bhandara", crop="rice", target="rice_blast", confirmed=20))
        db.commit()
        assert services.audit_rate(db, farm, "rice_blast") == 0.05


def test_an_audit_becomes_a_real_case_when_the_farmer_asks_for_a_person(client, mail):
    _officer("Officer", "o@kvk.test")
    cid = _case(reason=services.AI_AUDIT)
    with SessionLocal() as db:
        case = db.get(Case, cid)
        again = services.escalate(db, db.get(Problem, case.problem_id), "FARMER_ASKED")
        db.commit()
        assert again.id == cid and again.reason == "FARMER_ASKED"


def test_the_dashboard_reports_how_often_officers_agree_with_the_sampled_advice(client, mail):
    _expert(client, mail, verified=True, supervisor=True)
    agreed, fixed = _case(reason=services.AI_AUDIT), _case(reason=services.AI_AUDIT)
    _resolve(client, agreed)
    client.post(f"/api/cases/{fixed}/resolve", json={"verdict": "corrected", "final_label": "rice_blast",
                                                     "expert_name": "x"})
    audit = client.get("/api/officials/summary").json()["audit"]
    assert audit["reviewed"] == 2 and audit["agreed"] == 1 and audit["agreement"] == 0.5


# --------------------------------------------------------------------------
# A note in the reader's language
# --------------------------------------------------------------------------

def test_a_note_is_translated_once_and_a_failure_is_tried_again(monkeypatch):
    """The translation was kept for the life of the process, failures too: one
    outage left every note in English until the next deploy."""
    from app import voice

    calls = []

    def down(text, source, target):
        calls.append(target)
        raise RuntimeError("translator down")

    monkeypatch.setattr(voice, "translate", down)
    text = f"Spray only on the lower leaves {time.time()}"
    assert services.translate_note(text, "mr") == (text, False)
    assert services.translate_note(text, "mr") == (text, False)
    assert len(calls) == 1          # not hammered while it is down

    monkeypatch.setattr(services, "NOTE_RETRY_SECONDS", 1)
    text2 = text + " again"
    services.translate_note(text2, "mr")
    time.sleep(1.2)                 # the failure marker has run out
    monkeypatch.setattr(voice, "translate", lambda t, s, g: "फक्त खालच्या पानांवर फवारा")
    assert services.translate_note(text2, "mr") == ("फक्त खालच्या पानांवर फवारा", True)
    monkeypatch.setattr(voice, "translate", down)
    assert services.translate_note(text2, "mr") == ("फक्त खालच्या पानांवर फवारा", True)  # cached


def test_a_note_says_which_language_it_is_in():
    assert services.note_lang("Spray in the evening") == "en"
    assert services.note_lang("संध्याकाळी फवारणी करा", "mr") == "mr"
    assert services.note_lang("শামে স্প্রে করুন") == "bn"



# --------------------------------------------------------------------------
# The office's own pages
# --------------------------------------------------------------------------

def test_an_advisory_refused_or_reaching_nobody_does_not_use_the_hourly_allowance(client, mail, monkeypatch):
    """Every press counted, sent or not: a few refusals for a missing field
    locked an officer out of the one advisory that mattered."""
    from app import cache, config

    cache._counts.clear()
    monkeypatch.setattr(config, "MAX_ADVISORIES_PER_OFFICER_PER_HOUR", 2)
    _expert(client, mail, verified=True)
    with SessionLocal() as db:
        db.add(Farm(farmer_name="F", crop="rice", district="Bhandara", lat=21.17, lon=79.65,
                    sowing_date=date.today() - timedelta(days=50)))
        db.commit()
    body = {"target": "rice_leaf_folder", "crop": "rice", "districts": ["Bhandara"], "kind": "advisory",
            "level": "high"}
    for _ in range(3):
        assert client.post("/api/officials/advisories", json=body | {"crop": "cotton"}).status_code == 422
    assert client.post("/api/officials/advisories", json=body).json()["sent"] == 1
    assert client.post("/api/officials/advisories", json=body).json()["sent"] == 0   # already sent today
    body2 = body | {"kind": "inspection"}
    assert client.post("/api/officials/advisories", json=body2).json()["sent"] == 1
    assert client.post("/api/officials/advisories", json=body2).status_code == 429


def test_the_officers_page_can_decline_revoke_and_promote(client, mail):
    boss = _expert(client, mail, verified=True, supervisor=True)
    waiting = _officer("Waiting", "w@kvk.test", verified=False)
    far = _officer("Far", "far@kvk.test", verified=False, districts=["Pune"])
    working = _officer("Working", "k@kvk.test")
    pending = [o["user_id"] for o in client.get("/api/officials/officers/pending").json()]
    assert pending == [waiting]                      # not the Pune sign-up this supervisor cannot decide on
    assert client.post(f"/api/officials/officers/{far}/decline", json={}).status_code == 403
    assert client.post(f"/api/officials/officers/{waiting}/decline",
                       json={"reason": "not on the staff list"}).status_code == 200
    assert client.get("/api/officials/officers/pending").json() == []

    roster = {o["user_id"]: o for o in client.get("/api/officials/officers/roster").json()}
    assert roster[boss]["is_me"] and roster[working]["may_change"]
    r = client.post(f"/api/officials/officers/{working}/verify", json={"verified": True, "supervisor": True})
    assert r.status_code == 200
    assert {o["user_id"]: o for o in client.get("/api/officials/officers/roster").json()}[working]["supervisor"]
    held = _case(assigned_to=working)
    closed = _case(assigned_to=working)
    at_the_lab = _case(assigned_to=working)
    with SessionLocal() as db:
        db.get(Case, closed).status = "resolved"
        db.get(Case, at_the_lab).status = "pending_lab"
        db.commit()
    r = client.post(f"/api/officials/officers/{working}/verify", json={"verified": False})
    assert r.json()["released"] == 2
    assert working not in {o["user_id"] for o in client.get("/api/officials/officers/roster").json()}
    with SessionLocal() as db:
        # Their open case goes back to the queue rather than waiting on a desk
        # nobody sits at; a closed one keeps the name that closed it.
        assert db.get(Case, held).assigned_to is None
        # And so does one waiting on a laboratory: somebody still here has to
        # be able to write the result down.
        assert db.get(Case, at_the_lab).assigned_to is None
        assert db.get(Case, closed).assigned_to == working
    log = [a["action"] for a in client.get("/api/officials/actions").json()]
    assert {"decline_officer", "grant_supervisor", "unverify_officer"} <= set(log)


def test_the_dashboard_counts_the_offices_broadcasts_apart_from_risk_alerts(client, mail):
    _expert(client, mail, verified=True, supervisor=True)
    with SessionLocal() as db:
        db.add(Farm(farmer_name="F", crop="rice", district="Bhandara", lat=21.17, lon=79.65,
                    sowing_date=date.today() - timedelta(days=50)))
        db.commit()
    before = client.get("/api/officials/summary").json()
    client.post("/api/officials/advisories", json={"target": "rice_leaf_folder", "crop": "rice",
                                                   "districts": ["Bhandara"], "kind": "advisory",
                                                   "level": "high"})
    after = client.get("/api/officials/summary").json()
    assert after["totals"]["advisories_sent"] == before["totals"]["advisories_sent"] + 1
    assert after["totals"]["alerts_issued"] == before["totals"]["alerts_issued"]


def test_a_verdict_says_the_spread_radius_the_server_used(client, mail):
    """The console wrote "within 5 km" itself; the number belongs to the server."""
    _expert(client, mail, verified=True, supervisor=True)
    r = _resolve(client, _case())
    assert r.status_code == 200, r.text
    assert r.json()["radius_km"] == services.SPREAD_RADIUS_KM


def test_a_case_is_set_aside_for_days_and_not_a_month(client, mail):
    me = _expert(client, mail, verified=True)
    cid = _case(assigned_to=me)
    assert client.post(f"/api/cases/{cid}/snooze", json={"hours": 24 * 30}).status_code == 403
    assert client.post(f"/api/cases/{cid}/snooze", json={"hours": 72}).status_code == 200
    for _ in range(2):      # brought back once, and written down once
        assert client.post(f"/api/cases/{cid}/wake").status_code == 200
    with SessionLocal() as db:
        said = [a.action for a in db.scalars(select(OfficerAction).where(OfficerAction.subject_id == cid))]
    assert said.count("wake") == 1 and said.count("snooze") == 1
    assert _resolve(client, cid).status_code == 200
    assert client.post(f"/api/cases/{cid}/wake").status_code == 409


def test_what_an_advisory_may_be_sent_for_is_offered_with_its_count(client, mail):
    _expert(client, mail, verified=True)
    _case()
    with SessionLocal() as db:
        farm = db.scalar(select(Farm.id).where(Farm.farmer_name == "Real farmer"))
        db.add(Alert(farm_id=farm, target="rice_blast", level="high", trigger="weather",
                     issued_on=date.today(), tasks={"en": ["Look"]}, reason={"en": "humid"}))
        db.commit()
    rows = client.get("/api/officials/advisories/targets", params={"crop": "rice"}).json()
    assert rows[0]["target"] == "rice_blast" and rows[0]["alerted"] == 1
    assert len(rows) > 1 and {r["crop"] for r in rows} == {"rice"}
    assert client.get("/api/officials/advisories/targets", params={"crop": "wheat"}).status_code == 422


def test_the_weekly_file_is_a_supervisors_and_counts_this_side_of_the_demo_line(client, mail):
    me = _expert(client, mail, verified=True)
    _case(district="Gondia", assigned_to=me)
    assert client.get("/api/officials/report").status_code == 403
    with SessionLocal() as db:
        db.get(ExpertProfile, me).supervisor = True
        db.commit()
    r = client.get("/api/officials/report")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    rows = [line.split(",") for line in r.text.splitlines()]
    gondia = next(x for x in rows if x[0] == "Gondia")
    assert gondia[1:4] == ["1", "1", "0"]
    with SessionLocal() as db:
        real = set(db.scalars(select(Farm.district).where(Farm.is_demo.is_(False))))
        demo = set(db.scalars(select(Farm.district).where(Farm.is_demo.is_(True)))) - real
    assert not demo & {x[0] for x in rows if x}


def test_new_cases_are_counted_from_the_one_the_screen_last_saw(client, mail):
    me = _expert(client, mail, verified=True)
    first = _case(assigned_to=me)
    assert client.get(f"/api/cases/since/{first}", params={"scope": "mine"}).json() == {"new_cases": 0}
    other = _officer("Dr. Rao", "rao@example.in")
    second = _case(assigned_to=me)
    _case(assigned_to=other)            # a colleague's is not "new" on my desk
    assert client.get(f"/api/cases/since/{first}", params={"scope": "mine"}).json() == {"new_cases": 1}
    # Under the list's own filters: "1 new - show" opened a list without it.
    assert client.get(f"/api/cases/since/{first}", params={"scope": "mine", "crop": "cotton"}).json() == {"new_cases": 0}
    assert client.post(f"/api/cases/{second}/snooze", json={"hours": 5}).status_code == 200
    assert client.get(f"/api/cases/since/{first}", params={"scope": "mine"}).json() == {"new_cases": 0}
