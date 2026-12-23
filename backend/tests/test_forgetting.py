"""Taking a field or a person out of the app takes all of them out.

A table added later that points at a field used to be forgotten in one of the
places that remove one: the clinic referrals and the trap keys were each left
behind that way, so a field could not be deleted at all, or an erased farmer's
probe went on writing. These read the schema instead of a list, so the next
table is not forgotten: they put a row in every table that points at a field
or a person, then look at what is left."""

import uuid
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import JSON, Boolean, Date, DateTime, Float, Integer, func, select, text

from app import clock, devices, erasure, services
from app.config import UPLOAD_DIR
from app.db import Base, SessionLocal, engine
from app.main import app
from app.models import Alert, Case, Diagnosis, Farm, FarmDevice, LabReferral, Problem, User

TABLES = Base.metadata.tables
ALLOWED = {"farm_device.kind": "trap", "alert.tasks": {"en": ["look"]}, "notice.severity": "info",
           "confirmation.verdict": "confirmed"}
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
