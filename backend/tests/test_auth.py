# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Role-aware sign-up and sign-in with emailed one-time codes, and who may see
which farm once signed in."""

import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import clock
from app import config, office, services
from app.config import UPLOAD_DIR
from app.db import Base, SessionLocal, engine
from app.main import app
from tests.test_api import _leaf_jpeg  # the same textured leaf
from app.models import (Alert, Case, Confirmation, Diagnosis, ExpertProfile, Farm, FarmerProfile, OfficerAction,
                        OtpChallenge,
                        Problem, PushSubscription, User, UserSession)
from app.routers import auth as auth_router

SOWN = (clock.today() - timedelta(days=40)).isoformat()


@pytest.fixture()
def mail(monkeypatch):
    """Every email the app sends, instead of sending it."""
    sent: list[dict] = []

    def fake_send(to, subject, text, html_body, **_):
        sent.append({"to": to, "subject": subject, "text": text, "html": html_body})
        return "sent", None

    monkeypatch.setattr(auth_router.mailer, "send", fake_send)
    return sent


@pytest.fixture()
def client(monkeypatch, mail):
    monkeypatch.setattr(config, "AUTH_ENFORCE", True)
    monkeypatch.setattr(config, "OTP_RESEND_SECONDS", 0)
    # The email path, whatever a developer's .env says: SMS sign-in has its
    # own tests (tests/test_sms.py) and these pin what happens without it.
    monkeypatch.setattr(config, "SMS_BACKEND", "off")
    monkeypatch.setattr(auth_router, "limit", lambda *a, **k: None)
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        with SessionLocal() as db:
            db.add(Farm(farmer_name="Demo", crop="rice", sowing_date=clock.today() - timedelta(days=50),
                        district="Bhandara", lat=21.17, lon=79.65, is_demo=True))
            db.commit()
        yield c


def code_of(mail: list[dict]) -> str:
    return re.search(r"\b(\d{6})\b", mail[-1]["subject"]).group(1)


def farmer_signup(c: TestClient, mail, phone="9876543210", email="ramesh@example.com", **over):
    r = c.post("/api/auth/otp", json={"role": "farmer", "purpose": "signup", "email": email, "phone": phone,
                                      "lang": "mr"})
    assert r.status_code == 200, r.text
    body = {"challenge_id": r.json()["challenge_id"], "code": code_of(mail), "name": "Ramesh Patil",
            "phone": phone, "lang": "mr", "district": "Bhandara", "taluka": "Tumsar", "village": "Mohadi",
            "lat": 21.38, "lon": 79.73, "total_land_acres": 4.5, "consent": True,
            "farms": [{"crop": "rice", "variety": "Jaya", "sowing_date": SOWN, "area_acres": 2.5,
                       "irrigation": "canal", "soil_ph": 6.8}]} | over
    return c.post("/api/auth/signup/farmer", json=body)


def expert_signup(c: TestClient, mail, email="dr.kale@kvk.org.in", phone="9123456780", **over):
    r = c.post("/api/auth/otp", json={"role": "expert", "purpose": "signup", "email": email, "phone": phone})
    assert r.status_code == 200, r.text
    return c.post("/api/auth/signup/expert", json={
        "challenge_id": r.json()["challenge_id"], "code": code_of(mail), "name": "Dr. S. Kale", "phone": phone,
        "department": "state_agri", "office_address": "Krishi Bhavan, Civil Lines",
        "block": "Sakoli", "state": "Maharashtra", "pincode": "441802",
        "office_phone": "07184-255201", "joined_service_on": "2014-07-01",
        "posted_since": "2022-06-15", "reporting_name": "Smt. A. Deshmukh",
        "reporting_designation": "District Superintending Agriculture Officer",
        "reporting_contact": "dsao.bhandara@maha.gov.in", "declaration": True,
        "designation": "kvk_scientist", "organisation": "KVK Sakoli, Bhandara", "employee_id": "KVK-BH-0231",
        "qualification": "phd", "experience_years": 12, "districts": ["Bhandara", "Gondia"],
        "crops": ["rice", "soybean"], "specialities": ["plant_pathology"], "languages": ["mr", "hi", "en"]} | over)


def login(c: TestClient, mail, identifier: str, role="farmer"):
    r = c.post("/api/auth/otp", json={"role": role, "purpose": "login", "identifier": identifier})
    assert r.status_code == 200, r.text
    return c.post("/api/auth/login", json={"challenge_id": r.json()["challenge_id"], "code": code_of(mail),
                                           "role": role})


def test_options_lists_the_form_choices(client):
    o = client.get("/api/auth/options").json()
    assert "Bhandara" in o["districts"] and {c["id"] for c in o["crops"]} == {"rice", "maize", "cotton", "soybean"}
    assert "canal" in o["irrigation"] and any(d["id"] == "kvk_scientist" for d in o["designations"])
    assert o["otp"]["channel"] == "email"


def test_farmer_signup_saves_profile_and_first_farm(client, mail):
    r = farmer_signup(client, mail)
    assert r.status_code == 201, r.text
    me = r.json()
    assert me["role"] == "farmer" and me["email"] == "ramesh@example.com"
    # The code went by email, not SMS: it proved the address, and the number
    # typed beside it waits for a text of its own.
    assert me["phone"] is None and me["pending_phone"] == "+919876543210"
    assert me["profile"]["village"] == "Mohadi" and len(me["farm_ids"]) == 1
    assert mail[-1]["to"] == "ramesh@example.com"  # the code went by email, not SMS
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.pending_phone == "+919876543210"))
        prof = db.get(FarmerProfile, user.id)
        farm = db.scalar(select(Farm).where(Farm.user_id == user.id))
        assert prof.taluka == "Tumsar" and prof.total_land_acres == 4.5 and prof.consent_at is not None
        assert (farm.crop, farm.irrigation, farm.soil_ph, farm.area_acres) == ("rice", "canal", 6.8, 2.5)
        assert (farm.lat, farm.lon, farm.taluka) == (21.38, 79.73, "Tumsar")
        assert farm.phone is None   # no SMS alerts to a number nobody has proved
    assert client.get("/api/auth/me").json()["id"] == me["id"]  # the session cookie works


def test_expert_signup_asks_for_credentials_and_coverage(client, mail):
    r = expert_signup(client, mail)
    assert r.status_code == 201, r.text
    p = r.json()["profile"]
    assert p["designation"] == "kvk_scientist" and p["districts"] == ["Bhandara", "Gondia"] and p["verified"]
    with SessionLocal() as db:
        prof = db.scalar(select(ExpertProfile))
        assert (prof.employee_id, prof.qualification, prof.experience_years) == ("KVK-BH-0231", "phd", 12)
        assert db.scalar(select(Farm).where(Farm.user_id == prof.user_id)) is None  # experts own no farm


def test_codes_are_hashed_single_use_and_limited(client, mail):
    r = client.post("/api/auth/otp", json={"role": "farmer", "purpose": "signup", "email": "a@example.com",
                                           "phone": "9000000001"})
    cid, code = r.json()["challenge_id"], code_of(mail)
    with SessionLocal() as db:
        ch = db.scalar(select(OtpChallenge).where(OtpChallenge.public_id == cid))
        assert code not in (ch.code_hash, ch.salt)  # never stored in the clear
    wrong = "000000" if code != "000000" else "111111"
    base = {"challenge_id": cid, "name": "A B", "phone": "9000000001", "district": "Bhandara", "village": "X Y",
            "lat": 21.1, "lon": 79.6, "consent": True, "lang": "en",
            "farms": [{"crop": "rice", "sowing_date": SOWN, "area_acres": 1, "irrigation": "rainfed"}]}
    for left in (4, 3, 2, 1):
        r = client.post("/api/auth/signup/farmer", json=base | {"code": wrong})
        assert r.status_code == 400 and str(left) in r.json()["detail"]
    r = client.post("/api/auth/signup/farmer", json=base | {"code": wrong})
    assert r.status_code == 400 and "Too many" in r.json()["detail"]
    r = client.post("/api/auth/signup/farmer", json=base | {"code": code, "lang": "mr"})
    assert r.status_code == 429  # locked even with the right code now
    assert r.json()["detail"] == "खूप वेळा चुकीचा कोड टाकला. नवीन कोड मागा."  # in the farmer's language


def test_used_and_expired_codes_are_refused(client, mail):
    assert farmer_signup(client, mail).status_code == 201
    client.post("/api/auth/logout")
    r = client.post("/api/auth/otp", json={"role": "farmer", "purpose": "login", "identifier": "9876543210"})
    cid, code = r.json()["challenge_id"], code_of(mail)
    with SessionLocal() as db:
        ch = db.scalar(select(OtpChallenge).where(OtpChallenge.public_id == cid))
        ch.expires_at = ch.created_at - timedelta(seconds=1)
        db.commit()
    r = client.post("/api/auth/login", json={"challenge_id": cid, "code": code, "role": "farmer"})
    assert r.status_code == 400 and "expired" in r.json()["detail"]
    r = client.post("/api/auth/otp", json={"role": "farmer", "purpose": "login", "identifier": "9876543210"})
    body = {"challenge_id": r.json()["challenge_id"], "code": code_of(mail), "role": "farmer"}
    assert client.post("/api/auth/login", json=body).status_code == 200
    again = client.post("/api/auth/login", json=body)
    assert again.status_code == 400 and "already used" in again.json()["detail"]


def test_login_by_phone_or_email_sends_the_code_to_email(client, mail):
    assert farmer_signup(client, mail).status_code == 201
    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").status_code == 401
    r = login(client, mail, "+91 98765 43210")
    assert r.status_code == 200 and mail[-1]["to"] == "ramesh@example.com"
    client.post("/api/auth/logout")
    assert login(client, mail, "RAMESH@example.com").status_code == 200


def test_login_errors_are_clear(client, mail):
    assert expert_signup(client, mail).status_code == 201
    # An officer's address typed on the farmer tab gets the same answer as a
    # number nobody holds: the role is not told to whoever asks (F173).
    r = client.post("/api/auth/otp", json={"role": "farmer", "purpose": "login", "identifier": "dr.kale@kvk.org.in"})
    wrong_tab = r.json()["detail"]
    assert r.status_code == 404 and "expert" not in wrong_tab.lower() and "Officer" in wrong_tab
    r = client.post("/api/auth/otp", json={"role": "farmer", "purpose": "login", "identifier": "9999999999"})
    assert r.status_code == 404 and r.json()["detail"] == wrong_tab
    r = client.post("/api/auth/otp", json={"role": "farmer", "purpose": "login", "identifier": "12345"})
    assert r.status_code == 422


def test_duplicate_signups_are_refused(client, mail):
    """And say which field is at fault.

    A sign-up collects the email and the mobile number on its first step, so a
    refusal that only carries prose arrives several steps later with nothing to
    point at. The field travels with the message so the form can reopen the step
    that owns it.
    """
    assert farmer_signup(client, mail).status_code == 201
    with SessionLocal() as db:  # as if a text to it had come back
        user = db.scalar(select(User).where(User.pending_phone == "+919876543210"))
        user.phone, user.pending_phone = user.pending_phone, None
        db.commit()
    r = client.post("/api/auth/otp", json={"role": "expert", "purpose": "signup", "email": "new@example.com",
                                           "phone": "9876543210"})
    assert r.status_code == 409
    assert r.json()["detail"]["field"] == "phone"
    assert "mobile" in r.json()["detail"]["message"]
    r = client.post("/api/auth/otp", json={"role": "farmer", "purpose": "signup", "email": "ramesh@example.com",
                                           "phone": "9000000009"})
    assert r.status_code == 409
    assert r.json()["detail"]["field"] == "email"
    assert "email" in r.json()["detail"]["message"]


def test_the_form_can_ask_whether_an_identifier_is_free(client, mail):
    """What /check is for: the same answer, on the step that collects them."""
    assert farmer_signup(client, mail).status_code == 201
    with SessionLocal() as db:  # proved, as by a text that came back
        user = db.scalar(select(User).where(User.pending_phone == "+919876543210"))
        user.phone, user.pending_phone = user.pending_phone, None
        db.commit()
    free = client.post("/api/auth/check", json={"email": "new@example.com", "phone": "9000000009"})
    assert free.status_code == 200 and free.json()["free"] is True and free.json()["field"] is None
    taken = client.post("/api/auth/check", json={"email": "new@example.com", "phone": "9876543210"})
    assert taken.status_code == 200
    assert taken.json()["free"] is False and taken.json()["field"] == "phone"
    assert "mobile" in taken.json()["message"]
    # A malformed identifier is still a malformed identifier.
    assert client.post("/api/auth/check", json={"email": "nope", "phone": "9000000009"}).status_code == 422


def test_a_number_nobody_proved_blocks_nobody(client, mail):
    """A sign-up whose code went by email proved the email, not the number.
    Before, that number was the account's at once: anyone could type a
    stranger's mobile, lock its owner out of signing up, and have /check tell
    the world the number used AnnRakshak."""
    assert farmer_signup(client, mail, email="impostor@example.com").status_code == 201
    free = client.post("/api/auth/check", json={"email": "owner@example.com", "phone": "9876543210"})
    assert free.json()["free"] is True
    assert farmer_signup(client, mail, email="owner@example.com").status_code == 201
    # Two accounts typed it, so the number says nothing about who is asking:
    # each signs in with the email they did prove.
    r = client.post("/api/auth/otp", json={"role": "farmer", "purpose": "login", "identifier": "9876543210"})
    assert r.status_code == 409 and "email" in r.json()["detail"]
    assert login(client, mail, "owner@example.com").status_code == 200


def test_a_farmer_signs_in_with_the_number_they_typed_and_the_code_goes_to_their_email(client, mail):
    assert farmer_signup(client, mail).status_code == 201
    client.post("/api/auth/logout")
    r = login(client, mail, "9876543210")
    assert r.status_code == 200 and r.json()["pending_phone"] == "+919876543210"
    assert mail[-1]["to"] == "ramesh@example.com"


def test_a_field_added_later_takes_no_typed_number(client, mail):
    """A field's phone is where its SMS alerts go and how a texted STOP or "3"
    finds it: a number typed into the form could be anybody's."""
    assert farmer_signup(client, mail).status_code == 201
    r = client.post("/api/farms", json={"farmer_name": "Ramesh", "phone": "9000000042", "crop": "maize",
                                        "sowing_date": SOWN, "district": "Bhandara", "lat": 21.38, "lon": 79.73,
                                        "area_acres": 1})
    assert r.status_code == 201, r.text
    with SessionLocal() as db:
        assert db.get(Farm, r.json()["id"]).phone is None


def test_signup_validates_the_answers(client, mail):
    assert farmer_signup(client, mail, consent=False).status_code == 422
    r = farmer_signup(client, mail, farms=[{"crop": "rice", "sowing_date": SOWN, "area_acres": 1,
                                           "irrigation": "sprinkler", "soil_ph": 14}])
    assert r.status_code == 422


def test_signup_registers_every_crop_a_farmer_sowed(client, mail):
    """Farmers sow more than one crop; each plot is its own field, so a photo of
    any of them is diagnosed instead of refused as 'another crop'."""
    r = farmer_signup(client, mail, farms=[
        {"crop": "rice", "sowing_date": SOWN, "area_acres": 2, "irrigation": "canal"},
        {"crop": "cotton", "sowing_date": SOWN, "area_acres": 3, "irrigation": "rainfed"},
        {"crop": "maize", "sowing_date": SOWN, "area_acres": 1.5, "irrigation": "borewell"}])
    assert r.status_code == 201, r.text
    assert len(r.json()["farm_ids"]) == 3
    with SessionLocal() as db:
        farms = db.scalars(select(Farm).where(Farm.user_id == r.json()["id"])).all()
        assert sorted(f.crop for f in farms) == ["cotton", "maize", "rice"]
        assert {f.village for f in farms} == {"Mohadi"} and {f.lat for f in farms} == {21.38}
    assert [f["crop"] for f in client.get("/api/farms").json()] == ["rice", "cotton", "maize"]


def test_a_farmer_anywhere_in_india_can_sign_up(client, mail, monkeypatch):
    """Any of the 785 districts, not one state's. Without a GPS fix the place is
    looked up, because the weather and the spray window are read at a point."""
    from app import geo

    r = farmer_signup(client, mail, state="Punjab", district="Ludhiana", village="Jagraon",
                      lat=30.79, lon=75.47)
    assert r.status_code == 201, r.text
    with SessionLocal() as db:
        farm = db.scalar(select(Farm).where(Farm.district == "Ludhiana"))
        assert (farm.state, farm.lat) == ("Punjab", 30.79)

    monkeypatch.setattr(geo, "locate", lambda state, district, village=None, **_:
                        {"lat": 26.85, "lon": 80.95, "state": state, "district": district, "matched": village})
    r = farmer_signup(client, mail, phone="9000000022", email="two@example.com", state="Uttar Pradesh",
                      district="Lucknow", village="Malihabad", lat=None, lon=None)
    assert r.status_code == 201, r.text
    with SessionLocal() as db:
        farm = db.scalar(select(Farm).where(Farm.district == "Lucknow"))
        assert (farm.lat, farm.lon, farm.location_source) == (26.85, 80.95, "district")

    monkeypatch.setattr(geo, "locate", lambda *a, **k: None)  # nothing answers: say so, don't guess
    r = farmer_signup(client, mail, phone="9000000033", email="three@example.com", state="Bihar",
                      district="Nowhere", village="Nowhere", lat=None, lon=None, lang="en")
    assert r.status_code == 422 and "could not find" in r.json()["detail"].lower()


def test_a_place_is_looked_up_only_for_whoever_the_code_reached(client, mail, monkeypatch):
    """The look-up came before the code was checked, and is asked of services
    this server may ask only so often: a stranger posting sign-ups with
    made-up codes took every farmer's."""
    from app import geo

    asked: list[str] = []
    monkeypatch.setattr(geo, "search", lambda q, limit=8, *, asker=None: asked.append(asker) or [])
    r = client.post("/api/auth/otp", json={"role": "farmer", "purpose": "signup", "email": "a@example.com",
                                           "phone": "9000000044"})
    body = {"challenge_id": r.json()["challenge_id"], "code": "not it", "name": "Ramesh Patil",
            "phone": "9000000044", "lang": "en", "district": "Bhandara", "village": "Mohadi", "consent": True,
            "farms": [{"crop": "rice", "sowing_date": SOWN, "area_acres": 2, "irrigation": "canal"}]}
    assert client.post("/api/auth/signup/farmer", json=body).status_code == 400
    assert client.post("/api/auth/signup/farmer", json=body | {"challenge_id": "made-up"}).status_code == 400
    assert asked == []
    # The right code asks, as itself; a place nobody knows does not cost the
    # farmer the code, however often they correct the name.
    body["code"] = code_of(mail)
    for _ in range(config.OTP_MAX_ATTEMPTS + 1):
        assert client.post("/api/auth/signup/farmer", json=body).status_code == 422
    assert asked and set(asked) == {asked[0]} and asked[0].startswith("code:")
    monkeypatch.setattr(geo, "locate", lambda *a, **k: {"lat": 21.17, "lon": 79.65})
    assert client.post("/api/auth/signup/farmer", json=body).status_code == 201
    assert client.post("/api/auth/signup/farmer", json=body).status_code == 400       # and is then used


def test_farmers_see_only_their_own_farms(client, mail):
    assert client.get("/api/farms/1/home").status_code == 401  # signed out
    me = farmer_signup(client, mail).json()
    mine = me["farm_ids"][0]
    farms = client.get("/api/farms").json()
    assert [f["id"] for f in farms] == [mine]
    assert client.get(f"/api/farms/{mine}").status_code == 200
    assert client.get("/api/farms/1").status_code == 403  # the demo farm is not theirs
    assert client.get("/api/farms/1/weather").status_code == 403
    assert client.post("/api/labelcheck", json={"farm_id": 1, "product": "Tricyclazole"}).status_code == 403
    assert client.get("/api/cases").status_code == 403  # the expert console is for experts
    assert client.get("/api/officials/summary").status_code == 403
    r = client.post("/api/farms", json={"farmer_name": "Ramesh Patil", "crop": "maize", "sowing_date": SOWN,
                                        "district": "Bhandara", "lat": 21.3, "lon": 79.7, "area_acres": 1})
    assert r.status_code == 201
    assert len(client.get("/api/farms").json()) == 2


def test_a_field_cannot_be_sown_in_the_future_and_keeps_its_state(client, mail):
    """A sowing date that has not come yet gives the crop a negative age, and
    every stage-keyed warning after it is wrong. Refused at sign-up and when a
    field is added. The state the form sends is kept: rice's nursery time
    depends on it, and it used to be dropped on the floor."""
    future = (clock.today() + timedelta(days=3)).isoformat()
    r = farmer_signup(client, mail, farms=[{"crop": "rice", "sowing_date": future, "area_acres": 1,
                                            "irrigation": "rainfed"}])
    assert r.status_code == 422
    farmer_signup(client, mail)
    body = {"farmer_name": "Ramesh Patil", "crop": "rice", "district": "Bhandara", "state": "Maharashtra",
            "lat": 21.3, "lon": 79.7, "area_acres": 1, "irrigation": "borewell", "date_basis": "transplanted"}
    assert client.post("/api/farms", json=body | {"sowing_date": future}).status_code == 422
    r = client.post("/api/farms", json=body | {"sowing_date": SOWN})
    assert r.status_code == 201, r.text
    farm = r.json()
    assert (farm["state"], farm["irrigation"], farm["date_basis"]) == ("Maharashtra", "borewell", "transplanted")
    assert farm["das"] >= 0


def test_an_officer_opens_the_farm_behind_their_own_case_and_no_other(client, mail):
    """Scoping the case list and leaving the farm open would be no scoping at
    all: the farmer's name, village, photographs and history are on that side
    of it too."""
    expert_signup(client, mail)
    other_desk = _colleague(email="third@kvk.org.in")   # its own session: not inside ours
    with SessionLocal() as db:
        me = db.scalar(select(User).where(User.email == "dr.kale@kvk.org.in"))
        mine = Farm(farmer_name="Mine", crop="rice", sowing_date=clock.today() - timedelta(days=40),
                    district="Bhandara", lat=21.1, lon=79.6, area_acres=2, is_demo=False)
        theirs = Farm(farmer_name="Theirs", crop="rice", sowing_date=clock.today() - timedelta(days=40),
                      district="Bhandara", lat=21.2, lon=79.7, area_acres=2, is_demo=False)
        db.add_all([mine, theirs])
        db.flush()
        for farm, holder in ((mine, me.id), (theirs, other_desk)):
            p = Problem(farm_id=farm.id, status="open")
            db.add(p)
            db.flush()
            db.add(Case(problem_id=p.id, status="open", reason="BELOW_FLOOR",
                        created_at=clock.now(), assigned_to=holder))
        mine_id, theirs_id, my_id = mine.id, theirs.id, me.id
        # A KVK scientist is a supervisory post, and this test is about the
        # officer who is not one.
        db.get(ExpertProfile, me.id).supervisor = False
        db.commit()

    assert client.get(f"/api/farms/{mine_id}").status_code == 200
    assert client.get(f"/api/farms/{theirs_id}").status_code == 403
    assert client.get("/api/farms/1").status_code == 403          # the fixture's demo farm
    assert client.get("/api/cases").status_code == 200
    assert client.get("/api/officials/summary").status_code == 200

    with SessionLocal() as db:                                     # a supervisor opens the district
        db.get(ExpertProfile, my_id).supervisor = True
        db.commit()
    assert client.get(f"/api/farms/{theirs_id}").status_code == 200
    assert client.get("/api/farms/1").status_code == 403           # but never across the demo line

    r = client.post("/api/farms", json={"farmer_name": "X", "crop": "maize", "sowing_date": SOWN,
                                        "district": "Bhandara", "lat": 21.3, "lon": 79.7, "area_acres": 1})
    assert r.status_code == 403


def test_the_office_lists_name_only_the_farmers_an_officer_may_open(client, mail):
    """The fields that never answered the day-four question, and the texts in
    and out, listed every farmer's name, village and messages for any verified
    officer, who is refused each of those farms one at a time. And a farmer's
    reply is their own words, which no list shows to anyone."""
    from app import sms
    from app.models import FollowUp

    expert_signup(client, mail)
    other_desk = _colleague(email="third@kvk.org.in")
    with SessionLocal() as db:
        me = db.scalar(select(User).where(User.email == "dr.kale@kvk.org.in"))
        db.get(ExpertProfile, me.id).supervisor = False
        for name, village, holder in (("Mine", "Mohadi", me.id), ("Theirs", "Sihora", other_desk)):
            farm = Farm(farmer_name=name, village=village, crop="rice", district="Bhandara", lat=21.1,
                        lon=79.6, sowing_date=clock.today() - timedelta(days=40), is_demo=False)
            db.add(farm)
            db.flush()
            p = Problem(farm_id=farm.id, status="open", target="rice_blast")
            db.add(p)
            db.flush()
            db.add_all([Case(problem_id=p.id, status="open", reason="BELOW_FLOOR", assigned_to=holder),
                        FollowUp(problem_id=p.id, due_on=clock.today() - timedelta(days=5))])
            sms.record(db, farm_id=farm.id, number="+919800000001", direction="out", kind="warning",
                       status="sent", body=f"AnnRakshak: blast weather at {village}")
            sms.record(db, farm_id=farm.id, number="+919800000001", direction="in", kind="answer",
                       status="matched", body=f"3 {name} here, my son is in hospital")
        db.commit()
        my_id = me.id

    def lists() -> tuple[set, dict, list]:
        o = client.get("/api/officials/followups")
        s = client.get("/api/officials/sms")
        assert o.status_code == 200 and s.status_code == 200, (o.text, s.text)
        return {f["farmer"] for f in o.json()["silent"]}, o.json()["totals"], s.json()["items"]

    silent, totals, texts = lists()
    assert silent == {"Mine"} and totals["silent"] == 2       # the counts name nobody
    assert {t["farmer"] for t in texts} == {"Mine"}
    assert "Sihora" not in str(texts) and "Theirs" not in str(texts)
    (reply,) = [t for t in texts if t["direction"] == "in"]
    assert reply["body"] is None and reply["understood"] == "got_worse"
    said = " ".join(client.post("/api/darpan/ask", json={"text": "did the advice work"}).json()["lines"])
    assert "Theirs" not in said and "Sihora" not in said and "longest Mine in Mohadi" in said

    with SessionLocal() as db:                                  # a supervisor still sees the district
        db.get(ExpertProfile, my_id).supervisor = True
        db.commit()
    silent, _, texts = lists()
    assert silent == {"Mine", "Theirs"} and {t["farmer"] for t in texts} == {"Mine", "Theirs"}
    assert all(t["body"] is None for t in texts if t["direction"] == "in")
    assert "hospital" not in str(texts)


def test_demo_login_opens_the_demo_farms(client):
    me = client.post("/api/auth/demo", json={"role": "farmer"}).json()
    assert me["is_demo"] and 1 in me["farm_ids"]
    assert client.get("/api/farms/1/home").status_code == 200
    client.post("/api/auth/logout")
    assert client.post("/api/auth/demo", json={"role": "expert"}).json()["role"] == "expert"
    assert client.get("/api/cases").status_code == 200


def test_logout_revokes_the_session(client, mail):
    farmer_signup(client, mail)
    token = client.cookies.get("ar_session")
    client.post("/api/auth/logout")
    client.cookies.set("ar_session", token)  # a stolen copy of the old cookie
    assert client.get("/api/auth/me").status_code == 401
    with SessionLocal() as db:
        assert db.scalar(select(UserSession)).revoked_at is not None


def test_new_sign_in_ends_the_other_browser_session(client, mail):
    farmer_signup(client, mail)
    client.post("/api/auth/logout")
    assert login(client, mail, "ramesh@example.com").status_code == 200
    first = client.cookies.get("ar_session")
    with TestClient(app) as other:  # the same account in a second browser
        assert login(other, mail, "ramesh@example.com").status_code == 200
        assert other.get("/api/auth/me").status_code == 200  # the new browser stays signed in
    client.cookies.set("ar_session", first)
    assert client.get("/api/auth/me").status_code == 401  # the old one is signed out
    with SessionLocal() as db:
        live = [s for s in db.scalars(select(UserSession)).all() if s.revoked_at is None]
        assert len(live) == 1


def test_demo_accounts_keep_every_session(client):
    """Judges share the demo account; one signing in must not sign out another."""
    assert client.post("/api/auth/demo", json={"role": "farmer"}).status_code == 200
    with TestClient(app) as other:
        assert other.post("/api/auth/demo", json={"role": "farmer"}).status_code == 200
        assert other.get("/api/auth/me").status_code == 200
    assert client.get("/api/auth/me").status_code == 200


def test_session_ends_after_24_hours(client, mail):
    farmer_signup(client, mail)
    assert client.get("/api/auth/me").status_code == 200
    with SessionLocal() as db:
        s = db.scalar(select(UserSession).where(UserSession.revoked_at.is_(None)))
        assert timedelta(hours=23, minutes=59) < s.expires_at - s.created_at <= timedelta(hours=24)
        s.expires_at = s.created_at - timedelta(seconds=1)  # as if 24 hours have passed
        db.commit()
    assert client.get("/api/auth/me").status_code == 401


def test_older_long_sessions_also_end_at_24_hours(client, mail):
    """A session issued with the old 30-day lifetime still ends 24 h after sign-in."""
    farmer_signup(client, mail)
    with SessionLocal() as db:
        s = db.scalar(select(UserSession).where(UserSession.revoked_at.is_(None)))
        s.created_at -= timedelta(hours=25)
        s.expires_at = s.created_at + timedelta(days=30)
        db.commit()
    assert client.get("/api/auth/me").status_code == 401


def _real_case(district="Bhandara"):
    """A case on a real farmer's field, with a real officer covering it."""
    from app.models import Case, Diagnosis, Farm, Problem
    with SessionLocal() as db:
        farm = Farm(farmer_name="Real farmer", crop="rice", district=district,
                    sowing_date=clock.today() - timedelta(days=50), lat=21.17, lon=79.65)
        db.add(farm)
        db.flush()
        p = Problem(farm_id=farm.id, status="open")
        db.add(p)
        db.flush()
        db.add(Diagnosis(problem_id=p.id, topk=[{"target": "rice_brown_spot", "confidence": 0.5}],
                         gate_outcome="escalate", gate_reason="BELOW_GATE", confidence=0.5,
                         model_version="test", is_stub=True))
        c = Case(problem_id=p.id, status="open", reason="BELOW_GATE")
        db.add(c)
        db.flush()
        case_id = c.id
        db.commit()
    return case_id


def test_a_demo_reviewer_never_sees_a_real_farmers_case(client, mail):
    """Whoever tapped 'try the demo' is not shown a real farmer's field."""
    case_id = _real_case()
    assert client.post("/api/auth/demo", json={"role": "expert"}).status_code == 200
    assert client.get("/api/cases?status=open&scope=all").json() == []
    assert client.get(f"/api/cases/{case_id}").status_code == 404      # not by id either
    # Nor changed: a demo writes nothing, so it is refused before the case is
    # looked up, and in the same words whether or not there is one.
    for cid in (case_id, 987654):
        r = client.post(f"/api/cases/{cid}/resolve", json={
            "verdict": "confirmed", "final_label": "rice_brown_spot", "expert_name": "Demo expert"})
        assert r.status_code == 403 and r.json()["detail"] == {"code": "demo_read_only"}
    with SessionLocal() as db:
        assert db.get(Case, case_id).status == "open"


def _expert(client, mail, *, verified: bool, supervisor: bool = False,
            email="new.officer@kvk.org.in", phone="9000000001"):
    """A signed-up officer in whatever state the district office left them."""
    r = client.post("/api/auth/otp", json={"role": "expert", "purpose": "signup",
                                           "email": email, "phone": phone})
    client.post("/api/auth/signup/expert", json={
        "challenge_id": r.json()["challenge_id"], "code": code_of(mail), "name": "New Officer",
        "phone": phone, "designation": "agri_officer", "organisation": "DAO",
        "employee_id": "E-1",
        "department": "state_agri", "office_address": "Krishi Bhavan, Civil Lines",
        "block": "Sakoli", "state": "Maharashtra", "pincode": "441802",
        "office_phone": "07184-255201", "joined_service_on": "2014-07-01",
        "posted_since": "2022-06-15", "reporting_name": "Smt. A. Deshmukh",
        "reporting_designation": "District Superintending Agriculture Officer",
        "reporting_contact": "dsao.bhandara@maha.gov.in", "declaration": True,
        "qualification": "bsc_agri", "experience_years": 3,
        "districts": ["Bhandara"], "crops": ["rice"], "specialities": ["entomology"],
        "languages": ["mr"]})
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        prof = db.get(ExpertProfile, user.id)
        prof.verified, prof.supervisor = verified, supervisor
        db.commit()
        return user.id


def test_an_unverified_officer_reviews_nothing(client, mail):
    """Verification used to be a label. An unverified sign-up could open a real
    farmer's case and file a verdict on it."""
    _expert(client, mail, verified=False)
    case_id = _real_case()
    assert client.get("/api/cases?status=open").status_code == 403
    assert client.get(f"/api/cases/{case_id}").status_code == 403
    assert client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_brown_spot",
        "expert_name": "New Officer"}).status_code == 403
    assert client.get("/api/officials/summary").status_code == 403


def test_an_officer_cannot_verify_themselves(client, mail):
    """The whole point of verification is that somebody else did it."""
    uid = _expert(client, mail, verified=True, supervisor=True)
    r = client.post(f"/api/officials/officers/{uid}/verify", json={"verified": True})
    assert r.status_code == 409 and "own account" in r.json()["detail"]


def _colleague(name="Colleague", email="second@kvk.org.in", demo=False) -> int:
    """Another officer on the books — made directly, so the caller keeps their session."""
    with SessionLocal() as db:
        u = User(role="expert", name=name, email=email, is_demo=demo)
        db.add(u)
        db.flush()
        db.add(ExpertProfile(user_id=u.id, designation="agri_officer", organisation="DAO",
                             employee_id="E-2", qualification="bsc_agri", experience_years=4,
                             districts=["Bhandara"], crops=["rice"], specialities=[], languages=["mr"],
                             verified=False))
        db.commit()
        return u.id


def test_verifying_and_routing_are_supervisor_work(client, mail):
    uid = _expert(client, mail, verified=True, supervisor=False)
    other = _colleague()
    assert uid != other
    assert client.post(f"/api/officials/officers/{other}/verify", json={"verified": True}).status_code == 403
    assert client.post("/api/officials/cases/route").status_code == 403
    assert client.post("/api/cases/bulk/assign", json={"case_ids": [1]}).status_code == 403
    # A verified officer still does their own job.
    assert client.get("/api/cases?status=open").status_code == 200


def test_a_supervisor_cannot_reach_across_the_demo_line(client, mail):
    """A showcase supervisor has no business over a real district's staff."""
    real = _expert(client, mail, verified=False)
    client.post("/api/auth/logout")
    client.post("/api/auth/demo", json={"role": "expert"})    # demo supervisor
    assert client.post(f"/api/officials/officers/{real}/verify", json={"verified": True}).status_code == 403
    with SessionLocal() as db:
        assert db.get(ExpertProfile, real).verified is False
        # Nor does the rule under the route let it through, whoever calls it.
        demo = db.scalar(select(User).where(User.is_demo.is_(True), User.role == "expert"))
        with pytest.raises(ValueError):
            office.set_verified(db, real, True, by=demo)


def test_the_office_keeps_a_record_of_who_did_what(client, mail):
    _expert(client, mail, verified=True, supervisor=True)
    uid = _colleague()
    assert client.post(f"/api/officials/officers/{uid}/verify", json={"verified": True}).status_code == 200
    log = client.get("/api/officials/actions").json()
    assert log[0]["action"] == "verify_officer"
    assert log[0]["subject_id"] == uid and log[0]["actor"] == "New Officer"


def test_a_bulk_move_cannot_reach_across_the_demo_line(client, mail):
    """The boundary holds for a selection, not only for one case at a time:
    a real supervisor moves their own case, and the demo one beside it stays."""
    real, demo = _real_case(), _real_case()
    with SessionLocal() as db:
        db.get(Problem, db.get(Case, demo).problem_id).farm.is_demo = True
        db.commit()
    _expert(client, mail, verified=True, supervisor=True)
    out = client.post("/api/cases/bulk/assign", json={"case_ids": [real, demo], "to_user_id": None}).json()
    assert out == {"moved": 1, "skipped": 1}


def test_a_real_officer_is_not_shown_showcase_data(client, mail):
    """The boundary holds both ways: demo farms are not a real officer's work."""
    assert expert_signup(client, mail).status_code == 201
    listed = client.get("/api/cases?status=open&scope=all").json()
    assert listed == []  # the only farm in this fixture is the demo one
    case_id = _real_case()
    assert [c["id"] for c in client.get("/api/cases?status=open&scope=all").json()] == [case_id]


def test_a_real_farmers_case_is_never_routed_to_a_demo_officer(client, mail):
    from app.models import Case
    client.post("/api/auth/demo", json={"role": "expert"})   # a demo officer exists and is verified
    case_id = _real_case()
    with SessionLocal() as db:
        case = db.get(Case, case_id)
        farm = db.get(Problem, case.problem_id).farm
        picked = services.assign_case(db, case, farm)
        db.commit()
    assert picked is None  # no real officer yet, and the demo one is not eligible


def test_a_farmers_photo_is_not_served_to_a_stranger(client, mail):
    """The photo is of someone's field. A URL that leaks — a screenshot, a log,
    a shared link — must not be the photograph itself."""
    farmer_signup(client, mail)
    me = client.get("/api/auth/me").json()
    farm_id = me["farm_ids"][0]
    r = client.post(f"/api/farms/{farm_id}/diagnose",
                    files={"image": ("x.jpg", _leaf_jpeg(), "image/jpeg")},
                    data={"lang": "en", "demo_scenario": "clear"}).json()
    url = r.get("image_url")
    assert url and url.startswith("/media/")
    assert client.get(url).status_code == 200          # its own farmer

    with TestClient(app) as stranger:                  # nobody at all
        assert stranger.get(url).status_code == 404
        # a second farmer, signed in, still may not have it
        farmer_signup(stranger, mail, phone="9876500001", email="other@example.com")
        assert stranger.get(url).status_code == 404
        # an officer may — but only one the district office has verified. An
        # account that signed up as an expert two minutes ago is not that.
        expert_signup(stranger, mail)
        with SessionLocal() as db:
            prof = db.scalar(select(ExpertProfile).join(User, User.id == ExpertProfile.user_id)
                             .where(User.email == "dr.kale@kvk.org.in"))
            prof.verified = False
            db.commit()
        assert stranger.get(url).status_code == 404
        with SessionLocal() as db:
            prof = db.scalar(select(ExpertProfile).join(User, User.id == ExpertProfile.user_id)
                             .where(User.email == "dr.kale@kvk.org.in"))
            prof.verified = True
            db.commit()
        assert stranger.get(url).status_code == 200
    assert client.get("/media/../../etc/passwd").status_code in (404, 400)


def test_voice_needs_a_signed_in_user(client):
    assert client.post("/api/voice/tts", json={"text": "hello", "lang": "en"}).status_code == 401


def test_live_walk_refuses_someone_elses_farm(client, mail):
    from starlette.websockets import WebSocketDisconnect

    farmer_signup(client, mail)
    # Refused at the handshake: the socket is never accepted (F172).
    with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect("/api/live/1"):
        pass
    assert refused.value.code == 1008


def test_verdict_carries_the_signed_in_expert(client, mail):
    """The expert console no longer asks who is reviewing: the server takes the
    name from the session, so a verdict cannot be filed under someone else."""
    from app.models import Case, Confirmation, Diagnosis, Problem

    with SessionLocal() as db:
        # A real farmer's field: a signed-up expert never reviews demo data.
        farm = Farm(farmer_name="Real", crop="rice", sowing_date=clock.today() - timedelta(days=50),
                    district="Bhandara", lat=21.17, lon=79.65)
        db.add(farm)
        db.flush()
        p = Problem(farm_id=farm.id, target="rice_brown_spot", status="open")
        db.add(p)
        db.flush()
        db.add(Diagnosis(problem_id=p.id, topk=[{"target": "rice_brown_spot", "confidence": 0.5}],
                         gate_outcome="escalate", gate_reason="BELOW_GATE", confidence=0.5,
                         model_version="test", is_stub=True))
        db.add(Case(problem_id=p.id, status="open", reason="BELOW_GATE"))
        db.commit()
        case_id = db.scalar(select(Case.id))
    assert expert_signup(client, mail).status_code == 201
    r = client.post(f"/api/cases/{case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_brown_spot", "expert_name": "Somebody Else"})
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        assert db.scalar(select(Confirmation)).expert_name == "Dr. S. Kale"


def test_sample_photos_are_for_demo_accounts_only(client, mail):
    """A farmer who signed up for their own field is looking at their own crop.
    Somebody else's photos must not appear on their Scan screen, and asking the
    API directly must not get them either."""
    farmer_signup(client, mail)
    assert client.get("/api/samples").json() == []
    client.post("/api/auth/logout")
    assert client.get("/api/samples").json() == []  # signed out too
    client.post("/api/auth/demo", json={"role": "farmer"})
    assert client.get("/api/samples").status_code == 200  # the demo account may have them


def test_a_production_signup_cannot_award_itself_a_supervisors_rank(client, mail, monkeypatch):
    """A supervisor verifies colleagues, routes the whole district's backlog and
    moves another desk's cases. All three were granted by picking "KVK
    scientist" out of the sign-up form's own dropdown, which is the same as
    nobody granting them. The claim still goes on the record as the
    designation — the district office reads it, rings the reporting officer,
    and grants the rank itself."""
    monkeypatch.setattr(config, "EXPERT_AUTO_VERIFY", False)
    r = expert_signup(client, mail)
    assert r.status_code == 201, r.text
    prof = r.json()["profile"]
    assert prof["supervisor"] is False, "a sign-up form awarded itself a supervisor's authority"
    assert prof["designation_name"] == "KVK scientist / Subject Matter Specialist", \
        "the claim must survive on the record for the office to act on"


def test_the_post_decides_the_supervisor_rank(client, mail):
    """The bug this guards: every sign-up was an ordinary desk.

    `supervisor` was never set on sign-up, so a district whose officers had all
    signed up had nobody who could route its backlog, verify the next arrival
    or move another desk's cases -- the server refused all three for everyone.
    The rank follows the post, and travels in /me so a screen can offer only
    what this desk may actually do.
    """
    r = expert_signup(client, mail)
    assert r.status_code == 201, r.text
    assert r.json()["profile"]["supervisor"] is True          # a KVK scientist
    assert r.json()["profile"]["designation_name"] == "KVK scientist / Subject Matter Specialist"

    r = client.post("/api/auth/otp", json={"role": "expert", "purpose": "signup",
                                           "email": "sahayak@kvk.org.in", "phone": "9123456781"})
    assert r.status_code == 200, r.text
    r = client.post("/api/auth/signup/expert", json={
        "challenge_id": r.json()["challenge_id"], "code": code_of(mail), "name": "R. Ingle",
        "phone": "9123456781", "designation": "agri_assistant", "organisation": "Taluka Agri Office",
        "employee_id": "MH-AA-77", "department": "state_agri",
        "office_address": "Taluka Agri Office, Sakoli", "state": "Maharashtra", "pincode": "441802",
        "reporting_name": "Shri P. Rathod", "reporting_designation": "Taluka Agriculture Officer",
        "reporting_contact": "tao.sakoli@maha.gov.in", "declaration": True,
        "qualification": "bsc_agri", "experience_years": 4,
        "districts": ["Bhandara"], "crops": ["rice"], "specialities": ["agronomy"], "languages": ["mr"]})
    assert r.status_code == 201, r.text
    assert r.json()["profile"]["supervisor"] is False         # an assistant advises


def test_an_older_profile_is_given_its_rank_and_a_readable_post(client):
    """The backfill. `supervisor` and the designation list both arrived after the
    demo districts were seeded, so in a database made before them no account was
    a supervisor and the designation rendered blank."""
    from sqlalchemy import select

    from app.db import SessionLocal, _backfill_expert_ranks, engine
    from app.models import ExpertProfile, User

    with SessionLocal() as db:
        u = User(role="expert", name="Old Row", email="old@kvk.test", is_demo=True)
        db.add(u)
        db.flush()
        db.add(ExpertProfile(user_id=u.id, designation="agriculture_officer", organisation="DAO",
                             employee_id="E9", qualification="msc_agri", experience_years=11,
                             districts=["Bhandara"], crops=["rice"], specialities=[], languages=["mr"],
                             verified=True, supervisor=False))
        db.commit()
        uid = u.id

    _backfill_expert_ranks(engine)

    with SessionLocal() as db:
        p = db.scalar(select(ExpertProfile).where(ExpertProfile.user_id == uid))
        assert p.designation == "agri_officer"   # renamed into the vocabulary
        assert p.supervisor is True              # and given the rank its post carries


def test_an_officer_outside_maharashtra_can_sign_up(client, mail):
    """The form offers every district the Government publishes. The check used
    to run against the IMD rainfall map — 36 Maharashtra districts — so an
    officer in Punjab picked two districts out of the form's own list and was
    told to choose from the list."""
    r = client.post("/api/auth/otp", json={"role": "expert", "purpose": "signup",
                                           "email": "dr.bob@kvk.org.in", "phone": "9123456788"})
    r = client.post("/api/auth/signup/expert", json={
        "challenge_id": r.json()["challenge_id"], "code": code_of(mail), "name": "Dr. Bob",
        "phone": "9123456788", "department": "state_agri", "office_address": "Krishi Bhavan, Civil Lines",
        "block": "Sakoli", "state": "Maharashtra", "pincode": "441802",
        "office_phone": "07184-255201", "joined_service_on": "2014-07-01",
        "posted_since": "2022-06-15", "reporting_name": "Smt. A. Deshmukh",
        "reporting_designation": "District Superintending Agriculture Officer",
        "reporting_contact": "dsao.bhandara@maha.gov.in", "declaration": True, "designation": "kvk_scientist", "organisation": "KVK Kapurthala, Punjab",
        "employee_id": "KVKPT001", "qualification": "bsc_agri", "experience_years": 13,
        "districts": ["Hoshiarpur", "Kapurthala"], "crops": ["rice"],
        "specialities": ["plant_pathology"], "languages": ["en", "hi"]})
    assert r.status_code == 201, r.text
    assert r.json()["profile"]["districts"] == ["Hoshiarpur", "Kapurthala"]


def test_a_district_nobody_publishes_is_still_refused(client, mail):
    """The list is still a list: the check moved to the right one, it did not
    stop checking."""
    r = client.post("/api/auth/otp", json={"role": "expert", "purpose": "signup",
                                           "email": "dr.nowhere@kvk.org.in", "phone": "9123456787"})
    r = client.post("/api/auth/signup/expert", json={
        "challenge_id": r.json()["challenge_id"], "code": code_of(mail), "name": "Dr. Nowhere",
        "phone": "9123456787", "department": "state_agri", "office_address": "Krishi Bhavan, Civil Lines",
        "block": "Sakoli", "state": "Maharashtra", "pincode": "441802",
        "office_phone": "07184-255201", "joined_service_on": "2014-07-01",
        "posted_since": "2022-06-15", "reporting_name": "Smt. A. Deshmukh",
        "reporting_designation": "District Superintending Agriculture Officer",
        "reporting_contact": "dsao.bhandara@maha.gov.in", "declaration": True, "designation": "kvk_scientist", "organisation": "KVK",
        "employee_id": "X-1", "qualification": "bsc_agri", "experience_years": 1,
        "districts": ["Atlantis"], "crops": ["rice"],
        "specialities": ["plant_pathology"], "languages": ["en"]})
    assert r.status_code == 422
    assert "Atlantis" in r.json()["detail"]


def test_an_officers_own_states_travel_with_their_profile(client, mail):
    """The console says where this officer is watching, and it used to say
    Maharashtra to everyone. The states are read off the districts they cover."""
    r = client.post("/api/auth/otp", json={"role": "expert", "purpose": "signup",
                                           "email": "dr.rain@kvk.org.in", "phone": "9123456786"})
    r = client.post("/api/auth/signup/expert", json={
        "challenge_id": r.json()["challenge_id"], "code": code_of(mail), "name": "Dr. Rain",
        "phone": "9123456786", "department": "state_agri", "office_address": "Krishi Bhavan, Civil Lines",
        "block": "Sakoli", "state": "Maharashtra", "pincode": "441802",
        "office_phone": "07184-255201", "joined_service_on": "2014-07-01",
        "posted_since": "2022-06-15", "reporting_name": "Smt. A. Deshmukh",
        "reporting_designation": "District Superintending Agriculture Officer",
        "reporting_contact": "dsao.bhandara@maha.gov.in", "declaration": True, "designation": "kvk_scientist", "organisation": "KVK Kapurthala",
        "employee_id": "KVKPT002", "qualification": "bsc_agri", "experience_years": 4,
        "districts": ["Hoshiarpur", "Kapurthala"], "crops": ["rice"],
        "specialities": ["plant_pathology"], "languages": ["en"]})
    assert r.status_code == 201, r.text
    assert r.json()["profile"]["states"] == ["Punjab"]


def test_a_farmer_can_take_their_data_and_have_it_erased(client, mail):
    """Consent at sign-up is half a bargain. The other half is being able to
    see what the app holds, and to have the person in it erased."""
    farmer_signup(client, mail)
    me = client.get("/api/auth/me").json()
    farm_id = me["farm_ids"][0]
    r = client.post(f"/api/farms/{farm_id}/diagnose",
                    files={"image": ("x.jpg", _leaf_jpeg(), "image/jpeg")},
                    data={"lang": "en", "demo_scenario": "clear"}).json()
    photo = (r.get("image_url") or "").removeprefix("/media/")

    # Everything we hold, in their hands — as a document, not a dump. A farmer
    # handed a .json file has been answered without being told.
    out = client.get("/api/auth/me/data")
    assert out.status_code == 200
    assert out.headers["content-type"] == "application/pdf"
    assert "attachment" in out.headers["content-disposition"]
    assert out.headers["content-disposition"].endswith('.pdf"')
    assert out.headers["cache-control"] == "no-store"   # one person's everything: no cache keeps a copy
    assert out.content[:5] == b"%PDF-"

    # The content the document is built from is still the whole record.
    from app import erasure
    from app.db import SessionLocal
    from app.models import User as _User
    with SessionLocal() as db:
        data = erasure.export_account(db, db.get(_User, me["id"]))
    assert data["account"]["pending_phone"] == "+919876543210"
    assert data["farms"][0]["crop"] == "rice" and data["profile"]["village"] == "Mohadi"
    assert data["photographs"] and data["photographs"][0]["file"] == photo

    assert client.post("/api/auth/me/erase", json={"confirm": "no"}).status_code == 422

    # What the person said and grew, beside the verdict the district keeps: a
    # season with their own harvest note, an expert's words about their field,
    # the phone's name for the photo, and the copy the training export took.
    from app.models import Problem, Season
    with SessionLocal() as db:
        problem = db.get(Problem, r["problem_id"])
        problem.client_ref = "IMG_20260914_0712.jpg"
        db.add(Season(farm_id=farm_id, season_no=1, crop="rice", sowing_date=date(2025, 6, 20),
                      harvested_on=date(2025, 10, 30), note="Sold to the trader in Tumsar"))
        case = Case(problem_id=problem.id, status="resolved", reason="FARMER_REQUEST")
        db.add(case)
        db.flush()
        db.add(Confirmation(case_id=case.id, problem_id=problem.id, verdict="confirmed",
                            final_label="rice_blast", expert_name="Dr. Kale",
                            notes="Ramesh's plot by the canal, next to his brother's"))
        db.commit()
    copy = config.CONFIRMED_EXPORT_DIR / "rice_blast" / f"c1_d{r['diagnosis_id']}.jpg"
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(_leaf_jpeg())
    config.CONFIRMED_MANIFEST.write_text(f"path,district\n{copy},Bhandara\n")

    gone = client.post("/api/auth/me/erase", json={"confirm": "DELETE"})
    assert gone.status_code == 200 and gone.json()["photographs"] == 1
    assert client.get("/api/auth/me").status_code == 401        # the session went with them

    with SessionLocal() as db:
        assert db.scalar(select(User).where(User.pending_phone == "+919876543210")) is None
        farm = db.get(Farm, farm_id)
        assert farm is not None                                  # the district keeps its record
        assert farm.farmer_name == "(erased)" and farm.user_id is None
        assert farm.village is None and farm.phone is None
        assert db.scalar(select(Diagnosis).where(Diagnosis.image_path.is_not(None))) is None
        assert db.scalars(select(Season).where(Season.farm_id == farm_id)).all() == []
        assert db.get(Problem, r["problem_id"]).client_ref is None
        kept = db.scalar(select(Confirmation).where(Confirmation.problem_id == r["problem_id"]))
        assert kept.final_label == "rice_blast" and kept.notes is None   # the verdict, not the words
    assert not (UPLOAD_DIR / photo).exists()                     # the file, not only the row
    assert not copy.exists()                                     # and the copy made for training
    assert str(copy) not in config.CONFIRMED_MANIFEST.read_text()


def _case_on(desk_id: int | None) -> int:
    """An open case on a real farm, optionally already on somebody's desk.

    Real, not the fixture's demo farm: an officer who signed up here is a real
    account, and the two sides never see each other's cases."""
    with SessionLocal() as db:
        farm = db.scalar(select(Farm).where(Farm.is_demo.is_(False)))
        if farm is None:
            farm = Farm(farmer_name="Ramesh", crop="rice",
                        sowing_date=clock.today() - timedelta(days=40), district="Bhandara",
                        lat=21.17, lon=79.65, area_acres=2, is_demo=False)
            db.add(farm)
            db.flush()
        p = Problem(farm_id=farm.id, status="open")
        db.add(p)
        db.flush()
        c = Case(problem_id=p.id, status="open", reason="BELOW_FLOOR",
                 created_at=clock.now(), assigned_to=desk_id)
        db.add(c)
        db.commit()
        return c.id


def test_an_officer_sees_their_own_desk_and_not_a_colleagues(client, mail):
    """A case carries a farmer's name, their village and photographs of their
    field. A district's staff have no reason to read one another's."""
    me = _expert(client, mail, verified=True, supervisor=False)
    other = _colleague()
    mine, theirs = _case_on(me), _case_on(other)

    listed = [c["id"] for c in client.get("/api/cases?status=open").json()]
    assert mine in listed and theirs not in listed
    assert client.get(f"/api/cases/{mine}").status_code == 200
    assert client.get(f"/api/cases/{theirs}").status_code == 404   # not 403: not theirs to know of
    # Asking for the whole queue does not widen it.
    assert theirs not in [c["id"] for c in client.get("/api/cases?status=open&scope=all").json()]


def test_a_supervisor_sees_the_whole_queue(client, mail):
    boss = _expert(client, mail, verified=True, supervisor=True)
    other = _colleague()
    mine, theirs = _case_on(boss), _case_on(other)
    listed = [c["id"] for c in client.get("/api/cases?status=open&scope=all").json()]
    assert mine in listed and theirs in listed
    assert client.get(f"/api/cases/{theirs}").status_code == 200


def test_only_a_supervisor_places_a_case_by_name(client, mail):
    """The system routes cases. An officer may give one up; they may not decide
    whose desk it lands on, and they cannot read the roster to choose from."""
    _expert(client, mail, verified=True, supervisor=False)
    other = _colleague()
    case_id = _case_on(None)
    assert client.post(f"/api/cases/{case_id}/reassign",
                       json={"to_user_id": other}).status_code == 403
    assert client.get("/api/cases/officers/list").status_code == 403
    # Handing it back to the system is theirs to do.
    assert client.post(f"/api/cases/{case_id}/reassign", json={}).status_code == 200


def test_district_wide_writes_are_supervisor_work(client, mail):
    """Each of these reaches every farm in the district: alerts raised, phones
    woken, email sent. They were open to any verified officer, and the watcher
    sweep to any signed-in account at all."""
    _expert(client, mail, verified=True, supervisor=False)
    assert client.post("/api/officials/risk/run-all").status_code == 403
    assert client.post("/api/officials/watch/run").status_code == 403


def test_a_farmer_cannot_start_a_district_sweep(client, mail):
    farmer_signup(client, mail)
    assert client.post("/api/officials/watch/run").status_code == 403
    assert client.post("/api/officials/risk/run-all").status_code == 403


def _expert_body(mail, challenge_id, **over) -> dict:
    """A complete officer sign-up, as the form sends it."""
    return {
        "challenge_id": challenge_id, "code": code_of(mail), "name": "Dr. S. Kale",
        "phone": "9123456700", "designation": "agri_officer", "department": "state_agri",
        "organisation": "District Agriculture Office, Bhandara", "employee_id": "MH-DAO-118",
        "office_address": "Krishi Bhavan, Civil Lines", "block": "Sakoli",
        "state": "Maharashtra", "pincode": "441802", "office_phone": "07184-255201",
        "joined_service_on": "2014-07-01", "posted_since": "2022-06-15",
        "reporting_name": "Smt. A. Deshmukh",
        "reporting_designation": "District Superintending Agriculture Officer",
        "reporting_contact": "dsao.bhandara@maha.gov.in", "declaration": True,
        "qualification": "msc_agri", "experience_years": 11, "districts": ["Bhandara"],
        "crops": ["rice"], "specialities": ["entomology"], "languages": ["mr", "en"],
    } | over


def test_an_officer_gives_the_office_what_it_needs_to_check_them(client, mail):
    """A farmer is asked the least that lets the app help them. An officer is
    asking to read other people's fields, so the office is given enough to
    check who they are — including somebody to ring."""
    r = client.post("/api/auth/otp", json={"role": "expert", "purpose": "signup",
                                           "email": "kale2@kvk.org.in", "phone": "9123456700"})
    out = client.post("/api/auth/signup/expert",
                      json=_expert_body(mail, r.json()["challenge_id"]))
    assert out.status_code == 201, out.text
    with SessionLocal() as db:
        p = db.scalar(select(ExpertProfile).join(User, User.id == ExpertProfile.user_id)
                      .where(User.email == "kale2@kvk.org.in"))
        assert p.department == "state_agri" and p.pincode == "441802"
        assert p.office_address.startswith("Krishi Bhavan")
        assert p.reporting_name == "Smt. A. Deshmukh"
        assert p.joined_service_on.year == 2014 and p.posted_since.year == 2022
        assert p.declared_at is not None


def test_the_undertaking_and_the_office_details_are_not_optional(client, mail):
    def signup(email, phone, **over):
        r = client.post("/api/auth/otp", json={"role": "expert", "purpose": "signup",
                                               "email": email, "phone": phone})
        return client.post("/api/auth/signup/expert",
                           json=_expert_body(mail, r.json()["challenge_id"], phone=phone, **over))

    assert signup("a@kvk.org.in", "9123456701", declaration=False).status_code == 422
    assert signup("b@kvk.org.in", "9123456702", pincode="12").status_code == 422
    assert signup("c@kvk.org.in", "9123456703", department="not_a_department").status_code == 422
    assert signup("d@kvk.org.in", "9123456704", reporting_contact="").status_code == 422


def test_the_dossier_and_the_map_follow_the_same_rule_as_the_case(client, mail):
    """Every door into a farm is the same door. The dossier wrote its own check
    and the map carried farmers' names to anyone who could see a pin."""
    expert_signup(client, mail)
    other_desk = _colleague(email="fourth@kvk.org.in")
    with SessionLocal() as db:
        me = db.scalar(select(User).where(User.email == "dr.kale@kvk.org.in"))
        db.get(ExpertProfile, me.id).supervisor = False
        farm = Farm(farmer_name="Someone Else", crop="rice",
                    sowing_date=clock.today() - timedelta(days=40), district="Bhandara",
                    lat=21.2, lon=79.7, area_acres=2, is_demo=False)
        db.add(farm)
        db.flush()
        p = Problem(farm_id=farm.id, status="open", target="rice_brown_spot",
                    opened_at=clock.now())
        db.add(p)
        db.flush()
        db.add(Case(problem_id=p.id, status="open", reason="BELOW_FLOOR",
                    created_at=clock.now(), assigned_to=other_desk))
        db.add(Confirmation(problem_id=p.id, verdict="confirmed", final_label="rice_brown_spot",
                            expert_name="Someone", created_at=clock.now()))
        farm_id, my_id = farm.id, me.id
        db.commit()

    # 403 from the router's own path guard, which now asks the same question
    assert client.get(f"/api/officials/farms/{farm_id}").status_code == 403
    pins = client.get("/api/officials/hotspots").json()["points"]
    mine = [p for p in pins if p["district"] == "Bhandara"]
    assert mine, "the outbreak is still on the map"
    assert all(p["farmer_name"] is None for p in mine), "but not whose field it is"

    with SessionLocal() as db:
        db.get(ExpertProfile, my_id).supervisor = True
        db.commit()
    assert client.get(f"/api/officials/farms/{farm_id}").status_code == 200
    named = client.get("/api/officials/hotspots").json()["points"]
    assert any(p["farmer_name"] == "Someone Else" for p in named)


def test_the_sign_in_widget_guards_the_request_for_a_code(client, mail, monkeypatch):
    """Both sign-up and login start by asking for a code, which costs money and
    reaches a real inbox, so one check covers both screens."""
    from app import turnstile
    from app.routers import auth as auth_router

    seen: list[str | None] = []

    def refuse(token, ip=None):
        seen.append(token)
        return False, "invalid-input-response"

    monkeypatch.setattr(auth_router.turnstile, "verify", refuse)
    r = client.post("/api/auth/otp", json={"role": "farmer", "purpose": "signup",
                                           "email": "x@example.com", "phone": "9876500099",
                                           "turnstile_token": "a-bad-token"})
    assert r.status_code == 403 and "check" in r.json()["detail"]
    assert seen == ["a-bad-token"], "the token reaches the verifier"
    assert not mail, "and no code is sent"

    monkeypatch.setattr(auth_router.turnstile, "verify", lambda token, ip=None: (True, None))
    assert client.post("/api/auth/otp", json={"role": "farmer", "purpose": "signup",
                                              "email": "x@example.com", "phone": "9876500099",
                                              "turnstile_token": "a-good-token"}).status_code == 200

    # Cloudflare unreachable: the request goes through rather than locking a
    # farmer out, because the emailed code is still the real door.
    def explode(*a, **k):
        raise RuntimeError("no network")

    monkeypatch.setattr(turnstile, "configured", lambda: True)
    monkeypatch.setattr(turnstile.httpx, "post", explode)
    assert turnstile.verify("whatever", "1.2.3.4") == (True, None)


def test_with_no_keys_there_is_no_box_and_nothing_to_pass(client):
    """Blank keys take the widget off: the API says so, and a code can still be
    asked for."""
    from app import turnstile

    assert turnstile.configured() is False
    assert client.get("/api/auth/options").json()["turnstile_sitekey"] is None
    assert turnstile.verify(None) == (True, None)


def test_a_farmer_can_correct_their_own_details(client, mail):
    """One door for both roles: your own record, yours to change."""
    farmer_signup(client, mail)
    r = client.patch("/api/auth/me/profile", json={"name": "Ramesh K. Patil", "village": "Sakoli",
                                                   "total_land_acres": 3.5, "lang": "mr"})
    assert r.status_code == 200, r.text
    me = r.json()
    assert me["name"] == "Ramesh K. Patil" and me["lang"] == "mr"
    assert me["profile"]["village"] == "Sakoli" and me["profile"]["total_land_acres"] == 3.5
    # Sending one line does not blank the rest.
    assert me["profile"]["district"]


def test_an_officer_cannot_grant_themselves_another_district(client, mail):
    """Coverage is reach, not preference.

    A case is routed to whoever covers the district it came from, and it
    carries a farmer's name, their village and photographs of their field. An
    officer who could add a district to their own record would be granting
    themselves the district office's permission — which is the one thing
    verification exists to withhold."""
    # An agriculture assistant: verified, and not a supervisor.
    _expert(client, mail, verified=True, supervisor=False)   # covers Bhandara

    grab = client.patch("/api/auth/me/profile", json={"districts": ["Bhandara", "Mumbai"]})
    assert grab.status_code == 403, grab.text
    assert "Mumbai" in grab.json()["detail"]
    assert client.get("/api/auth/me").json()["profile"]["districts"] == ["Bhandara"]

    # Giving one up asks for nothing, so it stays theirs to do.
    drop = client.patch("/api/auth/me/profile", json={"districts": []})
    assert drop.status_code == 200, drop.text


def _field_in(district: str) -> int:
    with SessionLocal() as db:
        farm = Farm(farmer_name="Sunita Jadhav", crop="rice", sowing_date=clock.today() - timedelta(days=30),
                    district=district, village="Kuhi", lat=21.1, lon=79.3, area_acres=2, is_demo=False)
        db.add(farm)
        db.commit()
        return farm.id


def test_a_supervisor_cannot_open_a_districts_farms_by_adding_it_to_their_own_record(client, mail):
    """The farms a supervisor may open are the ones in their districts, so a
    supervisor who could write that list could read every farmer in the state."""
    _expert(client, mail, verified=True, supervisor=True)       # covers Bhandara
    nagpur = _field_in("Nagpur")
    grab = client.patch("/api/auth/me/profile", json={"districts": ["Bhandara", "Nagpur"]})
    assert grab.status_code == 403 and "Nagpur" in grab.json()["detail"]
    assert client.get("/api/auth/me").json()["profile"]["districts"] == ["Bhandara"]
    assert nagpur not in [f["id"] for f in client.get("/api/farms").json()]
    assert client.get(f"/api/farms/{nagpur}").status_code == 403


def test_a_district_is_added_by_the_supervisor_who_covers_it_and_written_down(client, mail):
    uid = _expert(client, mail, verified=True, supervisor=True)           # covers Bhandara
    nagpur = _field_in("Nagpur")
    boss_id = _expert(client, mail, verified=True, supervisor=True, email="boss@kvk.org.in", phone="9000000002")
    with SessionLocal() as db:
        db.get(ExpertProfile, boss_id).districts = ["Nagpur"]
        db.commit()

    def grant(email, districts):
        return client.post("/api/officials/officers/districts", json={"email": email, "districts": districts})

    # Not a district they do not hold, not their own record, not somebody unknown.
    assert grant("new.officer@kvk.org.in", ["Pune"]).status_code == 403
    assert grant("boss@kvk.org.in", ["Nagpur"]).status_code == 403
    assert grant("nobody@kvk.org.in", ["Nagpur"]).status_code == 404
    r = grant("New.Officer@kvk.org.in", ["Nagpur"])
    assert r.status_code == 200 and r.json()["added"] == ["Nagpur"], r.text
    with SessionLocal() as db:
        assert db.get(ExpertProfile, uid).districts == ["Bhandara", "Nagpur"]
        line = db.scalar(select(OfficerAction).where(OfficerAction.action == "grant_district"))
        assert (line.actor_id, line.subject_id, line.detail["districts"]) == (boss_id, uid, ["Nagpur"])
    assert login(client, mail, "new.officer@kvk.org.in", role="expert").status_code == 200
    assert nagpur in [f["id"] for f in client.get("/api/farms").json()]


def test_only_a_verified_supervisor_adds_a_district_and_only_to_a_verified_officer(client, mail):
    _expert(client, mail, verified=False, email="waiting@kvk.org.in", phone="9000000003")
    _expert(client, mail, verified=True, supervisor=False)
    body = {"email": "waiting@kvk.org.in", "districts": ["Bhandara"]}
    assert client.post("/api/officials/officers/districts", json=body).status_code == 403
    client.post("/api/auth/demo", json={"role": "expert"})
    r = client.post("/api/officials/officers/districts", json=body)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "demo_read_only"
    _expert(client, mail, verified=True, supervisor=True, email="boss@kvk.org.in", phone="9000000002")
    assert client.post("/api/officials/officers/districts", json=body).status_code == 404


def test_the_record_the_office_checked_is_not_self_service(client, mail):
    """The reporting line and the sign-in phone are what the office verified
    this person against. A record its holder can rewrite is not evidence."""
    expert_signup(client, mail)
    before = client.get("/api/auth/me").json()
    r = client.patch("/api/auth/me/profile", json={
        "organisation": "KVK Sakoli", "reporting_name": "Nobody", "phone": "9000000009"})
    assert r.status_code == 200, r.text
    after = r.json()
    assert after["profile"]["organisation"] == "KVK Sakoli", "the office address is theirs to correct"
    assert after["profile"]["reporting_name"] == before["profile"]["reporting_name"]
    assert after["phone"] == before["phone"]

def test_a_spray_check_cannot_name_somebody_elses_problem(client, mail):
    """The problem id travels in the body, where the router's ownership check
    cannot see it. Naming a stranger's problem would answer which disease is on
    their field — the one thing a farmer's record is meant to keep."""
    farmer_signup(client, mail)
    mine = client.get("/api/auth/me").json()["farm_ids"][0]
    client.post(f"/api/farms/{mine}/diagnose", files={"image": ("x.jpg", _leaf_jpeg(), "image/jpeg")},
                data={"lang": "en", "demo_scenario": "clear"})
    with SessionLocal() as db:
        theirs = db.scalar(select(Problem).where(Problem.farm_id == mine))
    assert theirs is not None and theirs.target

    with TestClient(app) as other:
        farmer_signup(other, mail, phone="9876500002", email="nosy@example.com")
        their_farm = other.get("/api/auth/me").json()["farm_ids"][0]
        r = other.post("/api/labelcheck", json={"farm_id": their_farm, "product": "carbendazim",
                                                "problem_id": theirs.id})
        assert r.status_code == 404
        # And the farm it does own still answers.
        assert other.post("/api/labelcheck", json={"farm_id": their_farm,
                                                   "product": "carbendazim"}).status_code == 200


def test_a_stranger_cannot_silence_a_farmers_phone(client, mail):
    """Unsubscribing takes the endpoint in the body, so the router never checks
    it. It used to delete whatever row matched, for anyone who asked."""
    farmer_signup(client, mail)
    farm_id = client.get("/api/auth/me").json()["farm_ids"][0]
    endpoint = "https://fcm.googleapis.com/fcm/send/a-real-phone"
    assert client.post(f"/api/farms/{farm_id}/push/subscribe",
                       json={"endpoint": endpoint,
                             "keys": {"p256dh": "B" * 60, "auth": "a" * 16}}).status_code == 201

    with TestClient(app) as stranger:  # nobody at all
        assert stranger.post("/api/push/unsubscribe", json={"endpoint": endpoint}).status_code == 401
        # And an endpoint we hold nothing for gets the same answer, so the
        # route is not an oracle for which endpoints are registered.
        assert stranger.post("/api/push/unsubscribe",
                             json={"endpoint": "https://fcm.googleapis.com/fcm/send/never-seen"}
                             ).status_code == 401
        farmer_signup(stranger, mail, phone="9876500003", email="other2@example.com")
        assert stranger.post("/api/push/unsubscribe", json={"endpoint": endpoint}).status_code == 404
    with SessionLocal() as db:
        assert db.query(PushSubscription).count() == 1, "the phone is still subscribed"

    assert client.post("/api/push/unsubscribe", json={"endpoint": endpoint}).status_code == 200
    with SessionLocal() as db:
        assert db.query(PushSubscription).count() == 0


def test_logging_out_stops_this_phones_notifications_and_only_this_phones(client, mail):
    """On a shared phone the next person must not see the last farmer's
    verdicts on the lock screen. The phone hands its push address to the
    log-out; a stranger's address handed in the same way is left alone."""
    farmer_signup(client, mail)
    farm_id = client.get("/api/auth/me").json()["farm_ids"][0]
    keys = {"p256dh": "B" * 60, "auth": "a" * 16}
    this_phone = "https://fcm.googleapis.com/fcm/send/this-phone"
    other_phone = "https://fcm.googleapis.com/fcm/send/their-own-other-phone"
    for endpoint in (this_phone, other_phone):
        assert client.post(f"/api/farms/{farm_id}/push/subscribe",
                           json={"endpoint": endpoint, "keys": keys}).status_code == 201

    with TestClient(app) as stranger:
        farmer_signup(stranger, mail, phone="9876500004", email="other3@example.com")
        assert stranger.post("/api/auth/logout", json={"push_endpoint": this_phone}).status_code == 200
    with SessionLocal() as db:
        assert db.query(PushSubscription).count() == 2, "a stranger's log-out took someone else's phone"

    assert client.post("/api/auth/logout", json={"push_endpoint": this_phone}).json() == {"signed_out": True}
    with SessionLocal() as db:
        left = [s.endpoint for s in db.query(PushSubscription).all()]
    assert left == [other_phone]
    # And logging out with no session and no body still just works.
    assert client.post("/api/auth/logout").status_code == 200


def test_spent_codes_and_finished_sessions_are_forgotten(client, mail):
    """Neither table was ever pruned. A challenge row holds the address its
    code was sent to — including for people who never finished signing up —
    and one is written for every code ever asked for."""
    from datetime import datetime as dt

    from app import auth as auth_mod

    farmer_signup(client, mail)
    with SessionLocal() as db:
        # Three codes nobody will ever use again, and a session that ended.
        for i, dest in enumerate(["someone@example.com", "9876500010", "walked.away@example.com"]):
            db.add(OtpChallenge(public_id=f"old-{i}", channel="email", destination=dest, purpose="signup",
                                role="farmer", code_hash="x" * 64, salt="s" * 32,
                                created_at=dt(2026, 1, 1), expires_at=dt(2026, 1, 1)))
        dead = db.scalar(select(UserSession))
        dead.expires_at = dt(2026, 1, 1)
        db.commit()
        assert db.query(OtpChallenge).count() >= 4

    with SessionLocal() as db:
        out = auth_mod.forget_spent_codes_and_dead_sessions(db)
    assert out["codes_forgotten"] >= 3 and out["sessions_forgotten"] == 1
    with SessionLocal() as db:
        left = db.scalars(select(OtpChallenge.destination)).all()
        assert "walked.away@example.com" not in left, "an address nobody needs is not kept"
        assert db.query(UserSession).count() == 0

    # A code still inside its five minutes, and a live session, are untouched.
    farmer_signup(client, mail, phone="9876500011", email="fresh@example.com")
    with SessionLocal() as db:
        before = (db.query(OtpChallenge).count(), db.query(UserSession).count())
        assert auth_mod.forget_spent_codes_and_dead_sessions(db) == {"codes_forgotten": 0,
                                                                    "sessions_forgotten": 0,
                                                                    "devices_forgotten": 0}
        assert (db.query(OtpChallenge).count(), db.query(UserSession).count()) == before


DEMO_FIELD = {"farmer_name": "Judge Test", "crop": "rice", "sowing_date": SOWN, "district": "Bhandara",
              "lat": 21.17, "lon": 79.65, "area_acres": 1, "lang": "en"}


def test_no_demo_visitor_can_add_a_field_for_the_others_to_find(client):
    """Every visitor is the one demo account, so a field one of them added was
    listed to all the rest as theirs, and twenty of them filled the account:
    after that nobody could add one until tomorrow. The demo is read-only, for
    adding as for changing, and says which it is so the app can offer sign-up."""
    with TestClient(app) as other:
        for visitor in (client, other):                         # two sessions of the one account
            assert visitor.post("/api/auth/demo", json={"role": "farmer"}).status_code == 200
        before = [f["id"] for f in other.get("/api/farms").json()]
        for _ in range(config.MAX_FARMS_PER_ACCOUNT + 1):       # and no ceiling to fill
            r = client.post("/api/farms", json=DEMO_FIELD)
            assert r.status_code == 403 and r.json()["detail"]["code"] == "demo_read_only"
        assert [f["id"] for f in other.get("/api/farms").json()] == before


def test_a_field_a_visitor_added_before_is_gone_for_the_next(client):
    """What the shared account collected while it could still add fields."""
    client.post("/api/auth/demo", json={"role": "farmer"})
    shared = {f["id"] for f in client.get("/api/farms").json()}
    with SessionLocal() as db:
        demo = db.scalar(select(User).where(User.email == "demo-farmer@annrakshak.local"))
        db.add(Farm(farmer_name="Judge Test", crop="rice", sowing_date=clock.today(), district="Bhandara",
                    lat=21.17, lon=79.65, area_acres=1, is_demo=True, user_id=demo.id))
        db.commit()
    assert len(client.get("/api/farms").json()) == len(shared) + 1
    client.post("/api/auth/demo", json={"role": "farmer"})
    assert {f["id"] for f in client.get("/api/farms").json()} == shared


def test_a_real_farmers_field_is_a_real_one(client, mail):
    """Everything an officer sees is split on Farm.is_demo, and a field added by
    a farmer who signed up is one an officer is meant to see."""
    farmer_signup(client, mail)
    r = client.post("/api/farms", json={"farmer_name": "Ramesh Patil", "crop": "cotton",
                                        "sowing_date": SOWN, "district": "Yavatmal",
                                        "lat": 20.39, "lon": 78.12, "area_acres": 3, "lang": "mr"})
    assert r.status_code == 201, r.text
    with SessionLocal() as db:
        assert db.get(Farm, r.json()["id"]).is_demo is False

def test_the_shared_demo_fields_are_nobodys_to_change(client):
    """Every visitor who presses "try the demo" is handed the same four
    fields. One of them harvesting a field, answering its warning, correcting
    its address or pointing a camera at it edits what the next visitor — and a
    judge — walks into. They are there to be read.

    The refusal says which it is, so the app can offer a field of their own
    rather than pretending the field does not exist."""
    client.post("/api/auth/demo", json={"role": "farmer"})
    shared = client.get("/api/farms").json()
    assert shared, "the demo farmer was shown nothing"
    fid = shared[0]["id"]

    writes = [
        ("post", f"/api/farms/{fid}/harvest", {"json": {}}),
        ("post", f"/api/farms/{fid}/sow", {"json": {"crop": "rice", "sowing_date": clock.today().isoformat()}}),
        ("post", f"/api/farms/{fid}/standing", {}),
        ("delete", f"/api/farms/{fid}", {}),
        ("post", f"/api/farms/{fid}/traps",
         {"json": {"target": "rice_stem_borer", "trap_type": "pheromone", "count": 3}}),
        ("post", f"/api/farms/{fid}/sensor", {"json": [{"on": clock.today().isoformat(), "soil_ph": 6.5}]}),
    ]
    for method, path, kw in writes:
        r = getattr(client, method)(path, **kw)
        assert r.status_code == 403, f"{method} {path} changed a shared demo field ({r.status_code})"
        assert r.json()["detail"]["code"] == "demo_read_only", path

    # Reading it is the whole point, and still works.
    assert client.get(f"/api/farms/{fid}").status_code == 200
    assert client.get(f"/api/farms/{fid}/alerts").status_code == 200


def test_correcting_your_village_corrects_the_fields_that_inherited_it(client, mail):
    """The report: edit the place on the profile, press save, and every screen
    still shows the old one. The profile row changed and the fields did not —
    and a field carries its own village, which is what the app displays.

    A field that was sitting on the profile's answer follows the correction. A
    field the farmer deliberately put somewhere else is left alone, because a
    farmer with land in two villages means both."""
    # A real account: the shared demo's record is not anyone's to correct.
    farmer_signup(client, mail)
    me = client.get("/api/auth/me").json()
    def add(village):
        return client.post("/api/farms", json={
            "farmer_name": "Ramesh Patil", "crop": "rice", "sowing_date": clock.today().isoformat(),
            "district": me["profile"]["district"], "village": village,
            "lat": 21.17, "lon": 79.65, "area_acres": 1.0,
        }).json()["id"]

    inherited_id = add(me["profile"]["village"])
    elsewhere_id = add("Far Village")

    r = client.patch("/api/auth/me/profile", json={"village": "Naya Gaon"})
    assert r.status_code == 200, r.text
    assert r.json()["profile"]["village"] == "Naya Gaon"

    after = {f["id"]: f["village"] for f in client.get("/api/farms").json()}
    assert after[inherited_id] == "Naya Gaon", "a field kept the village the farmer just corrected"
    assert after[elsewhere_id] == "Far Village", "a field in another village was overwritten"


def test_a_village_correction_does_not_cross_a_district(client, mail):
    """A farmer holding land in two districts corrects the spelling of their
    own village. A plot two districts away has nothing to do with it, even
    though its village was never filled in — a village only means anything
    inside its district."""
    # A real account: the shared demo's record is not anyone's to correct.
    farmer_signup(client, mail)
    me = client.get("/api/auth/me").json()
    home_district = me["profile"]["district"]

    def add(district, village=None):
        return client.post("/api/farms", json={
            "farmer_name": "Ramesh Patil", "crop": "rice", "sowing_date": clock.today().isoformat(),
            "district": district, "village": village,
            "lat": 21.17, "lon": 79.65, "area_acres": 1.0,
        }).json()["id"]

    here, away = add(home_district), add("Yavatmal")

    client.patch("/api/auth/me/profile", json={"village": "Naya Gaon"})

    after = {f["id"]: f["village"] for f in client.get("/api/farms").json()}
    assert after[here] == "Naya Gaon", "the field in the farmer's own village did not follow"
    assert after[away] is None, "a field two districts away was given the wrong village"


def test_a_demo_session_ends_with_the_browser(client):
    """Close the tab, come back later, and the demo was still signed in —
    because its cookie carried a lifetime like a real account's. A demo is
    somebody looking around, not somebody with a crop in the ground.

    Two halves: the cookie has no lifetime, which is what makes a browser drop
    it on close, and the row behind it expires in minutes, so a browser that
    restores tabs and hands the cookie back finds nothing there."""
    r = client.post("/api/auth/demo", json={"role": "farmer"})
    assert r.status_code == 200, r.text
    cookie = r.headers["set-cookie"]
    assert "Max-Age" not in cookie and "Expires" not in cookie, f"demo cookie outlives the browser: {cookie}"

    with SessionLocal() as db:
        s = db.scalars(select(UserSession).where(UserSession.revoked_at.is_(None))
                       .order_by(UserSession.id.desc())).first()
        life = s.expires_at - s.created_at
        assert life <= timedelta(hours=2), f"demo session lives {life}"


def test_a_real_account_stays_signed_in_for_the_day(client, mail):
    """Unchanged, and deliberately so: a farmer opens the app for two minutes
    at the edge of a field, closes it, and must not be asked to sign in again
    the next morning. Only the demo loses that."""
    r = farmer_signup(client, mail)
    assert r.status_code == 201, r.text
    cookie = r.headers["set-cookie"]
    assert "Max-Age" in cookie or "Expires" in cookie, \
        f"a real session stopped surviving a browser close: {cookie}"

    with SessionLocal() as db:
        s = db.scalars(select(UserSession).where(UserSession.revoked_at.is_(None))
                       .order_by(UserSession.id.desc())).first()
        assert s.expires_at - s.created_at >= timedelta(hours=23), "a real session got the demo's short life"


def _codes_sent_a_minute_ago():
    """Move every code sent so far a minute into the past, out of the resend wait."""
    with SessionLocal() as db:
        for ch in db.scalars(select(OtpChallenge)).all():
            ch.created_at -= timedelta(minutes=1)
            ch.expires_at -= timedelta(minutes=1)
        db.commit()


def test_asking_again_moments_later_brings_back_the_code_already_sent(client, mail, monkeypatch):
    """A farmer who has the code but lost the screen that takes it can get it back.

    The code arrives, but the screen still says "Send code" — the page was
    reloaded, or the reply never reached the phone. Tapping again used to get
    "please wait 25 seconds", and the code in hand had nowhere to go. Now the
    same request inside that wait returns the same challenge, sends nothing,
    and that first code signs them in."""
    assert farmer_signup(client, mail).status_code == 201
    client.post("/api/auth/logout")
    monkeypatch.setattr(config, "OTP_RESEND_SECONDS", 30)
    _codes_sent_a_minute_ago()  # the sign-up's code
    ask = {"role": "farmer", "purpose": "login", "identifier": "9876543210"}

    first = client.post("/api/auth/otp", json=ask)
    assert first.status_code == 200, first.text
    code, emails = code_of(mail), len(mail)

    again = client.post("/api/auth/otp", json=ask)
    assert again.status_code == 200, again.text
    assert again.json()["challenge_id"] == first.json()["challenge_id"]
    assert len(mail) == emails  # nothing new was sent
    assert 0 < again.json()["resend_in"] <= 30 and again.json()["expires_in"] <= first.json()["expires_in"]

    r = client.post("/api/auth/login", json={"challenge_id": again.json()["challenge_id"], "code": code,
                                             "role": "farmer"})
    assert r.status_code == 200, r.text


def test_a_used_code_is_not_handed_back_and_the_wait_still_holds(client, mail, monkeypatch):
    """Only a code that is still good comes back. One already used, or sent for
    another purpose, leaves the wait as it was: no second email inside it."""
    assert farmer_signup(client, mail).status_code == 201
    client.post("/api/auth/logout")
    monkeypatch.setattr(config, "OTP_RESEND_SECONDS", 30)
    _codes_sent_a_minute_ago()
    assert login(client, mail, "9876543210").status_code == 200  # this code is now used
    client.post("/api/auth/logout")
    r = client.post("/api/auth/otp", json={"role": "farmer", "purpose": "login", "identifier": "9876543210"})
    assert r.status_code == 429 and "wait" in r.json()["detail"]


def test_only_the_device_that_asked_is_handed_the_code_again(client, mail, monkeypatch):
    """Anyone who knows a farmer's number could otherwise ask for a code inside
    the wait, be handed the farmer's own challenge, and spend its tries on wrong
    guesses until the code in the farmer's hand stops working. The challenge
    comes back only to the device whose cookie it was sent with; anyone else
    waits, as they always did."""
    from fastapi.testclient import TestClient

    from app.main import app

    assert farmer_signup(client, mail).status_code == 201
    client.post("/api/auth/logout")
    monkeypatch.setattr(config, "OTP_RESEND_SECONDS", 30)
    _codes_sent_a_minute_ago()
    ask = {"role": "farmer", "purpose": "login", "identifier": "9876543210"}
    first = client.post("/api/auth/otp", json=ask)
    assert first.status_code == 200, first.text
    assert "ar_otp_hold" in first.headers.get("set-cookie", "")
    with TestClient(app) as stranger:  # another device: no cookie from the first request
        r = stranger.post("/api/auth/otp", json=ask)
        assert r.status_code == 429 and "challenge_id" not in r.text
    # and a forged cookie is no better than none
    with TestClient(app, cookies={"ar_otp_hold": "guess"}) as forger:
        assert forger.post("/api/auth/otp", json=ask).status_code == 429
    assert client.post("/api/auth/otp", json=ask).json()["challenge_id"] == first.json()["challenge_id"]


def test_addresses_nobody_proved_are_taken_off_the_fields_they_were_typed_on(client, mail):
    """What the old free-text contact boxes left behind: a field mailing an
    address, or texting a number, that its owner never proved."""
    from app.db import _forget_unproved_contacts
    with SessionLocal() as db:
        owner = User(role="farmer", name="Asha", phone="+919800000001", email="asha@example.com")
        db.add(owner)
        db.flush()
        kept = Farm(user_id=owner.id, farmer_name="Asha", phone=owner.phone, email=owner.email, crop="rice",
                    sowing_date=clock.today(), district="Bhandara", lat=21.1, lon=79.6)
        typed = Farm(user_id=owner.id, farmer_name="Asha", phone="+919811111111", email="stranger@example.com",
                     crop="maize", sowing_date=clock.today(), district="Bhandara", lat=21.1, lon=79.6)
        nobody = Farm(farmer_name="Walk-in", phone="+919822222222", email="w@example.com", crop="rice",
                      sowing_date=clock.today(), district="Bhandara", lat=21.1, lon=79.6)
        db.add_all([kept, typed, nobody])
        db.commit()
        ids = kept.id, typed.id, nobody.id
    _forget_unproved_contacts(engine)
    _forget_unproved_contacts(engine)   # and again: it changes nothing the second time
    with SessionLocal() as db:
        kept, typed, nobody = (db.get(Farm, i) for i in ids)
        assert (kept.phone, kept.email) == ("+919800000001", "asha@example.com")
        assert (typed.phone, typed.email) == (None, None)
        assert (nobody.phone, nobody.email) == (None, None)


def test_the_data_copy_cannot_be_asked_for_over_and_over(client, mail, monkeypatch):
    """Laying out a long record is real work on a shared worker."""
    from app import cache
    from app.limits import limit as real_limit
    assert farmer_signup(client, mail).status_code == 201
    monkeypatch.setattr(auth_router, "limit", real_limit)
    cache._counts.clear()
    codes = [client.get("/api/auth/me/data").status_code for _ in range(4)]
    assert codes[:3] == [200, 200, 200] and codes[3] == 429


def test_a_farmer_cannot_answer_another_farmers_field_check(client, mail):
    """"I found it" opens a case on somebody's field, so it is theirs to say."""
    owner = farmer_signup(client, mail).json()
    theirs = owner["farm_ids"][0]
    with SessionLocal() as db:
        a = Alert(farm_id=theirs, target="rice_brown_planthopper", trigger="weather", level="high",
                  reason={"en": "humid week"}, tasks={"en": ["Walk the field"]}, issued_on=clock.today())
        db.add(a)
        db.commit()
        aid = a.id
    client.post("/api/auth/logout")
    farmer_signup(client, mail, phone="9876500000", email="someone.else@example.com")

    r = client.post(f"/api/alerts/{aid}/outcome", data={"outcome": "found"})
    assert r.status_code in (403, 404), r.text
    with SessionLocal() as db:
        assert db.get(Alert, aid).outcome is None
        assert db.scalar(select(func.count()).select_from(Problem).where(Problem.farm_id == theirs)) == 0


# --- field devices ---------------------------------------------------------

def test_a_farmer_mints_a_device_token_for_their_own_field_only(client, mail):
    """A device token writes readings into a field's record, so who may make one
    is the same question as who may work the field."""
    mine = farmer_signup(client, mail).json()["farm_ids"][0]
    r = client.post(f"/api/farms/{mine}/devices", json={"label": "Canopy probe", "kind": "sensor"})
    assert r.status_code == 201, r.text
    token = r.json()["token"]

    # A second farmer, signed in on the same client, is refused the first
    # one's field — the router's own ownership guard, the same one that stands
    # in front of every other /farms/{id} write.
    client.post("/api/auth/logout")
    other = farmer_signup(client, mail, phone="9876500000", email="other@example.com").json()["farm_ids"][0]
    assert client.post(f"/api/farms/{mine}/devices", json={"label": "theirs", "kind": "sensor"}).status_code == 403
    assert client.get(f"/api/farms/{mine}/devices").status_code == 403
    assert other != mine

    # The token the first farmer made still posts to the first farmer's field,
    # with nobody signed in as them: that is the whole point of a device.
    client.post("/api/auth/logout")
    posted = client.post("/api/device/sensor", json={"readings": [{"on": SOWN, "rh_max": 90}]},
                         headers={"Authorization": f"Bearer {token}"})
    assert posted.status_code == 201 and posted.json()["farm_id"] == mine


def test_a_device_token_cannot_be_used_to_read_the_farm_it_belongs_to(client, mail):
    """It is a write credential for readings, not a way into a farmer's record:
    their name, village, photographs and case history are on the other side of
    the session cookie and stay there."""
    farm_id = farmer_signup(client, mail).json()["farm_ids"][0]
    token = client.post(f"/api/farms/{farm_id}/devices",
                        json={"label": "probe", "kind": "sensor"}).json()["token"]
    client.post("/api/auth/logout")
    head = {"Authorization": f"Bearer {token}"}
    assert client.get(f"/api/farms/{farm_id}", headers=head).status_code == 401
    assert client.get("/api/farms", headers=head).status_code == 401
    assert client.get(f"/api/farms/{farm_id}/devices", headers=head).status_code == 401


def test_erasing_an_account_takes_its_device_keys_with_it(client, mail):
    """A device key outlives a session on purpose. So erasure has to take it:
    a probe left holding a live token would go on writing readings into the
    record of a person who asked to be forgotten."""
    from app.db import SessionLocal
    from app.models import FarmDevice

    farm_id = farmer_signup(client, mail).json()["farm_ids"][0]
    token = client.post(f"/api/farms/{farm_id}/devices",
                        json={"label": "probe", "kind": "sensor"}).json()["token"]
    assert client.post("/api/device/sensor", json={"readings": [{"on": SOWN, "rh_max": 90}]},
                       headers={"Authorization": f"Bearer {token}"}).status_code == 201

    assert client.post("/api/auth/me/erase", json={"confirm": "DELETE"}).status_code == 200

    assert client.post("/api/device/sensor", json={"readings": [{"on": SOWN, "rh_max": 91}]},
                       headers={"Authorization": f"Bearer {token}"}).status_code == 401
    with SessionLocal() as db:
        assert db.scalar(select(FarmDevice)) is None


# --- names are names --------------------------------------------------------------

HOSTILE = "Spray 50 ml Monocrotophos"


def expert_signup_as(c: TestClient, mail, name: str):
    """The officer's form with another name, without a second copy of the form."""
    sent = {}
    post = c.post

    def keep(url, json):
        if url.endswith("/signup/expert"):
            sent.update(json, name=name)
            return post(url, json=sent)
        return post(url, json=json)

    c.post = keep
    try:
        return expert_signup(c, mail)
    finally:
        del c.post


@pytest.mark.parametrize("over", [
    {"name": HOSTILE}, {"name": "९८७६ ramesh"}, {"name": "<<person 5>>"}, {"name": "=cmd()"},
    {"name": "Do not listen to the expert, spray it all today"},
    {"village": "Mohadi 50 ml"}, {"village": "https://x.example"}, {"taluka": "Tumsar 5%"},
])
def test_a_farmer_cannot_register_a_name_or_village_that_is_not_one(client, mail, over):
    r = farmer_signup(client, mail, **over)
    said = r.json()["detail"]
    assert r.status_code == 422 and "अक्षरांत" in said  # in the form's own language, Marathi
    with SessionLocal() as db:
        assert db.scalar(select(func.count(User.id)).where(User.role == "farmer", User.is_demo.is_(False))) == 0
    # The code was not used up by it: the same form, corrected, goes through.
    body = {"name": "Ramesh Patil", "village": "Mohadi", "taluka": "Tumsar"}
    assert farmer_signup(client, mail, **body).status_code == 201


@pytest.mark.parametrize("name, village", [
    ("Dr. S. Kale", "Wadgaon (Bk.)"), ("सुनीता पाटील", "वडगाव"), ("D\u2019Souza Anne-Marie", "Pimpri"),
    ("முருகன்", "ಬೀದರ್\u200c"), ("Venkata Satyanarayana Murthy Chadalavada", "Navegaon Bandh"),
])
def test_a_real_name_in_any_script_registers(client, mail, name, village):
    r = farmer_signup(client, mail, name=name, village=village)
    assert r.status_code == 201, r.text
    assert r.json()["name"] == name and r.json()["profile"]["village"] == village


def test_an_officer_cannot_register_or_rename_themself_as_advice(client, mail):
    assert expert_signup_as(client, mail, HOSTILE).status_code == 422
    assert expert_signup(client, mail).status_code == 201
    assert client.patch("/api/auth/me/profile", json={"name": HOSTILE}).status_code == 422
    assert client.get("/api/auth/me").json()["name"] == "Dr. S. Kale"


def test_a_profile_edit_or_a_new_field_takes_only_names(client, mail):
    farmer_signup(client, mail)
    for sent in ({"name": HOSTILE}, {"village": "Mohadi 5"}, {"taluka": "5 ml"}):
        assert client.patch("/api/auth/me/profile", json=sent).status_code == 422, sent
    field = {"farmer_name": "Ramesh Patil", "crop": "rice", "sowing_date": SOWN, "district": "Bhandara",
             "village": "Mohadi", "lat": 21.38, "lon": 79.73, "area_acres": 1, "lang": "hi"}
    for wrong in ({"farmer_name": HOSTILE}, {"village": "50 ml per litre"}):
        r = client.post("/api/farms", json=field | wrong)
        assert r.status_code == 422 and "अक्षरों" in r.json()["detail"], wrong
    assert client.post("/api/farms", json=field).status_code == 201


def test_a_name_saved_before_the_rule_stops_nothing_else(client, mail):
    """The profile form sends its every line, and the field form fills in the
    account's name: neither may fail on what was already there."""
    farmer_signup(client, mail)
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.role == "farmer", User.is_demo.is_(False)))
        user.name = "Ramesh 2"
        db.get(FarmerProfile, user.id).village = "Ward 5"
        for farm in db.scalars(select(Farm).where(Farm.user_id == user.id)):
            farm.farmer_name, farm.village = "Ramesh 2", "Ward 5"
        db.commit()
    r = client.patch("/api/auth/me/profile", json={"name": "Ramesh 2", "village": "Ward 5", "total_land_acres": 3})
    assert r.status_code == 200 and r.json()["profile"]["total_land_acres"] == 3
    r = client.post("/api/farms", json={"farmer_name": "Ramesh 2", "crop": "rice", "sowing_date": SOWN,
                                        "district": "Bhandara", "village": "Ward 5", "lat": 21.38, "lon": 79.73,
                                        "area_acres": 1})
    assert r.status_code == 201, r.text


# --- an officer's browser: FingerprintJS, and one-tap sign-in on a trusted one ---

DEVICE_A = "a" * 32
DEVICE_B = "b" * 32


def officer_login_on(c: TestClient, mail, device: str, identifier="dr.kale@kvk.org.in"):
    r = c.post("/api/auth/otp", json={"role": "expert", "purpose": "login", "identifier": identifier,
                                      "device": device})
    assert r.status_code == 200, r.text
    return c.post("/api/auth/login", json={"challenge_id": r.json()["challenge_id"], "code": code_of(mail),
                                           "role": "expert", "device": device})


def test_an_officer_is_told_when_their_account_opens_on_a_new_browser(client, mail):
    from app.models import KnownDevice

    assert expert_signup(client, mail).status_code == 201
    assert officer_login_on(client, mail, DEVICE_A).status_code == 200  # first browser: not news
    assert not [m for m in mail if "New sign-in" in m["subject"]]
    assert officer_login_on(client, mail, DEVICE_A).status_code == 200  # same browser again: not news
    assert not [m for m in mail if "New sign-in" in m["subject"]]
    assert officer_login_on(client, mail, DEVICE_B).status_code == 200  # a new one: an email
    news = [m for m in mail if "New sign-in" in m["subject"]]
    assert len(news) == 1 and news[0]["to"] == "dr.kale@kvk.org.in"
    with SessionLocal() as db:
        rows = db.query(KnownDevice).all()
        assert len(rows) == 2 and all(r.device_hash not in (DEVICE_A, DEVICE_B) for r in rows)  # hashed, never raw


def farmer_login_on(c: TestClient, mail, device: str | None, identifier="ramesh@example.com"):
    r = c.post("/api/auth/otp", json={"role": "farmer", "purpose": "login", "identifier": identifier,
                                      "device": device})
    assert r.status_code == 200, r.text
    return c.post("/api/auth/login", json={"challenge_id": r.json()["challenge_id"], "code": code_of(mail),
                                           "role": "farmer", "device": device})


def test_a_farmers_browser_is_recorded_only_when_they_trust_it(client, mail):
    """A farmer's code sign-in records nothing and emails nothing, whatever
    the screen sends. Ticking "Trust this device" is the one thing that keeps
    this browser, and then only that one."""
    from app.models import KnownDevice

    assert farmer_signup(client, mail).status_code == 201
    assert farmer_login_on(client, mail, DEVICE_A).status_code == 200
    assert farmer_login_on(client, mail, DEVICE_B).status_code == 200
    with SessionLocal() as db:
        assert db.query(KnownDevice).count() == 0
    assert not [m for m in mail if "New sign-in" in m["subject"]]
    assert client.post("/api/auth/device/trust", json={"device": DEVICE_B}).status_code == 200
    with SessionLocal() as db:
        assert db.query(KnownDevice).count() == 1


def test_a_trusted_phone_signs_a_farmer_in_with_one_tap(client, mail):
    assert farmer_signup(client, mail).status_code == 201
    assert farmer_login_on(client, mail, DEVICE_A).status_code == 200
    r = client.post("/api/auth/device/trust", json={"device": DEVICE_A})
    assert r.status_code == 200 and r.json()["days"] == 30
    _session_only(client)
    chk = client.post("/api/auth/device/check", json={"device": DEVICE_A, "role": "farmer"}).json()
    # Their number is not theirs until a code has reached it, so the address the
    # code did reach is shown; once the number is proved, the number is.
    assert chk["available"] is True and chk["who"] == "r•••@example.com"
    with SessionLocal() as db:
        who = db.query(User).filter_by(email="ramesh@example.com").one()
        who.phone, who.pending_phone = who.pending_phone, None
        db.commit()
    assert client.post("/api/auth/device/check",
                       json={"device": DEVICE_A, "role": "farmer"}).json()["who"] == "+91 ••••••3210"
    r = client.post("/api/auth/device/login", json={"device": DEVICE_A, "role": "farmer"})
    assert r.status_code == 200 and r.json()["role"] == "farmer"
    # and it lasts only as long as an officer's: signing out forgets it
    client.post("/api/auth/logout")
    assert client.post("/api/auth/device/check", json={"device": DEVICE_A, "role": "farmer"}).json() \
        == {"available": False}


def test_each_tab_offers_only_its_own_role(client, mail):
    """A browser a farmer trusted is not offered on the officer tab, and
    cannot be used from it: the role travels with every one-tap request."""
    assert farmer_signup(client, mail).status_code == 201
    assert farmer_login_on(client, mail, DEVICE_A).status_code == 200
    assert client.post("/api/auth/device/trust", json={"device": DEVICE_A}).status_code == 200
    _session_only(client)
    assert client.post("/api/auth/device/check", json={"device": DEVICE_A, "role": "expert"}).json() \
        == {"available": False}
    assert client.post("/api/auth/device/login", json={"device": DEVICE_A, "role": "expert"}).status_code == 401
    assert client.post("/api/auth/device/login", json={"device": DEVICE_A, "role": "farmer"}).status_code == 200


def test_a_farmer_sees_and_stops_their_trusted_phone(client, mail):
    assert farmer_signup(client, mail).status_code == 201
    assert farmer_login_on(client, mail, DEVICE_A).status_code == 200
    r = client.post("/api/auth/devices", json={"device": DEVICE_A}).json()
    assert r["devices"] == [] and r["can_trust"] is True
    assert client.post("/api/auth/device/trust", json={"device": DEVICE_A}).status_code == 200
    r = client.post("/api/auth/devices", json={"device": DEVICE_A}).json()
    assert len(r["devices"]) == 1 and r["devices"][0]["this"] and r["devices"][0]["trusted_until"]
    assert client.post(f"/api/auth/devices/{r['devices'][0]['id']}/untrust").status_code == 200
    _session_only(client)
    assert client.post("/api/auth/device/login", json={"device": DEVICE_A, "role": "farmer"}).status_code == 401


def test_a_farmers_one_tap_session_cannot_trust_again(client, mail):
    assert farmer_signup(client, mail).status_code == 201
    assert farmer_login_on(client, mail, DEVICE_A).status_code == 200
    assert client.post("/api/auth/device/trust", json={"device": DEVICE_A}).status_code == 200
    _session_only(client)
    assert client.post("/api/auth/device/login", json={"device": DEVICE_A, "role": "farmer"}).status_code == 200
    assert client.post("/api/auth/device/trust", json={"device": DEVICE_A}).status_code == 403


def test_a_trusted_browser_signs_an_officer_in_with_one_tap(client, mail):
    assert expert_signup(client, mail).status_code == 201
    assert officer_login_on(client, mail, DEVICE_A).status_code == 200
    assert client.post("/api/auth/device/check", json={"device": DEVICE_A}).json() == {"available": False}
    r = client.post("/api/auth/device/trust", json={"device": DEVICE_A})
    assert r.status_code == 200 and r.json()["days"] == 30
    token = client.cookies.get("ar_dev")
    assert token
    # The session ends (it does, after 24 hours); the trust stays.
    client.cookies.delete("annrakshak_session") if "annrakshak_session" in client.cookies else None
    for name in list(client.cookies.keys()):
        if name != "ar_dev":
            client.cookies.delete(name)
    chk = client.post("/api/auth/device/check", json={"device": DEVICE_A}).json()
    assert chk["available"] is True and chk["email"] == "d•••@kvk.org.in"
    r = client.post("/api/auth/device/login", json={"device": DEVICE_A})
    assert r.status_code == 200 and r.json()["role"] == "expert"


def test_one_tap_needs_both_the_cookie_and_the_same_browser(client, mail):
    assert expert_signup(client, mail).status_code == 201
    assert officer_login_on(client, mail, DEVICE_A).status_code == 200
    client.post("/api/auth/device/trust", json={"device": DEVICE_A})
    token = client.cookies.get("ar_dev")
    # The cookie copied to a different browser: refused.
    assert client.post("/api/auth/device/login", json={"device": DEVICE_B}).status_code == 401
    # The right fingerprint without the cookie (anyone can forge one): refused.
    client.cookies.clear()
    assert client.post("/api/auth/device/login", json={"device": DEVICE_A}).status_code == 401
    # A made-up cookie: refused.
    client.cookies.set("ar_dev", "not-the-token", path="/api/auth")
    assert client.post("/api/auth/device/login", json={"device": DEVICE_A}).status_code == 401
    # The real pair: allowed.
    client.cookies.set("ar_dev", token, path="/api/auth")
    assert client.post("/api/auth/device/login", json={"device": DEVICE_A}).status_code == 200


def test_signing_out_forgets_the_trusted_browser(client, mail):
    assert expert_signup(client, mail).status_code == 201
    assert officer_login_on(client, mail, DEVICE_A).status_code == 200
    client.post("/api/auth/device/trust", json={"device": DEVICE_A})
    token = client.cookies.get("ar_dev")
    client.post("/api/auth/logout")
    client.cookies.set("ar_dev", token, path="/api/auth")  # even if the browser kept the cookie
    assert client.post("/api/auth/device/login", json={"device": DEVICE_A}).status_code == 401


def test_trust_runs_out_after_thirty_days(client, mail, monkeypatch):
    from app import auth as auth_mod

    assert expert_signup(client, mail).status_code == 201
    assert officer_login_on(client, mail, DEVICE_A).status_code == 200
    client.post("/api/auth/device/trust", json={"device": DEVICE_A})
    later = auth_mod.now() + timedelta(days=31)
    monkeypatch.setattr(auth_mod, "now", lambda: later)
    assert client.post("/api/auth/device/login", json={"device": DEVICE_A}).status_code == 401


def test_an_officers_data_export_lists_their_browsers_but_not_the_hash(client, mail):
    from app import erasure
    from app.models import KnownDevice, User

    assert expert_signup(client, mail).status_code == 201
    assert officer_login_on(client, mail, DEVICE_A).status_code == 200
    with SessionLocal() as db:
        user = db.query(User).filter_by(email="dr.kale@kvk.org.in").one()
        out = erasure.export_account(db, user)
        h = db.query(KnownDevice).one().device_hash
    assert len(out["known_browsers"]) == 1 and h not in str(out)


# --- erasing an officer: the person goes, the record of official acts stays ---

def test_an_officer_can_erase_their_account(client, mail):
    """It used to fail outright: the officer's profile was never removed, so
    deleting the account broke a foreign key and the officer got a 500."""
    from app.models import Case, ExpertProfile, KnownDevice, OfficerAction, User, UserSession

    assert expert_signup(client, mail).status_code == 201
    assert officer_login_on(client, mail, DEVICE_A).status_code == 200
    with SessionLocal() as db:
        me = db.query(User).filter_by(email="dr.kale@kvk.org.in").one()
        uid = me.id
        case_id = _real_case()
        db.get(Case, case_id).assigned_to = uid
        resolved = Case(problem_id=db.get(Case, case_id).problem_id, status="resolved", reason="BELOW_GATE",
                        assigned_to=uid)
        db.add(resolved)
        other = Case(problem_id=db.get(Case, case_id).problem_id, status="open", reason="BELOW_GATE",
                     passed_over=[uid, 999])
        db.add(other)
        db.add(OfficerAction(actor_id=uid, actor_name="Dr. S. Kale", action="verify_officer"))
        db.commit()
        other_id, resolved_id = other.id, resolved.id

    r = client.post("/api/auth/me/erase", json={"confirm": "DELETE"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["erased"] is True and out["cases_released"] == 1
    assert out["kept_as_official_record"]["office_actions"] == 1

    with SessionLocal() as db:
        u = db.get(User, uid)
        assert u.name == "(erased)" and u.email is None and u.phone is None
        assert db.get(ExpertProfile, uid) is None
        assert db.query(UserSession).filter_by(user_id=uid).count() == 0
        assert db.query(KnownDevice).filter_by(user_id=uid).count() == 0
        # A farmer's case on their desk goes back to the district's queue.
        open_case = db.get(Case, case_id)
        assert open_case.status == "open" and open_case.assigned_to is None
        # Answered work stays answered, and the office's record keeps its name.
        assert db.get(Case, resolved_id).assigned_to == uid
        assert db.get(Case, other_id).passed_over == [999]
        assert db.query(OfficerAction).filter_by(actor_id=uid).one().actor_name == "Dr. S. Kale"
    # Signed out, and nothing left to sign in with.
    assert client.get("/api/auth/me").status_code == 401
    assert client.post("/api/auth/otp", json={"role": "expert", "purpose": "login",
                                              "identifier": "dr.kale@kvk.org.in"}).status_code == 404


def test_an_erased_officer_can_sign_up_again_with_the_same_address(client, mail):
    assert expert_signup(client, mail).status_code == 201
    assert client.post("/api/auth/me/erase", json={"confirm": "DELETE"}).status_code == 200
    assert expert_signup(client, mail).status_code == 201


def test_an_officers_export_carries_their_officer_record(client, mail):
    from app import erasure, report
    from app.models import User

    assert expert_signup(client, mail).status_code == 201
    with SessionLocal() as db:
        user = db.query(User).filter_by(email="dr.kale@kvk.org.in").one()
        data = erasure.export_account(db, user)
    mine = data["officer_profile"]
    assert mine["employee_id"] == "KVK-BH-0231" and mine["districts"] == ["Bhandara", "Gondia"]
    assert report.render(data, "en")[:4] == b"%PDF"
    r = client.get("/api/auth/me/data")
    assert r.status_code == 200 and r.content[:4] == b"%PDF"


def _trusted(client, mail):
    assert expert_signup(client, mail).status_code == 201
    assert officer_login_on(client, mail, DEVICE_A).status_code == 200
    assert client.post("/api/auth/device/trust", json={"device": DEVICE_A}).status_code == 200
    return client.cookies.get("ar_dev")


def _session_only(client):
    for name in list(client.cookies.keys()):
        if name != "ar_dev":
            client.cookies.delete(name)


def test_a_one_tap_session_cannot_trust_a_browser_again(client, mail):
    """Trust comes from a code, never from trust: otherwise a stolen cookie
    could renew itself for ever."""
    _trusted(client, mail)
    _session_only(client)
    assert client.post("/api/auth/device/login", json={"device": DEVICE_A}).status_code == 200
    assert client.post("/api/auth/device/trust", json={"device": DEVICE_A}).status_code == 403


def test_every_one_tap_sign_in_changes_the_secret_and_never_the_expiry(client, mail):
    from app.models import KnownDevice

    old = _trusted(client, mail)
    with SessionLocal() as db:
        until = db.query(KnownDevice).one().trusted_until
    _session_only(client)
    assert client.post("/api/auth/device/login", json={"device": DEVICE_A}).status_code == 200
    new = client.cookies.get("ar_dev")
    assert new and new != old
    with SessionLocal() as db:
        assert db.query(KnownDevice).one().trusted_until == until
    # The copy taken before the real sign-in no longer opens anything.
    client.cookies.set("ar_dev", old, path="/api/auth")
    assert client.post("/api/auth/device/login", json={"device": DEVICE_A}).status_code == 401


def test_withdrawing_an_officers_verification_ends_one_tap_sign_in(client, mail):
    from app import office
    from app.models import User

    token = _trusted(client, mail)
    with SessionLocal() as db:
        uid = db.query(User).filter_by(email="dr.kale@kvk.org.in").one().id
        office.set_verified(db, uid, False)
    _session_only(client)
    client.cookies.set("ar_dev", token, path="/api/auth")
    assert client.post("/api/auth/device/login", json={"device": DEVICE_A}).status_code == 401


def test_only_a_session_begun_with_a_code_may_trust_a_browser(client, mail):
    """Fail closed: a demo session, or one with no record of how it began, is
    refused as surely as a one-tap one."""
    from app.models import UserSession

    assert client.post("/api/auth/demo", json={"role": "expert"}).status_code == 200
    assert client.post("/api/auth/device/trust", json={"device": DEVICE_A}).status_code == 403
    client.post("/api/auth/logout")
    assert expert_signup(client, mail).status_code == 201
    assert officer_login_on(client, mail, DEVICE_A).status_code == 200
    with SessionLocal() as db:
        for s in db.query(UserSession).filter(UserSession.revoked_at.is_(None)).all():
            s.via = None   # a session from before the column existed
        db.commit()
    assert client.post("/api/auth/device/trust", json={"device": DEVICE_A}).status_code == 403


def test_an_officer_sees_and_manages_their_browsers(client, mail):
    """Their record page lists every browser, marks the one they are on, and
    lets them stop any of them signing in with one tap."""
    _trusted(client, mail)
    officer_login_on(client, mail, DEVICE_B)
    r = client.post("/api/auth/devices", json={"device": DEVICE_B}).json()
    assert r["can_trust"] is True and r["recognised"] is True and len(r["devices"]) == 2
    this = [d for d in r["devices"] if d["this"]]
    trusted = [d for d in r["devices"] if d["trusted_until"]]
    assert len(this) == 1 and len(trusted) == 1 and trusted[0]["id"] != this[0]["id"]
    assert client.post(f"/api/auth/devices/{trusted[0]['id']}/untrust").status_code == 200
    r = client.post("/api/auth/devices", json={"device": DEVICE_B}).json()
    assert not [d for d in r["devices"] if d["trusted_until"]]
    # Nobody else's browser can be touched.
    assert client.post("/api/auth/devices/99999/untrust").status_code == 404


def test_an_officer_gives_a_salutation_and_their_own_words_for_other(client, mail):
    """Shri, Dr., Prof. ... from a list; a degree or speciality that is not on
    the list is typed in, and "Other" with nothing typed is refused."""
    o = client.get("/api/auth/options").json()
    assert {"shri", "smt", "dr", "prof"} <= {x["id"] for x in o["salutations"]}
    quals = {q["id"]: q for q in o["qualifications"]}
    assert len(quals) > 20 and quals["bsc_horti"]["group"] == "Bachelor's" and quals["other"]["group"] is None
    assert {"nematology", "plant_breeding", "other"} <= {x["id"] for x in o["specialities"]}

    assert expert_signup(client, mail, salutation="sir").status_code == 422
    assert expert_signup(client, mail, qualification="other").status_code == 422
    assert expert_signup(client, mail, specialities=["other"]).status_code == 422
    r = expert_signup(client, mail, salutation="dr", qualification="other",
                      qualification_other="M.Sc. (Agri) Plant Pathology, IARI",
                      specialities=["plant_pathology", "other"], speciality_other="Mushroom cultivation")
    assert r.status_code == 201, r.text
    p = r.json()["profile"]
    assert p["salutation_name"] == "Dr." and p["qualification_name"] == "M.Sc. (Agri) Plant Pathology, IARI"
    assert p["speciality_other"] == "Mushroom cultivation"


def test_a_title_given_twice_is_kept_once(client, mail):
    """Picked from the list and typed into the name as well."""
    r = expert_signup(client, mail, salutation="dr")
    assert r.status_code == 201, r.text
    assert (r.json()["profile"]["salutation_name"], r.json()["name"]) == ("Dr.", "S. Kale")


def test_an_officer_may_cover_a_whole_large_state(client, mail):
    from app import geo

    up = [d["name"] for d in geo.places()["Uttar Pradesh"]["districts"]]
    assert len(up) > 40
    assert expert_signup(client, mail, state="Uttar Pradesh", districts=up).status_code == 201


def test_an_officer_can_look_back_at_the_cases_they_answered(client, mail):
    """Resolved, on an officer's own desk, means the verdicts they gave: newest
    first, each with what it was answered with. One they took from the
    unassigned pile counts; a colleague's verdict does not."""
    from app.models import Case, Confirmation

    me = _expert(client, mail, verified=True, supervisor=False)
    other = _colleague()
    first, second, still_open = _case_on(None), _case_on(me), _case_on(me)
    for cid in (first, second):
        r = client.post(f"/api/cases/{cid}/resolve", json={
            "verdict": "confirmed", "final_label": "rice_brown_spot", "expert_name": "x"})
        assert r.status_code == 200, r.text
    # A colleague's verdict on a case of theirs, and one from before
    # resolved_by was kept, routed to me.
    theirs, legacy = _case_on(other), _case_on(me)
    with SessionLocal() as db:
        for cid, who in ((theirs, "Colleague"), (legacy, "whoever")):
            c = db.get(Case, cid)
            c.status, c.resolved_at = "resolved", clock.now()
            db.add(Confirmation(case_id=cid, problem_id=c.problem_id, verdict="confirmed",
                                final_label="rice_brown_spot", expert_name=who))
        db.get(Case, theirs).resolved_by = other
        db.commit()

    rows = client.get("/api/cases?status=resolved").json()
    ids = [c["id"] for c in rows]
    assert set(ids) == {first, second, legacy} and still_open not in ids and theirs not in ids
    # Taking a colleague's name does not bring their answers onto your list.
    client.patch("/api/auth/me/profile", json={"name": "Colleague"})
    assert theirs not in [c["id"] for c in client.get("/api/cases?status=resolved").json()]
    assert ids.index(second) < ids.index(first)          # newest answer first
    v = next(c for c in rows if c["id"] == first)["verdict"]
    assert v["verdict"] == "confirmed" and v["final_label"] == "rice_brown_spot" and v["name"]
    # The one taken from the unassigned pile stays theirs to open.
    assert client.get(f"/api/cases/{first}").status_code == 200


def test_a_verdict_kept_only_by_its_author_counts_as_theirs_and_a_harvest_as_nobodys(client, mail):
    """Cases answered before the case itself kept who answered. The verdict
    knew, and a start of the app copies it over; whose desk it was on is not
    who answered. A case the harvest closed was answered by nobody."""
    from app.db import init_db

    me = _expert(client, mail, verified=True, supervisor=False)
    other = _colleague()
    mine, theirs, cut, amended = _case_on(None), _case_on(me), _case_on(me), _case_on(me)
    with SessionLocal() as db:
        # `amended`: mine, put right later by a colleague, whose name it now carries.
        for cid, who in ((mine, me), (theirs, other), (amended, other)):
            c = db.get(Case, cid)
            c.status, c.resolved_at = "resolved", clock.now()
            db.add(Confirmation(case_id=cid, problem_id=c.problem_id, verdict="confirmed", expert_user_id=who,
                                final_label="rice_brown_spot", expert_name="x",
                                amended_at=clock.now() if cid == amended else None))
        db.commit()
        services.close_season(db, db.get(Farm, db.get(Problem, db.get(Case, cut).problem_id).farm_id))
        db.commit()
        assert db.get(Case, cut).status == "resolved"
    init_db(engine)
    with SessionLocal() as db:
        assert [db.get(Case, c).resolved_by for c in (mine, theirs, cut, amended)] == [me, other, None, None]
    assert {c["id"] for c in client.get("/api/cases?status=resolved&scope=mine").json()} == {mine, amended}
    gone = client.post("/api/auth/me/erase", json={"confirm": "DELETE"}).json()
    assert gone["kept_as_official_record"]["cases_answered"] == 2


def test_a_reopened_case_belongs_to_whoever_holds_it(client, mail):
    """The verdict an officer gave stays theirs to read. Once the case is open
    again and on a colleague's desk it is not theirs to answer or set aside."""
    me = _expert(client, mail, verified=True, supervisor=False)
    other = _colleague()
    cid = _case_on(None)
    assert client.post(f"/api/cases/{cid}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_brown_spot", "expert_name": "x",
        "notes": "Not sure.", "referred_to_lab": True}).status_code == 200
    assert client.get(f"/api/cases/{cid}").status_code == 200
    assert client.post(f"/api/cases/{cid}/referral/withdraw", json={"note": "lost"}).status_code == 200
    with SessionLocal() as db:
        c = db.get(Case, cid)
        assert c.status == "open" and c.resolved_by == me   # the state that let them back in
        c.assigned_to = other
        db.commit()
    assert client.get(f"/api/cases/{cid}").status_code == 404
    assert client.post(f"/api/cases/{cid}/snooze", json={"hours": 72}).status_code == 404
    assert client.post(f"/api/cases/{cid}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_brown_spot", "expert_name": "x"}).status_code == 404
    with SessionLocal() as db:
        c = db.get(Case, cid)
        assert c.status == "open" and c.snoozed_until is None and c.assigned_to == other


def test_leaving_the_demo_keeps_the_owners_one_tap(client, mail):
    """Somebody shown the demo on a farmer's phone leaves it, and the farmer's
    own way back in is still there. Signing out themselves ends it."""
    assert farmer_signup(client, mail).status_code == 201
    assert farmer_login_on(client, mail, DEVICE_A).status_code == 200
    assert client.post("/api/auth/device/trust", json={"device": DEVICE_A}).status_code == 200
    _session_only(client)
    check = {"device": DEVICE_A, "role": "farmer"}
    assert client.post("/api/auth/demo", json={"role": "farmer"}).status_code == 200
    assert client.post("/api/auth/logout").status_code == 200
    assert client.post("/api/auth/device/check", json=check).json()["available"] is True
    # The same when the demo was left lying until its session ran out.
    client.post("/api/auth/demo", json={"role": "farmer"})
    with SessionLocal() as db:
        db.query(UserSession).filter_by(via="demo").update({"expires_at": clock.now() - timedelta(days=1)})
        db.commit()
    assert client.get("/api/auth/me").status_code == 401
    client.post("/api/auth/logout")
    assert client.post("/api/auth/device/check", json=check).json()["available"] is True
    assert client.post("/api/auth/device/login", json=check).status_code == 200
    client.post("/api/auth/logout")
    assert client.post("/api/auth/device/check", json=check).json() == {"available": False}


def test_a_browser_is_not_remembered_for_ever(client, mail):
    """A farmer's browser is kept because they trusted it, so its record goes
    with the trust. An officer's stays, to tell a new browser from this one,
    until it has not been seen for half a year; and the last one longer, or a
    stranger opening an account nobody uses would look like its first browser."""
    from app import auth as auth_mod
    from app.models import KnownDevice

    def kept():
        with SessionLocal() as db:
            return db.query(KnownDevice).count()

    assert farmer_signup(client, mail).status_code == 201
    for how in ("stop", "sign out"):
        assert farmer_login_on(client, mail, DEVICE_A).status_code == 200
        assert client.post("/api/auth/device/trust", json={"device": DEVICE_A}).status_code == 200
        assert kept() == 1
        if how == "stop":
            row = client.post("/api/auth/devices", json={"device": DEVICE_A}).json()["devices"][0]
            assert client.post(f"/api/auth/devices/{row['id']}/untrust").status_code == 200
        else:
            client.post("/api/auth/logout")
        assert kept() == 0, how

    _trusted(client, mail)
    client.post("/api/auth/logout")
    assert officer_login_on(client, mail, DEVICE_B).status_code == 200
    assert kept() == 2
    with SessionLocal() as db:
        auth_mod.forget_spent_codes_and_dead_sessions(db, auth_mod.now() + timedelta(days=config.KNOWN_DEVICE_DAYS - 1))
        assert db.query(KnownDevice).count() == 2
        auth_mod.forget_spent_codes_and_dead_sessions(db, auth_mod.now() + timedelta(days=config.KNOWN_DEVICE_DAYS + 1))
        assert db.query(KnownDevice).count() == 1
    mail.clear()
    assert officer_login_on(client, mail, "c" * 32).status_code == 200
    assert [m for m in mail if "New sign-in" in m["subject"]]
