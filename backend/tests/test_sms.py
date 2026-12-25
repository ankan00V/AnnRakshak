# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""SMS: the channel that reaches a farmer with a basic phone.

What a farmer or an officer would notice, end to end: a code that arrives by
SMS to the number they typed and says nothing but the code and how long it
lasts; a sign-up that needs no email; a warning, the expert's answer and the
day-four question on a phone with no app, once each and never at night; a
reply of "3" that puts an expert back on the case; a forged reply refused; and
a STOP that is obeyed.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
from datetime import date, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import cache, clock, config, notify, sms
from app.db import Base, SessionLocal, engine
from app.kb import get_kb
from app.main import app
from app.models import Case, Farm, FollowUp, Notice, OtpChallenge, Problem, SmsLog, User
from app.routers import auth as auth_router

SOWN = (clock.today() - timedelta(days=40)).isoformat()
PHONE = "9876543210"
E164 = "+919876543210"
SECRET = "inbound-shared-secret-for-tests"


# --------------------------------------------------------------------------
# Fixtures
# --------------------------------------------------------------------------

class Phone:
    """Every SMS the app sends, instead of sending it."""

    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.fail = False

    def code(self) -> str:
        return re.search(r"\b(\d{6})\b", self.sent[-1]["text"]).group(1)

    def to(self, number: str) -> list[dict]:
        return [m for m in self.sent if m["to"] == number]


@pytest.fixture()
def phone(monkeypatch):
    p = Phone()

    def fake_outbox(to, text, kind, variables):
        if p.fail:
            return "failed", "provider down"
        p.sent.append({"to": to, "text": text, "kind": kind, "vars": variables})
        return "outbox", None

    monkeypatch.setattr(config, "SMS_BACKEND", "outbox")
    monkeypatch.setattr(config, "SMS_INBOUND_SECRET", SECRET)
    monkeypatch.setattr(sms, "_outbox", fake_outbox)
    cache._counts.clear()  # the per-number hourly cap is in-process here
    return p


@pytest.fixture()
def mail(monkeypatch):
    sent: list[dict] = []

    def fake_send(to, subject, text, html_body, **_):
        sent.append({"to": to, "subject": subject, "text": text})
        return "sent", None

    monkeypatch.setattr(auth_router.mailer, "send", fake_send)
    return sent


@pytest.fixture()
def client(monkeypatch, mail, phone):
    monkeypatch.setattr(config, "AUTH_ENFORCE", True)
    monkeypatch.setattr(config, "OTP_RESEND_SECONDS", 0)
    monkeypatch.setattr(auth_router, "limit", lambda *a, **k: None)
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        yield c


def signup(c: TestClient, phone: Phone, number=PHONE, email: str | None = None, lang="mr"):
    r = c.post("/api/auth/otp", json={"role": "farmer", "purpose": "signup", "phone": number,
                                      "email": email, "lang": lang})
    assert r.status_code == 200, r.text
    sent = r.json()
    code = phone.code() if sent["channel"] == "sms" else None
    return sent, code


def finish_signup(c: TestClient, challenge_id: str, code: str, number=PHONE, email=None, lang="mr"):
    return c.post("/api/auth/signup/farmer", json={
        "challenge_id": challenge_id, "code": code, "name": "Sunita Bhoyar", "phone": number, "email": email,
        "lang": lang, "district": "Bhandara", "village": "Mohadi", "lat": 21.38, "lon": 79.73, "consent": True,
        "farms": [{"crop": "rice", "sowing_date": SOWN, "area_acres": 2, "irrigation": "canal"}]})


def prove_email(c: TestClient, mail: list[dict]) -> None:
    """Confirm the email the farmer typed at an SMS sign-up, the only way it
    becomes theirs: a code sent there, typed back."""
    r = c.post("/api/auth/me/email", json={"lang": "en"})
    assert r.status_code == 200, r.text
    code = re.search(r"\b(\d{6})\b", mail[-1]["text"]).group(1)
    ok = c.post("/api/auth/me/email/verify", json={"challenge_id": r.json()["challenge_id"], "code": code})
    assert ok.status_code == 200, ok.text


@pytest.fixture()
def db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as s:
        yield s


def a_farmer(db, *, email: str | None = None, sms_pref: str | None = None, number=E164, demo=False,
             lang="hi") -> Farm:
    user = User(role="farmer", name="Sunita", phone=number, email=email, lang=lang, sms_pref=sms_pref)
    db.add(user)
    db.flush()
    farm = Farm(user_id=user.id, farmer_name="Sunita", phone=number, email=email, lang=lang, crop="rice",
                sowing_date=clock.today() - timedelta(days=40), district="Bhandara", lat=21.17, lon=79.65,
                is_demo=demo)
    db.add(farm)
    db.commit()
    return farm


def a_warning(db, farm: Farm, now: datetime, key="thunderstorm:1") -> Notice:
    n = Notice(farm_id=farm.id, rule="thunderstorm", severity="warning", category="safety", dedupe_key=key,
               values={"when": (now + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M")},
               valid_until=now + timedelta(hours=8), created_at=now)
    db.add(n)
    db.commit()
    return n


def a_question(db, farm: Farm, due: date | None = None) -> FollowUp:
    p = Problem(farm_id=farm.id, status="open", target="rice_blast")
    db.add(p)
    db.flush()
    fu = FollowUp(problem_id=p.id, due_on=due or clock.today())
    db.add(fu)
    db.commit()
    return fu


DAY = datetime.combine(clock.today(), datetime.min.time()).replace(hour=10)
NIGHT = DAY.replace(hour=22)


# --------------------------------------------------------------------------
# Signing in by SMS
# --------------------------------------------------------------------------

def test_a_farmer_signs_up_with_a_mobile_number_and_nothing_else(client, phone, mail):
    sent, code = signup(client, phone)
    assert sent["channel"] == "sms" and sent["sent_to"] == "+91 ••••••3210"
    assert phone.sent[-1]["to"] == E164 and not mail  # by SMS, and no email went anywhere
    r = finish_signup(client, sent["challenge_id"], code)
    assert r.status_code == 201, r.text
    me = r.json()
    assert me["phone"] == E164 and me["email"] is None
    # With no email, SMS is how this farmer hears from us: on until they say no.
    assert me["sms_pref"] == "warnings" and me["sms_available"] is True
    with SessionLocal() as s:
        ch = s.scalar(select(OtpChallenge))
        assert (ch.channel, ch.destination) == ("sms", E164)


def test_a_number_typed_at_an_email_sign_up_gets_no_sms_until_a_text_to_it_comes_back(client, phone, mail,
                                                                                        monkeypatch):
    """The sign-up code went by email (SMS off that day), so nobody has shown
    they hold the number. Nothing is texted to it and no field is tied to it
    until a code texted there is typed back."""
    monkeypatch.setattr(config, "SMS_BACKEND", "off")
    sent, _ = signup(client, phone, email="sunita@example.in")
    assert sent["channel"] == "email"
    code = re.search(r"\b(\d{6})\b", mail[-1]["subject"]).group(1)
    me = finish_signup(client, sent["challenge_id"], code, email="sunita@example.in").json()
    assert me["phone"] is None and me["pending_phone"] == E164
    assert client.post("/api/auth/me/phone", json={"lang": "en"}).status_code == 409   # SMS is off: say so

    monkeypatch.setattr(config, "SMS_BACKEND", "outbox")   # SMS arrives
    r = client.post("/api/auth/me/phone", json={"lang": "en"})
    assert r.status_code == 200 and phone.sent[-1]["to"] == E164
    wrong = client.post("/api/auth/me/phone/verify", json={"challenge_id": r.json()["challenge_id"],
                                                           "code": "000000"})
    assert wrong.status_code >= 400
    ok = client.post("/api/auth/me/phone/verify", json={"challenge_id": r.json()["challenge_id"],
                                                        "code": phone.code()})
    assert ok.status_code == 200 and ok.json()["phone"] == E164 and ok.json()["pending_phone"] is None
    with SessionLocal() as s:   # and now the field's alerts and texted replies are tied to it
        assert s.scalar(select(Farm).where(Farm.user_id == me["id"])).phone == E164


def test_a_number_is_proved_on_the_farmers_own_phone_while_others_guess_at_it(client, phone, mail, monkeypatch):
    """This code was checked without saying which browser typed it, so while a
    number was being guessed at from many places the farmer's own right code,
    on the phone that asked for it, was refused as if a stranger had it."""
    from app import auth

    monkeypatch.setattr(config, "SMS_BACKEND", "off")
    sent, _ = signup(client, phone, email="sunita@example.in")
    code = re.search(r"\b(\d{6})\b", mail[-1]["subject"]).group(1)
    assert finish_signup(client, sent["challenge_id"], code, email="sunita@example.in").status_code == 201
    monkeypatch.setattr(config, "SMS_BACKEND", "outbox")
    r = client.post("/api/auth/me/phone", json={"lang": "en"})
    with SessionLocal() as s:
        for i in range(-(-config.OTP_WRONG_PER_DAY // config.OTP_MAX_ATTEMPTS)):
            s.add(OtpChallenge(public_id=f"guess-{i}", channel="sms", destination=E164, purpose="login",
                               role="farmer", code_hash="x" * 64, salt="s", attempts=config.OTP_MAX_ATTEMPTS,
                               created_at=auth.now(), expires_at=auth.now() + timedelta(minutes=5)))
        s.commit()
    ok = client.post("/api/auth/me/phone/verify", json={"challenge_id": r.json()["challenge_id"],
                                                        "code": phone.code()})
    assert ok.status_code == 200, ok.text


def test_a_number_proved_by_sms_wins_over_one_only_typed(client, phone, mail, monkeypatch):
    """Someone typed Sunita's number at an email sign-up. Sunita, signing up
    with a text to that number, gets it; the other account's claim goes."""
    monkeypatch.setattr(config, "SMS_BACKEND", "off")
    sent, _ = signup(client, phone, email="impostor@example.com")
    code = re.search(r"\b(\d{6})\b", mail[-1]["subject"]).group(1)
    assert finish_signup(client, sent["challenge_id"], code, email="impostor@example.com").status_code == 201
    client.post("/api/auth/logout")

    monkeypatch.setattr(config, "SMS_BACKEND", "outbox")
    sent, code = signup(client, phone)
    assert sent["channel"] == "sms"
    assert finish_signup(client, sent["challenge_id"], code).json()["phone"] == E164
    with SessionLocal() as s:
        assert s.scalar(select(func.count(User.id)).where(User.pending_phone == E164)) == 0


def test_the_code_sms_is_the_code_and_its_expiry_in_the_farmers_language(client, phone):
    signup(client, phone, lang="mr")
    text = phone.sent[-1]["text"]
    code = phone.code()
    assert text.startswith(code) and "5 मिनिटे" in text
    assert "http" not in text and "www" not in text  # a link in a code message is what phishing looks like
    assert sms.segments(text) == 1
    assert phone.sent[-1]["vars"]["otp"] == code  # what a DLT template is filled with


def test_the_code_is_never_written_down(client, phone):
    signup(client, phone)
    code = phone.code()
    with SessionLocal() as s:
        rows = s.scalars(select(SmsLog)).all()
        assert rows and all(r.body is None or code not in r.body for r in rows)
        assert all(PHONE not in r.number for r in rows) and rows[0].number.endswith("3210")


def test_login_by_mobile_goes_by_sms_and_by_email_goes_by_email(client, phone, mail):
    sent, code = signup(client, phone, email="sunita@example.in")
    assert sent["channel"] == "sms"  # a farmer's number first, even with an email on the form
    assert finish_signup(client, sent["challenge_id"], code, email="sunita@example.in").status_code == 201
    prove_email(client, mail)

    r = client.post("/api/auth/otp", json={"role": "farmer", "purpose": "login", "identifier": PHONE})
    assert r.json()["channel"] == "sms" and r.json()["sent_to"].endswith("3210")
    ok = client.post("/api/auth/login", json={"challenge_id": r.json()["challenge_id"], "code": phone.code(),
                                              "role": "farmer"})
    assert ok.status_code == 200 and ok.json()["phone"] == E164

    r = client.post("/api/auth/otp", json={"role": "farmer", "purpose": "login", "identifier": "sunita@example.in"})
    assert r.json()["channel"] == "email" and mail[-1]["to"] == "sunita@example.in"


def test_when_the_sms_does_not_go_the_code_falls_back_to_email_and_says_so(client, phone, mail):
    sent, code = signup(client, phone, email="sunita@example.in")
    finish_signup(client, sent["challenge_id"], code, email="sunita@example.in")
    prove_email(client, mail)
    phone.fail = True
    r = client.post("/api/auth/otp", json={"role": "farmer", "purpose": "login", "identifier": PHONE})
    assert r.status_code == 200
    assert r.json()["channel"] == "email" and r.json()["sent_to"].startswith("su")
    assert mail[-1]["to"] == "sunita@example.in"
    with SessionLocal() as s:  # the failed SMS left no challenge behind to be checked against
        assert s.scalar(select(OtpChallenge).where(OtpChallenge.channel == "sms",
                                                   OtpChallenge.purpose == "login")) is None
        assert s.scalar(select(SmsLog).where(SmsLog.status == "failed")).error == "provider down"


def test_a_failed_sms_with_no_email_to_fall_back_on_says_try_again(client, phone):
    phone.fail = True
    r = client.post("/api/auth/otp", json={"role": "farmer", "purpose": "signup", "phone": PHONE, "lang": "hi"})
    assert r.status_code == 502 and "SMS" in r.json()["detail"]


def test_a_code_proves_only_the_number_it_went_to(client, phone):
    sent, code = signup(client, phone)
    r = finish_signup(client, sent["challenge_id"], code, number="9123456780")
    assert r.status_code == 400 and "मोबाइल" in r.json()["detail"]


def test_without_sms_a_farmer_still_needs_an_email(client, monkeypatch):
    monkeypatch.setattr(config, "SMS_BACKEND", "off")
    assert client.get("/api/auth/options").json()["otp"] == {"digits": 6, "minutes": 5, "channel": "email",
                                                             "sms": False}
    r = client.post("/api/auth/otp", json={"role": "farmer", "purpose": "signup", "phone": PHONE, "lang": "en"})
    assert r.status_code == 422 and "email" in r.json()["detail"]


def test_options_tell_the_form_a_mobile_number_is_enough(client):
    assert client.get("/api/auth/options").json()["otp"]["sms"] is True


def test_an_officers_code_never_goes_by_sms(client, phone, mail):
    r = client.post("/api/auth/otp", json={"role": "expert", "purpose": "signup", "phone": "9123456780",
                                           "email": "dr.kale@kvk.org.in"})
    assert r.json()["channel"] == "email" and not phone.sent and mail[-1]["to"] == "dr.kale@kvk.org.in"


def test_a_farmer_turns_sms_alerts_off_and_an_officer_has_none(client, phone):
    sent, code = signup(client, phone)
    finish_signup(client, sent["challenge_id"], code)
    r = client.patch("/api/auth/me/profile", json={"sms_pref": "off"})
    assert r.status_code == 200 and r.json()["sms_pref"] == "off"
    assert client.get("/api/auth/me").json()["sms_pref"] == "off"
    assert client.patch("/api/auth/me/profile", json={"sms_pref": "often"}).status_code == 422


# --------------------------------------------------------------------------
# Alerts by SMS
# --------------------------------------------------------------------------

def test_a_weather_warning_reaches_a_phone_without_the_app_once(db, phone):
    kb = get_kb()
    farm = a_farmer(db)
    a_warning(db, farm, DAY)
    assert notify.sms_alerts(db, kb, farm, DAY) == 1
    db.commit()
    msg = phone.sent[-1]
    assert msg["to"] == E164 and msg["kind"] == "warning"
    assert msg["text"].startswith("AnnRakshak: ") and "बिजली" in msg["text"]  # Hindi, the farmer's language
    assert msg["text"].endswith(f"{config.PUBLIC_APP_URL}/app/weather") and sms.segments(msg["text"]) <= 2
    # The watcher runs every half hour; the farmer hears it once.
    assert notify.sms_alerts(db, kb, farm, DAY + timedelta(minutes=30)) == 0
    assert len(phone.sent) == 1


def test_a_warning_waits_out_the_night(db, phone):
    farm = a_farmer(db)
    a_warning(db, farm, NIGHT)
    assert notify.sms_alerts(db, get_kb(), farm, NIGHT) == 0 and not phone.sent


def test_no_sms_for_a_farmer_who_said_no_or_has_email_and_never_asked(db, phone):
    kb = get_kb()
    said_no = a_farmer(db, sms_pref="off")
    has_email = a_farmer(db, email="r@example.in", number="+919000000002")
    said_yes = a_farmer(db, email="s@example.in", number="+919000000003", sms_pref="warnings")
    for f in (said_no, has_email, said_yes):
        a_warning(db, f, DAY)
    assert [notify.sms_alerts(db, kb, f, DAY) for f in (said_no, has_email, said_yes)] == [0, 0, 1]


def test_a_demo_field_is_never_texted(db, phone):
    farm = a_farmer(db, demo=True)
    a_warning(db, farm, DAY)
    assert notify.sms_alerts(db, get_kb(), farm, DAY) == 0 and not phone.sent


def test_alert_sms_stop_at_the_daily_cap_but_the_verdict_still_goes(db, phone, monkeypatch):
    kb = get_kb()
    farm = a_farmer(db)
    for i in range(config.MAX_ALERT_SMS_PER_PERSON_PER_DAY + 2):
        a_warning(db, farm, DAY, key=f"thunderstorm:{i}")
    assert notify.sms_alerts(db, kb, farm, DAY) == config.MAX_ALERT_SMS_PER_PERSON_PER_DAY
    db.commit()
    fu = a_question(db, farm)
    out = notify.verdict_reached(db, kb, farm, fu.problem_id, "rice_blast")
    assert out["sms"] == "outbox" and phone.sent[-1]["kind"] == "verdict"


def test_the_daily_cap_is_per_farmer_not_per_field(db, phone):
    """One phone in one pocket: a farmer with two plots is not texted twice as often."""
    kb = get_kb()
    farm = a_farmer(db)
    second = Farm(user_id=farm.user_id, farmer_name="Sunita", phone=E164, lang="hi", crop="cotton",
                  sowing_date=clock.today() - timedelta(days=40), district="Bhandara", lat=21.18, lon=79.66)
    db.add(second)
    db.commit()
    for f in (farm, second):
        for i in range(config.MAX_ALERT_SMS_PER_PERSON_PER_DAY):
            a_warning(db, f, DAY, key=f"thunderstorm:{f.id}:{i}")
    sent = notify.sms_alerts(db, kb, farm, DAY) + notify.sms_alerts(db, kb, second, DAY)
    assert sent == config.MAX_ALERT_SMS_PER_PERSON_PER_DAY


def test_one_storm_over_two_plots_is_one_text_and_one_email(db, phone, mail):
    """The same warning on a farmer's adjacent fields was texted and emailed
    once per field, and the copies used up the day's allowance that a high
    alert later the same day needed."""
    from app.models import Alert

    kb = get_kb()
    farm = a_farmer(db, email="sunita@example.in", sms_pref="warnings")
    second = Farm(user_id=farm.user_id, farmer_name="Sunita", phone=E164, email="sunita@example.in", lang="hi",
                  crop="rice", sowing_date=clock.today() - timedelta(days=40), district="Bhandara",
                  lat=21.18, lon=79.66)
    db.add(second)
    db.commit()
    for f in (farm, second):
        a_warning(db, f, DAY)
    assert notify.sms_alerts(db, kb, farm, DAY) + notify.sms_alerts(db, kb, second, DAY) == 1
    assert len(phone.to(E164)) == 1
    assert notify.email_alerts(db, kb, farm, None, DAY) in notify.WENT
    assert notify.email_alerts(db, kb, second, None, DAY) is None and len(mail) == 1

    # A different warning on the other plot is its own news, and the
    # allowance the copy no longer takes is there for an outbreak next door.
    gusts = {"when": (DAY + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M"), "gust": 55}
    other = Notice(farm_id=second.id, rule="strong_wind", severity="warning", category="wind",
                   dedupe_key="strong_wind:1", values=gusts, valid_until=DAY + timedelta(hours=8), created_at=DAY)
    db.add_all([other, Alert(farm_id=second.id, target="rice_blast", trigger="spread", level="high",
                             reason={"en": "Blast was confirmed nearby."}, tasks={"en": ["Look at the leaves."]},
                             issued_on=DAY.date())])
    db.commit()
    assert notify.sms_alerts(db, kb, second, DAY) == 2 and len(phone.to(E164)) == 3


def test_the_experts_answer_goes_whatever_the_hour_and_once(db, phone):
    kb = get_kb()
    farm = a_farmer(db, lang="mr")
    fu = a_question(db, farm)
    notify.verdict_reached(db, kb, farm, fu.problem_id, "rice_blast")
    text = phone.sent[-1]["text"]
    assert "तज्ज्ञ" in text and text.endswith(f"/app/history/{fu.problem_id}")
    notify.verdict_reached(db, kb, farm, fu.problem_id, "rice_blast")
    assert len(phone.sent) == 1
    # A corrected verdict is news.
    notify.verdict_reached(db, kb, farm, fu.problem_id, "rice_brown_spot")
    assert len(phone.sent) == 2


def test_the_day_four_question_asks_for_a_reply_only_when_one_will_be_read(db, phone, monkeypatch):
    kb = get_kb()
    farm = a_farmer(db, lang="en")
    a_question(db, farm)
    assert notify.sms_alerts(db, kb, farm, DAY) == 1
    assert "Reply 1 if better, 2 if the same, 3 if worse." in phone.sent[-1]["text"]

    monkeypatch.setattr(config, "SMS_INBOUND_SECRET", "")
    other = a_farmer(db, lang="en", number="+919000000004")
    a_question(db, other)
    notify.sms_alerts(db, kb, other, DAY)
    assert "Tell us in the app:" in phone.sent[-1]["text"] and "Reply 1" not in phone.sent[-1]["text"]


def test_an_old_unanswered_question_is_not_texted_months_late(db, phone):
    farm = a_farmer(db)
    a_question(db, farm, due=clock.today() - timedelta(days=30))
    assert notify.sms_alerts(db, get_kb(), farm, DAY) == 0


def test_a_provider_that_is_down_is_tried_again_then_given_up(db, phone):
    kb = get_kb()
    farm = a_farmer(db)
    a_warning(db, farm, DAY)
    phone.fail = True
    for _ in range(config.SMS_RETRIES + 2):
        notify.sms_alerts(db, kb, farm, DAY)
        db.commit()
    tries = db.scalar(select(func.count(SmsLog.id)).where(SmsLog.status == "failed"))
    assert tries == config.SMS_RETRIES


def test_a_field_that_was_texted_can_still_be_removed(client, phone):
    sent, code = signup(client, phone)
    farm_id = finish_signup(client, sent["challenge_id"], code).json()["farm_ids"][0]
    with SessionLocal() as s:
        farm = s.get(Farm, farm_id)
        fu = a_question(s, farm)
        notify.verdict_reached(s, get_kb(), farm, fu.problem_id, "rice_blast")
    assert client.delete(f"/api/farms/{farm_id}").status_code == 204
    with SessionLocal() as s:
        assert s.scalar(select(func.count(SmsLog.id)).where(SmsLog.farm_id == farm_id)) == 0


# --------------------------------------------------------------------------
# Replies by SMS
# --------------------------------------------------------------------------

def reply(c: TestClient, text: str, sender=PHONE, secret: str | None = SECRET):
    headers = {"X-AnnRakshak-Secret": secret} if secret else {}
    return c.post("/api/sms/inbound", data={"sender": sender, "message": text}, headers=headers)


@pytest.fixture()
def asked(client, phone):
    """A farmer with no app, asked on day four how the crop is."""
    sent, code = signup(client, phone, lang="hi")
    farm_id = finish_signup(client, sent["challenge_id"], code, lang="hi").json()["farm_ids"][0]
    with SessionLocal() as s:
        fu = a_question(s, s.get(Farm, farm_id))
        return fu.id


def test_three_by_sms_puts_an_expert_back_on_the_case(client, phone, asked):
    r = reply(client, "3 पत्ते और पीले हो गए")
    assert r.status_code == 200 and r.json()["response"] == "got_worse" and r.json()["escalated"]
    with SessionLocal() as s:
        fu = s.get(FollowUp, asked)
        assert fu.response == "got_worse"
        assert s.scalar(select(Case).where(Case.problem_id == fu.problem_id)).status == "open"
    assert phone.sent[-1]["to"] == E164 and "विशेषज्ञ" in phone.sent[-1]["text"]


@pytest.mark.parametrize("text,answer", [
    ("1", "improved"), ("better", "improved"), ("बेहतर है", "improved"), ("१", "improved"),
    ("2", "no_change"), ("वैसा ही", "no_change"), ("3.", "got_worse"), ("kharab", "got_worse"),
])
def test_a_reply_in_digits_or_the_farmers_own_words_is_read(client, asked, text, answer):
    assert reply(client, text).json()["response"] == answer
    with SessionLocal() as s:
        assert s.get(FollowUp, asked).response == answer


def test_better_closes_the_case_and_same_asks_again_later(client, phone, asked):
    assert reply(client, "2").json()["response"] == "no_change"
    with SessionLocal() as s:
        assert s.get(FollowUp, asked).response == "no_change"
        assert s.scalar(select(func.count(FollowUp.id)).where(FollowUp.response.is_(None))) == 1
    assert f"{config.FOLLOWUP_DUE_DAYS} दिन" in phone.sent[-1]["text"]


@pytest.mark.parametrize("text", ["not better", "बेहतर नहीं", "hello", "12", ""])
def test_what_cannot_be_read_is_answered_with_the_options_and_changes_nothing(client, phone, asked, text):
    r = reply(client, text)
    assert r.json()["matched"] is False
    assert "1" in phone.sent[-1]["text"] and "3" in phone.sent[-1]["text"]
    with SessionLocal() as s:
        assert s.get(FollowUp, asked).response is None


def test_an_unknown_number_is_logged_and_told_the_options(client, phone):
    r = reply(client, "3", sender="9000000099")
    assert r.json() == {"matched": False, "reason": "unknown sender"}
    assert phone.sent[-1]["to"] == "+919000000099" and "Reply 1 if better" in phone.sent[-1]["text"]
    with SessionLocal() as s:
        row = s.scalar(select(SmsLog).where(SmsLog.direction == "in"))
        assert row.kind == "unknown" and "9000000099" not in row.number


@pytest.mark.parametrize("secret", [None, "wrong"])
def test_a_reply_without_the_providers_secret_is_refused(client, asked, secret):
    assert reply(client, "1", secret=secret).status_code == 403
    with SessionLocal() as s:
        assert s.get(FollowUp, asked).response is None


def test_nothing_is_taken_when_no_secret_is_configured(client, monkeypatch, asked):
    monkeypatch.setattr(config, "SMS_INBOUND_SECRET", "")
    assert reply(client, "1", secret="").status_code == 403


def test_stop_turns_sms_off_and_start_turns_it_back_on(client, phone, asked):
    r = reply(client, "STOP")
    assert r.json()["sms_pref"] == "off" and "START" in phone.sent[-1]["text"]
    assert client.get("/api/auth/me").json()["sms_pref"] == "off"
    with SessionLocal() as s:
        farm = s.scalar(select(Farm).where(Farm.phone == E164))
        assert notify.sms_alerts(s, get_kb(), farm, DAY) == 0  # the day-four question is not sent
    reply(client, "चालू")
    assert client.get("/api/auth/me").json()["sms_pref"] == "warnings"


def test_stop_inside_a_sentence_is_not_an_unsubscribe():
    assert sms.parse_switch("stop the spray?") is None
    assert sms.parse_switch("STOP") == "off" and sms.parse_switch("SMS बंद करो") == "off"
    assert sms.parse_switch("बंद") == "off" and sms.parse_switch("Start") == "on"


def test_a_twilio_reply_is_taken_on_twilios_signature(client, phone, asked, monkeypatch):
    monkeypatch.setattr(config, "SMS_INBOUND_SECRET", "")
    monkeypatch.setattr(config, "SMS_BACKEND", "twilio")
    monkeypatch.setattr(config, "TWILIO_ACCOUNT_SID", "AC123")
    monkeypatch.setattr(config, "TWILIO_AUTH_TOKEN", "tok")
    monkeypatch.setattr(config, "TWILIO_FROM", "+15550001111")
    posted = []
    monkeypatch.setattr(sms.httpx, "post", lambda url, **kw: posted.append((url, kw)) or httpx.Response(201))
    params = {"From": E164, "Body": "1"}
    url = f"{config.PUBLIC_APP_URL}/api/sms/inbound"
    data = url + "".join(k + params[k] for k in sorted(params))
    good = base64.b64encode(hmac.new(b"tok", data.encode(), hashlib.sha1).digest()).decode()

    assert client.post("/api/sms/inbound", data=params, headers={"X-Twilio-Signature": "forged"}).status_code == 403
    r = client.post("/api/sms/inbound", data=params, headers={"X-Twilio-Signature": good})
    assert r.status_code == 200 and "<Response/>" in r.text
    with SessionLocal() as s:
        assert s.get(FollowUp, asked).response == "improved"
    assert posted[-1][1]["data"]["To"] == E164  # the thank-you went back by Twilio


# --------------------------------------------------------------------------
# The sender itself
# --------------------------------------------------------------------------

def test_msg91_is_sent_with_its_dlt_template_and_never_raises(monkeypatch):
    monkeypatch.setattr(config, "SMS_BACKEND", "msg91")
    monkeypatch.setattr(config, "MSG91_AUTH_KEY", "key")
    monkeypatch.setattr(config, "SMS_SENDER_ID", "ANRKSK")
    monkeypatch.setattr(config, "MSG91_TEMPLATES", {k: f"tpl-{k}" for k in sms.KINDS})
    cache._counts.clear()
    calls = []

    def fake_post(url, **kw):
        calls.append(kw)
        return httpx.Response(200, json={"type": "success"})

    monkeypatch.setattr(sms.httpx, "post", fake_post)
    assert sms.send(E164, "123456 is your code", kind="otp", variables={"otp": "123456"}) == ("sent", None)
    body = calls[-1]["json"]
    assert body["template_id"] == "tpl-otp" and body["sender"] == "ANRKSK"
    assert body["recipients"] == [{"mobiles": "919876543210", "text": "123456 is your code", "otp": "123456"}]
    assert calls[-1]["headers"]["authkey"] == "key" and calls[-1]["timeout"] == config.SMS_TIMEOUT_S

    monkeypatch.setattr(sms.httpx, "post", lambda url, **kw: httpx.Response(
        200, json={"type": "error", "message": "Invalid template for 919876543210"}))
    status, err = sms.send(E164, "x", kind="otp")
    assert status == "failed" and "9876543210" not in err

    def down(url, **kw):
        raise httpx.ConnectTimeout("timed out")

    monkeypatch.setattr(sms.httpx, "post", down)
    assert sms.send(E164, "x", kind="otp") == ("failed", "ConnectTimeout")


def test_one_number_is_never_flooded(phone):
    results = [sms.send(E164, "hello", kind="reply")[0] for _ in range(config.SMS_MAX_PER_NUMBER_PER_HOUR + 2)]
    assert results.count("outbox") == config.SMS_MAX_PER_NUMBER_PER_HOUR
    assert results[-1] == "limited"


def test_the_outbox_writes_a_file_a_developer_can_read(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SMS_BACKEND", "outbox")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    cache._counts.clear()
    assert sms.send(E164, "मौसम चेतावनी", kind="warning") == ("outbox", None)
    (f,) = (tmp_path / "sms-outbox").iterdir()
    assert "मौसम चेतावनी" in f.read_text(encoding="utf-8")


def test_a_long_message_is_cut_to_two_sms_and_the_link_survives():
    link = "https://annrakshak.in/app/history/42"
    words, whole = sms.fit("AnnRakshak: " + "धान में झुलसा रोग का खतरा है। " * 20, link)
    assert sms.segments(whole) <= 2 and whole.endswith(link) and words.endswith("…")
    assert sms.segments("a" * 160) == 1 and sms.segments("a" * 161) == 2
    assert sms.segments("क" * 70) == 1 and sms.segments("क" * 71) == 2
    assert sms.plain("Rain — 30°C") == "Rain - 30 C"  # typography that would cost a segment


def test_a_number_is_masked_wherever_it_is_written():
    assert sms.mask(E164) == "+91 ••••••3210"
    assert sms.mask("12") == "••••"


# --------------------------------------------------------------------------
# What production refuses
# --------------------------------------------------------------------------

@pytest.fixture()
def safe(monkeypatch):
    monkeypatch.setattr(config, "DEMO_LOGIN", False)
    monkeypatch.setattr(config, "EXPERT_AUTO_VERIFY", False)
    monkeypatch.setattr(config, "COOKIE_SECURE", True)
    monkeypatch.setattr(config, "DB_URL", "postgresql+psycopg://user@host/annrakshak")
    monkeypatch.setattr(config, "PUBLIC_APP_URL", "https://annrakshak.in")
    monkeypatch.setattr(config, "EMAIL_BACKEND", "smtp")
    monkeypatch.setattr(config, "TURNSTILE_SECRET", "0xAREALSECRETFROMCLOUDFLARE")
    monkeypatch.setattr(config, "SMS_BACKEND", "off")
    monkeypatch.setattr(config, "REDIS_URL", "redis://cache:6379/0")
    monkeypatch.setattr(config, "VAPID_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\\n...")
    monkeypatch.setattr(config, "TRUST_PROXY_SET", True)
    monkeypatch.setattr(config, "AUTH_ENFORCE", True)
    return monkeypatch


def test_sms_off_is_a_decision_and_says_nothing(safe):
    assert config.start_checks() == []


def test_production_refuses_an_sms_outbox(safe):
    safe.setattr(config, "SMS_BACKEND", "outbox")
    (problem,) = config.start_checks()
    assert "SMS_BACKEND is 'outbox'" in problem


def test_production_refuses_msg91_without_its_key_or_a_dlt_template(safe):
    safe.setattr(config, "SMS_BACKEND", "msg91")
    safe.setattr(config, "MSG91_AUTH_KEY", "key")
    safe.setattr(config, "SMS_SENDER_ID", "ANRKSK")
    every = {f"{name}:en": f"tpl-{name}" for name in sms.DLT}
    safe.setattr(config, "MSG91_DLT_TEMPLATES", every)
    assert config.start_checks() == []
    safe.setattr(config, "MSG91_DLT_TEMPLATES", {k: v for k, v in every.items() if k != "verdict:en"})
    (problem,) = config.start_checks()
    assert "MSG91_DLT_TEMPLATES[verdict:en]" in problem
    # One template per kind, the older setup, cannot stand in for a verdict:
    # a DLT template is fixed wording, and a verdict has two.
    safe.setattr(config, "MSG91_TEMPLATES", {k: f"tpl-{k}" for k in sms.KINDS})
    assert "verdict:en" in config.start_checks()[0]
    safe.setattr(config, "MSG91_AUTH_KEY", "")
    assert "MSG91_AUTH_KEY" in config.start_checks()[0]


def test_production_refuses_twilio_without_its_token(safe):
    safe.setattr(config, "SMS_BACKEND", "twilio")
    safe.setattr(config, "TWILIO_ACCOUNT_SID", "AC123")
    safe.setattr(config, "TWILIO_FROM", "+15550001111")
    safe.setattr(config, "TWILIO_AUTH_TOKEN", "")
    (problem,) = config.start_checks()
    assert "TWILIO_AUTH_TOKEN" in problem


def test_a_misspelt_backend_is_caught(safe):
    safe.setattr(config, "SMS_BACKEND", "msg-91")
    assert "must be one of" in config.start_checks()[0]


# --- the secret stays out of logs ---------------------------------------------

def test_a_secret_in_the_query_string_is_refused_even_when_it_is_right(client, asked):
    """A query string is written into every access log on the way here. A
    callback registered with ?key= would leave the secret wherever the logs
    go, so it is refused outright rather than quietly accepted."""
    r = client.post(f"/api/sms/inbound?key={SECRET}", data={"sender": PHONE, "message": "1"})
    assert r.status_code == 403
    with SessionLocal() as s:
        assert s.get(FollowUp, asked).response is None


def test_a_provider_without_headers_puts_the_secret_in_the_path(client, phone, asked):
    r = client.post(f"/api/sms/inbound/{SECRET}", data={"sender": PHONE, "message": "1"})
    assert r.status_code == 200 and r.json()["matched"]
    assert client.post("/api/sms/inbound/not-the-secret", data={"sender": PHONE, "message": "1"}).status_code == 403


def test_the_path_secret_is_redacted_from_the_access_log():
    import logging

    from app.logs import RedactSecrets

    rec = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                            ("1.2.3.4:5", "POST", f"/api/sms/inbound/{SECRET}", "1.1", 200), None)
    RedactSecrets().filter(rec)
    line = rec.getMessage()
    assert SECRET not in line and "/api/sms/inbound/[redacted]" in line
    # And on the delivery report, which takes the same secret in its path.
    rec = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                            ("1.2.3.4:5", "POST", f"/api/sms/report/{SECRET}", "1.1", 200), None)
    RedactSecrets().filter(rec)
    line = rec.getMessage()
    assert SECRET not in line and "/api/sms/report/[redacted]" in line


# --- an email typed beside a phone is not proved by the phone's code -----------

def test_a_changed_email_moves_every_field_with_it_and_survives_a_restart(client, phone, mail):
    """A farmer who changes the account's email from one address to another
    used to keep the old one on every field; the next boot cleared it as no
    longer theirs, and from then on that field's warnings went nowhere."""
    from app.db import init_db
    sent, code = signup(client, phone, email="old@example.com")
    me = finish_signup(client, sent["challenge_id"], code, email="old@example.com").json()
    prove_email(client, mail)
    with SessionLocal() as s:
        farm = s.scalar(select(Farm).where(Farm.user_id == me["id"]))
        old_token = farm.email_token = "old-unsubscribe-secret-0123456789"
        s.commit()

    r = client.post("/api/auth/me/email", json={"email": "new@example.com", "lang": "en"})
    assert r.status_code == 200, r.text
    code = re.search(r"\b(\d{6})\b", mail[-1]["text"]).group(1)
    ok = client.post("/api/auth/me/email/verify", json={"challenge_id": r.json()["challenge_id"], "code": code})
    assert ok.status_code == 200 and ok.json()["email"] == "new@example.com"

    init_db()

    with SessionLocal() as s:
        farms = s.scalars(select(Farm).where(Farm.user_id == me["id"])).all()
        assert farms and all(f.email == "new@example.com" for f in farms)
        # The old address's unsubscribe link does not speak for the new one.
        assert all(f.email_token and f.email_token != old_token for f in farms)


def test_an_email_typed_at_an_sms_sign_up_is_not_the_accounts_until_it_is_proved(client, phone, mail):
    """The SMS code proves the phone. Taken at its word, the email beside it let
    anyone put someone else's address on their account: that person could no
    longer sign up with it, and the app wrote to a stranger's inbox."""
    victim = "someone.else@example.com"
    sent, code = signup(client, phone, email=victim)
    me = finish_signup(client, sent["challenge_id"], code, email=victim).json()
    assert me["email"] is None and me["pending_email"] == victim
    with SessionLocal() as s:
        farms = s.scalars(select(Farm).where(Farm.user_id == me["id"])).all()
        assert farms and all(f.email is None for f in farms), "the farm would email a stranger"

    # The owner of that inbox can still sign up with it.
    other = TestClient(app)
    r = other.post("/api/auth/check", json={"email": victim, "phone": "9123456780"})
    assert r.json()["free"] is True

    # And nobody signs in with it.
    r = other.post("/api/auth/otp", json={"role": "farmer", "purpose": "login", "identifier": victim})
    assert r.status_code == 404


def test_the_farmer_proves_the_email_with_a_code_sent_there(client, phone, mail):
    sent, code = signup(client, phone, email="mine@example.com")
    me = finish_signup(client, sent["challenge_id"], code, email="mine@example.com").json()
    r = client.post("/api/auth/me/email", json={"lang": "en"})
    assert r.status_code == 200, r.text
    challenge = r.json()["challenge_id"]
    assert mail[-1]["to"] == "mine@example.com"
    emailed = re.search(r"\b(\d{6})\b", mail[-1]["text"]).group(1)
    wrong = client.post("/api/auth/me/email/verify", json={"challenge_id": challenge, "code": "000000"})
    assert wrong.status_code == 400
    ok = client.post("/api/auth/me/email/verify", json={"challenge_id": challenge, "code": emailed})
    assert ok.status_code == 200, ok.text
    assert ok.json()["email"] == "mine@example.com" and ok.json()["pending_email"] is None
    with SessionLocal() as s:
        assert all(f.email == "mine@example.com"
                   for f in s.scalars(select(Farm).where(Farm.user_id == me["id"])).all())


# --------------------------------------------------------------------------
# DLT: fixed wording, short slots, one template per language
# --------------------------------------------------------------------------

def msg91_on(monkeypatch, templates: dict[str, str]):
    monkeypatch.setattr(config, "SMS_BACKEND", "msg91")
    monkeypatch.setattr(config, "MSG91_AUTH_KEY", "key")
    monkeypatch.setattr(config, "SMS_SENDER_ID", "ANRKSK")
    monkeypatch.setattr(config, "MSG91_DLT_TEMPLATES", templates)
    cache._counts.clear()
    calls = []

    def fake_post(url, **kw):
        calls.append(kw["json"])
        return httpx.Response(200, json={"type": "success", "message": f"req-{len(calls)}"})

    monkeypatch.setattr(sms.httpx, "post", fake_post)
    return calls


def test_a_warning_goes_to_msg91_as_its_marathi_template_with_short_slots(db, monkeypatch):
    """The whole Marathi warning as one variable is what DLT scrubbing drops
    while MSG91 says 'sent'. Each slot is short, the wording is the template's."""
    calls = msg91_on(monkeypatch, {f"{n}:en": f"en-{n}" for n in sms.DLT} | {"warning:mr": "mr-warning"})
    kb = get_kb()
    farm = a_farmer(db, lang="mr")
    a_warning(db, farm, DAY)
    assert notify.sms_alerts(db, kb, farm, DAY) == 1
    (body,) = calls
    assert body["template_id"] == "mr-warning"
    (rcpt,) = body["recipients"]
    assert "text" not in rcpt and set(rcpt) == {"mobiles", "what", "link"}
    assert len(rcpt["what"]) <= sms.DLT_VAR_MAX and rcpt["link"].startswith("http")
    row = db.query(SmsLog).filter(SmsLog.kind == "warning").one()
    assert row.body.startswith("AnnRakshak: तुमच्या शेतासाठी इशारा:") and row.provider_ref == "req-1"


def test_a_language_without_its_template_goes_in_english_not_half_and_half(db, monkeypatch):
    calls = msg91_on(monkeypatch, {f"{n}:en": f"en-{n}" for n in sms.DLT})
    kb = get_kb()
    farm = a_farmer(db, lang="mr")
    fu = a_question(db, farm)
    notify.verdict_reached(db, kb, farm, fu.problem_id, "rice_blast")
    body = calls[-1]
    assert body["template_id"] == "en-verdict"
    assert body["recipients"][0]["what"] == "Rice blast"
    assert body["recipients"][0]["step"] == "Keep water standing in field"


def test_the_expert_s_answer_by_msg91_says_what_to_do_in_the_farmer_s_language(db, monkeypatch):
    """The registered verdict template carried the disease's name and a link,
    which opens nothing on a basic phone: the 'first step' the free text gave
    was dropped on the one path that reaches India's phones."""
    calls = msg91_on(monkeypatch, {f"{n}:en": f"en-{n}" for n in sms.DLT} | {"verdict:mr": "mr-verdict"})
    kb = get_kb()
    farm = a_farmer(db, lang="mr")
    fu = a_question(db, farm)
    notify.verdict_reached(db, kb, farm, fu.problem_id, "rice_blast")
    (rcpt,) = calls[-1]["recipients"]
    assert calls[-1]["template_id"] == "mr-verdict" and rcpt["step"] == "शेतात पाणी साचलेले ठेवा"
    row = db.query(SmsLog).filter(SmsLog.kind == "verdict").one()
    assert "पहिले पाऊल: शेतात पाणी साचलेले ठेवा." in row.body and "1800-180-1551" in row.body


def test_every_problem_has_a_first_step_that_fits_a_dlt_slot():
    """Cut at thirty characters, a step says half of something; so each is
    written short, by hand, in every language a template is registered in."""
    kb = get_kb()
    for target in kb.targets:
        step = kb.advisories[target].get("sms_step") or {}
        for lang in sms.DLT_LANGS:
            assert step.get(lang), f"{target} has no {lang} step for the verdict SMS"
            assert len(step[lang]) <= sms.DLT_VAR_MAX, f"{target} {lang}: {step[lang]!r} does not fit"
            assert sms.clip(step[lang]) == step[lang]


def test_the_delivery_report_turns_a_dropped_message_into_a_retry(db, monkeypatch, client):
    calls = msg91_on(monkeypatch, {f"{n}:en": f"en-{n}" for n in sms.DLT})
    monkeypatch.setattr(config, "MSG91_DLR_SECRET", "dlr-secret")
    kb = get_kb()
    farm = a_farmer(db)
    a_warning(db, farm, DAY)
    assert notify.sms_alerts(db, kb, farm, DAY) == 1
    db.commit()
    report = {"data": [{"requestId": "req-1", "report": [{"status": "2", "desc": "FAILED"}]}]}
    assert client.post("/api/sms/report/wrong", json=report).status_code == 403
    assert client.post("/api/sms/report/dlr-secret", json=report).json() == {"updated": 1}
    db.expire_all()
    assert db.query(SmsLog).filter(SmsLog.kind == "warning").one().status == "failed"
    assert notify.sms_alerts(db, kb, farm, DAY + timedelta(minutes=30)) == 1  # tried again
    assert len(calls) == 2


# --------------------------------------------------------------------------
# Outbreaks, office advisories and the expert's answer, by SMS
# --------------------------------------------------------------------------

NEIGHBOUR = "+919812345678"


def test_an_outbreak_confirmed_next_door_reaches_the_neighbour_at_once_by_every_channel(db, phone, monkeypatch):
    """A verdict on one field used to leave the farms around it a row in a
    table until the watcher came by: no event in the open app, no SMS ever.
    And it is sent off the expert's request: pushing, texting and emailing
    every farm in a dense village held the expert's "confirm" for minutes."""
    from app import services
    from app.models import Alert, Case, PushSubscription

    kb = get_kb()
    monkeypatch.setattr(clock, "now", lambda: DAY)
    handed: list[list[int]] = []
    monkeypatch.setattr(notify, "_spawn", handed.append)
    events, pushes = [], []
    monkeypatch.setattr(notify.broker, "publish", lambda fid, ev: events.append((fid, ev)) or 1)
    monkeypatch.setattr(notify, "webpush", lambda sub, data, **kw: pushes.append(kw["headers"]))
    origin = a_farmer(db)
    near = a_farmer(db, number=NEIGHBOUR, lang="mr")
    near.lat, near.lon = origin.lat + 0.01, origin.lon
    db.add(PushSubscription(farm_id=near.id, user_id=near.user_id, endpoint="https://fcm.googleapis.com/x",
                            p256dh="B" * 60, auth="a" * 16))
    problem = Problem(farm_id=origin.id, status="open")
    db.add(problem)
    db.flush()
    case = Case(problem_id=problem.id, reason="UNSURE")
    db.add(case)
    db.commit()
    services.resolve_case(db, kb, case, verdict="confirmed", final_label="rice_blast", expert_name="Dr. Kale",
                          notes=None, referred_to_lab=False)
    alert = db.query(Alert).filter(Alert.farm_id == near.id, Alert.trigger == "spread").one()
    assert handed == [[alert.id]], "handed to a thread of its own"
    assert not pushes and not phone.to(NEIGHBOUR) and (near.id, "alert") not in {
        (fid, ev["type"]) for fid, ev in events}, "nothing sent on the expert's request"

    notify.deliver_in_background(handed[0])
    db.expire_all()
    alert = db.get(Alert, alert.id)
    assert (near.id, "alert") in {(fid, ev["type"]) for fid, ev in events}
    assert {"Urgency": "high"} in pushes and alert.notified_at is not None
    (text,) = [m for m in phone.to(NEIGHBOUR) if m["kind"] == "warning"]
    assert "करपा" in text["text"] or "blast" in text["text"].lower()


def test_a_high_office_advisory_is_texted_and_a_medium_one_is_not(db, phone):
    from app.models import Alert

    kb = get_kb()
    farm = a_farmer(db)
    for level, target in (("medium", "rice_brown_spot"), ("high", "rice_blast")):
        db.add(Alert(farm_id=farm.id, target=target, trigger="officer", level=level,
                     reason={"en": "The district office warns of blast."}, tasks={"en": ["Look at the leaves."]},
                     issued_on=DAY.date()))
    db.commit()
    assert notify.sms_alerts(db, kb, farm, DAY) == 1
    assert notify.sms_alerts(db, kb, farm, DAY + timedelta(minutes=30)) == 0  # once
    assert notify.sms_alerts(db, kb, farm, NIGHT) == 0


def an_officer(db) -> User:
    officer = User(role="expert", name="Dr. Kale", email="kale@kvk.test")
    db.add(officer)
    db.commit()
    return officer


def test_a_high_advisory_sent_at_night_is_emailed_in_the_morning(db, phone, mail):
    """Held overnight as promised, and then never emailed: by six it was
    yesterday's alert, and the email sweep read only today's. The officer's
    preview said 'emailed … held until 6 am'."""
    from app import office

    kb = get_kb()
    farm = a_farmer(db, email="sunita@example.in")
    out = office.issue(db, kb, target="rice_blast", crop="rice", districts=["Bhandara"], kind="advisory",
                       level="high", note=None, officer=an_officer(db), demo=False, today=NIGHT.date())
    assert out["sent"] == 1
    assert notify.deliver_now(db, kb, out["alert_ids"], now=NIGHT)["emails"] == 0
    assert mail == [], "an office does not write at 22:00"
    morning = NIGHT.replace(hour=6, minute=5) + timedelta(days=1)
    assert notify.email_alerts(db, kb, farm, None, morning) in notify.WENT
    (sent,) = mail
    assert sent["to"] == "sunita@example.in"
    assert notify.email_alerts(db, kb, farm, None, morning + timedelta(minutes=30)) is None  # once


def test_a_high_advisory_to_every_farm_does_not_text_a_harvested_field(db, phone):
    """'Every rice farm in Bhandara' reached fields whose rice came off a
    month ago, and a high one went to their phones as 'check your field for
    blast today'."""
    from app import office
    from app.models import Alert

    kb = get_kb()
    growing = a_farmer(db)
    cut = a_farmer(db, number=NEIGHBOUR)
    cut.status, cut.harvested_on = "fallow", DAY.date() - timedelta(days=30)
    db.commit()
    out = office.issue(db, kb, target="rice_blast", crop="rice", districts=["Bhandara"], kind="advisory",
                       level="high", note=None, officer=an_officer(db), demo=False, today=DAY.date())
    assert out["sent"] == 1
    assert {a.farm_id for a in db.query(Alert).all()} == {growing.id}
    notify.deliver_now(db, kb, out["alert_ids"], now=DAY)
    assert phone.to(E164) and not phone.to(NEIGHBOUR)

    # And an alert made before the harvest was marked does not reach it either.
    db.add(Alert(farm_id=cut.id, target="rice_blast", trigger="spread", level="high",
                 reason={"en": "Blast was confirmed nearby."}, tasks={"en": ["Look at the leaves."]},
                 issued_on=DAY.date()))
    db.commit()
    assert notify.sms_alerts(db, kb, cut, DAY) == 0
    assert notify.deliver_push(db, kb, cut, DAY) == 0 and not phone.to(NEIGHBOUR)


def test_the_verdict_sms_says_what_to_do_and_a_failed_one_is_sent_again(db, phone, monkeypatch):
    """'Open it to see what to do' with a link a basic phone cannot open told
    the farmer the disease and nothing they could do; and one provider error
    lost the message for good, because no sweep ever looked at verdicts."""
    monkeypatch.setattr(notify, "push", lambda *a, **k: {"sent": 0, "removed": 0, "failed": 0})
    kb = get_kb()
    farm = a_farmer(db, lang="mr")
    fu = a_question(db, farm)
    phone.fail = True
    assert notify.verdict_reached(db, kb, farm, fu.problem_id, "rice_blast")["sms"] == "failed"
    phone.fail = False
    assert notify.sms_alerts(db, kb, farm, NIGHT) == 1  # the answer does not wait for morning
    text = phone.sent[-1]["text"]
    assert "1800-180-1551" in text and "पहिले पाऊल" in text
    assert notify.sms_alerts(db, kb, farm, NIGHT + timedelta(minutes=30)) == 0


def test_the_same_twice_goes_to_an_expert_and_the_farmer_is_told_so(client, phone, asked):
    """'No change' only ever asked again in four days, for ever: a treatment
    that was not working never reached anyone who could change it."""
    reply(client, "2")
    with SessionLocal() as s:
        again = s.scalar(select(FollowUp).where(FollowUp.response.is_(None)))
        again.due_on = clock.today()
        s.commit()
        problem_id = again.problem_id
    out = reply(client, "2").json()
    assert out["escalated"] is True
    with SessionLocal() as s:
        case = s.scalar(select(Case).where(Case.problem_id == problem_id))
        assert case.status == "open" and case.reason == "FOLLOWUP_NO_CHANGE"
    assert "विशेषज्ञ" in phone.sent[-1]["text"]  # not "we will ask again"


def test_the_registration_sheet_has_every_message_with_typed_slots():
    """What dlt_sheet.py writes is pasted into the DLT portal. Since January
    2026 an untyped slot is refused there, and so are more than three."""
    import dlt_sheet

    sheet = dlt_sheet.sheet()
    assert "{#var#} |" not in sheet
    for name, (_, words) in sms.DLT.items():
        for lang in sms.DLT_LANGS:
            text = sms.dlt_wording(name, lang)
            assert f"| `{name}:{lang}` | {text} |" in sheet
            slots = re.findall(r"{(\w+)}", words[lang])
            assert "{#var#}" not in text and text.count("{#") == len(slots) <= 3, (name, lang)
            assert text.count("{#url#}") == slots.count("link"), (name, lang)
            assert "AnnRakshak" in text
