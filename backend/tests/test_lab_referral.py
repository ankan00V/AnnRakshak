"""Referral to a plant clinic: the sample goes somewhere real, the case waits
for the answer, and the answer can correct the label it was sent to check.

The flow these pin down is the one PS 26131 asks for by name — "referral to
extension workers and labs" — and which used to be a single tick box that
closed the case and showed the farmer the word "laboratory".
"""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import geo, services
from app.db import Base, SessionLocal, engine
from app.engine.weather import Day, Window
from app.kb import get_kb
from app.main import app
from app.models import Case, Confirmation, Farm, LabelPrior, LabReferral, OfficerAction

from tests.test_api import _leaf_jpeg, _officers, diagnose


@pytest.fixture()
def client(monkeypatch):
    humid = Window([Day(date.today() - timedelta(6 - i), 92, 23, 30, 6.0) for i in range(7)], "test", None)
    monkeypatch.setattr(services, "fetch_window", lambda lat, lon: humid)
    monkeypatch.setattr(services, "fetch_month_rain", lambda lat, lon: None)
    monkeypatch.setattr(geo, "locate", lambda state, district, village=None: {"lat": 21.168, "lon": 79.649})
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        with SessionLocal() as db:
            # Bhandara: a district with a Krishi Vigyan Kendra of its own in the
            # directory, which is what makes the "nearest" ordering visible.
            db.add(Farm(farmer_name="Sunita", crop="rice", sowing_date=date.today() - timedelta(days=60),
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
    # The follow-up comes due and the farmer says it got worse. That used to
    # open a fresh case beside the one holding the referral.
    with SessionLocal() as db:
        from app.models import FollowUp
        fu = db.scalar(select(FollowUp).where(FollowUp.problem_id == 1))
        fu.due_on = date.today()
        db.commit()
        fu_id = fu.id
    client.post(f"/api/followups/{fu_id}/respond", data={"response": "got_worse", "lang": "en"},
                files={"image": ("x.jpg", _leaf_jpeg(), "image/jpeg")})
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
