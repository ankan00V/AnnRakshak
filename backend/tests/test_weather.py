# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Weather rules, spray windows, water balance, notices and their delivery
(in-app, phone, email). Weather is synthetic and hour-by-hour so every rule can
be driven exactly; nothing here touches the network."""

import asyncio
import email
import email.policy
import html
import re
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import clock, mailer, notify, services, watch
from app.db import Base, SessionLocal, engine
from app.engine import agromet, agroweather
from app.engine.weather import Day, Window
from app.kb import get_kb
from app.main import app
from app.models import EmailLog, Farm, Notice, Problem, PushSubscription, User

kb = get_kb()
AM = kb.agromet
NOW = datetime(2026, 9, 15, 10, 0)  # a Tuesday, 10 am IST


def bundle(hour=None, day=None, now=NOW) -> dict:
    """Seven past and seven coming days of calm, dry, mild weather; `hour(t, row)`
    and `day(d, row)` may change any row."""
    start = datetime.combine(now.date() - timedelta(days=7), datetime.min.time())
    hours, days = [], []
    for i in range(14 * 24):
        t = start + timedelta(hours=i)
        row = {"t": t.strftime("%Y-%m-%dT%H:%M"), "temp": 27.0, "rh": 65, "dew": 19.0, "feels": 28.0,
               "precip": 0.0, "prob": 5, "code": 1, "cloud": 30, "vis": 20000, "wind": 8.0, "gust": 14.0,
               "wdir": 250, "uv": 6.0 if 9 <= t.hour <= 15 else 0.5, "et0": 0.2, "pressure": 1010.0,
               "is_day": 1 if 6 <= t.hour < 18 else 0, "soil_t0": 26.0, "soil_t6": 25.0,
               "sm0": 0.30, "sm1": 0.31, "sm3": 0.32, "sm9": 0.34}
        if hour:
            hour(t, row)
        hours.append(row)
    for k in range(14):
        d = now.date() - timedelta(days=7) + timedelta(days=k)
        row = {"on": d.isoformat(), "tmin": 22.0, "tmax": 31.0, "feels_max": 33.0, "rain": 0.0, "prob": 5,
               "rain_hours": 0, "wind_max": 12.0, "gust_max": 20.0, "wdir": 250, "uv_max": 7.0,
               "sunshine_s": 30000, "radiation": 20.0, "et0": 4.5, "code": 1, "sunrise": None, "sunset": None}
        if day:
            day(d, row)
        days.append(row)
    return {"lat": 21.17, "lon": 79.65, "fetched_at": now.isoformat(), "stale": False,
            "current": {"temp": 27.5, "feels": 29.0, "rh": 64, "precip": 0.0, "wind": 8.0, "gust": 14.0,
                        "wdir": 250, "uv": 6.0, "cloud": 30, "vis": 20000, "pressure": 1009.0, "code": 1,
                        "is_day": 1, "time": now.isoformat()},
            "hours": hours, "days": days,
            "source": {"forecast": "test", "current": "test", "soil": "test", "et0": "test"}}


def rules(b, crop="rice", stage="tillering", **kw):
    return {a["rule"]: a for a in agromet.evaluate(b, AM, crop, stage, NOW, **kw)}


def ahead(t, h0, h1):
    return NOW + timedelta(hours=h0) <= t < NOW + timedelta(hours=h1)


# --- rules ---------------------------------------------------------------------

def test_calm_dry_day_has_a_spray_window_and_no_warnings():
    r = rules(bundle(day=lambda d, row: row.update(rain=6.0) if d < NOW.date() else None))
    assert "spray_window" in r and not r["spray_window"]["notify"]
    assert not [a for a in r.values() if a["severity"] == "warning"]
    assert "irrigate" not in r  # a week of rain covered the crop's use


def test_thunderstorm_is_a_warning_with_the_hour():
    b = bundle(hour=lambda t, row: row.update(code=95, prob=70) if t == NOW.replace(hour=17) else None)
    a = rules(b)["thunderstorm"]
    assert a["severity"] == "warning" and a["key"] == f"thunderstorm:{NOW.date()}"
    assert agromet.render(a, AM, "en", "rice", NOW)["title"] == "Thunderstorm likely today 17:00"
    assert agromet.render(a, AM, "mr", "rice", NOW)["title"].startswith("आज 17:00")


def test_heavy_rain_replaces_hold_irrigation():
    tomorrow = NOW.date() + timedelta(days=1)
    b = bundle(hour=lambda t, row: row.update(precip=4.0, prob=90) if t.date() == tomorrow else None,
               day=lambda d, row: row.update(rain=96.0, prob=90) if d == tomorrow else None)
    r = rules(b)
    assert r["heavy_rain"]["values"]["mm"] == 96 and "rain_skip_irrigation" not in r
    assert "Heavy rain tomorrow: about 96 mm" == agromet.render(r["heavy_rain"], AM, "en", "rice", NOW)["title"]


def test_moderate_rain_holds_irrigation():
    b = bundle(hour=lambda t, row: row.update(precip=1.0, prob=80) if ahead(t, 20, 34) else None)
    r = rules(b)
    assert r["rain_skip_irrigation"]["values"] == {"mm": 14, "prob": 80}


def test_humid_warm_hours_flag_fungal_weather():
    b = bundle(hour=lambda t, row: row.update(rh=95, temp=24.0) if ahead(t, 0, 14) else None)
    a = rules(b)["fungal_weather"]
    assert a["values"]["hours"] == 14 and a["severity"] == "advice"


def test_heat_at_flowering_uses_the_lower_threshold():
    hot = bundle(day=lambda d, row: row.update(tmax=36.0) if d == NOW.date() + timedelta(days=1) else None)
    assert rules(hot, "rice", "flowering")["heat_crop"]["values"]["why"] == "flowering"
    assert "heat_crop" not in rules(hot, "rice", "tillering")
    very = bundle(day=lambda d, row: row.update(tmax=39.0) if d == NOW.date() else None)
    assert rules(very, "cotton", "vegetative")["heat_crop"]["values"]["why"] == "any"


def test_gusts_fog_and_frost():
    b = bundle(hour=lambda t, row: row.update(gust=52.0) if t == NOW.replace(hour=15) else
               row.update(vis=400) if t == NOW.replace(hour=13) else None)
    r = rules(b)
    assert r["strong_wind"]["values"]["gust"] == 52 and r["fog"]["values"]["vis"] == 400
    frost_night = NOW.date() + timedelta(days=1)
    f = bundle(hour=lambda t, row: row.update(cloud=5, wind=2.0) if t.date() == frost_night and t.hour < 8 else None,
               day=lambda d, row: row.update(tmin=3.0) if d == frost_night else None)
    r = rules(f)
    assert "frost" in r and "cold" not in r


def test_rain_after_a_logged_spray():
    b = bundle(hour=lambda t, row: row.update(precip=1.5, prob=90) if ahead(t, 1, 4) else None)
    spray = {"id": 7, "at": NOW - timedelta(hours=1), "product": "Mancozeb"}
    a = rules(b, sprays=[spray])["rain_after_spray"]
    assert a["key"] == "rain_after_spray:7" and a["values"]["verb"] == "future"
    txt = agromet.render(a, AM, "en", "rice", NOW)["text"]
    assert "Mancozeb at 09:00" in txt and "is expected" in txt


def test_no_spray_window_only_notifies_a_farm_with_a_problem():
    windy = bundle(hour=lambda t, row: row.update(wind=26.0, gust=40.0))
    assert rules(windy, needs_spray=True)["spray_no_window"]["notify"]
    a = rules(windy, needs_spray=False)["spray_no_window"]
    assert not a["notify"]
    assert agromet.render(a, AM, "en", "rice", NOW)["text"].startswith("Wind up to 26 km/h")


def test_spray_hours_explain_themselves():
    b = bundle(hour=lambda t, row: row.update(prob=70) if ahead(t, 2, 3) else None)
    hours = agromet.spray_hours(b, NOW, AM["spray"], horizon=6)
    assert hours[0]["status"] == "avoid" and hours[0]["reasons"][0][0] == "rain"  # rain within the rain-free period
    assert hours[4]["status"] == "good"


def test_water_balance_asks_for_irrigation_in_a_dry_week_but_not_at_maturity():
    b = bundle()  # no rain for a week, ET0 4.5 mm/day
    r = rules(b, "maize", "silking")
    assert r["irrigate"]["values"]["deficit"] == round(4.5 * 7 * 1.2)
    assert "irrigate" not in rules(b, "maize", "maturity")
    wb = agromet.water_balance(b, NOW.date(), 0.5, AM["thresholds"], "maize", stop=True)
    assert wb["verdict"] == "stop_stage"


def test_a_rainfed_field_is_never_told_to_irrigate():
    """Most kharif fields have no well or canal. The same dry week is a
    'dry spell' note with what can be done without water, never 'irrigate',
    and never 'hold irrigation' either."""
    b = bundle()
    r = rules(b, "maize", "silking", irrigation="rainfed")
    assert "irrigate" not in r and "dry_spell" in r and not r["dry_spell"]["notify"]
    assert agromet.water_balance(b, NOW.date(), 1.2, AM["thresholds"], "maize", False, "rainfed")["verdict"] == "dry"
    wet = bundle(hour=lambda t, row: row.update(precip=1.0, prob=80) if ahead(t, 1, 20) else None)
    assert "rain_skip_irrigation" in rules(wet) and "rain_skip_irrigation" not in rules(wet, irrigation="rainfed")
    assert "irrigate" in rules(b, "maize", "silking", irrigation="borewell")


def test_rain_coming_to_a_dry_rainfed_field_is_said_as_rain_coming():
    b = bundle(day=lambda d, row: row.update(rain=12.0, prob=80) if d == NOW.date() + timedelta(days=1) else None)
    assert agromet.water_balance(b, NOW.date(), 1.2, AM["thresholds"], "maize", False, "rainfed")["verdict"] == "rain_due"


def test_the_irrigate_notice_is_said_once_per_dry_spell():
    """Keyed by the day, the same shortfall went out every morning."""
    tue = rules(bundle(), "maize", "silking")["irrigate"]["key"]
    wed = {a["rule"]: a for a in agromet.evaluate(bundle(now=NOW + timedelta(days=1)), AM, "maize", "silking",
                                                   NOW + timedelta(days=1))}["irrigate"]["key"]
    assert tue == wed == "irrigate:2026-09-14"


def test_an_explicit_zero_percent_chance_is_not_useful_rain():
    b = bundle(day=lambda d, row: row.update(rain=8.0, prob=0) if d == NOW.date() + timedelta(days=1) else None)
    assert agromet.water_balance(b, NOW.date(), 1.2, AM["thresholds"], "maize", False)["verdict"] == "irrigate"


def test_rain_is_read_for_the_hour_it_fell_in():
    """An hourly rain figure covers the hour before its label. Rain labelled
    14:00 fell 13:00–14:00: within four hours of a 09:00 spray that ends at
    10:00, so 09:00 is not a good hour; and rain labelled 10:00 fell before a
    10:00 spray, so it did not wash it off."""
    b = bundle(hour=lambda t, row: row.update(precip=3.0, prob=90) if t == NOW.replace(hour=14) else None)
    by_hour = {h["t"]: h["status"] for h in agromet.spray_hours(b, NOW - timedelta(hours=1), AM["spray"])}
    assert by_hour["2026-09-15T09:00"] != "good" and by_hour["2026-09-15T14:00"] == "good"
    before = bundle(hour=lambda t, row: row.update(precip=3.0, prob=90) if t == NOW else None)
    spray = {"id": 3, "at": NOW, "product": None}
    assert "rain_after_spray" not in {a["rule"] for a in agromet.evaluate(
        before, AM, "rice", "tillering", NOW + timedelta(hours=2), sprays=[spray])}
    last = bundle(hour=lambda t, row: row.update(precip=3.0, prob=90) if t == NOW + timedelta(hours=6) else None)
    assert "rain_after_spray" in {a["rule"] for a in agromet.evaluate(
        last, AM, "rice", "tillering", NOW + timedelta(hours=7), sprays=[spray])}


def test_every_rule_renders_in_every_language():
    b = bundle()
    fake_values = {
        "thunderstorm": {"when": "2026-09-15T17:00"}, "heavy_rain": {"day": "2026-09-16", "mm": 80},
        "strong_wind": {"when": "2026-09-15T15:00", "gust": 50}, "frost": {"day": "2026-09-16", "tmin": 3},
        "rain_after_spray": {"product": None, "time": "09:00", "mm": 3.1, "hours": 6, "verb": "past"},
        "heat_crop": {"day": "2026-09-16", "tmax": 36, "why": "flowering"},
        "fungal_weather": {"hours": 20, "tmin": 22, "tmax": 27},
        "spray_no_window": {"reasons": [["rain", 70], ["calm", None]]},
        "rain_skip_irrigation": {"mm": 14, "prob": 80}, "irrigate": {"etc": 30, "rain": 2, "deficit": 28},
        "dry_spell": {"etc": 30, "rain": 2, "deficit": 28},
        "heat_people": {"day": "2026-09-15", "uv": 9, "tmax": 37, "feels": 42}, "cold": {"day": "2026-09-16", "tmin": 8},
        "fog": {"when": "2026-09-16T06:00", "vis": 300},
        "spray_window": {"start": "2026-09-15T16:00", "end": "2026-09-15T18:00", "wind": 7},
        "greenness_drop": {"before": 0.71, "after": 0.55, "d1": "2026-09-01", "d2": "2026-09-11", "source": "Sentinel-2"},
    }
    assert set(fake_values) == {r["id"] for r in AM["rules"]}
    for rid, values in fake_values.items():
        rule = next(r for r in AM["rules"] if r["id"] == rid)
        adv = {"rule": rid, "severity": rule["severity"], "category": rule["category"], "notify": rule["notify"],
               "key": rid, "values": values, "valid_until": "2026-09-16T00:00"}
        for lang in ("en", "hi", "mr"):
            r = agromet.render(adv, AM, lang, "rice", NOW)
            assert r["title"] and r["text"] and r["do"]
            assert not re.search(r"[{}]", r["title"] + r["text"]), (rid, lang)
    assert b  # the builder itself is sound


def test_view_has_every_parameter_the_farmer_asked_for():
    v = agromet.view(bundle(), AM, "rice", "flowering", NOW, "en")
    for k in ("temp", "feels", "rh", "dew", "precip", "prob_3h", "wind", "gust", "wdir", "uv", "uv_band",
              "cloud", "vis", "pressure", "pressure_trend_24h"):
        assert k in v["current"], k
    assert len(v["hourly"]) == 48 and len(v["daily"]) == 7
    assert {"rain", "prob", "gust_max", "uv_max", "sunshine_h", "et0"} <= set(v["daily"][0])
    assert v["soil"]["moisture"][3]["pct"] == 34 and v["water"]["available"]
    assert v["current"]["pressure_trend_24h"] == -1.0


# --- sources --------------------------------------------------------------------

def test_hargreaves_matches_fao56():
    # FAO-56 Example 8: 20° S on 3 September -> Ra = 32.2 MJ m-2 day-1
    assert agroweather.extraterrestrial_radiation(-20, 246) == pytest.approx(32.2, abs=0.2)
    # Nagpur in mid-September, 24/31 °C: Open-Meteo's Penman-Monteith said ~4.2 mm
    assert agroweather.hargreaves_et0(24, 31, 21.15, 258) == pytest.approx(4.2, abs=0.6)


def test_openweather_forecast_fallback_parses_to_hours_and_days():
    ts = int(datetime(2026, 9, 15, 12, 0, tzinfo=agroweather.IST).timestamp())
    payload = {"list": [{"dt": ts + 3 * 3600 * i, "main": {"temp": 28 + i, "feels_like": 31, "humidity": 80,
                                                           "pressure": 1008},
                         "wind": {"speed": 3.0, "deg": 200, "gust": 6.0}, "visibility": 9000, "pop": 0.6,
                         "rain": {"3h": 3.0}, "clouds": {"all": 75}, "weather": [{"id": 501}], "sys": {"pod": "d"}}
                        for i in range(8)]}
    hours, days = agroweather.parse_owm_forecast(payload, 21.17)
    assert len(hours) == 24 and hours[0]["t"] == "2026-09-15T10:00" and hours[0]["precip"] == 1.0
    assert hours[0]["wind"] == 10.8 and hours[0]["prob"] == 60 and hours[0]["code"] == 63
    assert days[0]["et0"] > 0 and days[0]["rain"] == pytest.approx(sum(h["precip"] for h in hours if h["t"].startswith("2026-09-15")))
    assert agroweather.owm_code(211) == 95 and agroweather.owm_code(741) == 45 and agroweather.owm_code(800) == 0


# --- notices and delivery ------------------------------------------------------

@pytest.fixture()
def world(monkeypatch):
    calm_window = Window([Day(clock.today() - timedelta(6 - i), 60, 22, 31, 0.0) for i in range(10)], "test", clock.now())
    monkeypatch.setattr(services, "fetch_window", lambda lat, lon: calm_window)
    monkeypatch.setattr(services, "fetch_month_rain", lambda lat, lon: None)
    sent = []

    def fake_webpush(sub, data, **kw):
        sent.append((sub["endpoint"], data))
        if "gone" in sub["endpoint"]:
            from pywebpush import WebPushException

            class R:
                status_code = 410
            raise WebPushException("gone", response=R())

    monkeypatch.setattr(notify, "webpush", fake_webpush)
    monkeypatch.setattr(notify.live, "soil_ph_for", lambda db, farm, lat, lon, lang: {
        "value": 7.4, "how": "estimated", "band": "neutral", "source": "test"})
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        with SessionLocal() as db:
            # Sunita proved her address on her account; a field's mail can go
            # to that address and no other.
            owner = User(role="farmer", name="Sunita", email="sunita@example.in", lang="mr")
            db.add(owner)
            db.flush()
            db.add(Farm(farmer_name="Sunita", crop="rice", sowing_date=NOW.date() - timedelta(days=80),
                        district="Bhandara", lat=21.17, lon=79.65, area_acres=2, lang="mr", user_id=owner.id))
            db.commit()
        yield c, sent


def storm(t, row):
    if t == NOW.replace(hour=17):
        row.update(code=95, prob=80)


def humid(t, row):
    if ahead(t, 0, 14):
        row.update(rh=95, temp=24.0)


def run(b, now=NOW):
    return watch.cycle(now=now, fetch=lambda lat, lon: b)


def test_the_day_four_check_is_actually_asked(world):
    """A follow-up was scheduled, shown on the home screen, and otherwise left
    to the farmer to remember. So "it got worse" — the answer that re-escalates
    to an expert — only ever came from someone who happened to open the app on
    the right day. The check meant to catch a treatment that did not work was
    the one nobody was asked to make."""
    from app.models import FollowUp, Problem

    with SessionLocal() as db:
        problem = Problem(farm_id=1, target="rice_brown_spot")
        db.add(problem)
        db.flush()
        db.add(FollowUp(problem_id=problem.id, due_on=NOW.date()))
        db.commit()

    b = bundle()
    first = run(b)
    assert first.get("followups", 0) >= 1, "nobody was asked how the crop is"

    again = run(b)
    assert again.get("followups", 0) == 0, "asked twice for the same follow-up"

    with SessionLocal() as db:
        fu = db.query(FollowUp).order_by(FollowUp.id.desc()).first()
        assert fu.reminded_at is not None


def test_a_follow_up_already_answered_is_not_asked_again(world):
    from app.models import FollowUp, Problem

    with SessionLocal() as db:
        problem = Problem(farm_id=1, target="rice_brown_spot")
        db.add(problem)
        db.flush()
        db.add(FollowUp(problem_id=problem.id, due_on=NOW.date(), response="improved"))
        db.commit()
    assert run(bundle()).get("followups", 0) == 0


def test_watch_issues_each_notice_once(world):
    b = bundle(hour=lambda t, row: (storm(t, row), humid(t, row)))
    first = run(b)
    again = run(b)
    assert first["notices"] >= 2 and again.get("notices", 0) == 0
    with SessionLocal() as db:
        rules_ = {n.rule for n in db.query(Notice).all()}
    assert {"thunderstorm", "fungal_weather"} <= rules_


def test_phone_gets_warnings_at_night_and_advice_waits_for_morning(world):
    c, sent = world
    c.post("/api/farms/1/push/subscribe", json={"endpoint": "https://fcm.googleapis.com/fcm/send/abc",
                                                "keys": {"p256dh": "B" * 60, "auth": "a" * 16}})
    night = NOW.replace(hour=23)
    b = bundle(now=night, hour=lambda t, row: (row.update(code=95, prob=80) if t == night.replace(hour=23) + timedelta(hours=2) else None,
                                               row.update(rh=95, temp=24.0) if night <= t < night + timedelta(hours=14) else None))
    watch.cycle(now=night, fetch=lambda lat, lon: b)
    titles = [d for _, d in sent]
    assert len(titles) == 1 and "वादळी" in titles[0]  # the storm, in Marathi; fungal advice held
    watch.cycle(now=night + timedelta(hours=8), fetch=lambda lat, lon: b)  # 07:00
    assert any("बुरशी" in d for _, d in sent[1:])  # held advice goes out in the morning


def test_gone_phone_is_forgotten(world):
    c, sent = world
    c.post("/api/farms/1/push/subscribe", json={"endpoint": "https://fcm.googleapis.com/fcm/send/gone",
                                                "keys": {"p256dh": "B" * 60, "auth": "a" * 16}})
    assert c.post("/api/farms/1/push/test").json()["removed"] == 1
    with SessionLocal() as db:
        assert db.query(PushSubscription).count() == 0


def test_warning_email_right_away_and_one_summary_a_day(world):
    c, _ = world
    assert c.put("/api/farms/1/contact", json={"email": "not-an-email"}).status_code == 422
    r = c.put("/api/farms/1/contact", json={"email": "sunita@example.in", "email_pref": "warnings"}).json()
    assert r["email"] == "sunita@example.in" and r["email_delivery"] == "outbox"
    b = bundle(hour=lambda t, row: (storm(t, row), humid(t, row)))
    stats = run(b)
    assert stats["alert_emails"] == 1 and stats["digests"] == 1
    assert run(b).get("digests", 0) == 0  # once per day
    with SessionLocal() as db:
        logs = db.query(EmailLog).order_by(EmailLog.id).all()
        assert [x.kind for x in logs] == ["alert", "digest"] and all(x.status == "outbox" for x in logs)
        # 'warnings' mode: the fungal advice is not emailed on its own, only the storm
        assert logs[0].subject.startswith("⚠") and "वादळी" in logs[0].subject
    msgs = [email.message_from_bytes(f.read_bytes(), policy=email.policy.default) for f in mailer.OUTBOX.glob("*.eml")]
    digest = next(m for m in msgs if "आज तुमचे पीक भात" in m["Subject"])
    assert digest["List-Unsubscribe"] and "Sunita" in digest.get_body(("plain",)).get_content()
    body = digest.get_body(("plain",)).get_content()
    assert "सामू (pH) 7.4" in body and "हवामान:" in body  # pH and the weather's own row, in Marathi
    # The emblem travels inside the email, and the summary is short enough to read at a glance.
    html_part = digest.get_body(("html",))
    assert "cid:emblem@annrakshak" in html_part.get_content()
    assert any(p.get_content_type() == "image/png" for p in digest.walk())
    assert len(body.split()) < 160


def test_email_refusals_carry_a_code_and_never_the_mail_servers_words(world, monkeypatch):
    """The farmer reads these in their own language, which the app can only do
    from a code. And why the mail server refused (its host, its account) is
    for the log, never the farmer's screen."""
    c, _ = world
    bad = c.put("/api/farms/1/contact", json={"email": "not-an-email"})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "email_invalid"
    none = c.post("/api/farms/1/email/test")
    assert none.status_code == 409 and none.json()["detail"]["code"] == "email_missing"
    c.put("/api/farms/1/contact", json={"email": "sunita@example.in"})

    def refuse(*a, **kw):
        raise agroweather.AgroWeatherUnavailable("offline in tests")
    monkeypatch.setattr(agroweather, "bundle", refuse)
    monkeypatch.setattr(mailer, "send", lambda *a, **kw: ("failed", "smtp.internal.example:587 535 auth for ops@x"))
    r = c.post("/api/farms/1/email/test")
    assert r.status_code == 502 and r.json()["detail"]["code"] == "email_not_sent"
    assert "smtp.internal" not in r.text and "ops@x" not in r.text


def test_a_fields_mail_goes_only_to_the_address_the_account_proved(world):
    """Typed freely, a field's email was the one address nobody had to prove:
    a typo or a stranger's address got the farmer's crop and village mailed to
    it, on the app's name."""
    c, _ = world
    r = c.put("/api/farms/1/contact", json={"email": "stranger@example.com", "email_pref": "all"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "email_unproved"
    assert c.get("/api/farms/1/contact").json()["email"] is None
    # The proved one, however it is capitalised, is taken as the account has it.
    ok = c.put("/api/farms/1/contact", json={"email": "Sunita@Example.in", "email_pref": "all"})
    assert ok.status_code == 200 and ok.json()["email"] == "sunita@example.in"
    assert ok.json()["account_email"] == "sunita@example.in"
    # And no address at all is always allowed: that is turning mail off.
    assert c.put("/api/farms/1/contact", json={"email": None}).json()["email"] is None


def test_a_field_whose_owner_proved_no_address_takes_none(world):
    c, _ = world
    with SessionLocal() as db:
        db.get(User, 1).email = None
        db.commit()
    r = c.put("/api/farms/1/contact", json={"email": "sunita@example.in"})
    assert r.status_code == 409 and c.get("/api/farms/1/contact").json()["account_email"] is None


def test_unsubscribe_link_asks_and_the_button_turns_emails_off(world):
    """Opening the link changes nothing: mail scanners open every link in a
    message before the farmer does, and used to switch their warnings off."""
    c, _ = world
    c.put("/api/farms/1/contact", json={"email": "sunita@example.in"})
    with SessionLocal() as db:
        farm = db.get(Farm, 1)
        farm.lang = "en"
        token = farm.email_token
        db.commit()
    page = c.get(f"/api/email/unsubscribe?token={token}").text
    assert '<form method="post"' in page and f"token={token}" in page
    assert c.get("/api/farms/1/contact").json()["email_pref"] != "off"       # a scanner's visit did nothing
    assert "any more" in c.post(f"/api/email/unsubscribe?token={token}").text
    assert c.get("/api/farms/1/contact").json()["email_pref"] == "off"
    assert "expired" in c.get("/api/email/unsubscribe?token=nope").text


def test_a_mail_programs_one_click_unsubscribe_still_acts_at_once(world):
    """RFC 8058: the mail program POSTs List-Unsubscribe=One-Click to the link."""
    c, _ = world
    c.put("/api/farms/1/contact", json={"email": "sunita@example.in"})
    with SessionLocal() as db:
        token = db.get(Farm, 1).email_token
    r = c.post(f"/api/email/unsubscribe?token={token}", data={"List-Unsubscribe": "One-Click"})
    assert r.status_code == 200
    assert c.get("/api/farms/1/contact").json()["email_pref"] == "off"


def test_the_unsubscribe_page_speaks_the_farms_language(world):
    from app.routers.weather import UNSUB_TEXT

    c, _ = world
    c.put("/api/farms/1/contact", json={"email": "sunita@example.in"})
    with SessionLocal() as db:
        farm = db.get(Farm, 1)
        farm.lang = "mr"
        token = farm.email_token
        db.commit()
    page = c.get(f"/api/email/unsubscribe?token={token}").text
    assert UNSUB_TEXT["ask"]["mr"] in page and UNSUB_TEXT["button"]["mr"] in page and 'lang="mr"' in page
    # The page escapes the quotes round the section's name, as it must.
    assert UNSUB_TEXT["done"]["mr"] in html.unescape(c.post(f"/api/email/unsubscribe?token={token}").text)


def test_weather_endpoint_and_spray_log(world, monkeypatch):
    c, _ = world
    b = bundle(hour=humid)
    monkeypatch.setattr(agroweather, "bundle", lambda lat, lon: b)
    monkeypatch.setattr(clock, "now", lambda: NOW)
    v = c.get("/api/farms/1/weather?lang=hi").json()
    assert v["crop"]["stage"] == "flowering" and v["crop"]["kc"] == 1.2
    assert any(a["rule"] == "fungal_weather" for a in v["advisories"])
    s = c.post("/api/farms/1/sprays?lang=en", json={"product": "Tricyclazole"}).json()
    assert s["check"]["status"] in ("good", "caution", "avoid")
    with SessionLocal() as db:
        db.add(Problem(farm_id=1, target="rice_blast", status="open"))
        db.commit()
    run(b)
    n = c.get("/api/farms/1/notices?lang=en").json()
    assert n["unread"] >= 1 and n["items"][0]["title"]
    assert c.post("/api/farms/1/notices/read", json={}).json()["marked"] >= 1
    assert c.get("/api/farms/1/notices").json()["unread"] == 0


def test_broker_delivers_across_threads():
    async def main():
        q = notify.broker.subscribe(99)
        await asyncio.get_running_loop().run_in_executor(None, notify.broker.publish, 99, {"type": "notice", "id": 1})
        ev = await asyncio.wait_for(q.get(), 1)
        notify.broker.unsubscribe(99, q)
        return ev
    assert asyncio.run(main())["id"] == 1


def test_push_key_is_a_p256_point(world):
    c, _ = world
    import base64
    k = c.get("/api/push/key").json()["public_key"]
    raw = base64.urlsafe_b64decode(k + "=" * (-len(k) % 4))
    assert len(raw) == 65 and raw[0] == 4


# --- satellite (NDVI) ----------------------------------------------------------

def _scene(day: str, mean: float, cloud: int = 5, cover: int = 100, kind: str = "s2") -> dict:
    ts = int(datetime.fromisoformat(day + "T05:30:00").timestamp())
    return {"dt": ts, "type": kind, "cl": cloud, "dc": cover, "data": {"mean": mean, "p25": mean - .05, "p75": mean + .05}}


def test_cloudy_scenes_never_count():
    from app.engine import satellite
    rows = [_scene("2026-09-01", 0.70), _scene("2026-09-05", 0.20, cloud=90), _scene("2026-09-07", 0.25, cover=40),
            _scene("2026-09-09", 0.72, kind="l8")]
    s = satellite.parse_history(rows)
    assert [x["on"] for x in s] == ["2026-09-01", "2026-09-09"] and s[1]["source"] == "Landsat 8"


def test_a_greenness_drop_is_a_notice_but_not_while_ripening():
    from app.engine import satellite
    today = clock.today()
    series = [{"on": (today - timedelta(days=12)).isoformat(), "mean": 0.72, "p25": 0.7, "p75": 0.75, "source": "Sentinel-2", "cloud": 3},
              {"on": (today - timedelta(days=2)).isoformat(), "mean": 0.55, "p25": 0.5, "p75": 0.6, "source": "Sentinel-2", "cloud": 8}]
    s = satellite.summarize(series, "rice", "flowering", today)
    assert s["drop"] and s["change"] == -0.17 and s["band"] == "moderate"
    adv = satellite.evaluate(s, NOW)
    assert adv["rule"] == "greenness_drop" and adv["values"]["before"] == 0.72
    r = agromet.render(adv, AM, "en", "rice", NOW)
    assert "0.72 → 0.55" in r["title"] and "Sentinel-2" in r["text"]
    assert not satellite.summarize(series, "rice", "maturity", today)["drop"]  # ripening: NDVI falls anyway
    assert satellite.evaluate(satellite.summarize(series[:1], "rice", "flowering"), NOW) is None


def test_a_crop_filling_its_grain_or_a_change_of_satellite_is_not_a_drop():
    """NDVI falls as grain and pods fill: a 0.80 to 0.66 fall at rice grain
    filling or soybean pod filling raised a 'walk your field' notice and lifted
    every fired blast or rust warning to high, just before harvest. And a
    Landsat scene after a Sentinel one compared two instruments."""
    from app.engine import satellite
    today = clock.today()

    def scene(days_ago, mean, src="Landsat 8"):
        return {"on": (today - timedelta(days=days_ago)).isoformat(), "mean": mean, "p25": mean, "p75": mean,
                "source": src, "cloud": 3}

    falling = [scene(12, 0.80), scene(2, 0.66)]
    assert satellite.summarize(falling, "rice", "flowering", today)["drop"]
    for crop, stage in (("rice", "grain_filling"), ("maize", "grain_filling"), ("soybean", "pod_filling")):
        assert not satellite.summarize(falling, crop, stage, today)["drop"], (crop, stage)

    mixed = [scene(14, 0.70, "Landsat 8"), scene(10, 0.81, "Sentinel-2"), scene(2, 0.68, "Landsat 8")]
    s = satellite.summarize(mixed, "rice", "flowering", today)
    assert s["previous"]["source"] == "Landsat 8" and s["change"] == -0.02 and not s["drop"]
    assert (s["sensor"], s["pixel_m"]) == ("Landsat 8", 30)

    cloudy = [_scene("2026-09-01", 0.70, cloud=25)]
    assert satellite.parse_history(cloudy) == [], "a quarter of the scene under cloud is not a clear view"


def test_field_polygon_is_the_farm_area_but_never_below_the_minimum():
    import math

    from app.engine import satellite
    ring = satellite.square(21.17, 79.65, 0.4)["geometry"]["coordinates"][0]
    side_m = (ring[2][1] - ring[0][1]) * 111_320
    assert ring[0] == ring[-1] and math.isclose(side_m ** 2 / 10_000, satellite.MIN_HA, rel_tol=0.01)


def test_watch_creates_the_polygon_once_and_issues_a_greenness_notice(world, monkeypatch):
    from app.engine import satellite
    monkeypatch.setattr(satellite, "configured", lambda: True)
    made = []
    monkeypatch.setattr(satellite, "create_polygon", lambda name, lat, lon, ha: made.append(name) or {"id": "poly-1"})
    today = NOW.date()
    monkeypatch.setattr(satellite, "ndvi_series", lambda pid, d: [
        {"on": (today - timedelta(days=11)).isoformat(), "mean": 0.74, "p25": 0.7, "p75": 0.8, "source": "Sentinel-2", "cloud": 2},
        {"on": (today - timedelta(days=1)).isoformat(), "mean": 0.58, "p25": 0.5, "p75": 0.6, "source": "Sentinel-2", "cloud": 4}])
    stats = run(bundle())
    run(bundle())
    assert made == ["annrakshak-farm-1"] and stats["satellite"] == 1
    with SessionLocal() as db:
        n = db.query(Notice).filter(Notice.rule == "greenness_drop").one()
        assert db.get(Farm, 1).agro_polygon_id == "poly-1" and n.values["after"] == 0.58


def test_a_subscription_may_only_point_at_a_push_service(world):
    """An endpoint is a URL this server posts to later, by itself, from inside
    whatever network it runs in. Unchecked, "subscribe me" is a request to make
    the server fetch an address of the caller's choosing."""
    c, _ = world
    keys = {"p256dh": "B" * 60, "auth": "a" * 16}
    for bad in ("https://10.0.0.5/steal", "https://169.254.169.254/latest/meta-data/",
                "https://evil.example.com/hook"):
        r = c.post("/api/farms/1/push/subscribe", json={"endpoint": bad, "keys": keys})
        assert r.status_code == 422, f"{bad} was accepted"
    with SessionLocal() as db:
        assert db.query(PushSubscription).count() == 0

    for good in ("https://fcm.googleapis.com/fcm/send/abc",
                 "https://updates.push.services.mozilla.com/wpush/v2/abc",
                 "https://web.push.apple.com/abc"):
        assert c.post("/api/farms/1/push/subscribe",
                      json={"endpoint": good, "keys": keys}).status_code == 201
    with SessionLocal() as db:
        assert db.query(PushSubscription).count() == 3


# --- reaching the person, not the plot ------------------------------------------

from app.models import Alert, User  # noqa: E402

SUB = {"endpoint": "https://fcm.googleapis.com/fcm/send/one-phone", "keys": {"p256dh": "B" * 60, "auth": "a" * 16}}


def summary_body() -> str:
    """The plain text of the one morning summary in the outbox."""
    msgs = [email.message_from_bytes(f.read_bytes(), policy=email.policy.default) for f in mailer.OUTBOX.glob("*.eml")]
    (m,) = [m for m in msgs if "आज तुमचे पीक" in m["Subject"]]
    return m.get_body(("plain",)).get_content()


def empty_outbox() -> None:
    for f in mailer.OUTBOX.glob("*.eml"):
        f.unlink()


def two_fields(email: str | None = "sunita@example.in", second_crop="cotton") -> tuple[int, int]:
    """The world's field 1 and a second one, both Sunita's, on one account:
    the account the world already made for field 1."""
    with SessionLocal() as db:
        f1 = db.get(Farm, 1)
        u = db.get(User, f1.user_id)
        u.email, u.lang = email, "mr"
        f1.email = email
        f2 = Farm(user_id=u.id, farmer_name="Sunita", crop=second_crop, email=email,
                  sowing_date=NOW.date() - timedelta(days=60), district="Bhandara", village="Mohadi",
                  lat=21.18, lon=79.66, area_acres=1, lang="mr")
        db.add(f2)
        db.commit()
        return f1.id, f2.id


def test_one_phone_hears_about_every_field_of_its_farmer(world):
    """Stored against one field, turning notifications on for the cotton moved
    the phone off the rice, and the rice went silent while both screens said on."""
    c, sent = world
    rice, cotton = two_fields()
    assert c.post(f"/api/farms/{rice}/push/subscribe", json=SUB).status_code == 201
    assert c.post(f"/api/farms/{cotton}/push/subscribe", json=SUB).status_code == 201
    for f in (rice, cotton):
        assert c.post(f"/api/farms/{f}/push/status", json={"endpoint": SUB["endpoint"]}).json() == {"on": True}
    run(bundle(hour=storm))
    farms_told = {__import__("json").loads(d)["farm"] for _, d in sent}
    assert farms_told == {rice, cotton}


def test_push_status_is_the_servers_answer_not_the_browsers(world):
    c, _ = world
    with SessionLocal() as db:
        db.add(Farm(farmer_name="Ravi", crop="maize", sowing_date=NOW.date() - timedelta(days=30),
                    district="Pune", lat=18.5, lon=73.8, area_acres=1, lang="en"))
        db.commit()
    c.post("/api/farms/1/push/subscribe", json=SUB)
    assert c.post("/api/farms/2/push/status", json={"endpoint": SUB["endpoint"]}).json() == {"on": False}


def test_a_failed_push_is_tried_again_and_a_warning_asks_to_wake_the_phone(world, monkeypatch):
    c, _ = world
    c.post("/api/farms/1/push/subscribe", json=SUB)
    calls = []

    def flaky(sub, data, **kw):
        calls.append(kw.get("headers"))
        if len(calls) == 1:
            raise TimeoutError("push service did not answer")

    monkeypatch.setattr(notify, "webpush", flaky)
    b = bundle(hour=storm)
    run(b)
    with SessionLocal() as db:
        n = db.query(Notice).filter(Notice.rule == "thunderstorm").one()
        assert n.pushed_at is None, "a push that failed was marked as sent"
    run(b)
    with SessionLocal() as db:
        assert db.query(Notice).filter(Notice.rule == "thunderstorm").one().pushed_at is not None
    assert calls[-1] == {"Urgency": "high"}


def test_a_phone_that_never_answers_is_dropped_in_the_end(world, monkeypatch):
    c, _ = world
    c.post("/api/farms/1/push/subscribe", json=SUB)

    def dead(sub, data, **kw):
        raise TimeoutError

    monkeypatch.setattr(notify, "webpush", dead)
    for _ in range(notify.PUSH_FAILURES_BEFORE_DROP):
        c.post("/api/farms/1/push/test")
    with SessionLocal() as db:
        assert db.query(PushSubscription).count() == 0


def test_the_email_choice_saved_on_alerts_is_the_one_that_applies(world):
    """The account's older choice (here an unsubscribe) used to win over the
    Alerts screen, which said Saved over a setting that did nothing."""
    c, _ = world
    two_fields()
    with SessionLocal() as db:
        db.query(User).one().email_pref = "off"
        db.commit()
    r = c.put("/api/farms/1/contact", json={"email": "sunita@example.in", "email_pref": "all"}).json()
    assert r["email_pref"] == "all"
    with SessionLocal() as db:
        assert notify.email_pref_for(db, db.get(Farm, 2)) == "all"  # one choice, every field
    # And what the screen shows is what applies, whichever screen set it.
    with SessionLocal() as db:
        db.query(User).one().email_pref = "digest"
        db.commit()
    assert c.get("/api/farms/1/contact").json()["email_pref"] == "digest"


def test_one_morning_summary_per_inbox_with_every_standing_field_in_it(world):
    c, _ = world
    two_fields()
    empty_outbox()
    stats = run(bundle())
    assert stats["digests"] == 1
    assert run(bundle()).get("digests", 0) == 0
    body = summary_body()
    assert "तुमची इतर शेते" in body and "Mohadi" in body  # the cotton field rides in the rice email


def test_alert_emails_are_capped_per_inbox_not_per_field(world):
    c, _ = world
    rice, cotton = two_fields()
    with SessionLocal() as db:
        for fid in (rice, cotton):
            for k in range(3):
                db.add(Notice(farm_id=fid, rule="thunderstorm", severity="warning", category="safety",
                              dedupe_key=f"thunderstorm:x{k}", values={"when": NOW.replace(hour=17).isoformat()},
                              valid_until=NOW + timedelta(hours=8), created_at=NOW))
                db.commit()
                with SessionLocal() as s2:
                    notify.email_alerts(s2, kb, s2.get(Farm, fid), None, NOW + timedelta(minutes=k))
                    s2.commit()
    with SessionLocal() as db:
        sent = db.query(EmailLog).filter(EmailLog.kind == "alert").count()
    assert sent == notify.MAX_ALERT_EMAILS_PER_PERSON_PER_DAY


def test_a_relay_outage_does_not_use_up_the_days_warning_emails(world, monkeypatch):
    c, _ = world
    c.put("/api/farms/1/contact", json={"email": "sunita@example.in", "email_pref": "warnings"})
    down = {"on": True}
    real = mailer.send
    monkeypatch.setattr(mailer, "send", lambda *a, **k: ("failed", "relay down") if down["on"] else real(*a, **k))
    b = bundle(hour=storm)
    for m in range(4):
        watch.cycle(now=NOW + timedelta(minutes=30 * m), fetch=lambda lat, lon: b)
    down["on"] = False
    stats = watch.cycle(now=NOW + timedelta(hours=3), fetch=lambda lat, lon: b)
    assert stats["alert_emails"] == 1 and stats["digests"] == 1  # the warning and the summary both went


def test_no_summary_into_the_night_and_a_failed_one_is_tried_again(world, monkeypatch):
    c, _ = world
    c.put("/api/farms/1/contact", json={"email": "sunita@example.in", "email_pref": "digest"})
    assert run(bundle(now=NOW.replace(hour=22)), now=NOW.replace(hour=22)).get("digests", 0) == 0
    monkeypatch.setattr(mailer, "send", lambda *a, **k: ("failed", "relay down"))
    assert run(bundle()).get("digests", 0) == 0
    monkeypatch.undo()
    monkeypatch.setattr(notify.live, "soil_ph_for", lambda db, farm, lat, lon, lang: None)
    monkeypatch.setattr(services, "fetch_window", lambda lat, lon: None)
    assert run(bundle(), now=NOW + timedelta(minutes=30)).get("digests", 0) == 1


def test_the_summary_says_which_soil_values_are_estimates(world):
    c, _ = world
    c.put("/api/farms/1/contact", json={"email": "sunita@example.in", "email_pref": "digest"})
    empty_outbox()
    run(bundle())
    body = summary_body()
    assert "सामू (pH) 7.4" in body and body.count("(अंदाज)") == 2  # a soil map's pH and a model's moisture


def test_a_harvested_field_hears_about_lightning_but_not_about_its_crop(world):
    c, _ = world
    c.put("/api/farms/1/contact", json={"email": "sunita@example.in", "email_pref": "all"})
    with SessionLocal() as db:
        f = db.get(Farm, 1)
        f.status, f.harvested_on = "fallow", NOW.date() - timedelta(days=10)
        db.commit()
    dry = bundle(hour=lambda t, row: (storm(t, row), humid(t, row)),
                 day=lambda d, row: row.update(et0=7.0))
    stats = run(dry)
    with SessionLocal() as db:
        rules_ = {n.rule for n in db.query(Notice).all()}
    assert rules_ == {"thunderstorm"}
    assert stats.get("digests", 0) == 0


def test_an_officers_advisory_waits_for_morning_whatever_its_level(world):
    night = NOW.replace(hour=23)
    a = Alert(farm_id=1, target="rice_blast", trigger="advisory", level="high", reason={}, tasks={},
              issued_on=night.date(), advisory_id=1)
    field = Alert(farm_id=1, target="rice_blast", trigger="weather", level="high", reason={}, tasks={},
                  issued_on=night.date())
    assert notify.alert_held(a, night) and not notify.alert_held(field, night)
    assert not notify.alert_held(a, NOW)


def test_one_stream_hears_every_field_and_a_reconnect_gets_what_it_missed():
    """Opened for the field on screen only, a warning for the farmer's other
    field reached neither a toast nor the phone. And a tab that dropped off
    on 2G got nothing of what happened while it was away."""
    async def main():
        q = notify.broker.subscribe([71, 72])
        notify.broker.publish(72, {"type": "alert", "id": 5})
        ev = await asyncio.wait_for(q.get(), 1)
        notify.broker.unsubscribe([71, 72], q)
        return ev
    ev = asyncio.run(main())
    assert ev["farm"] == 72 and ev["seq"] > 0
    notify.broker.publish(71, {"type": "notice", "id": 6})  # while nobody was listening
    missed = notify.broker.missed([71, 72], ev["seq"])
    assert [(e["farm"], e["id"]) for e in missed] == [(71, 6)]
    assert notify.broker.missed([71, 72], missed[-1]["seq"]) == []


def test_the_stream_carries_a_farmers_other_fields_only_for_that_farmer(monkeypatch):
    """Widened to every field of the owner for whoever opened it, an officer
    holding a case on one field heard live warnings for the farmer's fields in
    districts the officer may not open. The stream also names the fields it
    covers as it opens, so the app can tell its service worker at once."""
    import json as _json

    from fastapi import Response

    from app import auth, config
    from app.models import Case, ExpertProfile, User
    from app.routers import weather as weather_router

    monkeypatch.setattr(config, "AUTH_ENFORCE", True)
    monkeypatch.setattr(weather_router, "SSE_MAX_SECONDS", 0)  # open, say what it covers, close
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        with SessionLocal() as db:
            farmer = User(role="farmer", name="Sunita", phone="+919876500001")
            officer = User(role="expert", name="Dr. Kale", email="kale@kvk.test")
            db.add_all([farmer, officer])
            db.flush()
            db.add(ExpertProfile(user_id=officer.id, designation="kvk_scientist", organisation="KVK",
                                 employee_id="E1", qualification="msc_agri", experience_years=5,
                                 districts=["Bhandara"], crops=["rice"], specialities=["plant_pathology"],
                                 languages=["en"], verified=True))
            here, there = (Farm(user_id=farmer.id, farmer_name="Sunita", crop="rice", district=d,
                                sowing_date=NOW.date() - timedelta(days=40), lat=21.17, lon=79.65)
                           for d in ("Bhandara", "Gondia"))
            db.add_all([here, there])
            db.flush()
            problem = Problem(farm_id=here.id, status="open")
            db.add(problem)
            db.flush()
            db.add(Case(problem_id=problem.id, reason="UNSURE", assigned_to=officer.id))
            db.commit()
            ids = {"farmer": farmer.id, "officer": officer.id, "here": here.id, "there": there.id}

        # A warning on each field, published before the tab (re)connects, so
        # the stream replays whatever it carries for them.
        before = notify.broker._seq()
        for fid in (ids["here"], ids["there"]):
            notify.broker.publish(fid, {"type": "notice", "severity": "warning", "title": f"storm {fid}"})

        def fields(who: str, farm: int) -> tuple[list[int], list[int]]:
            """The fields the stream says it covers, and the fields of the events it sent."""
            c.cookies.clear()
            with SessionLocal() as db:
                r = Response()
                auth.start_session(db, db.get(User, ids[who]), r, "test")
                db.commit()
            name, value = r.headers["set-cookie"].split(";")[0].split("=", 1)
            c.cookies.set(name, value)
            res = c.get(f"/api/farms/{farm}/events", headers={"Last-Event-ID": str(before)})
            assert res.status_code == 200, res.text
            data = res.text.split("event: fields\ndata: ", 1)[1].split("\n", 1)[0]
            heard = [_json.loads(chunk.split("data: ", 1)[1])["farm"]
                     for chunk in res.text.split("\n\n") if chunk.startswith("id: ")]
            return sorted(_json.loads(data)["farms"]), sorted(heard)

        both = sorted([ids["here"], ids["there"]])
        assert fields("farmer", ids["here"]) == (both, both)
        assert fields("officer", ids["here"]) == ([ids["here"]], [ids["here"]]), "no event for the other field"
        assert c.get(f"/api/farms/{ids['there']}/events").status_code == 403


# --- one weather pipeline per farm, and nothing warned from old weather --------

def test_the_risk_window_is_read_off_the_same_bundle_the_screen_shows(monkeypatch):
    """Two Open-Meteo requests per farm, cached for different times, let the
    humidity on the screen and the 'watch for' list come from different model
    runs. The window is now the bundle's days, with each day's highest hourly
    humidity, and no daily request is made at all."""
    from app.engine import weather

    humid_day = NOW.date() - timedelta(days=2)
    b = bundle(hour=lambda t, row: row.update(rh=97) if t.date() == humid_day and t.hour == 5 else None,
               day=lambda d, row: row.update(rain=12.0, rain_src="satellite") if d == humid_day else None)
    monkeypatch.setattr(agroweather, "bundle", lambda lat, lon, client=None: b)

    class NoCalls:
        def get(self, *a, **k):
            raise AssertionError("a second request for the same weather")

        def close(self):
            pass

    w = weather.fetch_window(21.17, 79.65, client=NoCalls())
    assert w.source == "live" and len(w.days) == 14
    day = next(d for d in w.days if d.on == humid_day)
    assert day.rh_max == 97 and day.rain_mm == 12.0 and day.t_max == 31.0
    assert next(d for d in w.days if d.on == NOW.date()).rh_max == 65


def owm_bundle() -> dict:
    """What agroweather sends when Open-Meteo is rate-limited and OpenWeather
    answers: today and the days ahead, three-hourly, and no past at all."""
    b = bundle()
    b["hours"] = [h for h in b["hours"] if h["t"] >= NOW.strftime("%Y-%m-%dT%H:%M") and int(h["t"][11:13]) % 3 == 0]
    b["days"] = [d for d in b["days"] if d["on"] >= NOW.date().isoformat()][:6]
    b["source"] = {"forecast": "OpenWeather 5-day / 3-hour", "current": "OpenWeather (observed)"}
    return b


class Archive:
    """The Open-Meteo archive: fourteen days ending today, the week behind
    humid, or down."""

    def __init__(self, up=True):
        self.up, self.calls = up, 0

    def get(self, url, params=None):
        import httpx

        self.calls += 1
        if not self.up:
            raise httpx.ConnectError("rate-limited")
        days = [NOW.date() - timedelta(days=13 - i) for i in range(14)]
        return httpx.Response(200, json={"daily": {
            "time": [d.isoformat() for d in days], "temperature_2m_max": [30.0] * 14,
            "temperature_2m_min": [23.0] * 14, "relative_humidity_2m_max": [96.0] * 14,
            "precipitation_sum": [6.0] * 14}})

    def close(self):
        pass


def test_a_forecast_with_no_past_never_becomes_the_risk_window(monkeypatch, tmp_path):
    """With Open-Meteo rate-limited, OpenWeather's five-day forecast was taken
    as the live window: the humid week behind today vanished, the archive was
    never asked, and the saved fourteen days were overwritten with the
    forecast. Now the week behind comes from the archive, or failing that from
    the saved window, and a forecast alone is never saved."""
    from app.engine import weather

    monkeypatch.setattr(weather, "WEATHER_CACHE_DIR", tmp_path)
    monkeypatch.setattr(agroweather, "bundle", lambda lat, lon, client=None: owm_bundle())
    past = range(1, 8)

    archive = Archive()
    w = weather.fetch_window(21.17, 79.65, client=archive)
    assert archive.calls == 1 and w.source == "archive+live"
    by_day = {d.on: d for d in w.days}
    assert all(by_day[NOW.date() - timedelta(days=k)].rh_max == 96.0 for k in past), "the week behind is kept"
    assert by_day[NOW.date() + timedelta(days=3)].t_max == 31.0, "and the days ahead are the forecast's"
    assert [d.on for d in w.days] == [w.days[0].on + timedelta(days=i) for i in range(len(w.days))]
    full = weather._read_cache(21.17, 79.65)
    assert full is not None and weather.covers_past_week(Window(full.days, "x", w.fetched_at))

    # The archive down as well: the saved window's past, the fresh forecast's
    # days, and the saved window left as it was.
    saved_text = (tmp_path / "21.17_79.65.json").read_text()
    w = weather.fetch_window(21.17, 79.65, client=Archive(up=False))
    assert w.source == "cache+live"
    assert {d.on: d for d in w.days}[NOW.date() - timedelta(days=3)].rh_max == 96.0
    assert (tmp_path / "21.17_79.65.json").read_text() == saved_text

    # Nothing saved and nothing else answering: the forecast is all there
    # is, and it is still not saved as if it were a window.
    (tmp_path / "21.17_79.65.json").unlink()
    w = weather.fetch_window(21.17, 79.65, client=Archive(up=False))
    assert min(d.on for d in w.days) == NOW.date()
    assert not (tmp_path / "21.17_79.65.json").exists()


def test_a_window_saved_weeks_ago_warns_nobody():
    """After an outage the last saved window was scored as today's weather:
    a window from sixty days ago fired rice blast today."""
    from datetime import UTC

    from app.engine.weather import too_old

    today = clock.today()
    days = [Day(today - timedelta(days=6 - i), 95, 22, 29, 4.0) for i in range(10)]
    fresh = Window(days, "live", datetime.now(UTC))
    assert not too_old(fresh, today)
    assert too_old(Window(days, "cache", datetime.now(UTC) - timedelta(days=60)), today)
    ended = Window([d for d in days if d.on < today], "cache", datetime.now(UTC))
    assert too_old(ended, today), "a window that stops before today says nothing about today"

    with SessionLocal() as db:
        Base.metadata.create_all(bind=engine)
        farm = Farm(farmer_name="x", crop="rice", sowing_date=today - timedelta(days=45), district="Bhandara",
                    lat=21.17, lon=79.65, area_acres=1)
        db.add(farm)
        db.flush()
        fired = services.risk_scores(db, kb, farm, today, fresh)
        old = services.risk_scores(db, kb, farm, today, Window(days, "cache", datetime.now(UTC) - timedelta(days=60)))
        db.rollback()
    assert any(s.trigger == "weather" for s in fired), "the fresh humid week fires a weather rule"
    assert not [s for s in old if s.trigger == "weather"]


def test_an_old_forecast_says_when_it_was_saved_and_sends_nothing():
    """A three-day-old bundle served after an outage said 'Updated 14:05' and
    showed its 'now' as now; its thunderstorm went out as a push."""
    storm_at = NOW.replace(hour=17)
    b = bundle(hour=lambda t, row: row.update(code=95, prob=80) if t == storm_at else None,
               now=NOW - timedelta(days=3))
    b["stale"] = True
    later = NOW - timedelta(hours=2)  # the storm hour is still ahead of this
    v = agromet.view(b, AM, "rice", "tillering", later, "en")
    assert v["outdated"] and v["age_minutes"] > 60 * 24
    assert v["current"]["temp"] is None and v["spray"]["now"] is None
    fresh = agromet.view(bundle(now=later), AM, "rice", "tillering", later, "en")
    assert not fresh["outdated"] and fresh["current"]["temp"] == 27.5

    with SessionLocal() as db:
        Base.metadata.create_all(bind=engine)
        farm = Farm(farmer_name="x", crop="rice", sowing_date=later.date() - timedelta(days=45),
                    district="Bhandara", lat=21.17, lon=79.65, area_acres=1)
        db.add(farm)
        db.flush()
        assert watch.issue_notices(db, kb, farm, b, later) == []
        db.rollback()


def test_the_sky_now_is_asked_once_per_place_whatever_the_language(monkeypatch):
    """The live walk's current weather was cached per (place, language): the
    same field read in Marathi and then in Hindi spent a second call."""
    from app.engine import fieldnow

    monkeypatch.setattr(fieldnow, "OPENWEATHER_API_KEY", "")
    fieldnow._now_cache.clear()
    calls = []

    class OM:
        def get(self, url, params=None):
            calls.append(url)

            class R:
                status_code = 200

                def raise_for_status(self):
                    pass

                def json(self):
                    return {"current": {"temperature_2m": 29.0, "relative_humidity_2m": 70, "precipitation": 0,
                                        "wind_speed_10m": 6, "weather_code": 63, "time": "2026-12-14T10:00"},
                            "hourly": {"time": [], "soil_moisture_0_to_1cm": []}}
            return R()

        def close(self):
            pass

    mr = fieldnow.conditions_now(20.5, 78.9, "mr", client=OM())
    hi = fieldnow.conditions_now(20.5, 78.9, "hi", client=OM())
    en = fieldnow.conditions_now(20.5, 78.9, "en", client=OM())
    assert len(calls) == 1
    assert (mr["weather"]["text"], hi["weather"]["text"], en["weather"]["text"]) == ("पाऊस", "बारिश", "rain")
    fieldnow._now_cache.clear()


def test_soil_map_clay_is_read_in_per_cent_once(monkeypatch, tmp_path):
    """SoilGrids gives clay in g/kg with a factor of 10 to per cent; the code
    divided by ten a second time, so a Nagpur vertisol read 3.9% clay."""
    import json as _json

    from app.engine import fieldnow

    monkeypatch.setattr(fieldnow, "SOIL_CACHE", tmp_path)

    def layer(name, mean, factor):
        return {"name": name, "unit_measure": {"d_factor": factor}, "depths": [{"values": {"mean": mean}}]}

    class Soil:
        def get(self, url, params=None):
            class R:
                def raise_for_status(self):
                    pass

                def json(self):
                    return {"properties": {"layers": [layer("phh2o", 78, 10), layer("soc", 90, 10),
                                                      layer("clay", 390, 10), layer("nitrogen", 120, 100)]}}
            return R()

        def close(self):
            pass

    assert fieldnow.soilgrids(21.19, 79.67, client=Soil())["clay_pct"] == 39.0
    # A copy saved before the fix is never read again (SOIL_CACHE_VERSION):
    # the field's soil is asked for afresh, and comes back right.
    old = tmp_path / "21.20_79.70.json"
    old.write_text(_json.dumps({"ok": True, "value": {"ph": 7.8, "clay_pct": 3.9}}))
    assert fieldnow.soilgrids(21.20, 79.70, client=Soil())["clay_pct"] == 39.0
    assert fieldnow.soilgrids(21.20, 79.70)["clay_pct"] == 39.0, "and kept"


def test_downloads_left_by_a_killed_cycle_are_swept(monkeypatch, tmp_path):
    """TemporaryDirectory cleans up only when the cycle ends: a process killed
    mid-download left 10 MB images behind every time."""
    import os
    import time as _time

    from app import mosdac

    monkeypatch.setattr(mosdac, "WORK_DIR", tmp_path)
    stale = _time.time() - 2 * mosdac.STALE_WORK_S
    (tmp_path / "tmpabc").mkdir()
    (tmp_path / "tmpabc" / "x.h5").write_bytes(b"0" * 10)
    (tmp_path / "y.part").write_bytes(b"0")
    for p in (tmp_path / "tmpabc", tmp_path / "y.part"):
        os.utime(p, (stale, stale))
    (tmp_path / "tmpnow").mkdir()  # a cycle running right now keeps its folder
    (tmp_path / "keep.txt").write_text("not ours")
    os.utime(tmp_path / "keep.txt", (stale, stale))
    assert mosdac.sweep_leftovers() == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == ["keep.txt", "tmpnow"]


def test_the_satellite_screen_says_what_it_has_and_never_a_provider_address(world, monkeypatch):
    from app import watch
    from app.engine import satellite
    c, _ = world
    assert c.get("/api/farms/1/satellite").json() == {"available": False, "reason": "not_configured"}
    monkeypatch.setattr(satellite, "configured", lambda: True)
    monkeypatch.setattr(watch, "satellite_summary", lambda *a: {"available": True, "sensor": "Landsat 8"})
    out = c.get("/api/farms/1/satellite").json()
    # Landsat's 30 m pixels are not credited with Sentinel-2's detail.
    assert out["available"] and out["source"] == "AgroMonitoring — Landsat 8"
    assert "http" not in str(out)

    def down(*a):
        raise satellite.SatelliteUnavailable("key 123 refused")
    monkeypatch.setattr(watch, "satellite_summary", down)
    r = c.get("/api/farms/1/satellite")
    assert r.status_code == 503 and "123" not in r.text


def test_a_summary_asked_for_is_sent_now_and_only_to_a_field_with_an_address(world, monkeypatch):
    c, _ = world
    none = c.post("/api/farms/1/email/summary")
    assert none.status_code == 409 and none.json()["detail"]["code"] == "email_missing"
    c.put("/api/farms/1/contact", json={"email": "sunita@example.in"})
    monkeypatch.setattr(agroweather, "bundle", lambda *a, **kw: bundle())
    for _ in range(2):      # asked for by hand, the once-a-day rule does not apply
        assert c.post("/api/farms/1/email/summary").json() == {"status": "outbox"}
    with SessionLocal() as db:
        assert [x.kind for x in db.query(EmailLog)].count("digest") == 2


def _rice_farm(db, today, **over) -> Farm:
    Base.metadata.create_all(bind=engine)
    farm = Farm(**({"farmer_name": "x", "crop": "rice", "sowing_date": today - timedelta(days=45),
                    "district": "Bhandara", "lat": 21.17, "lon": 79.65, "area_acres": 1} | over))
    db.add(farm)
    db.flush()
    return farm


@pytest.mark.parametrize("topic", ["weather_now", "spray_now", "irrigate_now", "today"])
def test_krishi_makes_up_no_now_from_an_old_forecast(monkeypatch, topic):
    """During a weather outage "what is the weather" was a server error, and
    "can I spray now?" said no with no reason and a time from the old forecast."""
    from app import krishi

    b = bundle(now=NOW - timedelta(days=3))
    monkeypatch.setattr(clock, "now", lambda: NOW)
    monkeypatch.setattr(agroweather, "bundle", lambda *a, **k: b)
    with SessionLocal() as db:
        farm = _rice_farm(db, NOW.date())
        out = {"weather_now": krishi._weather, "spray_now": krishi._spray, "irrigate_now": krishi._water,
               "today": krishi._today}[topic](db, kb, farm, "en")
        db.rollback()
    if topic == "today":
        assert not any("spray" in s.lower() for s in out["steps"])
    else:
        assert "isn't reachable" in out["text"] and out["steps"] == []


def test_a_spell_that_grows_worse_is_news_again():
    """Warned about at medium, a spell was never spoken of again when it turned
    high, and only a high alert goes by SMS and email."""
    from types import SimpleNamespace

    from app.models import Alert

    first, last = NOW.date() - timedelta(days=4), NOW.date()
    reason = {"_parts": [{"args": {"first": first.isoformat(), "last": last.isoformat()}}]}
    with SessionLocal() as db:
        farm = _rice_farm(db, NOW.date())
        db.add(Alert(farm_id=farm.id, target="rice_blast", trigger="weather", level="medium", reason=reason,
                     tasks={"en": ["look"]}, issued_on=NOW.date() - timedelta(days=3)))
        db.flush()

        def warned(level):
            s = SimpleNamespace(target="rice_blast", trigger="weather", level=level,
                                detail={"first": first.isoformat(), "last": last.isoformat()})
            return services._already_warned(db, farm, s, NOW.date())

        assert warned("medium") and not warned("high")
        db.rollback()


def test_a_field_watered_yesterday_is_not_told_to_water():
    b, th = bundle(), AM["thresholds"]
    assert agromet.water_balance(b, NOW.date(), 1.2, th, "maize", False)["verdict"] == "irrigate"
    yesterday = NOW.date() - timedelta(days=1)
    wb = agromet.water_balance(b, NOW.date(), 1.2, th, "maize", False, None, yesterday)
    assert wb["verdict"] == "ok" and wb["deficit"] == 0
    assert "irrigate" not in rules(b, "maize", "silking", irrigated_on=yesterday)
    # A week later the same field is thirsty again, and it is a new spell.
    long_ago = NOW.date() - timedelta(days=7)
    assert rules(b, "maize", "silking", irrigated_on=long_ago)["irrigate"]["key"] == f"irrigate:{long_ago}"


def test_one_dry_spell_does_not_change_its_name_and_go_out_again(monkeypatch):
    """Named by its last wet day, a spell was renamed once that day was more
    than a week old, and the same advice went out two mornings running."""
    wet_on = NOW.date() - timedelta(days=7)

    def rained(d, row):
        if d == wet_on:
            row["rain"] = 12.0

    with SessionLocal() as db:
        farm = _rice_farm(db, NOW.date(), crop="maize", sowing_date=NOW.date() - timedelta(days=55))
        said = []
        for k in range(4):
            now = NOW + timedelta(days=k)
            said.append([n.rule for n in watch.issue_notices(db, kb, farm, bundle(day=rained, now=now), now)])
        assert sum("irrigate" in day for day in said) == 1, said
        db.rollback()


def test_no_summary_goes_out_from_an_old_forecast(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "digest_due", lambda now: True)
    monkeypatch.setattr(notify, "email_pref_for", lambda db, farm: "all")
    monkeypatch.setattr(notify, "digest_lead", lambda *a: [])
    monkeypatch.setattr(notify, "email_alerts", lambda *a: "skipped")
    monkeypatch.setattr(notify, "email_digest", lambda *a, **k: sent.append(a) or "sent")
    with SessionLocal() as db:
        monkeypatch.setattr(db, "commit", db.flush)   # nothing here outlives the test
        farm = _rice_farm(db, NOW.date(), email="a@example.test")
        for age, count in ((3, 0), (0, 1)):
            b = bundle(now=NOW - timedelta(days=age))
            watch.farm_cycle(db, kb, farm, NOW, fetch=lambda lat, lon, b=b: b)
            assert len(sent) == count
        db.rollback()


def test_after_a_watering_the_figures_are_not_called_the_weeks():
    """The evening after watering, the card read "used this week: 0 mm"."""
    today = NOW.date()

    def since(on):
        return agromet.water_balance(bundle(), today, 1.2, AM["thresholds"], "maize", False, None, on)["since_watering"]

    assert since(today) and since(today - timedelta(days=6))
    assert not since(None) and not since(today - timedelta(days=7))


def _days_running(wet, days=14, sown_ago=45, day=(92, 23, 28, 6.0)):
    """A rice field swept once a day for a fortnight, as the watcher does it:
    old alerts close, then the risk is read. `wet(d)`: whether day d (0 is the
    first sweep) was humid. What was sent (day, target), what the risk engine
    said each day, and the targets the farmer's list had open each day."""
    from app.engine.weather import Day, Window
    from app.models import Alert

    start, sent, fired, listed = NOW.date(), [], [], []
    with SessionLocal() as db:
        farm = _rice_farm(db, start, sowing_date=start - timedelta(days=sown_ago))
        try:
            for n in range(days):
                today = start + timedelta(days=n)
                window = Window([Day(today + timedelta(k), *(day if wet(n + k) else (45, 18, 36, 0.0)))
                                 for k in range(-6, 3)], "test", None)
                services.expire_stale_alerts(db, [farm.id], today)
                out = services.run_risk(db, kb, farm, today, window=window)
                sent += [(n, db.get(Alert, i).target) for i in out["issued"]]
                fired.append({f["target"] for f in out["fired"] if f["trigger"].startswith("weather")})
                listed.append([a.target for a in db.query(Alert).filter(
                    Alert.farm_id == farm.id, Alert.outcome.is_(None), Alert.trigger.like("weather%"))])
        finally:
            db.rollback()
            db.query(Alert).filter(Alert.farm_id == farm.id).delete()
            db.delete(farm)
            db.commit()
    return sent, fired, listed


@pytest.mark.parametrize("sown_ago, day", [(45, (92, 23, 28, 6.0)), (60, (92, 19, 25, 6.0)), (100, (92, 23, 28, 6.0)),
                                           (45, (92, 25, 28, 12.0))])
def test_a_warning_stays_as_long_as_its_weather_does(sown_ago, day):
    """An unanswered warning closes after a day, and one spell is warned about
    once. Together they left the list empty, which reads as the all-clear, for
    most of a wet fortnight. Now the one card stays: not sent again every few
    days, not on the list twice, and not in the way of a threat not told yet."""
    sent, fired, listed = _days_running(lambda d: True, sown_ago=sown_ago, day=day)
    told = set()
    for n in range(14):
        new = {t for d, t in sent if d == n}
        assert len(new) <= services.MAX_RISK_ALERTS_PER_FARM_PER_DAY
        told |= new
        assert (told & fired[n]) <= set(listed[n]), f"day {n}: a danger still there left the list"
        assert len(listed[n]) == len(set(listed[n])), f"day {n}: one disease on the list twice"
    dangers = set().union(*fired)
    assert dangers and dangers <= told, "every danger was told about"
    for target in dangers:
        when = [d for d, t in sent if t == target]
        assert all(b - a >= 8 for a, b in zip(when, when[1:])), (target, when)


def test_a_warning_closes_a_day_after_its_weather_ends():
    sent, _, listed = _days_running(lambda d: d <= 4)
    assert [d for d, t in sent if t == "rice_blast"] == [0], "a spell that is over is not news again"
    assert [n for n, on in enumerate(listed) if "rice_blast" in on] == [0, 1, 2, 3, 4, 5]


def _wet(today, first, last, day=(92, 19, 25, 6.0)):
    """The nine-day window seen on `today`, humid from `first` to `last`."""
    from app.engine.weather import Day, Window

    return Window([Day(today + timedelta(k), *(day if first <= k <= last else (45, 18, 36, 0.0)))
                   for k in range(-6, 3)], "test", None)


@pytest.fixture()
def rice_field():
    from app.models import Alert

    with SessionLocal() as db:
        farm = _rice_farm(db, NOW.date(), sowing_date=NOW.date() - timedelta(days=60))
        db.commit()
        try:
            yield db, farm
        finally:
            db.rollback()
            db.query(Alert).filter(Alert.farm_id == farm.id).delete()
            db.delete(farm)
            db.commit()


def _blast(db, farm):
    from app.models import Alert

    return db.query(Alert).filter(Alert.farm_id == farm.id, Alert.target == "rice_blast").order_by(Alert.id).all()


def test_a_danger_that_grows_during_the_day_raises_the_mornings_warning(rice_field):
    """One alert a day for one thing. The second row was refused, and every
    text, push and email this field had waiting went with it until tomorrow."""
    db, farm = rice_field
    today = NOW.date()
    levels = {}
    for last in range(-6, 3):
        score = [s for s in services.risk_scores(db, kb, farm, today, _wet(today, -6, last)) if s.target == "rice_blast"]
        if score:
            levels.setdefault(score[0].level, last)
    assert set(levels) >= {"medium", "high"}, levels
    services.run_risk(db, kb, farm, today, window=_wet(today, -6, levels["medium"]))
    (morning,) = _blast(db, farm)
    assert morning.level == "medium"
    morning.notified_at = morning.emailed_at = NOW
    db.commit()
    out = services.run_risk(db, kb, farm, today, window=_wet(today, -6, levels["high"]))
    (noon,) = _blast(db, farm)
    assert noon.id == morning.id and noon.level == "high" and noon.id in out["issued"]
    assert noon.notified_at is None and noon.emailed_at is None, "the rise is told"
    assert services.run_risk(db, kb, farm, today, window=_wet(today, -6, levels["high"]))["issued"] == []


def test_a_warning_answered_this_morning_is_not_reopened_at_noon(rice_field):
    db, farm = rice_field
    today = NOW.date()
    services.run_risk(db, kb, farm, today, window=_wet(today, -6, -2))
    (a,) = _blast(db, farm)
    a.level, a.outcome = "medium", "nothing_found"
    db.commit()
    services.run_risk(db, kb, farm, today, window=_wet(today, -6, 2))
    (a,) = _blast(db, farm)
    assert (a.level, a.outcome) == ("medium", "nothing_found")


def test_a_long_spell_is_one_field_on_every_officer_count(rice_field, monkeypatch):
    """After nine days a new alert replaces the old one. The old one had been
    open until yesterday, and the outlook counted the field twice."""
    from app import office
    from app.routers import officials

    db, farm = rice_field
    monkeypatch.setattr(officials, "_demo", lambda *a: False)
    for n in range(13):
        today = NOW.date() + timedelta(days=n)
        monkeypatch.setattr(clock, "today", lambda t=today: t)
        services.expire_stale_alerts(db, [farm.id], today)
        services.run_risk(db, kb, farm, today, window=_wet(today, -6, 2))
        row = next(r for r in officials.risk_outlook(None, "en", db, kb) if r["target"] == "rice_blast")
        assert (row["farms"], row["high"]) == (1, 1), n
        stock = next(r for r in office.indent(db, kb, demo=False, today=today) if r["target"] == "rice_blast")
        assert stock["farms"] == 1, n
        assert sum(a.outcome is None for a in _blast(db, farm)) == 1, n
    assert len(_blast(db, farm)) == 2


def test_a_warning_comes_back_after_missed_days_and_only_for_this_crop(rice_field, monkeypatch):
    from app.models import Alert

    db, farm = rice_field
    today = NOW.date()
    services.run_risk(db, kb, farm, today, window=_wet(today, 0, 2))
    later = today + timedelta(days=4)
    services.expire_stale_alerts(db, [farm.id], later)
    assert [a.outcome for a in _blast(db, farm)] == ["expired"]
    # The day's places are taken by others: the card still comes back.
    monkeypatch.setattr(services, "MAX_RISK_ALERTS_PER_FARM_PER_DAY", 0)
    _blast(db, farm)[0].level = "low"
    db.commit()
    services.run_risk(db, kb, farm, later, window=_wet(later, -4, 2))
    assert [(a.outcome, a.still_on) for a in _blast(db, farm)] == [(None, later)]
    monkeypatch.undo()
    # The same crop sown again is a new crop nobody has been warned about.
    farm.season_no += 1
    db.commit()
    after = later + timedelta(days=1)
    services.run_risk(db, kb, farm, after, window=_wet(after, -5, 2))
    assert db.query(Alert).filter(Alert.farm_id == farm.id, Alert.target == "rice_blast",
                                  Alert.season_no == farm.season_no, Alert.outcome.is_(None)).count() == 1
