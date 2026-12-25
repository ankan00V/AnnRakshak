# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The demo seed: fields that are in season whatever the date, neighbours a
confirmed case can warn, and presenter accounts that sign in like anyone's."""

import re
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import make_url

import seed
from app import clock
from app import auth, config, mailer, services
from app.db import SessionLocal
from app.services import haversine_km
from app.kb import get_kb
from app.main import app
from app.models import ExpertProfile, Farm, User, UserSession
from app.routers import auth as auth_router
from tests.test_api import _leaf_jpeg


@pytest.fixture()
def seeded(monkeypatch, tmp_path):
    """A fresh database seeded with the demo line and the presenter accounts,
    with the outbox in a folder of the test's own."""
    monkeypatch.setattr(mailer, "OUTBOX", tmp_path / "outbox")
    assert seed.main(["--reset", "--presenter"]) == 0
    with SessionLocal() as db:
        yield db


def anchors(db) -> list[Farm]:
    """The fields a demonstration is given from: the shared demo fields and
    the presenter farmers' own."""
    return [f for f in seed.showcase_farms(db) if f.user_id is None or seed._is_presenter_field(db, f)]


def test_every_field_is_in_season_whatever_the_date(seeded):
    """The seed used to write June dates down; by December every field but
    cotton was past its season, dormant, and out of every warning."""
    kb = get_kb()
    farms = seed.showcase_farms(seeded)
    assert len(farms) == 4 + 4 * 3 + 4 + 4 * 3
    assert all(f.status == "growing" for f in farms)
    assert seed.not_growing(seeded, kb, farms, clock.today()) == []
    stage = {f.crop: kb.stage_of(f)[0] for f in anchors(seeded) if f.is_demo}
    assert stage == {"rice": "flowering", "maize": "tasseling", "cotton": "flowering", "soybean": "flowering"}


def test_the_check_catches_a_field_left_past_its_season(seeded):
    kb = get_kb()
    farms = seed.showcase_farms(seeded)
    rice = next(f for f in farms if f.crop == "rice" and f.user_id is None)
    rice.sowing_date = clock.today() - timedelta(days=200)
    problems = seed.not_growing(seeded, kb, farms, clock.today())
    assert len(problems) == 1 and f"#{rice.id} " in problems[0] and "not growing" in problems[0]
    rice.sowing_date = clock.today() - timedelta(days=130)   # standing, but nothing left to protect
    assert "maturity" in " ".join(seed.not_growing(seeded, kb, farms, clock.today()))


def test_season_day_puts_every_crop_on_that_day(monkeypatch, tmp_path):
    monkeypatch.setattr(mailer, "OUTBOX", tmp_path / "outbox")
    assert seed.main(["--reset", "--season-day", "40"]) == 0
    with SessionLocal() as db:
        demo = db.scalars(select(Farm).where(Farm.is_demo.is_(True), Farm.user_id.is_(None))).all()
        assert {(clock.today() - f.sowing_date).days for f in demo} == {40}


@pytest.mark.parametrize("day", ["0", "1", "2", "3", "92", "100", "101", "150"])
def test_season_day_that_sows_a_neighbour_ahead_or_past_maturity_is_refused(day):
    """The bound was the anchor's alone: 1 and 2 sowed a neighbour after
    today, and 100 put six neighbours at maturity."""
    with pytest.raises(SystemExit):
        seed.parse(["--season-day", day])


def test_the_season_day_range_comes_from_the_neighbours():
    """Neighbours sow up to 3 days after their field and 9 before; soybean
    reaches maturity on day 101, the earliest of the four crops."""
    assert seed.season_day_range(get_kb()) == (4, 91)


@pytest.mark.parametrize("day", ["4", "91"])
def test_every_season_day_allowed_leaves_every_field_sown_and_growing(monkeypatch, tmp_path, day):
    monkeypatch.setattr(mailer, "OUTBOX", tmp_path / "outbox")
    assert seed.main(["--reset", "--presenter", "--season-day", day]) == 0
    with SessionLocal() as db:
        farms = seed.showcase_farms(db)
        assert len(farms) == 32 and all(f.sowing_date < clock.today() for f in farms)
        assert seed.not_growing(db, get_kb(), farms, clock.today()) == []


def test_the_check_catches_a_field_sown_in_the_future(seeded):
    """The app reads a future sowing as the first stage, so --check used to
    pass a neighbour sown two days ahead as growing."""
    farms = seed.showcase_farms(seeded)
    neighbour = next(f for f in farms if f.crop == "maize" and f.is_demo and f.user_id is not None)
    neighbour.sowing_date = clock.today() + timedelta(days=2)
    problems = seed.not_growing(seeded, get_kb(), farms, clock.today())
    assert len(problems) == 1 and f"#{neighbour.id} " in problems[0] and "future" in problems[0]
    seeded.rollback()


def test_every_field_has_neighbours_a_confirmed_case_warns(seeded):
    """A confirmed case warns the farms of its crop around it. With one field
    per crop there was nobody to warn, and the screen said so on stage."""
    kb = get_kb()
    for f in anchors(seeded):
        near = [g for g in seed.showcase_farms(seeded)
                if g.id != f.id and g.crop == f.crop and g.is_demo == f.is_demo
                and haversine_km(f.lat, f.lon, g.lat, g.lon) <= 2.0]
        assert len(near) == 3, f.farmer_name
        target = next(t for t, v in kb.targets.items() if v["crop"] == f.crop and t in kb.rules)
        assert services.propagate(seeded, kb, f, target, case_id=None) == 3
    seeded.rollback()


def test_the_demo_line_and_the_presenter_line_never_warn_each_other(seeded):
    """Same crop, same district, but a demonstration field and a real
    account's are not neighbours, which is why each line has its own."""
    farms = seed.showcase_farms(seeded)
    demo_rice = next(f for f in farms if f.crop == "rice" and f.user_id is None)
    presenter_rice = [f for f in farms if f.crop == "rice" and not f.is_demo]
    assert presenter_rice and all(haversine_km(demo_rice.lat, demo_rice.lon, f.lat, f.lon) > config.SPREAD_RADIUS_KM
                                  for f in presenter_rice)


def test_presenter_accounts_are_ordinary_verified_accounts(seeded):
    users = seeded.scalars(select(User).where(User.email.like("presenter-%"))).all()
    farmers = [u for u in users if u.role == "farmer" and "neighbours" not in u.email]
    assert sorted(seeded.scalar(select(Farm.crop).where(Farm.user_id == u.id)) for u in farmers) \
        == ["cotton", "maize", "rice", "soybean"]
    assert not any(u.is_demo for u in users)
    officer = next(u for u in users if u.email.startswith("presenter-officer"))
    profile = seeded.get(ExpertProfile, officer.id)
    assert profile.verified and profile.supervisor
    assert set(profile.districts) == {r[4] for r in seed.PRESENTER_FARMS}


def test_the_ordinary_presenter_officer_is_offered_nobody_elses_work(seeded):
    """Verified and not a supervisor, with only values the sign-up form
    offers. And beside the supervisor, not in the way: every case a presenter
    farmer sends still lands on the desk the demonstration is given from,
    however many the supervisor already holds."""
    from app.engine import assign
    from app.models import Case, Problem
    from app.routers import auth as forms

    by = {u.email.split("@")[0]: u for u in
          seeded.scalars(select(User).where(User.role == "expert", User.is_demo.is_(False)))}
    supervisor, ordinary = by["presenter-officer"], by["presenter-assistant"]
    profile = seeded.get(ExpertProfile, ordinary.id)
    assert profile.verified and not profile.supervisor
    assert profile.designation in forms.DESIGNATIONS and profile.department in forms.DEPARTMENTS
    assert profile.qualification in forms.QUALIFICATIONS and set(profile.specialities) <= set(forms.SPECIALITIES)
    assert profile.office_phone is None and profile.reporting_contact.endswith("@annrakshak.test")

    fields = [f for f in anchors(seeded) if not f.is_demo]
    assert len(fields) == 4
    for farm in fields:
        for _ in range(3):
            problem = Problem(farm_id=farm.id, status="open")
            seeded.add(problem)
            seeded.flush()
            seeded.add(Case(problem_id=problem.id, status="open", reason="BELOW_GATE", assigned_to=supervisor.id,
                            assigned_at=farm.created_at))
    seeded.flush()
    for farm in fields:
        for kind in (None, "disease", "pest", "deficiency", "disorder"):
            desks = services.officers_for(seeded, farm.district, crop=farm.crop, kind=kind)
            assert assign.pick(desks) == supervisor.id, (farm.crop, kind)


def test_seeding_presenters_again_leaves_the_rehearsal_alone(seeded):
    rice = seeded.scalar(select(Farm).join(User, User.id == Farm.user_id)
                         .where(User.email == "presenter-rice@annrakshak.test"))
    rice.variety = "changed in rehearsal"
    seeded.commit()
    before = seeded.scalar(select(Farm.id).order_by(Farm.id.desc()))
    assert seed.main(["--presenter"]) == 0
    seeded.expire_all()
    assert seeded.scalar(select(Farm.id).order_by(Farm.id.desc())) == before
    assert seeded.get(Farm, rice.id).variety == "changed in rehearsal"


def test_presenter_email_is_plus_addressed_to_one_inbox():
    assert seed.presenter_address("Me+old@Example.com", "rice") == "me+presenter-rice@example.com"
    assert seed.presenter_address(None, "officer") == "presenter-officer@annrakshak.test"
    with pytest.raises(SystemExit):
        seed.presenter_address("not-an-address", "rice")


def test_production_refuses_presenter_accounts(monkeypatch):
    monkeypatch.setattr(config, "PROD", True)
    with pytest.raises(SystemExit):
        seed.main(["--presenter"])


def test_a_presenter_signs_in_with_the_outbox_code_and_can_work_the_field(seeded, monkeypatch):
    """The point of the presenter accounts: what the read-only demo cannot do,
    a presenter can, after signing in exactly as a farmer would."""
    monkeypatch.setattr(config, "AUTH_ENFORCE", True)
    monkeypatch.setattr(config, "SMS_BACKEND", "off")
    monkeypatch.setattr(config, "OTP_RESEND_SECONDS", 0)
    monkeypatch.setattr(auth_router, "limit", lambda *a, **k: None)
    address = "presenter-cotton@annrakshak.test"
    with TestClient(app) as c:
        r = c.post("/api/auth/otp", json={"role": "farmer", "purpose": "login", "identifier": address, "lang": "mr"})
        assert r.status_code == 200, r.text
        code = seed.last_code(address)
        assert code and re.fullmatch(r"\d{6}", code)
        assert seed.last_code("presenter-rice@annrakshak.test") is None   # another account's code is not this one's
        r = c.post("/api/auth/login", json={"challenge_id": r.json()["challenge_id"], "code": code, "role": "farmer"})
        assert r.status_code == 200, r.text
        assert r.json()["is_demo"] is False
        farms = c.get("/api/farms").json()
        assert [f["crop"] for f in farms] == ["cotton"]
        out = c.post(f"/api/farms/{farms[0]['id']}/diagnose", files={"image": ("leaf.jpg", _leaf_jpeg(), "image/jpeg")},
                     data={"lang": "mr"})
        assert out.status_code == 200, out.text   # a demo field answers 403 demo_read_only here


def test_a_demo_farmer_is_shown_the_shared_fields_not_their_neighbours(seeded, monkeypatch):
    monkeypatch.setattr(config, "AUTH_ENFORCE", True)
    visitor = User(role="farmer", name="Visitor", is_demo=True)
    seeded.add(visitor)
    seeded.commit()
    ids = auth.farm_ids_for(seeded, visitor)
    shared = seeded.scalars(select(Farm.id).where(Farm.is_demo.is_(True), Farm.user_id.is_(None))).all()
    assert sorted(ids) == sorted(shared) and len(ids) == 4
    neighbour = seeded.scalar(select(Farm).where(Farm.is_demo.is_(True), Farm.user_id.is_not(None)))
    assert not auth.can_open_farm(visitor, neighbour, seeded)


def test_the_presenter_officer_signs_in_and_is_answered_on_a_real_districts_record(seeded, monkeypatch):
    """The demo officer is greeted and sent to register, by design. The
    presenter officer is who shows Darpan and the console: an ordinary verified
    supervisor whose dashboard is not the demo line's, so nothing on it is
    labelled demonstration data, and Darpan answers rather than greets."""
    monkeypatch.setattr(config, "AUTH_ENFORCE", True)
    monkeypatch.setattr(config, "SMS_BACKEND", "off")
    monkeypatch.setattr(config, "OTP_RESEND_SECONDS", 0)
    monkeypatch.setattr(auth_router, "limit", lambda *a, **k: None)
    address = "presenter-officer@annrakshak.test"
    with TestClient(app) as c:
        r = c.post("/api/auth/otp", json={"role": "expert", "purpose": "login", "identifier": address, "lang": "en"})
        assert r.status_code == 200, r.text
        r = c.post("/api/auth/login", json={"challenge_id": r.json()["challenge_id"],
                                            "code": seed.last_code(address), "role": "expert"})
        assert r.status_code == 200, r.text
        assert r.json()["is_demo"] is False
        # A working day's session, not the demo's sixty minutes: a judge who
        # arrives late is not met by the sign-in screen.
        with SessionLocal() as db:
            sess = db.scalars(select(UserSession).join(User, User.id == UserSession.user_id)
                              .where(User.email == address)).one()
            assert sess.expires_at - sess.created_at >= timedelta(hours=config.SESSION_HOURS)
        summary = c.get("/api/officials/summary")
        assert summary.status_code == 200, summary.text
        assert summary.json()["includes_demo_data"] is False
        # Its districts' growing fields: the four presenter fields and their neighbours.
        assert summary.json()["totals"]["farms"] == 4 * (1 + len(seed.NEIGHBOUR_OFFSETS))
        hello = c.get("/api/darpan/hello")
        assert hello.status_code == 200, hello.text
        assert "demo account" not in hello.json()["greeting"]


CLOUD = "postgresql+psycopg://postgres.abc:secret@aws-0-ap-south-1.pooler.supabase.com:6543/postgres"


@pytest.fixture()
def on_the_cloud_database(monkeypatch):
    """seed.py pointed at a shared database, on a laptop whose .env says
    nothing about the environment: config.PROD is off. Any write is a failure."""
    monkeypatch.setattr(config, "PROD", False)
    monkeypatch.setattr(seed, "engine", SimpleNamespace(url=make_url(CLOUD)))
    monkeypatch.setattr(seed.Base.metadata, "drop_all", lambda **kw: pytest.fail("the shared database was wiped"))
    monkeypatch.setattr(seed, "init_db", lambda: pytest.fail("the shared database was written to"))


@pytest.mark.parametrize("switches", [["--reset"], ["--presenter"], ["--reset", "--presenter"]])
def test_a_shared_database_is_neither_wiped_nor_given_presenters(on_the_cloud_database, switches, capsys):
    """PROD reads ANNRAKSHAK_ENV, which this laptop's .env never set while its
    ANNRAKSHAK_DB_URL pointed at the cloud: --reset dropped every table there."""
    with pytest.raises(SystemExit) as stop:
        seed.main(switches)
    said = str(stop.value)
    assert "aws-0-ap-south-1.pooler.supabase.com" in said and "secret" not in said
    assert "--on-shared-database aws-0-ap-south-1.pooler.supabase.com" in said


@pytest.mark.parametrize("host", [None, "", "localhost", "aws-0-ap-south-1.pooler.supabase.co"])
def test_only_the_databases_own_host_lets_a_shared_database_through(on_the_cloud_database, host):
    args = seed.parse(["--reset", "--presenter"] + ([] if host is None else ["--on-shared-database", host]))
    with pytest.raises(SystemExit):
        seed.refuse_shared_database(args, make_url(CLOUD))


def test_naming_the_host_lets_a_shared_database_through(on_the_cloud_database, capsys):
    args = seed.parse(["--reset", "--on-shared-database", "AWS-0-ap-south-1.pooler.supabase.com"])
    seed.refuse_shared_database(args, make_url(CLOUD))
    assert "aws-0-ap-south-1.pooler.supabase.com:6543/postgres" in capsys.readouterr().out


def test_production_refuses_presenters_even_on_a_named_host(monkeypatch):
    monkeypatch.setattr(config, "PROD", True)
    args = seed.parse(["--presenter", "--on-shared-database", "aws-0-ap-south-1.pooler.supabase.com"])
    with pytest.raises(SystemExit):
        seed.refuse_shared_database(args, make_url(CLOUD))


@pytest.mark.parametrize("url", ["sqlite:///backend/.data/demo.db", "sqlite://",
                                 "postgresql://postgres:postgres@localhost:5432/annrakshak_test",
                                 "postgresql://127.0.0.1/demo"])
def test_a_database_on_this_machine_may_be_reset(monkeypatch, url):
    monkeypatch.setattr(config, "PROD", False)
    seed.refuse_shared_database(seed.parse(["--reset", "--presenter"]), make_url(url))


def test_seeding_the_demo_line_alone_is_not_stopped(on_the_cloud_database):
    """No --reset, no --presenter: the shared demo fields, which a hosted
    "Try the demo" needs, still go wherever the database is."""
    seed.refuse_shared_database(seed.parse([]), make_url(CLOUD))


@pytest.mark.parametrize("typo", [["--season_day", "60"], ["--presenter-emial", "me@example.com"], ["--keep"]])
def test_a_switch_the_seed_does_not_know_stops_it(typo):
    """A typo used to reseed with the defaults and report success."""
    with pytest.raises(SystemExit):
        seed.parse(typo)


def test_a_database_with_no_host_named_is_refused_with_no_way_through(monkeypatch):
    """postgresql:///db reaches whatever server the driver's defaults say,
    which nobody can type as a host to let it through."""
    monkeypatch.setattr(config, "PROD", False)
    with pytest.raises(SystemExit) as stop:
        seed.refuse_shared_database(seed.parse(["--reset"]), make_url("postgresql:///annrakshak"))
    assert "None" not in str(stop.value) and "host in ANNRAKSHAK_DB_URL" in str(stop.value)


def test_the_presenter_officers_record_has_no_contact_anyone_could_reach(seeded):
    """It sits among real officers' records: a made-up phone number or a
    gov.in-looking address there could be somebody's."""
    officer = seeded.scalar(select(User).where(User.email == "presenter-officer@annrakshak.test"))
    profile = seeded.get(ExpertProfile, officer.id)
    assert profile.office_phone is None
    assert profile.reporting_contact.endswith("@annrakshak.test")
    assert not re.search(r"\d{4}", profile.employee_id)
