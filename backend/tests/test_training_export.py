"""What ml/export_confirmed.py is allowed to learn from.

The bug this exists for: the export took every expert verdict, including the
ones judges and visitors gave on the shared demo farms during a walkthrough.
Those clicks became training labels for the next model."""

import importlib.util
from datetime import date, timedelta

import pytest

from app.config import BACKEND_DIR
from app.db import Base, SessionLocal, engine
from app.models import Case, Confirmation, Farm, Problem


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
    farm = Farm(farmer_name="t", crop="rice", sowing_date=date.today() - timedelta(days=60),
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
