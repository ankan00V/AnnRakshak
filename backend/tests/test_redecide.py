# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Re-reading the open queue with the model that is actually deployed.

The bug this exists for: a case is a request for an expert's time, made by the
model that was live when the photo arrived. Deploying a new model left those
requests untouched, so the queue carried decisions the current model would not
make -- after v9 shipped, all but one open case had been decided by a model two
generations old, three of them a photograph of a person.
"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app import clock
from app import redecide, services
from app.config import UPLOAD_DIR
from app.db import Base, SessionLocal, engine
from app.engine import gate, vision
from app.kb import get_kb
from app.models import Case, Diagnosis, Farm, OfficerAction, Problem

SOWN = clock.today() - timedelta(days=60)
LIVE = "live-model-2"
OLD = "old-model-1"


@pytest.fixture()
def db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as s:
        yield s


def _case(db, reason="CROP_MISMATCH", crop="rice", image="reread.jpg", model=OLD, demo=False):
    """A farm, a photo, a reading from an older model, and the case it opened."""
    farm = Farm(farmer_name="Sunita", crop=crop, sowing_date=SOWN, district="Bhandara",
                lat=21.17, lon=79.65, area_acres=2, is_demo=demo)
    db.add(farm)
    db.flush()
    problem = Problem(farm_id=farm.id, status="open")
    db.add(problem)
    db.flush()
    db.add(Diagnosis(problem_id=problem.id, image_path=image,
                     topk=[{"target": "maize_fall_armyworm", "confidence": 0.66}],
                     gate_outcome="escalate", gate_reason=reason, confidence=0.66,
                     model_version=model, is_stub=False))
    case = Case(problem_id=problem.id, status="open", reason=reason)
    db.add(case)
    db.commit()
    return case


@pytest.fixture()
def photo():
    """A real file on disk, because the pass reads the photo back."""
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    path = UPLOAD_DIR / "reread.jpg"
    from PIL import Image
    Image.new("RGB", (64, 64), (40, 120, 50)).save(path, "JPEG")
    yield path
    path.unlink(missing_ok=True)


def _decide_as(monkeypatch, outcome, reason, *, target="rice_brown_spot", confidence=0.9):
    """Pin the live model and what the gate makes of it, so each policy branch
    can be asserted without depending on a checkpoint being present."""
    monkeypatch.setattr(vision, "model_status", lambda: {"is_stub": False, "model_version": LIVE})
    monkeypatch.setattr(vision, "classify", lambda *a, **k: gate.TopK(
        [gate.Prediction(target, confidence), gate.Prediction("rice_hispa", 0.02)], LIVE, False))
    monkeypatch.setattr(redecide.prior, "apply_prior", lambda topk, counts: topk)
    monkeypatch.setattr(redecide.gate, "decide", lambda *a, **k: gate.GateDecision(
        outcome, reason, confidence, 0.7, [gate.Prediction(target, confidence)]))


def test_a_photo_that_is_not_a_crop_is_put_to_an_officer_not_closed(db, photo, monkeypatch):
    """Three of the real stale cases were a photograph of a person. The case
    says so -- but closing it here made the farmer's request vanish from their
    own screens with nobody having looked and nothing said to them."""
    case = _case(db)
    _decide_as(monkeypatch, "retake", "NOT_A_CROP_PHOTO")

    rows = redecide.redecide(db, get_kb(), apply=True)

    assert [r.action for r in rows] == [redecide.RETAKE_SUGGESTED]
    db.expire_all()
    c = db.get(Case, case.id)
    assert (c.status, c.resolved_at) == ("open", None)
    assert c.reason == "NOT_A_CROP_PHOTO" and c.model_note["outcome"] == "retake"
    assert db.get(Problem, case.problem_id).status == "open"
    # What the farmer was told is untouched: their screens read the newest
    # Diagnosis, and a "retake" there hid the problem from them.
    assert [d.gate_outcome for d in db.scalars(select(Diagnosis)).all()] == ["escalate"]


@pytest.mark.parametrize("reason", ["FARMER_REQUEST", "FOLLOWUP_WORSE", "INSPECTION_FOUND",
                                    "ANSWER_DID_NOT_DISCRIMINATE", "LIVE_FEW_VIEWS", "LIVE_MULTI_VIEW"])
def test_a_case_a_person_opened_is_never_re_read(db, photo, monkeypatch, reason):
    """A farmer who pressed "ask an expert", or said the crop got worse after
    spraying, asked a person. A new model has nothing to say about that, and
    it must not close the request or overwrite why it was made."""
    case = _case(db, reason=reason)
    _decide_as(monkeypatch, "retake", "NOT_A_CROP_PHOTO")

    assert redecide.redecide(db, get_kb(), apply=True) == []
    db.expire_all()
    c = db.get(Case, case.id)
    assert (c.status, c.reason, c.model_note) == ("open", reason, None)


def test_every_reason_the_model_can_give_is_one_that_is_re_read():
    """The allow-list is the safe direction, but it must still know every
    reason the gate and the classifier produce, or a model's own decision is
    never revisited."""
    import inspect
    import re as _re
    from app.engine import gate as _gate, vision as _vision
    given = set(_re.findall(r'out\("escalate", "([A-Z_]+)"', inspect.getsource(_gate)))
    given |= set(_re.findall(r'oos_reason="([A-Z_]+)"', inspect.getsource(_vision)))
    assert given and given <= redecide.MODEL_REASONS


def test_a_case_that_is_still_an_experts_call_keeps_its_place_with_a_current_reason(db, photo, monkeypatch):
    case = _case(db, reason="CROP_MISMATCH")
    _decide_as(monkeypatch, "escalate", "UNFAMILIAR_PHOTO")

    rows = redecide.redecide(db, get_kb(), apply=True)

    assert [r.action for r in rows] == [redecide.REASON_UPDATED]
    db.expire_all()
    assert db.get(Case, case.id).status == "open"          # still waiting on a human
    assert db.get(Case, case.id).reason == "UNFAMILIAR_PHOTO"


def test_a_model_that_is_now_confident_does_not_advise_the_farmer_by_itself(db, photo, monkeypatch):
    """The sharp edge of this pass. No farmer is standing here to receive
    advice, and an advisory schedules a follow-up and notifies them, so the
    case stays open for an officer to confirm -- marked so the console puts
    it first with the model's answer already chosen, rather than left reading
    why it was opened in September."""
    from app.models import Advisory, FollowUp

    case = _case(db, reason="BELOW_GATE")
    _decide_as(monkeypatch, "advise", "ABOVE_GATE")

    rows = redecide.redecide(db, get_kb(), apply=True)

    assert [r.action for r in rows] == [redecide.NOW_CONFIDENT]
    db.expire_all()
    c = db.get(Case, case.id)
    assert c.status == "open" and c.reason == redecide.NOW_CONFIDENT_REASON
    assert c.model_note["target"] == "rice_brown_spot" and c.model_note["confidence"] == 0.9
    assert db.get(Problem, case.problem_id).target is None
    assert db.scalars(select(Advisory)).all() == []
    assert db.scalars(select(FollowUp)).all() == []


def test_the_new_reading_is_what_an_officer_sees_and_the_old_one_survives(db, photo, monkeypatch):
    case = _case(db, reason="BELOW_GATE")
    _decide_as(monkeypatch, "escalate", "BELOW_FLOOR")

    redecide.redecide(db, get_kb(), apply=True)

    db.expire_all()
    diags = db.scalars(select(Diagnosis).where(Diagnosis.problem_id == case.problem_id)).all()
    assert [d.model_version for d in diags] == [OLD]             # what the farmer was told, alone
    bundle = services.case_bundle(db, get_kb(), db.get(Case, case.id))
    assert bundle["model"]["live_reading"]["model_version"] == LIVE   # and the officer reads this
    assert bundle["photos"] == [services._image_url("reread.jpg")]    # one photo, not one per pass


def test_a_second_pass_with_the_same_model_finds_nothing(db, photo, monkeypatch):
    _case(db, reason="BELOW_GATE")
    _decide_as(monkeypatch, "escalate", "BELOW_FLOOR")
    assert len(redecide.redecide(db, get_kb(), apply=True)) == 1
    assert redecide.redecide(db, get_kb(), apply=True) == []


def test_a_dry_run_changes_nothing(db, photo, monkeypatch):
    case = _case(db, reason="CROP_MISMATCH")
    _decide_as(monkeypatch, "retake", "NOT_A_CROP_PHOTO")

    rows = redecide.redecide(db, get_kb(), apply=False)

    assert [r.action for r in rows] == [redecide.RETAKE_SUGGESTED]   # it still says what it would do
    db.expire_all()
    assert db.get(Case, case.id).reason == "CROP_MISMATCH" and db.get(Case, case.id).model_note is None


def test_a_case_already_read_by_the_live_model_is_left_alone(db, photo, monkeypatch):
    _case(db, model=LIVE)
    _decide_as(monkeypatch, "retake", "NOT_A_CROP_PHOTO")

    assert redecide.redecide(db, get_kb(), apply=True) == []


def test_a_missing_photo_is_skipped_rather_than_guessed(db, monkeypatch):
    """The photo is the evidence; without it the old decision is all there is."""
    case = _case(db, image="gone.jpg")
    _decide_as(monkeypatch, "retake", "NOT_A_CROP_PHOTO")

    rows = redecide.redecide(db, get_kb(), apply=True)

    assert [r.action for r in rows] == [redecide.SKIPPED]
    db.expire_all()
    assert db.get(Case, case.id).status == "open"


def test_a_re_read_of_a_demo_case_stays_on_the_demo_side_of_the_record(db, photo, monkeypatch):
    """With nobody acting, the audit line took the real side: a walkthrough's
    re-reads showed up in a real office's record of who did what."""
    from app import office
    case = _case(db, demo=True)
    _decide_as(monkeypatch, "escalate", "UNFAMILIAR_PHOTO")

    redecide.redecide(db, get_kb(), apply=True, demo=True)

    assert [a["subject_id"] for a in office.actions(db, demo=True)] == [case.id]
    assert office.actions(db, demo=False) == []


def test_a_crop_the_model_cannot_read_is_not_given_a_reading(db, photo, monkeypatch):
    """`services.diagnose` refuses before the classifier for these, and so
    must this, or the queue fills with readings the live app never produces."""
    kb = get_kb()
    not_photo = next((c for c, v in kb.crops.items() if not v["photo_diagnosis"]), None)
    if not_photo is None:
        pytest.skip("every crop in the knowledge base is photo-diagnosable")
    case = _case(db, crop=not_photo, reason="CROP_NOT_SUPPORTED")
    _decide_as(monkeypatch, "advise", "ABOVE_GATE")

    rows = redecide.redecide(db, get_kb(), apply=True)

    assert [r.action for r in rows] == [redecide.SKIPPED]
    db.expire_all()
    assert db.get(Case, case.id).reason == "CROP_NOT_SUPPORTED"


def test_a_stub_must_not_re_decide_a_real_queue(db, photo, monkeypatch):
    _case(db)
    monkeypatch.setattr(vision, "model_status", lambda: {"is_stub": True, "model_version": "stub-0"})
    with pytest.raises(RuntimeError, match="stub"):
        redecide.redecide(db, get_kb(), apply=True)


def test_every_change_is_written_into_the_offices_own_record(db, photo, monkeypatch):
    case = _case(db, reason="CROP_MISMATCH")
    _decide_as(monkeypatch, "escalate", "UNFAMILIAR_PHOTO")

    redecide.redecide(db, get_kb(), apply=True)

    db.expire_all()
    line = db.scalars(select(OfficerAction).where(OfficerAction.action == "redecide")).one()
    assert line.actor_name == "system"
    assert line.subject_id == case.id
    assert line.detail["was"] == "CROP_MISMATCH"          # the reason it carried, not the new one
    assert line.detail["now"] == "UNFAMILIAR_PHOTO"
    assert (line.detail["from_model"], line.detail["to_model"]) == (OLD, LIVE)


def test_an_office_can_see_and_clear_the_cases_an_older_model_decided(photo, monkeypatch):
    """Nothing told an office the re-read was due, and only someone with a
    shell could run it. The supervisor's workload says how many, and one
    press does it, closing nothing and telling no farmer anything."""
    from fastapi.testclient import TestClient
    from app.main import app

    _decide_as(monkeypatch, "advise", "ABOVE_GATE")
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as client:
        with SessionLocal() as s:
            human = _case(s, reason="FARMER_REQUEST")       # waiting longer
            case = _case(s, reason="BELOW_GATE")
            s.get(Case, human.id).created_at = datetime(2026, 9, 1)
            s.commit()
            ids = case.id, human.id
        assert client.get("/api/officials/workload").json()["older_reads"] == 1
        r = client.post("/api/officials/cases/reread")
        assert r.status_code == 200 and r.json() == {"reread": 1, "skipped": 0, "left": 0,
                                                    "actions": {redecide.NOW_CONFIDENT: 1}}
        assert client.get("/api/officials/workload").json()["older_reads"] == 0
        # The case the model would now answer is first in the queue.
        queue = client.get("/api/cases").json()
        first = queue[0] if isinstance(queue, list) else queue["items"][0]
        assert (first.get("case") or first)["id"] == ids[0]
    with SessionLocal() as s:
        assert s.get(Case, ids[1]).reason == "FARMER_REQUEST"


# --------------------------------------------------------------------------
# A problem with more than one photograph
# --------------------------------------------------------------------------


@pytest.fixture()
def leaves():
    """Three different photos on disk; what each "shows" is set per test."""
    from PIL import Image
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, colour in enumerate([(40, 120, 50), (120, 40, 50), (50, 40, 120)]):
        path = UPLOAD_DIR / f"leaf-{i}.jpg"
        Image.new("RGB", (64, 64), colour).save(path, "JPEG")
        paths.append(path)
    yield paths
    for path in paths:
        path.unlink(missing_ok=True)


def _more_photos(db, case, *images):
    """Later photos of the same problem, as a farmer's follow-up adds them."""
    for image in images:
        db.add(Diagnosis(problem_id=case.problem_id, image_path=image, topk=[], gate_outcome="escalate",
                         gate_reason=case.reason, confidence=0.0, model_version="none", is_stub=False))
    db.commit()


def _each_photo_reads(monkeypatch, readings):
    """`readings[file] = (outcome, reason, target, confidence)`: what the live
    model and gate make of each photo, told apart by the file's bytes."""
    by_bytes = {(UPLOAD_DIR / f).read_bytes(): spec for f, spec in readings.items()}
    said: dict[int, tuple] = {}

    def classify(data, crop):
        outcome, reason, target, confidence = by_bytes[data]
        topk = gate.TopK([gate.Prediction(target, confidence), gate.Prediction("rice_hispa", 0.01)], LIVE, False)
        said[id(topk)] = (outcome, reason, target, confidence)
        return topk

    def decide(topk, **k):
        outcome, reason, target, confidence = said[id(topk)]
        return gate.GateDecision(outcome, reason, confidence, 0.7, [gate.Prediction(target, confidence)])

    monkeypatch.setattr(vision, "model_status", lambda: {"is_stub": False, "model_version": LIVE})
    monkeypatch.setattr(vision, "classify", classify)
    monkeypatch.setattr(redecide.prior, "apply_prior", lambda topk, counts: topk)
    monkeypatch.setattr(redecide.gate, "decide", decide)


def test_every_photo_of_a_problem_is_read_not_only_the_newest(db, leaves, monkeypatch):
    """The newest photo alone was the whole evidence: a farmer who sent three
    leaves was judged on the last one."""
    case = _case(db, image="leaf-0.jpg", reason="BELOW_GATE")
    _more_photos(db, case, "leaf-1.jpg", "leaf-2.jpg")
    _each_photo_reads(monkeypatch, {
        "leaf-0.jpg": ("advise", "ABOVE_GATE", "rice_brown_spot", 0.88),
        "leaf-1.jpg": ("advise", "ABOVE_GATE", "rice_brown_spot", 0.95),
        "leaf-2.jpg": ("advise", "ABOVE_GATE", "rice_brown_spot", 0.81),
    })

    rows = redecide.redecide(db, get_kb(), apply=True)

    assert [r.action for r in rows] == [redecide.NOW_CONFIDENT]
    db.expire_all()
    note = db.get(Case, case.id).model_note
    assert note["photos"] == 3
    assert (note["target"], note["confidence"]) == ("rice_brown_spot", 0.95)   # the surest of the three


def test_one_photo_that_still_needs_a_person_keeps_the_case_with_a_person(db, leaves, monkeypatch):
    case = _case(db, image="leaf-0.jpg", reason="BELOW_GATE")
    _more_photos(db, case, "leaf-1.jpg")
    _each_photo_reads(monkeypatch, {
        "leaf-0.jpg": ("escalate", "UNFAMILIAR_PHOTO", "rice_blast", 0.4),
        "leaf-1.jpg": ("advise", "ABOVE_GATE", "rice_brown_spot", 0.95),   # the newest, and sure
    })

    rows = redecide.redecide(db, get_kb(), apply=True)

    assert [r.action for r in rows] == [redecide.REASON_UPDATED]
    db.expire_all()
    c = db.get(Case, case.id)
    assert c.reason == "UNFAMILIAR_PHOTO" and c.model_note["outcome"] == "escalate"


def test_photos_that_name_different_problems_are_not_offered_as_one_answer(db, leaves, monkeypatch):
    """Sure of each, but not of the same thing: no answer is chosen for the
    officer's one-press confirm."""
    case = _case(db, image="leaf-0.jpg", reason="BELOW_GATE")
    _more_photos(db, case, "leaf-1.jpg")
    _each_photo_reads(monkeypatch, {
        "leaf-0.jpg": ("advise", "ABOVE_GATE", "rice_brown_spot", 0.9),
        "leaf-1.jpg": ("advise", "ABOVE_GATE", "rice_blast", 0.92),
    })

    rows = redecide.redecide(db, get_kb(), apply=True)

    assert [(r.action, r.now) for r in rows] == [(redecide.REASON_UPDATED, redecide.DISAGREE_REASON)]
    db.expire_all()
    c = db.get(Case, case.id)
    assert c.reason == redecide.DISAGREE_REASON
    assert (c.model_note["outcome"], c.model_note["target"]) == ("escalate", None)
    # A later pass with the same model leaves it be; a newer model reads it again.
    assert redecide.DISAGREE_REASON in redecide.MODEL_REASONS
    assert redecide.redecide(db, get_kb(), apply=True) == []


def test_a_photo_of_something_else_does_not_outvote_the_leaves(db, leaves, monkeypatch):
    case = _case(db, image="leaf-0.jpg", reason="CROP_MISMATCH")
    _more_photos(db, case, "leaf-1.jpg")
    _each_photo_reads(monkeypatch, {
        "leaf-0.jpg": ("advise", "ABOVE_GATE", "rice_brown_spot", 0.9),
        "leaf-1.jpg": ("retake", "NOT_A_CROP_PHOTO", "rice_brown_spot", 0.1),
    })

    assert [r.action for r in redecide.redecide(db, get_kb(), apply=True)] == [redecide.NOW_CONFIDENT]


def test_only_when_no_photo_is_of_a_crop_is_a_new_photo_suggested(db, leaves, monkeypatch):
    case = _case(db, image="leaf-0.jpg", reason="CROP_MISMATCH")
    _more_photos(db, case, "leaf-1.jpg")
    _each_photo_reads(monkeypatch, {
        "leaf-0.jpg": ("retake", "NOT_A_CROP_PHOTO", "rice_brown_spot", 0.1),
        "leaf-1.jpg": ("retake", "UNFAMILIAR_PHOTO", "rice_brown_spot", 0.1),
    })

    rows = redecide.redecide(db, get_kb(), apply=True)

    assert [(r.action, r.now) for r in rows] == [(redecide.RETAKE_SUGGESTED, "UNFAMILIAR_PHOTO")]  # the newest


def test_a_photo_gone_from_disk_leaves_the_others_to_be_read(db, leaves, monkeypatch):
    case = _case(db, image="leaf-0.jpg", reason="BELOW_GATE")
    _more_photos(db, case, "gone.jpg")
    _each_photo_reads(monkeypatch, {"leaf-0.jpg": ("advise", "ABOVE_GATE", "rice_brown_spot", 0.9)})

    rows = redecide.redecide(db, get_kb(), apply=True)

    assert [r.action for r in rows] == [redecide.NOW_CONFIDENT]
    db.expire_all()
    assert db.get(Case, case.id).model_note["photos"] == 1


# --------------------------------------------------------------------------
# A case the deployed model cannot read
# --------------------------------------------------------------------------


def test_a_case_whose_photo_is_gone_is_not_offered_for_a_re_read_again(db, monkeypatch):
    """It was skipped without a word on the case, so it stayed "decided by an
    older model" for ever: the office's count never came down and every press
    re-ran the pass and claimed it had read it."""
    case = _case(db, image="gone.jpg", reason="BELOW_GATE")
    _decide_as(monkeypatch, "advise", "ABOVE_GATE")

    assert [r.action for r in redecide.redecide(db, get_kb(), apply=True)] == [redecide.SKIPPED]

    db.expire_all()
    c = db.get(Case, case.id)
    assert redecide.stale(db, LIVE) == []
    assert (c.status, c.reason) == ("open", "BELOW_GATE")        # the old decision is all there is
    assert c.model_note["skipped"] == "photo missing"
    # There is no reading, so the console shows none.
    assert services.case_bundle(db, get_kb(), c)["model"]["live_reading"] is None
    assert redecide.redecide(db, get_kb(), apply=True) == []


def test_a_dry_run_does_not_mark_a_case_it_could_not_read(db, monkeypatch):
    case = _case(db, image="gone.jpg")
    _decide_as(monkeypatch, "advise", "ABOVE_GATE")
    redecide.redecide(db, get_kb(), apply=False)
    db.expire_all()
    assert db.get(Case, case.id).model_note is None


def test_a_case_an_earlier_pass_called_now_confident_goes_back_to_why_it_was_opened(db, photo, monkeypatch):
    """"The new model is sure, confirm" with no reading on the case would put
    it first in the queue with nothing to confirm."""
    case = _case(db, reason="BELOW_GATE")
    _decide_as(monkeypatch, "advise", "ABOVE_GATE")
    redecide.redecide(db, get_kb(), apply=True)
    photo.unlink()
    monkeypatch.setattr(vision, "model_status", lambda: {"is_stub": False, "model_version": "live-model-3"})

    assert [r.action for r in redecide.redecide(db, get_kb(), apply=True)] == [redecide.SKIPPED]

    db.expire_all()
    c = db.get(Case, case.id)
    assert c.reason == "BELOW_GATE" and c.model_note.get("outcome") is None


def test_the_office_can_clear_a_case_whose_photo_is_gone_in_one_press(photo, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app

    _decide_as(monkeypatch, "advise", "ABOVE_GATE")
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as client:
        with SessionLocal() as s:
            _case(s, image="gone.jpg", reason="BELOW_GATE")
            _case(s, reason="BELOW_GATE")
        assert client.get("/api/officials/workload").json()["older_reads"] == 2
        first = client.post("/api/officials/cases/reread").json()
        assert first == {"reread": 1, "skipped": 1, "actions": {redecide.NOW_CONFIDENT: 1}, "left": 0}
        assert client.get("/api/officials/workload").json()["older_reads"] == 0
        assert client.post("/api/officials/cases/reread").json()["reread"] == 0


def test_one_press_reads_a_batch_and_says_how_many_are_left(photo, monkeypatch):
    """Every photo of every stale case went through the model inside one
    request, however long the backlog after a deploy."""
    from fastapi.testclient import TestClient
    from app.main import app
    from app.routers import officials

    _decide_as(monkeypatch, "escalate", "BELOW_FLOOR")
    monkeypatch.setattr(officials, "REREAD_BATCH", 2)
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as client:
        with SessionLocal() as s:
            for _ in range(3):
                _case(s, reason="BELOW_GATE")
        r = client.post("/api/officials/cases/reread").json()
        assert (r["reread"], r["left"]) == (2, 1)
        r = client.post("/api/officials/cases/reread").json()
        assert (r["reread"], r["left"]) == (1, 0)


def test_one_press_stops_inside_the_browsers_wait_and_says_how_many_are_left(photo, monkeypatch):
    """On a CPU a case takes seconds, and the browser calls a request lost after
    15. A press that ran past that showed the supervisor "offline" while the
    server went on writing. It stops starting cases at its time budget."""
    from fastapi.testclient import TestClient
    from app.main import app
    from app.routers import officials

    _decide_as(monkeypatch, "escalate", "BELOW_FLOOR")
    clock = iter(range(0, 1000, 3))                       # every look at the clock is 3 s later
    monkeypatch.setattr(redecide, "monotonic", lambda: next(clock))
    monkeypatch.setattr(officials, "REREAD_BUDGET_S", 8.0)
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as client:
        with SessionLocal() as s:
            for _ in range(4):
                _case(s, reason="BELOW_GATE")
        r = client.post("/api/officials/cases/reread").json()
        assert (r["reread"], r["left"]) == (2, 2)          # began cases at 3 s and 6 s; stopped at 9 s


def test_a_case_another_pass_is_reading_is_not_read_twice(db, photo, monkeypatch):
    """A second press while the first was still reading picked up the same
    cases, because nothing was written until the end: both wrote a note and
    each case got two lines in the office's record."""
    from app import cache

    first, second = _case(db), _case(db)
    _decide_as(monkeypatch, "escalate", "UNFAMILIAR_PHOTO")
    token = cache.hold(f"redecide:case:{first.id}", 60)    # the other press, mid-read
    try:
        rows = redecide.redecide(db, get_kb(), apply=True)
    finally:
        cache.let_go(f"redecide:case:{first.id}", token)

    assert [r.case_id for r in rows] == [second.id]
    assert [a.subject_id for a in db.scalars(select(OfficerAction)).all()] == [second.id]
    # Let go once read, so the next press, or this one's case, is free.
    assert len(redecide.redecide(db, get_kb(), apply=True)) == 1


def test_a_hold_is_one_holders_until_they_let_go_or_it_runs_out():
    """Two requests on one instance are two holders, which `cache.leader` is not."""
    from app import cache

    mine = cache.hold("test:hold", 60)
    assert mine and cache.hold("test:hold", 60) is None
    cache.let_go("test:hold", "somebody-else")       # only the holder can give it back
    assert cache.hold("test:hold", 60) is None
    cache.let_go("test:hold", mine)
    assert cache.hold("test:hold", 0)                # a holder that died: free once its time is up
    last = cache.hold("test:hold", 60)
    assert last
    cache.let_go("test:hold", last)


def test_a_case_answered_while_the_pass_was_running_is_left_alone(db, photo, monkeypatch):
    """The list is read once at the start; an officer may answer a case before
    the pass reaches it, and a re-read must not write onto a closed case."""
    first, second = _case(db), _case(db)
    _decide_as(monkeypatch, "escalate", "UNFAMILIAR_PHOTO")
    real = redecide._reread

    def answer_the_next_meanwhile(db, kb, case, *a, **k):
        with SessionLocal() as other:
            other.get(Case, second.id).status = "resolved"
            other.commit()
        return real(db, kb, case, *a, **k)

    monkeypatch.setattr(redecide, "_reread", answer_the_next_meanwhile)
    rows = redecide.redecide(db, get_kb(), apply=True)

    assert [r.case_id for r in rows] == [first.id]
    db.expire_all()
    assert db.get(Case, second.id).model_note is None


def test_every_case_read_is_kept_when_a_later_one_fails(db, photo, monkeypatch):
    """Committed one case at a time: a pass that dies half way, or a request the
    browser gave up on, keeps what it finished instead of reading it again."""
    first, second = _case(db), _case(db)
    _decide_as(monkeypatch, "escalate", "UNFAMILIAR_PHOTO")
    real = redecide._reread

    def fail_on_the_second(db, kb, case, *a, **k):
        if case.id == second.id:
            raise RuntimeError("worker killed")
        return real(db, kb, case, *a, **k)

    monkeypatch.setattr(redecide, "_reread", fail_on_the_second)
    with pytest.raises(RuntimeError):
        redecide.redecide(db, get_kb(), apply=True)
    db.rollback()
    assert [c.id for c in redecide.stale(db, LIVE)] == [second.id]
    assert db.get(Case, first.id).model_note["model_version"] == LIVE


def test_counting_the_older_reads_is_one_query_however_long_the_queue(db, photo, monkeypatch):
    """The supervisor's workload panel counts these on every load, and it asked
    the database once per open case."""
    from sqlalchemy import event

    for _ in range(6):
        _case(db)
    seen = []
    listen = lambda *a, **k: seen.append(1)  # noqa: E731
    event.listen(engine, "before_cursor_execute", listen)
    try:
        assert len(redecide.stale(db, LIVE)) == 6
    finally:
        event.remove(engine, "before_cursor_execute", listen)
    assert len(seen) == 1


def test_the_supervisor_who_pressed_is_named_in_the_record(db, photo, monkeypatch):
    """The line said "system" for a re-read a person chose to run."""
    from app import office
    from app.models import User

    boss = User(role="expert", name="Asha Kale", email="asha@kvk.test")
    db.add(boss)
    db.commit()
    case = _case(db)
    _decide_as(monkeypatch, "escalate", "UNFAMILIAR_PHOTO")

    redecide.redecide(db, get_kb(), apply=True, by=boss)

    [line] = office.actions(db, demo=False)
    assert (line["actor"], line["subject_id"]) == ("Asha Kale", case.id)


# --------------------------------------------------------------------------
# What the farmer reads stays what they were told
# --------------------------------------------------------------------------


@pytest.mark.parametrize("outcome,reason", [("advise", "ABOVE_GATE"), ("escalate", "BELOW_FLOOR")])
def test_a_re_read_does_not_change_what_the_farmer_is_told(db, photo, monkeypatch, outcome, reason):
    """The officer's reason became the farmer's: MODEL_NOW_CONFIDENT has no
    words for a farmer, so their "sent to an expert" panel went blank in every
    language, and a reason the re-read updated reached them unasked."""
    case = _case(db, reason="BELOW_GATE")
    problem = db.get(Problem, case.problem_id)
    before = {lang: services.result_view(db, get_kb(), problem, lang) for lang in ("en", "hi", "mr")}
    _decide_as(monkeypatch, outcome, reason)

    redecide.redecide(db, get_kb(), apply=True)

    db.expire_all()
    assert db.get(Case, case.id).reason != "BELOW_GATE"        # the officer's reason did move
    for lang, was in before.items():
        now = services.result_view(db, get_kb(), db.get(Problem, case.problem_id), lang)
        assert now["message"] and now["message"] == was["message"]
        assert now["gate"]["reason"] == "BELOW_GATE"


def test_the_reason_a_case_was_opened_survives_a_second_model(db, photo, monkeypatch):
    case = _case(db, reason="CROP_MISMATCH")
    _decide_as(monkeypatch, "advise", "ABOVE_GATE")
    redecide.redecide(db, get_kb(), apply=True)
    monkeypatch.setattr(vision, "model_status", lambda: {"is_stub": False, "model_version": "live-model-3"})
    redecide.redecide(db, get_kb(), apply=True)

    db.expire_all()
    c = db.get(Case, case.id)
    assert c.model_note["opened_reason"] == "CROP_MISMATCH"
    assert services.opened_reason(db, c) == "CROP_MISMATCH"


def test_a_case_re_read_before_the_opening_reason_was_kept_falls_back_to_its_photo_check(db):
    """Notes written by a pass that kept no opening reason are already in the
    queue; their farmers should not see a blank panel either."""
    case = _case(db, reason="UNFAMILIAR_PHOTO")
    c = db.get(Case, case.id)
    c.reason, c.model_note = redecide.NOW_CONFIDENT_REASON, {"outcome": "advise", "model_version": LIVE}
    db.commit()

    view = services.result_view(db, get_kb(), db.get(Problem, case.problem_id), "hi")

    assert view["gate"]["reason"] == "UNFAMILIAR_PHOTO" and view["message"]


def test_the_farmers_data_copy_says_why_in_the_words_they_were_shown(db, photo, monkeypatch):
    from app import erasure
    from app.models import User

    farmer = User(role="farmer", name="Sunita")
    db.add(farmer)
    db.commit()
    case = _case(db, reason="BELOW_GATE")
    db.get(Farm, db.get(Problem, case.problem_id).farm_id).user_id = farmer.id
    db.commit()
    _decide_as(monkeypatch, "advise", "ABOVE_GATE")
    redecide.redecide(db, get_kb(), apply=True)

    db.expire_all()
    data = erasure.export_account(db, db.get(User, farmer.id))
    assert [r["why"] for r in data["expert_reviews"]] == ["BELOW_GATE"]


@pytest.mark.parametrize("demo", [True, False])
def test_the_record_line_is_on_the_same_side_of_the_demo_line_as_the_case(db, photo, monkeypatch, demo):
    """There is no signed-in actor to read the side from, so it is the farm's:
    a re-read of a demo case must not show up in a real district's log."""
    case = _case(db, reason="CROP_MISMATCH")
    db.get(Farm, db.get(Problem, case.problem_id).farm_id).is_demo = demo
    db.commit()
    _decide_as(monkeypatch, "escalate", "UNFAMILIAR_PHOTO")

    redecide.redecide(db, get_kb(), apply=True)

    db.expire_all()
    assert db.scalars(select(OfficerAction).where(OfficerAction.action == "redecide")).one().is_demo is demo
