# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The demo story: a history written onto the read-only demo line through the
same functions a farmer's photo and an officer's verdict go through, and
nowhere else."""

from datetime import date
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import make_url

import demo_story
from app import config, mailer
from app.engine import vision
from app.kb import get_kb
from app.models import Alert, Confirmation, Farm, OfficerAction, Problem
from tests.photos import leaf_jpeg

CLASSES = {
    "rice": ["rice_brown_spot", "rice_bacterial_leaf_blight", "rice_sheath_blight"],
    "maize": ["maize_turcicum_leaf_blight", "maize_maydis_leaf_blight", "maize_curvularia_leaf_spot"],
    "cotton": ["cotton_bacterial_blight", "cotton_leaf_curl", "cotton_wilt"],
    "soybean": ["soybean_rust", "soybean_target_spot", "soybean_frogeye_leaf_spot"],
}


def _photo(tmp_path, cls: str, i: int) -> str:
    """A textured leaf JPEG in a folder named for its class, as split.json lists
    them. Textured, not one flat green: the photo path sends a picture with no
    detail in it back as blurred, and the story's photos must be read."""
    path = tmp_path / "processed" / "test_640" / cls / f"{i}.jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(leaf_jpeg(i))
    return str(path)


@pytest.fixture()
def story(monkeypatch, tmp_path):
    """The story played on a fresh seed, with the photos, the label map and the
    weather sweep made here: the stub stands in for the model, and no test
    reaches Open-Meteo."""
    kb = get_kb()
    monkeypatch.setattr(mailer, "OUTBOX", tmp_path / "outbox")
    monkeypatch.setattr(vision, "model_status", lambda: {"is_stub": False, "model_version": "test"})
    monkeypatch.setattr(demo_story, "PHOTOS_PER_FARM", 6)
    photos = {crop: [_photo(tmp_path, cls, i) for i in range(6) for cls in classes]
              for crop, classes in CLASSES.items()}
    monkeypatch.setattr(demo_story, "test_photos", lambda: {c: list(p) for c, p in photos.items()})
    monkeypatch.setattr(demo_story, "class_to_target",
                        lambda: {cls: cls for classes in CLASSES.values() for cls in classes})

    def sweep(db, kb_):
        for f in demo_story.shared_fields(db):
            target = next(t for t, v in kb.targets.items() if v["crop"] == f.crop and t in kb.rules)
            for level, trigger in (("high", "weather"), ("medium", "calendar"), ("low", "trap")):
                db.add(Alert(farm_id=f.id, target=target, trigger=trigger, level=level, reason="test",
                             tasks=kb.rules[target]["tasks"], issued_on=date.today()))
        db.commit()
        return {"farms": 4}

    monkeypatch.setattr(demo_story, "sweep", sweep)
    assert demo_story.main(["--presenter"]) == 0
    from app.db import SessionLocal
    with SessionLocal() as db:
        yield db


def test_the_story_is_told_on_the_shared_fields_only(story):
    shared = {f.id for f in demo_story.shared_fields(story)}
    on = set(story.scalars(select(Problem.farm_id).distinct()).all())
    assert on and on <= shared
    # The presenter accounts start clean: what is on them is what is done on them.
    presenter = story.scalars(select(Farm.id).where(Farm.is_demo.is_(False))).all()
    assert presenter and not on & set(presenter)


def test_a_verdict_says_it_is_the_dataset_label_and_warns_the_neighbours(story):
    verdicts = story.scalars(select(Confirmation)).all()
    assert verdicts and {v.expert_name for v in verdicts} == {demo_story.REVIEWER}
    warned = story.scalar(select(func.count(Alert.id)).where(Alert.trigger == "spread"))
    assert warned >= 2   # the seeded neighbours: a confirmed case is no longer the only farm


def test_every_inspection_the_story_makes_up_says_so(story):
    inspected = story.scalars(select(Alert).where(Alert.outcome.is_not(None))).all()
    assert inspected
    notes = {a.subject_id: a.detail for a in story.scalars(
        select(OfficerAction).where(OfficerAction.action == "record_inspection")).all()}
    for a in inspected:
        assert notes[a.id]["simulated"] is True and notes[a.id]["note"] == demo_story.SIMULATED


def test_the_made_up_inspections_stay_on_the_demo_lines_record(story):
    """A simulated inspection in a real supervisor's 'who did what' log would be
    made-up data on the real side; the demo officer's log is where it belongs."""
    from app import office
    lines = story.scalars(select(OfficerAction).where(OfficerAction.action == "record_inspection")).all()
    assert lines and {a.is_demo for a in lines} == {True}
    assert not [a for a in office.actions(story, demo=False) if a["action"] == "record_inspection"]
    assert {a["subject_id"] for a in office.actions(story, demo=True, limit=500)
            if a["action"] == "record_inspection"} == {a.subject_id for a in lines}


def test_a_field_that_is_not_ready_stops_the_story_and_says_so(monkeypatch, tmp_path):
    """seed.py's readiness check failing used to be printed and then ignored:
    the story played anyway and exited 0."""
    monkeypatch.setattr(mailer, "OUTBOX", tmp_path / "outbox")
    monkeypatch.setattr(vision, "model_status", lambda: {"is_stub": False, "model_version": "test"})
    monkeypatch.setattr(demo_story.seed, "check", lambda db, kb, today: 1)
    monkeypatch.setattr(demo_story, "sweep", lambda db, kb: pytest.fail("the story was played"))
    assert demo_story.main(["--presenter"]) == 1


def test_the_story_refuses_to_replay_the_stub(monkeypatch):
    monkeypatch.setattr(vision, "model_status", lambda: {"is_stub": True, "model_version": "stub-0"})
    with pytest.raises(SystemExit):
        demo_story.main(["--keep"])


def test_keep_with_a_switch_for_the_seed_stops_instead_of_dropping_it(monkeypatch):
    """--keep reseeds nothing, so --keep --presenter used to play the story and
    say nothing of the presenter accounts it never made."""
    monkeypatch.setattr(vision, "model_status", lambda: {"is_stub": False, "model_version": "test"})
    monkeypatch.setattr(demo_story, "sweep", lambda db, kb: pytest.fail("the story was played"))
    with pytest.raises(SystemExit) as stop:
        demo_story.main(["--keep", "--presenter"])
    assert "--presenter" in str(stop.value)


def test_the_story_does_not_wipe_a_shared_database(monkeypatch):
    """The README's demonstration step is demo_story.py --presenter, which
    resets the database. On a laptop whose .env points at the cloud it must
    stop before the reset, whatever ANNRAKSHAK_ENV says."""
    monkeypatch.setattr(config, "PROD", False)
    monkeypatch.setattr(vision, "model_status", lambda: {"is_stub": False, "model_version": "test"})
    monkeypatch.setattr(demo_story.seed, "engine",
                        SimpleNamespace(url=make_url("postgresql://u:p@db.example.supabase.co:5432/postgres")))
    monkeypatch.setattr(demo_story.seed.Base.metadata, "drop_all", lambda **kw: pytest.fail("wiped"))
    monkeypatch.setattr(demo_story, "sweep", lambda db, kb: pytest.fail("the story was played"))
    with pytest.raises(SystemExit) as stop:
        demo_story.main(["--presenter"])
    assert "db.example.supabase.co" in str(stop.value)
