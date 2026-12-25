# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Referral to a plant clinic: the sample goes somewhere real, the case waits
for the answer, and the answer can correct the label it was sent to check.

The flow these pin down is the one PS 26131 asks for by name — "referral to
extension workers and labs" — and which used to be a single tick box that
closed the case and showed the farmer the word "laboratory".
"""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import cache, clock, geo, services
from app.db import Base, SessionLocal, engine
from app.engine.weather import Day, Window
from app.kb import get_kb
from app.main import app
from app.models import (
    Alert, Case, Confirmation, Farm, FarmDevice, FollowUp, LabelPrior, LabReferral, OfficerAction, Problem,
)

from tests.test_api import _leaf_jpeg, _officers, diagnose


@pytest.fixture()
def client(monkeypatch):
    humid = Window([Day(clock.today() - timedelta(6 - i), 92, 23, 30, 6.0) for i in range(7)], "test", None)
    monkeypatch.setattr(services, "fetch_window", lambda lat, lon: humid)
    monkeypatch.setattr(services, "fetch_month_rain", lambda lat, lon: None)
    monkeypatch.setattr(geo, "locate", lambda state, district, village=None, **_: {"lat": 21.168, "lon": 79.649})
    cache._counts.clear()  # the hourly photo limit is one window for the whole process
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        with SessionLocal() as db:
            # Bhandara: a district with a Krishi Vigyan Kendra of its own in the
            # directory, which is what makes the "nearest" ordering visible.
            db.add(Farm(farmer_name="Sunita", crop="rice", sowing_date=clock.today() - timedelta(days=60),
                        district="Bhandara", lat=21.17, lon=79.65, area_acres=2, lang="mr"))
            db.commit()
        yield c


def _case(c):
    _officers(1)
    return diagnose(c, 1, "unsure")["case"]["id"]


def _refer(c, case_id, label="rice_brown_spot", lab_id=None):
    body = {"verdict": "confirmed", "final_label": label, "expert_name": "Dr. Kale",
            "notes": "Spots do not match either picture.", "referred_to_lab": True}
    if lab_id:
        body["lab_id"] = lab_id
    r = c.post(f"/api/cases/{case_id}/resolve", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_a_referred_case_waits_for_the_laboratory_instead_of_closing(client):
    case_id = _case(client)
    out = _refer(client, case_id)

    assert out["lab_referral"]["status"] == "pending"
    with SessionLocal() as db:
        case = db.get(Case, case_id)
        assert case.status == "pending_lab"
        assert case.resolved_at is None
    # And it is out of the officer's open queue, without being counted as answered.
    assert case_id not in [c["id"] for c in client.get("/api/cases?status=open").json()]
    assert case_id in [c["id"] for c in client.get("/api/cases?status=pending_lab").json()]


def test_the_referral_names_the_clinic_in_the_farmers_own_district(client):
    out = _refer(client, _case(client))

    lab = out["lab_referral"]["lab"]
    assert lab["district"] == "Bhandara" and lab["in_district"]
    # Reachable and sourced: a referral with no telephone and no provenance is
    # a word, not a place.
    assert lab["phone"] or (lab["university"] or {}).get("phone")
    assert lab["source"]


def test_the_farmer_is_told_where_to_go_and_what_to_put_in_the_bag(client):
    case_id = _case(client)
    _refer(client, case_id)

    problem = client.get("/api/problems/1?lang=mr").json()
    referral = problem["lab_referral"]
    assert referral["status"] == "pending"
    assert referral["lab"]["name"].startswith("कृषी विज्ञान केंद्र")
    assert referral["lab"]["phone"] or referral["lab"]["university"]["phone"]
    # The steps are the farmer's half of the referral: five of them, in Marathi,
    # because a sample packed wrong is a fortnight wasted.
    assert len(referral["sampling_steps"]) >= 5
    assert all(any("\u0900" <= ch <= "\u097f" for ch in step) for step in referral["sampling_steps"])


def test_an_insect_referral_adds_the_steps_that_keep_the_insect_whole(client):
    kb = get_kb()
    disease = kb.sampling_steps("disease", "en")
    pest = kb.sampling_steps("pest", "en")
    assert len(pest) == len(disease) + 2
    assert "container" in pest[-2]


def test_a_result_that_disagrees_amends_the_verdict_the_prior_and_the_advice(client):
    case_id = _case(client)
    _refer(client, case_id, label="rice_brown_spot")
    with SessionLocal() as db:
        before = db.get(LabelPrior, ("Bhandara", "rice", "rice_brown_spot")).confirmed

    out = client.post(f"/api/cases/{case_id}/referral/result",
                      json={"result_label": "rice_blast", "notes": "Pyricularia confirmed on culture."})
    assert out.status_code == 200, out.text
    body = out.json()
    assert body["label_changed"] is True
    assert body["result_label"] == "rice_blast"

    with SessionLocal() as db:
        conf = db.scalar(select(Confirmation).where(Confirmation.problem_id == 1))
        assert conf.final_label == "rice_blast"          # the verdict is amended, not duplicated
        assert db.scalar(select(Confirmation.id).where(Confirmation.problem_id == 1).limit(1))
        # The district's prior holds one answer per case, not both.
        assert db.get(LabelPrior, ("Bhandara", "rice", "rice_brown_spot")).confirmed == before - 1
        assert db.get(LabelPrior, ("Bhandara", "rice", "rice_blast")).confirmed == 1
        case = db.get(Case, case_id)
        assert case.status == "resolved" and case.resolved_at is not None

    # And the farmer's advice follows the label that is actually there now.
    problem = client.get("/api/problems/1?lang=en").json()
    assert problem["target"] == "rice_blast"
    assert problem["lab_referral"]["status"] == "result_recorded"
    assert problem["lab_referral"]["result_notes"]


def test_a_result_that_agrees_closes_the_case_and_leaves_the_label_alone(client):
    case_id = _case(client)
    _refer(client, case_id, label="rice_brown_spot")

    body = client.post(f"/api/cases/{case_id}/referral/result",
                       json={"result_label": "rice_brown_spot"}).json()
    assert body["label_changed"] is False
    with SessionLocal() as db:
        assert db.get(Case, case_id).status == "resolved"
        assert db.get(LabelPrior, ("Bhandara", "rice", "rice_brown_spot")).confirmed == 1


def test_a_result_cannot_be_recorded_twice(client):
    case_id = _case(client)
    _refer(client, case_id)
    client.post(f"/api/cases/{case_id}/referral/result", json={"result_label": "rice_brown_spot"})
    again = client.post(f"/api/cases/{case_id}/referral/result", json={"result_label": "rice_blast"})
    assert again.status_code == 404  # nothing is out with a laboratory any more


def test_a_result_from_another_crop_is_refused(client):
    case_id = _case(client)
    _refer(client, case_id)
    r = client.post(f"/api/cases/{case_id}/referral/result", json={"result_label": "cotton_pink_bollworm"})
    assert r.status_code == 422


def test_the_officer_may_send_the_sample_to_a_lab_they_choose(client):
    case_id = _case(client)
    out = _refer(client, case_id, lab_id="cicr_nagpur")
    assert out["lab_referral"]["lab"]["id"] == "cicr_nagpur"


def test_naming_a_lab_that_is_not_in_the_directory_is_refused(client):
    case_id = _case(client)
    r = client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_brown_spot", "expert_name": "Dr. Kale",
        "referred_to_lab": True, "lab_id": "nowhere"})
    assert r.status_code == 422
    with SessionLocal() as db:
        assert db.get(Case, case_id).status == "open"   # the case is untouched


def test_the_office_records_who_referred_and_who_recorded_the_result(client):
    case_id = _case(client)
    _refer(client, case_id)
    client.post(f"/api/cases/{case_id}/referral/result", json={"result_label": "rice_blast"})
    with SessionLocal() as db:
        actions = [a.action for a in db.scalars(select(OfficerAction)).all()]
    assert "refer_to_lab" in actions and "lab_result" in actions


def test_a_problem_waiting_on_a_laboratory_does_not_open_a_second_case(client):
    case_id = _case(client)
    _refer(client, case_id)
    # That used to open a fresh case beside the one holding the referral.
    _worse(client)
    with SessionLocal() as db:
        assert db.scalar(select(Case).where(Case.problem_id == 1, Case.id != case_id)) is None


def test_the_district_counts_a_case_waiting_on_a_lab_as_neither_open_nor_answered(client):
    case_id = _case(client)
    _refer(client, case_id)
    totals = client.get("/api/officials/summary").json()["totals"]
    assert totals["awaiting_lab"] == 1
    assert totals["open_cases"] == 0 and totals["resolved_cases"] == 0
    assert case_id  # the case still exists: it is waiting, not gone


def test_a_referral_is_only_ever_made_on_purpose(client):
    """Without the tick there is no referral row and no waiting state."""
    case_id = _case(client)
    out = client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_brown_spot", "expert_name": "Dr. Kale"}).json()
    assert out["lab_referral"] is None
    with SessionLocal() as db:
        assert db.scalar(select(LabReferral)) is None
        assert db.get(Case, case_id).status == "resolved"


def test_a_case_with_a_sample_out_cannot_be_given_a_second_verdict(client):
    """The officer in front of it needs the result form, not another verdict —
    and the message says so rather than "already resolved", which it is not."""
    case_id = _case(client)
    _refer(client, case_id)
    again = client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_blast", "expert_name": "Dr. Kale"})
    assert again.status_code == 409
    assert "laboratory" in again.json()["detail"]
    # Nor can it be snoozed: it is not in anybody's queue to set aside.
    assert client.post(f"/api/cases/{case_id}/snooze", json={"hours": 24}).status_code == 409


def _worse(c, response="got_worse"):
    """The follow-up falls due and the farmer says it got worse (or better)."""
    with SessionLocal() as db:
        fu = db.scalar(select(FollowUp).where(FollowUp.problem_id == 1, FollowUp.response.is_(None)))
        fu.due_on = clock.today()
        db.commit()
        fu_id = fu.id
    r = c.post(f"/api/followups/{fu_id}", data={"response": response, "lang": "en"},
               files={"image": ("x.jpg", _leaf_jpeg(), "image/jpeg")})
    assert r.status_code == 200, r.text


def _neighbour():
    with SessionLocal() as db:
        db.add(Farm(farmer_name="Ramesh", crop="rice", sowing_date=clock.today() - timedelta(days=60),
                    district="Bhandara", lat=21.18, lon=79.66, area_acres=1, location_source="gps"))
        db.commit()


def _standing():
    """Warnings that still stand: one taken back is kept, marked withdrawn."""
    return Alert.outcome.is_distinct_from("withdrawn")


def _spread_targets():
    with SessionLocal() as db:
        return sorted(db.scalars(select(Alert.target).where(Alert.trigger == "spread", _standing())).all())


def test_a_crop_that_gets_worse_while_the_sample_is_away_comes_back_to_the_desk(client):
    """Waiting on a laboratory took the case out of every queue. A farmer who
    then said it was worse was told an expert would look, and nobody could."""
    case_id = _case(client)
    _refer(client, case_id)
    _worse(client)

    row = next(c for c in client.get("/api/cases?status=open").json() if c["id"] == case_id)
    assert row["reason"] == "FOLLOWUP_WORSE" and row["severity"] == "high"
    with SessionLocal() as db:
        assert db.scalar(select(LabReferral)).status == "pending"       # the sample is still out
        assert db.get(Case, case_id).response_due_at > clock.now()   # and the clock starts again


def test_a_second_verdict_while_the_sample_is_away_amends_the_first(client):
    case_id = _case(client)
    _refer(client, case_id, label="rice_brown_spot")
    _worse(client)
    # Only one sample can be out: a second referral would orphan the first.
    assert client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "corrected", "final_label": "rice_blast", "expert_name": "Dr. Kale",
        "referred_to_lab": True}).status_code == 422
    r = client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "corrected", "final_label": "rice_blast", "expert_name": "Dr. Kale"})
    assert r.status_code == 200, r.text

    with SessionLocal() as db:
        assert [c.final_label for c in db.scalars(select(Confirmation)).all()] == ["rice_blast"]
        assert db.get(LabelPrior, ("Bhandara", "rice", "rice_brown_spot")).confirmed == 0
        assert db.get(LabelPrior, ("Bhandara", "rice", "rice_blast")).confirmed == 1
        assert db.get(Case, case_id).status == "pending_lab"            # it goes on waiting
    out = client.post(f"/api/cases/{case_id}/referral/result", json={"result_label": "rice_blast"})
    assert out.status_code == 200 and out.json()["label_changed"] is False


def test_a_sample_nobody_will_answer_can_be_withdrawn_and_the_case_answered(client):
    case_id = _case(client)
    _refer(client, case_id)
    r = client.post(f"/api/cases/{case_id}/referral/withdraw", json={"note": "The sample rotted on the bus."})
    assert r.status_code == 200 and r.json()["status"] == "open"
    # The farmer is not still being told to carry a leaf somewhere.
    assert client.get("/api/problems/1?lang=en").json()["lab_referral"]["status"] == "cancelled"
    assert client.post(f"/api/cases/{case_id}/referral/withdraw", json={}).status_code == 404
    done = client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_brown_spot", "expert_name": "Dr. Kale"})
    assert done.status_code == 200
    with SessionLocal() as db:
        assert db.get(Case, case_id).status == "resolved"
        assert len(db.scalars(select(Confirmation)).all()) == 1


def test_a_corrected_label_takes_back_the_warnings_the_wrong_one_sent(client):
    """The neighbours were told to look for a disease that was not there."""
    case_id = _case(client)
    _neighbour()
    _refer(client, case_id, label="rice_brown_spot")
    assert _spread_targets() == ["rice_brown_spot"]
    client.post(f"/api/cases/{case_id}/referral/result", json={"result_label": "rice_blast"})
    assert _spread_targets() == ["rice_blast"]
    with SessionLocal() as db:   # the farm was told, and the record keeps saying so
        old = db.scalar(select(Alert).where(Alert.target == "rice_brown_spot", Alert.trigger == "spread"))
        assert old.outcome == "withdrawn"


def test_a_warning_a_neighbour_has_already_answered_is_their_record_and_stays(client):
    case_id = _case(client)
    _neighbour()
    _refer(client, case_id, label="rice_brown_spot")
    with SessionLocal() as db:
        db.scalar(select(Alert).where(Alert.trigger == "spread")).outcome = "nothing_found"
        db.commit()
    client.post(f"/api/cases/{case_id}/referral/result", json={"result_label": "rice_blast"})
    assert _spread_targets() == ["rice_blast", "rice_brown_spot"]


def test_a_laboratory_that_finds_nothing_takes_the_treatment_down(client):
    case_id = _case(client)
    _refer(client, case_id, label="rice_brown_spot")
    assert client.get("/api/problems/1?lang=en").json()["advisory"]
    client.post(f"/api/cases/{case_id}/referral/result", json={"result_label": "healthy"})
    problem = client.get("/api/problems/1?lang=en").json()
    assert problem["advisory"] is None and problem["followup"] is None
    assert problem["status"] == "resolved"


def test_a_result_that_agrees_still_reaches_the_farmer_by_sms(client, monkeypatch):
    """Sent under the verdict's own once-only key, the agreeing result was the
    one text the farmer never got, while the officer read that they had."""
    from app import config, sms
    sent = []
    monkeypatch.setattr(config, "SMS_BACKEND", "outbox")
    monkeypatch.setattr(sms, "_outbox", lambda to, text, kind, variables: (sent.append(text), ("outbox", None))[1])
    with SessionLocal() as db:
        farm = db.get(Farm, 1)
        farm.phone, farm.sms_pref, farm.lang = "+919876500001", "warnings", "en"
        db.commit()
    case_id = _case(client)
    _refer(client, case_id, label="rice_brown_spot")
    client.post(f"/api/cases/{case_id}/referral/result", json={"result_label": "rice_brown_spot"})
    assert len(sent) == 2
    assert "laboratory" in sent[1].lower()


def test_a_field_with_a_sample_out_and_a_trap_in_it_can_still_be_deleted(client):
    case_id = _case(client)
    _refer(client, case_id)
    assert client.post("/api/farms/1/devices", json={"label": "Trap", "kind": "trap"}).status_code == 201
    assert client.delete("/api/farms/1").status_code == 204
    with SessionLocal() as db:
        assert db.scalar(select(LabReferral)) is None and db.scalar(select(FarmDevice)) is None


def test_closing_the_season_stops_asking_the_farmer_to_carry_a_sample(client):
    _refer(client, _case(client))
    with SessionLocal() as db:
        services.close_season(db, db.get(Farm, 1))
        db.commit()
        assert db.scalar(select(LabReferral)).status == "cancelled"


def _verdict():
    """What a late letter could change: the verdict, and the district's counts."""
    with SessionLocal() as db:
        return (db.scalar(select(Confirmation.final_label)),
                sorted((p.target, p.confirmed, p.corrected) for p in db.scalars(select(LabelPrior)).all()))


def test_closing_the_season_ends_the_wait_even_when_the_farmer_said_it_improved(client):
    """"It improved" settles the problem and leaves its case with the
    laboratory. Harvest passed over it, being closed to "open" problems only,
    and the letter then changed the verdict on a crop that was already off."""
    case_id = _case(client)
    _refer(client, case_id, label="rice_brown_spot")
    _worse(client, "improved")
    _neighbour()
    before, warned = _verdict(), _spread_targets()
    with SessionLocal() as db:
        assert db.get(Problem, 1).status == "resolved"
        services.close_season(db, db.get(Farm, 1))
        assert db.get(Case, case_id).status == "resolved"
        assert db.scalar(select(LabReferral)).status == "cancelled"
        assert db.get(Problem, 1).status == "resolved"       # it did improve: that stands

    late = client.post(f"/api/cases/{case_id}/referral/result", json={"result_label": "rice_blast"})
    assert late.status_code == 404
    assert _verdict() == before and _spread_targets() == warned


def test_a_result_for_a_case_that_is_already_closed_changes_nothing(client):
    """Whatever closed it, there is nobody left waiting for the answer."""
    case_id = _case(client)
    _refer(client, case_id, label="rice_brown_spot")
    _neighbour()
    before, warned = _verdict(), _spread_targets()
    with SessionLocal() as db:
        db.get(Case, case_id).status = "resolved"
        db.commit()
    late = client.post(f"/api/cases/{case_id}/referral/result", json={"result_label": "rice_blast"})
    assert late.status_code == 409 and "already closed" in late.json()["detail"]
    assert _verdict() == before and _spread_targets() == warned
    with SessionLocal() as db:
        assert db.scalar(select(LabReferral)).result_label is None


def test_the_wait_for_a_laboratory_is_not_counted_against_the_officer(client):
    from app import office
    case_id = _case(client)
    _refer(client, case_id)
    client.post(f"/api/cases/{case_id}/referral/result", json={"result_label": "rice_brown_spot"})
    with SessionLocal() as db:
        case = db.get(Case, case_id)
        case.resolved_at = case.created_at + timedelta(days=14)
        db.commit()
        row = next(r for r in office.performance(db, demo=False) if r["user_id"] == case.assigned_to)
        assert row["resolved"] == 1 and row["median_hours"] < 1


def test_krishi_says_the_answer_is_still_with_the_laboratory(client):
    """"Confirmed by Dr. Kale" and nothing else, to a farmer who was asked to
    carry a sample to Sakoli, sounds like the matter is closed."""
    from app import krishi
    _refer(client, _case(client))
    with SessionLocal() as db:
        out = krishi._cases(db, get_kb(), db.get(Farm, 1), "mr")
    assert "निकाल अजून आलेला नाही" in out["steps"][0]
    assert "कृषी विज्ञान केंद्र" in out["steps"][0]


def _result(c, case_id, label, notes=None):
    r = c.post(f"/api/cases/{case_id}/referral/result", json={"result_label": label, "notes": notes})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("found", ["rice_brown_spot", "rice_blast", "healthy"])
def test_a_result_does_not_answer_a_farmer_who_said_it_got_worse(client, found):
    """They were told an expert would look today. The laboratory's letter came
    first, closed the case, and nobody ever did."""
    case_id = _case(client)
    _refer(client, case_id, label="rice_brown_spot")
    _worse(client)
    out = _result(client, case_id, found)
    assert out["case_open"] is True and out["label_changed"] is (found != "rice_brown_spot")

    assert case_id in [c["id"] for c in client.get("/api/cases?status=open").json()]
    problem = client.get("/api/problems/1?lang=en").json()
    assert problem["status"] == "open" and problem["case"]["status"] == "open"
    assert problem["lab_referral"]["status"] == "result_recorded"    # the finding is not held back

    # The officer's answer is what closes it, and schedules the next question.
    done = client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "corrected", "final_label": "rice_blast", "expert_name": "Dr. Kale", "notes": "Drain the field."})
    assert done.status_code == 200, done.text
    problem = client.get("/api/problems/1?lang=en").json()
    assert problem["case"]["status"] == "resolved" and problem["followup"]
    assert problem["expert"]["notes"] == "Drain the field."


def test_a_result_the_case_was_waiting_for_says_it_closed_it(client):
    case_id = _case(client)
    _refer(client, case_id)
    assert _result(client, case_id, "rice_brown_spot")["case_open"] is False


def _overruled(c):
    """The officer said brown spot and what to spray; the laboratory found blast."""
    case_id = _case(c)
    r = c.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_brown_spot", "expert_name": "Dr. Kale",
        "notes": "Brown spot. Spray mancozeb this week.", "referred_to_lab": True, "lab_id": "kvk_sakoli"})
    assert r.status_code == 200, r.text
    _result(c, case_id, "rice_blast", "Pyricularia seen.")
    return case_id


def test_the_farmer_is_not_shown_the_note_of_a_verdict_the_laboratory_overruled(client):
    _overruled(client)
    expert = client.get("/api/problems/1?lang=en").json()["expert"]
    assert expert["final_label"] == "rice_blast" and expert["by_laboratory"] is True
    assert expert["notes"] is None
    assert expert["expert_name"] == "Krishi Vigyan Kendra, Sakoli"
    with SessionLocal() as db:   # what the officer said is kept, as what the officer said
        conf = db.scalar(select(Confirmation))
        assert (conf.officer_label, conf.expert_name) == ("rice_brown_spot", "Dr. Kale")
        assert "mancozeb" in conf.notes


def test_krishi_credits_the_laboratory_and_drops_the_overruled_note(client):
    from app import krishi
    _overruled(client)
    with SessionLocal() as db:
        step = krishi._cases(db, get_kb(), db.get(Farm, 1), "en")["steps"][0]
        user = type("U", (), {"id": 0, "name": "Sunita", "email": None, "phone": None})()
        facts, _ = krishi.facts(db, get_kb(), user, [db.get(Farm, 1)], "en")
    for said in (step, facts):
        assert "Sakoli" in said
        assert "Kale" not in said and "mancozeb" not in said.lower()


def test_the_office_record_credits_the_laboratory_too(client):
    _overruled(client)
    row = client.get("/api/officials/farms/1").json()["confirmations"][0]
    assert (row["final_label"], row["expert"], row["notes"]) == (
        "rice_blast", "Krishi Vigyan Kendra, Sakoli", "Pyricularia seen.")


def test_a_laboratorys_something_else_is_logged_in_the_laboratorys_words(client):
    case_id = _case(client)
    _refer(client, case_id, label="rice_brown_spot")
    _result(client, case_id, "other", "Zinc deficiency.")
    gap = client.get("/api/officials/gaps").json()["rows"][0]
    assert gap["note"] == "Zinc deficiency." and gap["expert"].startswith("Krishi Vigyan Kendra")


def test_a_result_that_agrees_leaves_the_officers_note_standing(client):
    case_id = _case(client)
    _refer(client, case_id, label="rice_brown_spot")
    _result(client, case_id, "rice_brown_spot")
    expert = client.get("/api/problems/1?lang=en").json()["expert"]
    assert expert["expert_name"] == "Dr. Kale" and expert["notes"] and expert["by_laboratory"] is False


def _confirmed_nearby(lat, lon, target="rice_brown_spot"):
    """Another field's case, confirmed today through the same path."""
    from app.models import Problem
    with SessionLocal() as db:
        farm = Farm(farmer_name="Vithal", crop="rice", sowing_date=clock.today() - timedelta(days=60),
                    district="Bhandara", lat=lat, lon=lon, area_acres=1, location_source="gps")
        db.add(farm)
        db.flush()
        problem = Problem(farm_id=farm.id, season_no=farm.season_no)
        db.add(problem)
        db.flush()
        case = Case(problem_id=problem.id, reason="BELOW_GATE")
        db.add(case)
        db.commit()
        services.resolve_case(db, get_kb(), case, verdict="confirmed", final_label=target,
                              expert_name="Dr. Kale", notes=None, referred_to_lab=False)
        return case.id, farm.id


def test_a_withdrawn_warning_is_handed_to_the_other_field_that_still_has_it(client):
    """The second case found the neighbour already warned that day, so it sent
    nothing. Taking the first one's warning back left the farm with none."""
    case_id = _case(client)
    _neighbour()                                       # farm 2, at 21.18, 79.66
    _refer(client, case_id, label="rice_brown_spot")
    other_case, other_farm = _confirmed_nearby(21.20, 79.67)
    _result(client, case_id, "healthy")
    with SessionLocal() as db:
        alert = db.scalar(select(Alert).where(Alert.farm_id == 2, Alert.trigger == "spread"))
        assert alert is not None and alert.source_case_id == other_case
        assert "2.5 km" in alert.reason["en"]          # the distance to the field that has it, not to the first
        # The field that has it was warned about the first one, which was not there.
        assert db.scalar(select(Alert).where(Alert.farm_id == other_farm, Alert.trigger == "spread",
                                             Alert.source_case_id == case_id, _standing())) is None


@pytest.mark.parametrize("lat,lon,target", [(21.40, 79.90, "rice_brown_spot"), (21.185, 79.665, "rice_blast")])
def test_a_case_too_far_off_or_of_something_else_does_not_keep_the_warning(client, lat, lon, target):
    case_id = _case(client)
    _neighbour()
    _refer(client, case_id, label="rice_brown_spot")
    _confirmed_nearby(lat, lon, target)
    _result(client, case_id, "healthy")
    with SessionLocal() as db:
        assert db.scalar(select(Alert).where(Alert.farm_id == 2, Alert.trigger == "spread",
                                             Alert.target == "rice_brown_spot", _standing())) is None


def test_a_field_whose_case_warned_a_neighbour_can_still_be_deleted(client):
    case_id = _case(client)
    _neighbour()
    _refer(client, case_id, label="rice_brown_spot")
    assert client.delete("/api/farms/1").status_code == 204
    with SessionLocal() as db:
        assert db.scalar(select(Alert).where(Alert.farm_id == 2)).source_case_id is None


def test_the_demo_story_does_not_put_words_in_a_real_centres_mouth():
    """The centre is a real one from the directory. It cultured nothing."""
    import demo_story
    note = demo_story.LAB_NOTE.lower()
    assert "demonstration" in note and "no sample was sent" in note and "culture" not in note
