# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""What ml/export_confirmed.py is allowed to learn from.

The bug this exists for: the export took every expert verdict, including the
ones judges and visitors gave on the shared demo farms during a walkthrough.
Those clicks became training labels for the next model."""

import importlib.util
from datetime import timedelta

import pytest

from app import clock
from app.config import BACKEND_DIR
from app.db import Base, SessionLocal, engine
from app import office
from app.models import Case, Confirmation, Diagnosis, Farm, Problem


def _export_module():
    spec = importlib.util.spec_from_file_location(
        "export_confirmed", BACKEND_DIR.parent / "ml" / "export_confirmed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as s:
        yield s


def _verdict(db, *, demo: bool, label: str) -> int:
    farm = Farm(farmer_name="t", crop="rice", sowing_date=clock.today() - timedelta(days=60),
                district="Bhandara", lat=21.17, lon=79.65, area_acres=2, is_demo=demo)
    db.add(farm)
    db.flush()
    problem = Problem(farm_id=farm.id, status="resolved")
    db.add(problem)
    db.flush()
    case = Case(problem_id=problem.id, status="resolved", reason="BELOW_GATE")
    db.add(case)
    db.flush()
    conf = Confirmation(case_id=case.id, problem_id=problem.id, verdict="confirmed",
                        final_label=label, expert_name="KVK")
    db.add(conf)
    db.commit()
    return conf.id


def test_demo_verdicts_are_not_training_labels(db):
    real = _verdict(db, demo=False, label="rice_blast")
    _verdict(db, demo=True, label="rice_false_smut")

    assert [c.id for c in _export_module().trainable(db)] == [real]


def _photo(db, confirmation_id: int, path: str | None = "a.jpg") -> None:
    conf = db.get(Confirmation, confirmation_id)
    problem = db.get(Problem, conf.problem_id)
    db.add(Diagnosis(problem_id=problem.id, image_path=path, topk=[], gate_outcome="escalate",
                     gate_reason="BELOW_GATE", confidence=0.5, model_version="stub-0"))
    db.commit()


def test_the_office_counts_the_photos_the_export_would_take(db):
    """The number on the officers' model page is the export's own rule: real
    farms, photos and not photoless answers, and only problems the model has a
    class for ("something else" never is one)."""
    blast = _verdict(db, demo=False, label="rice_blast")
    _photo(db, blast)
    _photo(db, blast, "b.jpg")
    _photo(db, blast, None)
    _photo(db, _verdict(db, demo=False, label="rice_brown_planthopper"))
    _photo(db, _verdict(db, demo=False, label="other"))
    _photo(db, _verdict(db, demo=True, label="rice_blast"))

    assert office.photos_for_training(db, frozenset({"rice_blast"})) == 2
    assert office.photos_for_training(db, None) == 3   # no model loaded: every problem that has a name
    assert office.photos_for_training(db, frozenset()) == 0
