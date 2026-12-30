# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Taking a field or a person out of the app takes all of them out.

A table added later that points at a field used to be forgotten in one of the
places that remove one: the clinic referrals and the trap keys were each left
behind that way, so a field could not be deleted at all, or an erased farmer's
probe went on writing. These read the schema instead of a list, so the next
table is not forgotten: they put a row in every table that points at a field
or a person, then look at what is left."""

import uuid
from datetime import date, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import JSON, Boolean, Date, DateTime, Float, Integer, String, func, select, text

from app import clock, devices, erasure, polygons, services, watch
from app.config import UPLOAD_DIR
from app.db import Base, SessionLocal, engine
from app.engine import satellite
from app.kb import get_kb
from app.main import app
from app.models import (
    Alert,
    Case,
    Confirmation,
    Diagnosis,
    Farm,
    FarmDevice,
    LabReferral,
    OfficerAction,
    PolygonToDelete,
    Problem,
    User,
)
from app.routers import farmer as farmer_routes

TABLES = Base.metadata.tables
ALLOWED = {"farm_device.kind": "trap", "alert.tasks": {"en": ["look"]}, "notice.severity": "info",
           "confirmation.verdict": "confirmed", "farmer_contact.kind": "call", "farmer_contact.outcome": "reached"}
"""The few columns a check constraint limits."""


def _pointing_at(*roots: str) -> list[str]:
    """Every table that names a row of these, or of one that does, parents first."""
    found = set(roots)
    while True:
        more = {name for name, t in TABLES.items()
                if any(fk.column.table.name in found for fk in t.foreign_keys)} - found
        if not more:
            return [t.name for t in Base.metadata.sorted_tables if t.name in found]
        found |= more


def _filler(col):
    if f"{col.table.name}.{col.name}" in ALLOWED:
        return ALLOWED[f"{col.table.name}.{col.name}"]
    kind = col.type
    if isinstance(kind, JSON):
        return {}
    if isinstance(kind, Boolean):
        return False
    if isinstance(kind, DateTime):
        return datetime(2026, 7, 1)
    if isinstance(kind, Date):
        return date(2026, 7, 1)
    if isinstance(kind, (Integer, Float)):
        return 1
    return uuid.uuid4().hex[:getattr(kind, "length", None) or 32]


def _insert(db, name: str, links: dict[str, int], *, only: tuple[str, ...] | None = None) -> int:
    """A row in this table naming the given rows: `links` is table -> id. With
    `only`, just the optional links to those tables, for a neighbour's row."""
    t, values = TABLES[name], {}
    for col in t.columns:
        fk = next(iter(col.foreign_keys), None)
        if fk is not None:
            parent = fk.column.table.name
            who = "officer" if f"{name}.{col.name}" in erasure.OFFICERS_ONLY else parent
            if only is None or not col.nullable or parent in only:
                values[col.name] = links[who]
        elif not col.primary_key and not col.nullable and col.default is None:
            values[col.name] = _filler(col)
    return db.execute(t.insert().values(**values)).inserted_primary_key[0]


@pytest.fixture()
def world():
    """A farmer's field with a row in every table that can point at it or at
    them, and a neighbour whose rows name that farmer and that field's case."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        officer = User(role="expert", name="Dr. Kale", email="kale@kvk.test")
        farmer = User(role="farmer", name="Sunita", email="sunita@example.com", phone="+919876500001")
        db.add_all([officer, farmer])
        db.flush()

        def field(owner):
            f = Farm(user_id=owner, farmer_name="F", crop="rice", district="Bhandara", lat=21.17, lon=79.65,
                     sowing_date=clock.today() - timedelta(days=40))
            db.add(f)
            db.flush()
            return f.id

        links = {"officer": officer.id, "app_user": farmer.id, "farm": field(farmer.id)}
        rows: dict[str, int] = {}
        for name in _pointing_at("farm", "app_user"):
            if name in ("farm", "app_user", "expert_profile"):
                continue
            rows[name] = links[name] = _insert(db, name, links)
        beside = links | {"farm": field(None)}
        theirs = {}
        for name in _pointing_at("farm"):
            t = TABLES[name]
            direct = {fk.column.table.name for fk in t.foreign_keys}
            if name != "farm" and "farm" in direct and direct & {"app_user", "case"}:
                theirs[name] = _insert(db, name, beside, only=("app_user", "case"))
        db.commit()
        yield {"farmer": farmer.id, "farm": links["farm"], "rows": rows, "theirs": theirs}


def _still_there(db, rows: dict[str, int]) -> set[str]:
    return {name for name, key in rows.items()
            if db.scalar(select(func.count()).select_from(TABLES[name])
                         .where(next(iter(TABLES[name].primary_key.columns)) == key))}


def _nothing_dangles(db) -> None:
    # Postgres refuses the dangling row itself; SQLite has to be asked.
    if db.get_bind().dialect.name == "sqlite":
        assert db.execute(text("PRAGMA foreign_key_check")).all() == []


def test_deleting_a_field_leaves_no_row_of_it_in_any_table(world):
    with SessionLocal() as db:
        services.delete_farm(db, db.get(Farm, world["farm"]))
        mine = {name: world["rows"][name] for name in _pointing_at("farm") if name != "farm"}
        assert _still_there(db, mine) == set()
        assert _still_there(db, world["theirs"]) == set(world["theirs"]), "the neighbour keeps theirs"
        _nothing_dangles(db)


def test_erasing_a_farmer_leaves_only_the_districts_record(world):
    with SessionLocal() as db:
        erasure.erase_account(db, db.get(User, world["farmer"]))
        mine = {name: world["rows"][name] for name in _pointing_at("farm") if name != "farm"}
        left = _still_there(db, mine)
        assert left == set(erasure.KEPT_ON_ERASURE) - {"farm"}, "either forgotten, or no longer kept"
        # Nobody is named by any column that can name a farmer, theirs or a neighbour's.
        for t in TABLES.values():
            for col in t.columns:
                if "app_user.id" in {fk.target_fullname for fk in col.foreign_keys}:
                    if f"{t.name}.{col.name}" in erasure.OFFICERS_ONLY:
                        continue
                    n = db.scalar(select(func.count()).select_from(t).where(col == world["farmer"]))
                    assert n == 0, f"{t.name}.{col.name} still names the erased farmer"
        assert _still_there(db, world["theirs"]) >= {"alert", "farm_device"}
        _nothing_dangles(db)


def test_every_table_about_a_field_is_in_the_farmers_copy():
    held = set(_pointing_at("farm", "app_user"))
    unaccounted = held - set(erasure.EXPORTED) - set(erasure.NOT_EXPORTED)
    assert not unaccounted, f"held about a person, and in nobody's copy: {sorted(unaccounted)}"


@pytest.mark.parametrize("how", ["erase", "delete"])
def test_a_key_left_in_the_field_stops_when_the_farmer_or_the_field_goes(world, how):
    with SessionLocal() as db:
        farm = db.get(Farm, world["farm"])
        _, live = devices.mint(db, farm, label="Probe", kind="sensor", by=None)
        old, stopped = devices.mint(db, farm, label="Old trap", kind="trap", by=None)
        devices.revoke(db, old, farm, by=None)
    with TestClient(app) as c:
        def answers() -> list[int]:
            return [c.get("/api/device/hello", headers={"Authorization": f"Bearer {t}"}).status_code
                    for t in (live, stopped)]

        assert answers() == [200, 401]
        with SessionLocal() as db:
            if how == "erase":
                erasure.erase_account(db, db.get(User, world["farmer"]))
            else:
                services.delete_farm(db, db.get(Farm, world["farm"]))
            assert db.scalar(select(func.count(FarmDevice.id)).where(FarmDevice.farm_id == world["farm"])) == 0
        assert answers() == [401, 401]


@pytest.mark.parametrize("how", ["erase", "delete"])
def test_a_photograph_outlives_an_erasure_that_failed(world, how, monkeypatch):
    """The file goes after the commit. The other order leaves a farmer looking
    at a broken picture, on an account that is still there."""
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    photo = UPLOAD_DIR / "forgetting-leaf.jpg"
    photo.write_bytes(b"leaf")
    try:
        with SessionLocal() as db:
            db.get(Diagnosis, world["rows"]["diagnosis"]).image_path = photo.name
            db.commit()

        def forget(db):
            if how == "erase":
                erasure.erase_account(db, db.get(User, world["farmer"]))
            else:
                services.delete_farm(db, db.get(Farm, world["farm"]))

        with SessionLocal() as db:
            def dead_disk():
                raise RuntimeError("the database went away")

            monkeypatch.setattr(db, "commit", dead_disk)
            with pytest.raises(RuntimeError):
                forget(db)
            db.rollback()
        assert photo.exists()
        with SessionLocal() as db:
            assert db.get(Diagnosis, world["rows"]["diagnosis"]).image_path == photo.name
            forget(db)
        assert not photo.exists()
    finally:
        photo.unlink(missing_ok=True)


def test_erasing_a_farmer_ends_the_wait_on_a_sample_and_keeps_the_finding_without_its_notes(world):
    with SessionLocal() as db:
        problem, case = world["rows"]["problem"], world["rows"]["case"]
        db.get(Case, case).status = "pending_lab"
        db.add(LabReferral(case_id=case, problem_id=problem, lab_id="kvk_sakoli", referred_by="Dr. Kale",
                           status="result_recorded", result_label="rice_blast", result_notes="Sunita's leaf"))
        db.commit()
        copy = erasure.export_account(db, db.get(User, world["farmer"]))
        assert {x["status"] for x in copy["laboratory_samples"]} == {"pending", "result_recorded"}
        erasure.erase_account(db, db.get(User, world["farmer"]))
        rows = db.scalars(select(LabReferral).order_by(LabReferral.id)).all()
        assert [(r.status, r.result_label, r.result_notes) for r in rows] == [
            ("cancelled", None, None), ("result_recorded", "rice_blast", None)]
        assert db.get(Case, case).status == "resolved"
        assert db.get(Alert, world["theirs"]["alert"]) is not None and db.get(Problem, problem) is not None


# --------------------------------------------------------------------------
# What a kept row still says
# --------------------------------------------------------------------------

MARK = "\u00a7\u00a7"
"""Two characters, which fit the narrowest column (a language)."""
FIXED = {"confirmation.verdict", "lab_referral.status"}
"""A check constraint allows these a few values and no other."""
WORDS_IN_JSON = {"note": MARK, "notes": MARK, "reason": MARK, "before": {"notes": MARK}, "en": [MARK]}


def _wordy(table) -> list:
    return [c for c in table.columns if isinstance(c.type, (String, JSON)) and f"{table.name}.{c.name}" not in FIXED]


def test_erasing_a_farmer_leaves_no_words_of_theirs_in_the_rows_that_stay(world):
    """The test above counts rows. The kept ones went on holding the officer's
    note in every language it was translated into, the heat map of the leaf, the
    variety and the soil card: a mark written into every column of words shows
    whatever is left, in the columns there are and in the ones added next."""
    with SessionLocal() as db:
        for name in erasure.KEPT_ON_ERASURE:
            t = TABLES[name]
            key = world["farm"] if name == "farm" else world["rows"][name]
            db.execute(t.update().where(t.c.id == key).values(
                {c.name: WORDS_IN_JSON if isinstance(c.type, JSON) else MARK for c in _wordy(t)}))
        about = {"farm": world["farm"], **{n: world["rows"][n] for n in ("problem", "case", "alert")}}
        for subject, key in about.items():
            db.add(OfficerAction(actor_id=world["rows"].get("officer"), actor_name=MARK, action=MARK, subject=subject,
                                 subject_id=key, detail=WORDS_IN_JSON | {"en": None, "outcome": "found"}))
        db.get(Farm, world["farm"]).soil_ph = 6.8
        db.commit()
        erasure.erase_account(db, db.get(User, world["farmer"]))
        left = set()
        for name in [*erasure.KEPT_ON_ERASURE, "officer_action"]:
            t = TABLES[name]
            for row in db.execute(select(t)).mappings():
                left |= {f"{name}.{c.name}" for c in _wordy(t) if MARK in str(row[c.name])}
        assert left <= set(erasure.KEPT_WORDS), f"still said after erasure: {sorted(left - set(erasure.KEPT_WORDS))}"
        farm = db.get(Farm, world["farm"])
        assert (farm.variety, farm.soil, farm.soil_ph, farm.soil_ph_on, farm.irrigation) == (None,) * 5
        assert {a.detail["outcome"] for a in db.scalars(select(OfficerAction).where(
            OfficerAction.subject.in_(about)))} == {"found"}, "what was done stays"
        # SQL's NULL, not the JSON word: "is there a translation" is asked of the column.
        assert db.execute(text("SELECT count(*) FROM confirmation WHERE notes_i18n IS NOT NULL "
                               "OR notes IS NOT NULL OR notes_lang IS NOT NULL")).scalar() == 0
        assert db.execute(text("SELECT count(*) FROM diagnosis WHERE heatmap IS NOT NULL")).scalar() == 0


def test_every_reason_for_keeping_a_column_is_about_one_that_is_there():
    columns = {f"{name}.{c.name}" for name in [*erasure.KEPT_ON_ERASURE, "officer_action"] for c in TABLES[name].columns}
    assert set(erasure.KEPT_WORDS) <= columns


@pytest.mark.parametrize("how", ["erase", "delete"])
def test_the_offices_log_keeps_what_was_done_and_not_what_was_written_of_the_field(world, how, monkeypatch):
    """The four places an officer types a sentence that goes into the log, each
    through its own door."""
    from app import auth, config

    said = "Sunita sprayed twice"
    case_id, alert_id = world["rows"]["case"], world["rows"]["alert"]
    monkeypatch.setattr(config, "AUTH_ENFORCE", False)
    with SessionLocal() as db:
        boss = db.scalar(select(User).where(User.role == "expert"))
        monkeypatch.setattr(auth, "current_user", lambda request, db: db.get(User, boss.id))
        db.get(Alert, alert_id).target = "rice_blast"
        db.get(Alert, alert_id).outcome = None
        case = db.get(Case, case_id)
        case.status, case.reason = "open", "BELOW_GATE"
        referral = db.get(LabReferral, world["rows"]["lab_referral"])
        referral.status, referral.lab_id = "pending", "kvk_sakoli"
        db.commit()
    with TestClient(app) as c:
        assert c.post(f"/api/officials/alerts/{alert_id}/outcome",
                      json={"outcome": "nothing_found", "note": said}).status_code == 200
        assert c.post(f"/api/cases/{case_id}/snooze", json={"hours": 5, "note": said}).status_code == 200
        r = c.post(f"/api/cases/{case_id}/referral/withdraw", json={"note": said})
        assert r.status_code == 200, r.text
        with SessionLocal() as db:
            conf = db.get(Confirmation, world["rows"]["confirmation"])
            conf.notes, conf.final_label, conf.case_id = said, "rice_blast", case_id
            db.get(Case, case_id).status = "resolved"
            db.commit()
            services.amend_case(db, get_kb(), db.get(Case, case_id), final_label="rice_brown_spot", notes=f"{said}, again",
                                referred_to_lab=False, reason=said, by=db.scalar(select(User).where(User.role == "expert")))
            wanted = {"record_inspection", "snooze", "lab_withdrawn", "amend_verdict"}
            log = select(OfficerAction).where(OfficerAction.action.in_(wanted))
            assert {a.action for a in db.scalars(log) if said in str(a.detail)} == wanted
            # Another field's line, which is nobody's to clear.
            db.add(OfficerAction(actor_name="Dr. Kale", action="snooze", subject="case", subject_id=99999,
                                 detail={"note": "elsewhere"}))
            db.commit()
            if how == "erase":
                erasure.erase_account(db, db.get(User, world["farmer"]))
            else:
                services.delete_farm(db, db.get(Farm, world["farm"]))
            db.expire_all()
            lines = {a.action: a for a in db.scalars(log.where(OfficerAction.subject_id != 99999))}
            assert set(lines) == wanted and not [a for a in lines.values() if said in str(a.detail)]
            assert all(a.actor_name == "Dr. Kale" and a.at for a in lines.values())
            assert lines["amend_verdict"].detail["before"]["final_label"] == "rice_blast"
            assert lines["amend_verdict"].detail["after"]["final_label"] == "rice_brown_spot"
            assert lines["snooze"].detail == {"hours": 5} and lines["record_inspection"].detail["outcome"] == "nothing_found"
            assert db.scalar(select(OfficerAction.detail).where(OfficerAction.subject_id == 99999)) == {"note": "elsewhere"}


# --------------------------------------------------------------------------
# The square around the field, at the satellite provider
# --------------------------------------------------------------------------

@pytest.fixture()
def provider(monkeypatch, tmp_path):
    """AgroMonitoring as this app sees it: the polygons it holds, and whether
    it is answering. The app's own client code runs, over a fake wire."""
    held: dict[str, dict] = {}
    state = {"up": True, "asked": 0}

    def answer(request: httpx.Request) -> httpx.Response:
        state["asked"] += 1
        if not state["up"]:
            raise httpx.ConnectError("no route")
        if request.method == "POST":
            polyid = f"poly{len(held) + 1}"
            held[polyid] = {}
            return httpx.Response(201, json={"id": polyid})
        if request.method == "DELETE":
            polyid = request.url.path.rsplit("/", 1)[-1]
            return httpx.Response(204 if held.pop(polyid, None) is not None else 404)
        return httpx.Response(200, json=[])

    real = httpx.Client
    monkeypatch.setattr(satellite.httpx, "Client",
                        lambda **kw: real(transport=httpx.MockTransport(answer), **kw))
    monkeypatch.setattr(satellite, "AGRO_API_KEY", "test-key")
    monkeypatch.setattr(satellite, "_FILE_CACHE", tmp_path)
    return held, state


def _field_with_a_polygon(world, held, tmp_path) -> None:
    with SessionLocal() as db:
        farm = db.get(Farm, world["farm"])
        farm.agro_polygon_id = None
        assert polygons.ensure(db, farm) == "poly1" and set(held) == {"poly1"}
        assert polygons.ensure(db, farm) == "poly1" and set(held) == {"poly1"}   # drawn once
    satellite.ndvi_series("poly1")
    assert list(tmp_path.glob("sat_ndvi_poly1_*"))
    (tmp_path / "sat_soil_poly1.json").write_text("{}")
    (tmp_path / "sat_soil_poly2.json").write_text("{}")


def _take_away(db, world, how: str) -> None:
    if how == "erase":
        erasure.erase_account(db, db.get(User, world["farmer"]))
    elif how == "delete":
        services.delete_farm(db, db.get(Farm, world["farm"]))
    else:
        farm = db.get(Farm, world["farm"])
        farmer_routes._set_spot(db, farm, 21.171, 79.651, False)
        db.commit()
        polygons.after_commit(db)


@pytest.mark.parametrize("how", ["erase", "delete", "move"])
def test_the_square_around_a_field_is_deleted_at_the_provider_too(world, provider, tmp_path, monkeypatch, how):
    monkeypatch.setattr(farmer_routes.geo, "locate", lambda *a, **k: {"lat": 21.17, "lon": 79.65})
    held, state = provider
    _field_with_a_polygon(world, held, tmp_path)
    with SessionLocal() as db:
        _take_away(db, world, how)
        assert held == {} and db.scalar(select(func.count(PolygonToDelete.id))) == 0
        assert [f.name for f in tmp_path.iterdir()] == ["sat_soil_poly2.json"]
        farm = db.get(Farm, world["farm"])
        if how == "delete":
            return
        assert farm.agro_polygon_id is None
        # A field whose farmer has gone gets no new square; one that moved does.
        assert polygons.ensure(db, farm) == ("poly1" if how == "move" else None)


@pytest.mark.parametrize("how", ["erase", "delete", "move"])
def test_a_provider_that_is_down_is_asked_again_until_the_square_is_gone(world, provider, tmp_path, monkeypatch, how):
    monkeypatch.setattr(farmer_routes.geo, "locate", lambda *a, **k: {"lat": 21.17, "lon": 79.65})
    held, state = provider
    _field_with_a_polygon(world, held, tmp_path)
    state["up"] = False
    with SessionLocal() as db:
        _take_away(db, world, how)   # the farmer's own request does not fail with it
        row = db.scalars(select(PolygonToDelete)).one()
        assert (row.polygon_id, row.tries) == ("poly1", 1) and row.next_try > clock.now()
        state["up"], asked = True, state["asked"]
        assert polygons.delete_due(db) == 0 and state["asked"] == asked, "not before its turn"
        row.next_try = clock.now()
        db.commit()
        assert watch.cycle(db, get_kb(), fetch=lambda lat, lon: None)["polygons_deleted"] == 1
        assert "poly1" not in held and db.scalar(select(func.count(PolygonToDelete.id))) == 0


def test_a_square_drawn_while_the_farmer_was_leaving_is_let_go(world, provider, tmp_path, monkeypatch):
    held, _ = provider
    real = satellite.create_polygon

    def slow(*a, **kw):
        out = real(*a, **kw)
        with SessionLocal() as other:
            erasure.erase_account(other, other.get(User, world["farmer"]))
        return out

    monkeypatch.setattr(satellite, "create_polygon", slow)
    with SessionLocal() as db:
        farm = db.get(Farm, world["farm"])
        farm.agro_polygon_id = None
        db.commit()
        assert polygons.ensure(db, farm) is None
        assert polygons.delete_due(db) == 1 and held == {}
    with SessionLocal() as db:
        assert db.get(Farm, world["farm"]).agro_polygon_id is None


def test_a_farmer_erased_before_squares_were_deleted_has_theirs_deleted_now(world, provider, tmp_path):
    held, _ = provider
    _field_with_a_polygon(world, held, tmp_path)
    with SessionLocal() as db:
        erasure.erase_account(db, db.get(User, world["farmer"]))
        db.get(Farm, world["farm"]).agro_polygon_id, held["poly1"] = "poly1", {}
        db.commit()
        assert polygons.delete_due(db) == 1 and held == {}
        assert db.get(Farm, world["farm"]).agro_polygon_id is None
