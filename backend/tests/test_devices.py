# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Traps and probes that post by themselves.

The PS asks for pest-trap and sensor integration. Before this there was no way
in for a device at all: both endpoints wanted the farmer's browser cookie, a
session lasts a day, and one account holds one live session — so a probe
signing in every morning would have logged the farmer's own phone out every
morning. These pin down the credential, what it may write, and the limits that
keep a stuck firmware loop from filling a district's database.
"""

from datetime import datetime, time, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import cache, clock, config, geo, services
from app.db import Base, SessionLocal, engine
from app.engine.weather import Day, Window
from app.main import app
from app.models import Farm, FarmDevice, SensorReading, TrapReading


@pytest.fixture()
def client(monkeypatch):
    humid = Window([Day(clock.today() - timedelta(6 - i), 92, 23, 30, 6.0) for i in range(7)], "test", None)
    monkeypatch.setattr(services, "fetch_window", lambda lat, lon: humid)
    monkeypatch.setattr(services, "fetch_month_rain", lambda lat, lon: None)
    monkeypatch.setattr(geo, "locate", lambda state, district, village=None, **_: {"lat": 21.168, "lon": 79.649})
    cache._counts.clear()  # the per-device rate limit is a process-wide window
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        with SessionLocal() as db:
            db.add(Farm(farmer_name="Sunita", crop="rice", sowing_date=clock.today() - timedelta(days=60),
                        district="Bhandara", lat=21.17, lon=79.65, area_acres=2))
            db.add(Farm(farmer_name="Ramesh", crop="cotton", sowing_date=clock.today() - timedelta(days=60),
                        district="Yavatmal", lat=20.39, lon=78.12, area_acres=2))
            # The shared demo field: readable by everybody, written by nobody.
            db.add(Farm(farmer_name="Demo", crop="rice", sowing_date=clock.today() - timedelta(days=50),
                        district="Bhandara", lat=21.19, lon=79.67, area_acres=1, is_demo=True))
            db.commit()
        yield c


def _device(c, farm_id=1, kind="both", label="North corner trap"):
    r = c.post(f"/api/farms/{farm_id}/devices", json={"label": label, "kind": kind})
    assert r.status_code == 201, r.text
    return r.json()


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _reading(**over):
    return {"on": clock.today().isoformat(), "rh_max": 94, "t_min": 23, "t_max": 29, **over}


def test_a_device_posts_readings_with_its_own_token_and_no_session(client):
    d = _device(client)
    r = client.post("/api/device/sensor", json={"readings": [_reading(leaf_wetness_h=12)]}, headers=_auth(d["token"]))
    assert r.status_code == 201, r.text
    assert r.json() == {"stored": 1, "farm_id": 1}
    with SessionLocal() as db:
        row = db.scalar(select(SensorReading).where(SensorReading.farm_id == 1))
        assert row.rh_max == 94 and row.leaf_wetness_h == 12
        # And the reading belongs to the season the field is actually on.
        assert row.season_no == db.get(Farm, 1).season_no


def test_the_token_is_shown_once_and_only_its_hash_is_kept(client):
    d = _device(client)
    assert d["token"].startswith("ark_")
    with SessionLocal() as db:
        row = db.scalar(select(FarmDevice))
        assert d["token"] not in (row.token_hash, row.token_prefix)
        assert len(row.token_hash) == 64
    # Reading the list back never hands the token out again.
    listed = client.get("/api/farms/1/devices").json()
    assert "token" not in listed[0]
    assert listed[0]["token_prefix"] == d["token"][:12]


def test_a_post_without_a_token_is_refused(client):
    assert client.post("/api/device/sensor", json={"readings": [_reading()]}).status_code == 401
    assert client.post("/api/device/sensor", json={"readings": [_reading()]},
                       headers={"Authorization": "Bearer ark_nonsense"}).status_code == 401
    # A token in a query string would be written to every access log on the way.
    assert client.post("/api/device/sensor?token=ark_nonsense",
                       json={"readings": [_reading()]}).status_code == 401


def test_a_revoked_device_stops_posting_but_keeps_what_it_wrote(client):
    d = _device(client)
    client.post("/api/device/sensor", json={"readings": [_reading()]}, headers=_auth(d["token"]))
    assert client.post(f"/api/farms/1/devices/{d['id']}/revoke").json()["revoked"] is True
    assert client.post("/api/device/sensor", json={"readings": [_reading()]},
                       headers=_auth(d["token"])).status_code == 401
    with SessionLocal() as db:
        assert db.scalar(select(SensorReading).where(SensorReading.farm_id == 1)) is not None


def test_a_trap_counter_may_not_write_weather_and_a_probe_may_not_write_counts(client):
    trap = _device(client, kind="trap")
    probe = _device(client, kind="sensor", label="Canopy probe")
    assert client.post("/api/device/sensor", json={"readings": [_reading()]},
                       headers=_auth(trap["token"])).status_code == 403
    assert client.post("/api/device/traps", json={"target": "rice_yellow_stem_borer", "count": 9},
                       headers=_auth(probe["token"])).status_code == 403


def test_a_trap_post_is_scored_against_the_action_level_there_and_then(client):
    """The answer says what the count did, so a device with an LED — and the
    person testing one — can see that it crossed the ICAR action level."""
    d = _device(client, farm_id=2, kind="trap")   # the cotton field: bollworm has an ETL
    out = client.post("/api/device/traps",
                      json={"target": "cotton_pink_bollworm", "count": 48, "traps": 1, "nights": 3},
                      headers=_auth(d["token"]))
    assert out.status_code == 201, out.text
    body = out.json()
    assert body["stored"] == 1
    # 16 moths per trap per night for three nights, against an ETL of 8.
    assert any(f["trigger"] == "trap" and f["target"] == "cotton_pink_bollworm" for f in body["fired"])
    assert body["alerts_issued"] >= 1
    with SessionLocal() as db:
        assert db.scalar(select(TrapReading).where(TrapReading.farm_id == 2)).count == 48


def test_a_device_can_only_write_to_its_own_field(client):
    """There is no farm id in the body at all: the credential is the field."""
    d = _device(client, farm_id=2, kind="trap")
    r = client.post("/api/device/traps", json={"target": "rice_yellow_stem_borer", "count": 5},
                    headers=_auth(d["token"]))
    assert r.status_code == 422  # a rice pest on the cotton field this token belongs to
    ok = client.post("/api/device/traps", json={"target": "cotton_pink_bollworm", "count": 5},
                     headers=_auth(d["token"]))
    assert ok.status_code == 201
    with SessionLocal() as db:
        assert db.scalar(select(TrapReading)).farm_id == 2


def test_a_trap_cannot_be_read_in_the_future(client):
    d = _device(client, kind="trap")
    r = client.post("/api/device/traps",
                    json={"target": "rice_yellow_stem_borer", "count": 5,
                          "recorded_on": (clock.today() + timedelta(days=2)).isoformat()},
                    headers=_auth(d["token"]))
    assert r.status_code == 422


def test_a_catch_up_post_is_capped(client):
    d = _device(client)
    many = [_reading(on=(clock.today() - timedelta(days=i)).isoformat()) for i in range(config.MAX_SENSOR_DAYS_PER_POST)]
    assert client.post("/api/device/sensor", json={"readings": many}, headers=_auth(d["token"])).status_code == 201
    too_many = many + [_reading(on=(clock.today() - timedelta(days=99)).isoformat())]
    assert client.post("/api/device/sensor", json={"readings": too_many},
                       headers=_auth(d["token"])).status_code == 422


def test_a_stuck_device_is_rate_limited_without_locking_out_the_village(client, monkeypatch):
    """Counted per device, not per IP: a village shares one mobile tower, and a
    per-IP bucket there would have one farmer's trap counter locking out the
    next farmer's."""
    monkeypatch.setattr(config, "MAX_DEVICE_POSTS_PER_HOUR", 3)
    mine, theirs = _device(client), _device(client, farm_id=2)
    for _ in range(3):
        assert client.post("/api/device/sensor", json={"readings": [_reading()]},
                           headers=_auth(mine["token"])).status_code == 201
    assert client.post("/api/device/sensor", json={"readings": [_reading()]},
                       headers=_auth(mine["token"])).status_code == 429
    assert client.post("/api/device/sensor", json={"readings": [_reading()]},
                       headers=_auth(theirs["token"])).status_code == 201


def test_a_field_may_not_collect_credentials_without_end(client, monkeypatch):
    monkeypatch.setattr(config, "MAX_DEVICES_PER_FARM", 2)
    _device(client)
    _device(client)
    assert client.post("/api/farms/1/devices", json={"label": "third", "kind": "trap"}).status_code == 422
    # Revoking one makes room again.
    first = client.get("/api/farms/1/devices").json()[0]
    client.post(f"/api/farms/1/devices/{first['id']}/revoke")
    assert client.post("/api/farms/1/devices", json={"label": "third", "kind": "trap"}).status_code == 201


def test_the_shared_demo_field_takes_no_devices(client):
    """It belongs to nobody and changes for nobody — a visitor minting a token
    on it would be editing what the next visitor walks into."""
    r = client.post("/api/farms/3/devices", json={"label": "demo trap", "kind": "trap"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "demo_read_only"


def test_a_device_can_say_hello_and_see_what_the_server_already_has(client):
    d = _device(client)
    hello = client.get("/api/device/hello", headers=_auth(d["token"])).json()
    assert hello["farm"]["id"] == 1 and hello["farm"]["crop"] == "rice"
    assert set(hello["accepts"]) == {"traps", "sensor"}
    client.post("/api/device/sensor", json={"readings": [_reading(rain_mm=8)]}, headers=_auth(d["token"]))
    back = client.get("/api/device/readings", headers=_auth(d["token"])).json()
    assert back[0]["rain_mm"] == 8


def test_the_owner_sees_when_a_device_last_spoke_and_how_much(client):
    """A field device that has gone quiet is the thing its owner most needs to
    see, and nothing else would show it."""
    d = _device(client)
    assert client.get("/api/farms/1/devices").json()[0]["last_seen_at"] is None
    client.post("/api/device/sensor", json={"readings": [_reading(), _reading(on=(clock.today() - timedelta(1)).isoformat())]},
                headers=_auth(d["token"]))
    row = client.get("/api/farms/1/devices").json()[0]
    assert row["last_seen_at"] is not None and row["readings"] == 2


def test_a_days_reading_is_updated_rather_than_duplicated(client):
    """A probe that reports soil pH separately must not wipe the day's weather
    with nulls, and the day must stay one row."""
    d = _device(client)
    client.post("/api/device/sensor", json={"readings": [_reading(rh_max=91)]}, headers=_auth(d["token"]))
    client.post("/api/device/sensor", json={"readings": [{"on": clock.today().isoformat(), "soil_ph": 6.4}]},
                headers=_auth(d["token"]))
    with SessionLocal() as db:
        rows = db.scalars(select(SensorReading).where(SensorReading.farm_id == 1)).all()
    assert len(rows) == 1 and rows[0].rh_max == 91 and rows[0].soil_ph == 6.4


def test_a_devices_readings_reach_the_risk_engine(client):
    """The whole point of the credential: what the probe posts is what the rules
    are scored on."""
    d = _device(client)
    client.post("/api/device/sensor",
                json={"readings": [_reading(on=(clock.today() - timedelta(i)).isoformat(), rh_max=99, rain_mm=12)
                                   for i in range(5)]},
                headers=_auth(d["token"]))
    with SessionLocal() as db:
        window = services.weather_for(db, db.get(Farm, 1))
    assert any(day.from_sensor and day.rh_max == 99 for day in window.days)


# --- the demo device -------------------------------------------------------

def _simulator():
    """scripts/simulate_device.py, imported without running it."""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "scripts" / "simulate_device.py"
    spec = importlib.util.spec_from_file_location("simulate_device", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_demo_simulator_posts_readings_the_api_accepts(client):
    """The script on the demo table is a client of the real endpoint, with
    nothing special-cased for it. If its readings ever stop validating, the
    demo breaks in front of a judge rather than here."""
    import random

    sim = _simulator()
    rng = random.Random(7)
    d = _device(client)
    for wet in (True, False, None):
        days = [sim.a_day(clock.today() - timedelta(days=i), wet=wet, rng=rng) for i in range(3)]
        r = client.post("/api/device/sensor", json={"readings": days}, headers=_auth(d["token"]))
        assert r.status_code == 201, r.text
    # And a wet spell really is wet enough to matter: the sourced infection
    # period for gray leaf spot is 11 hours.
    wet_days = [sim.a_day(clock.today() - timedelta(days=i), wet=True, rng=rng) for i in range(5)]
    assert all(day["leaf_wetness_h"] >= 11 for day in wet_days)
    assert all(day["rh_max"] >= 92 for day in wet_days)


def test_the_demo_simulator_stops_when_its_token_is_revoked(client):
    """Nothing about it is privileged: it is a device like any other."""
    sim = _simulator()
    import random

    d = _device(client)
    client.post(f"/api/farms/1/devices/{d['id']}/revoke")
    day = sim.a_day(clock.today(), wet=True, rng=random.Random(1))
    assert client.post("/api/device/sensor", json={"readings": [day]},
                       headers=_auth(d["token"])).status_code == 401


def test_a_probe_with_a_wrong_clock_cannot_overwrite_the_forecast(client):
    """A sensor day replaces the regional weather, so a day that has not
    happened yet would put last week's reading over next week's forecast."""
    d = _device(client, kind="sensor")
    tomorrow = (clock.today() + timedelta(days=1)).isoformat()
    r = client.post("/api/device/sensor", json={"readings": [_reading(), _reading(on=tomorrow)]},
                    headers=_auth(d["token"]))
    assert r.status_code == 422 and "future" in r.json()["detail"]
    assert client.post("/api/farms/1/sensor", json=[_reading(on=tomorrow)]).status_code == 422
    assert client.post("/api/farms/1/traps", json={"target": "rice_yellow_stem_borer", "count": 5,
                                                   "recorded_on": tomorrow}).status_code == 422
    with SessionLocal() as db:
        assert db.scalar(select(SensorReading)) is None     # refused whole, not half written


def test_a_count_sent_twice_because_the_answer_was_lost_is_kept_once(client):
    d = _device(client, kind="trap")
    body = {"target": "rice_yellow_stem_borer", "count": 5, "recorded_on": clock.today().isoformat()}
    first = client.post("/api/device/traps", json=body, headers=_auth(d["token"]))
    again = client.post("/api/device/traps", json=body, headers=_auth(d["token"]))
    assert (first.json()["stored"], again.json()["stored"]) == (1, 0)
    assert client.post("/api/device/traps", json=body | {"count": 6}, headers=_auth(d["token"])).json()["stored"] == 1
    with SessionLocal() as db:
        assert len(db.scalars(select(TrapReading)).all()) == 2


def test_a_device_that_stopped_speaking_is_shown_as_quiet(client):
    d = _device(client)
    assert client.get("/api/farms/1/devices").json()[0]["quiet"] is True     # never spoke
    client.post("/api/device/sensor", json={"readings": [_reading()]}, headers=_auth(d["token"]))
    assert client.get("/api/farms/1/devices").json()[0]["quiet"] is False
    with SessionLocal() as db:
        db.get(FarmDevice, d["id"]).last_seen_at -= timedelta(hours=config.DEVICE_QUIET_HOURS + 1)
        db.commit()
    assert client.get("/api/farms/1/devices").json()[0]["quiet"] is True


def test_erasing_whoever_set_a_trap_up_leaves_it_counting_on_the_field_it_is_in(client):
    """An officer's account is not erased at all (it is the district's record);
    a farmer's is, and a key they made on somebody else's field must neither
    stop working nor hold the account back."""
    from app import erasure
    from app.models import User
    d = _device(client, kind="trap")
    with SessionLocal() as db:
        maker = User(role="farmer", name="Ramesh", email="ramesh@example.com", lang="en")
        db.add(maker)
        db.flush()
        db.get(FarmDevice, d["id"]).created_by = maker.id
        db.commit()
        erasure.erase_account(db, maker)
        assert db.get(FarmDevice, d["id"]).created_by is None
    assert client.get("/api/device/hello", headers=_auth(d["token"])).status_code == 200


def _moths(count, nights=1, **over):
    return {"target": "cotton_pink_bollworm", "count": count, "nights": nights,
            "recorded_on": clock.today().isoformat(), **over}


@pytest.mark.parametrize("status", ["fallow", "dormant"])
def test_a_trap_left_out_after_the_crop_is_off_is_still_answered(client, status):
    """The count was saved and then the answer fell over, so the device took it
    for a failure and sent the same night again, for ever."""
    d = _device(client, farm_id=2, kind="trap")
    with SessionLocal() as db:
        db.get(Farm, 2).status = status
        db.commit()
    r = client.post("/api/device/traps", json=_moths(60, 3), headers=_auth(d["token"]))
    assert r.status_code == 201, r.text
    assert r.json()["stored"] == 1 and r.json()["fired"] == [] and r.json()["alerts_issued"] == 0
    assert r.json()["why"]
    with SessionLocal() as db:
        assert db.scalar(select(TrapReading)).count == 60


def test_a_scored_field_gives_the_device_no_excuse(client):
    d = _device(client, farm_id=2, kind="trap")
    assert client.post("/api/device/traps", json=_moths(60, 3), headers=_auth(d["token"])).json()["why"] is None


@pytest.fixture()
def three_in_the_morning(monkeypatch):
    """03:00 in India, on a server whose own clock (UTC, 21:30) says yesterday.
    Returns India's date: the one on the device's clock."""
    india = clock.today() + timedelta(days=1)
    monkeypatch.setattr(clock, "now", lambda: datetime.combine(india, time(3, 0)))
    return india


def test_a_device_posting_at_three_in_the_morning_is_not_told_its_clock_is_wrong(client, three_in_the_morning):
    today = three_in_the_morning.isoformat()
    d = _device(client)
    r = client.post("/api/device/sensor", json={"readings": [_reading(on=today)]}, headers=_auth(d["token"]))
    assert r.status_code == 201, r.text
    body = {"target": "rice_yellow_stem_borer", "count": 5}
    assert client.post("/api/device/traps", json=body | {"recorded_on": today},
                       headers=_auth(d["token"])).status_code == 201
    assert client.post("/api/farms/1/traps", json=body | {"recorded_on": today}).status_code == 201
    assert client.post("/api/farms/1/sensor", json=[_reading(on=today)]).status_code == 201
    # Tomorrow is still tomorrow.
    ahead = (three_in_the_morning + timedelta(days=1)).isoformat()
    assert client.post("/api/device/sensor", json={"readings": [_reading(on=ahead)]},
                       headers=_auth(d["token"])).status_code == 422
    assert client.post("/api/device/traps", json=body | {"recorded_on": ahead},
                       headers=_auth(d["token"])).status_code == 422
    assert client.post("/api/farms/1/traps", json=body | {"recorded_on": ahead}).status_code == 422


def test_an_undated_count_at_three_in_the_morning_is_todays_not_yesterdays(client, three_in_the_morning):
    d = _device(client, kind="trap")
    body = {"target": "rice_yellow_stem_borer", "count": 5}
    client.post("/api/device/traps", json=body, headers=_auth(d["token"]))
    client.post("/api/farms/1/traps", json=body)
    with SessionLocal() as db:
        assert [r.recorded_on for r in db.scalars(select(TrapReading)).all()] == [three_in_the_morning] * 2


def test_an_empty_trap_does_not_cancel_the_warning_a_full_one_raised(client):
    a = _device(client, farm_id=2, kind="trap", label="North trap")
    b = _device(client, farm_id=2, kind="trap", label="South trap")

    def fired(r):
        return [f for f in r.json()["fired"] if f["trigger"] == "trap"]

    assert fired(client.post("/api/device/traps", json=_moths(60, 3), headers=_auth(a["token"])))
    both = fired(client.post("/api/device/traps", json=_moths(0, 3), headers=_auth(b["token"])))
    # 60 moths over six trap-nights: 10 a trap a night, and the action level is 8.
    assert both and both[0]["detail"]["rate"] == 10


def test_two_traps_with_the_same_catch_are_two_readings(client):
    a = _device(client, farm_id=2, kind="trap", label="North trap")
    b = _device(client, farm_id=2, kind="trap", label="South trap")
    stored = [client.post("/api/device/traps", json=_moths(9), headers=_auth(x["token"])).json()["stored"]
              for x in (a, b, b)]
    assert stored == [1, 1, 0]          # the third is b's own, sent twice
    with SessionLocal() as db:
        assert {r.device_id for r in db.scalars(select(TrapReading)).all()} == {a["id"], b["id"]}


def test_a_field_whose_trap_has_counted_can_be_deleted_and_its_owner_erased(client):
    """A count names the trap that sent it, so it has to go before the trap."""
    from app import erasure
    from app.models import User
    d = _device(client, farm_id=2, kind="trap")
    client.post("/api/device/traps", json=_moths(9), headers=_auth(d["token"]))
    assert client.delete("/api/farms/2").status_code == 204
    d = _device(client, kind="trap")
    client.post("/api/device/traps", json={"target": "rice_yellow_stem_borer", "count": 5}, headers=_auth(d["token"]))
    with SessionLocal() as db:
        owner = User(role="farmer", name="Sunita", email="sunita@example.com", lang="mr")
        db.add(owner)
        db.flush()
        db.get(Farm, 1).user_id = owner.id
        db.commit()
        erasure.erase_account(db, owner)
        assert db.scalar(select(TrapReading)) is None and db.scalar(select(FarmDevice)) is None


def test_a_database_from_before_devices_gains_the_new_columns():
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.pool import StaticPool

    from app.db import init_db
    added = ("officer_label", "taught_prior", "notes_lang", "notes_i18n", "amended_at")
    old = create_engine("sqlite://", poolclass=StaticPool)
    init_db(old)
    with old.begin() as conn:
        conn.execute(text("DROP TABLE trap_reading"))
        conn.execute(text("CREATE TABLE trap_reading (id INTEGER PRIMARY KEY, farm_id INTEGER, target VARCHAR(60))"))
        conn.execute(text("INSERT INTO trap_reading (farm_id, target) VALUES (1, 'cotton_pink_bollworm')"))
        # Columns from two different releases: each has to come back, whichever
        # of them the list of added columns learned about last.
        for column in added:
            conn.execute(text(f"ALTER TABLE confirmation DROP COLUMN {column}"))
    init_db(old)
    assert "device_id" in {c["name"] for c in inspect(old).get_columns("trap_reading")}
    assert set(added) <= {c["name"] for c in inspect(old).get_columns("confirmation")}
    with old.connect() as conn:
        assert conn.scalar(text("SELECT device_id FROM trap_reading")) is None
