# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The sample photos a demo visitor is shown on Scan, and the example result a
tap on one opens: named in the visitor's language, credited to the dataset
they really came from, and checked without a word of it saved."""

import json
from datetime import timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import clock
from app import config
from app.limits import limit as real_limit
from app.db import Base, SessionLocal, engine
from app.engine import vision
from app.kb import get_kb, tr
from app.main import app
from app.models import Advisory, Case, Diagnosis, Farm, FollowUp, Observation, Problem
from app.routers import auth as auth_router
from app.routers import farmer as farmer_router
from tests.photos import leaf_jpeg

# (folder under data/processed, class): one of each kind of place a sample can be.
PHOTOS = [
    ("icar_640", "rice_brown_spot"),
    ("extra_640/crop_diseases", "rice_leaf_blast"),
    ("more_640/crops_mix", "rice_bacterial_leaf_blight"),
    ("more_640/mh_soya", "soybean_rust"),
    ("more_640/cotton_orig", "cotton_healthy"),
]


def _leaf(i: int) -> bytes:
    """A sharp, textured leaf, a different one for each i. Not one flat green:
    the photo path sends a picture with no detail in it back as blurred, and
    these samples are meant to be read."""
    return leaf_jpeg(i, size=(96, 96))


@pytest.fixture()
def photos(monkeypatch, tmp_path):
    """A split, a label map and the photo files, in folders of the test's own."""
    processed = tmp_path / "processed"
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    test = []
    for i, (folder, cls) in enumerate(PHOTOS):
        f = processed / folder / cls / f"{i}.jpg"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(_leaf(i))
        test.append(f"data/processed/{folder}/{cls}/{i}.jpg")
    # In the split, but in a set with no mount: never offered, never called ICAR.
    (processed / "paddy_640" / "rice_brown_spot").mkdir(parents=True)
    (processed / "paddy_640" / "rice_brown_spot" / "9.jpg").write_bytes(_leaf(9))
    test.append("data/processed/paddy_640/rice_brown_spot/9.jpg")
    (artifacts / "split.json").write_text(json.dumps({"test": test}))
    (artifacts / "meta.json").write_text(json.dumps({"class_to_target": {"rice_leaf_blast": "rice_blast"}}))
    monkeypatch.setattr(vision, "ARTIFACTS", artifacts)
    monkeypatch.setattr(farmer_router, "_processed_root", lambda: processed)
    return processed


@pytest.fixture()
def demo(monkeypatch, photos):
    """Signed in as a demo farmer, with a shared demo field of each crop."""
    monkeypatch.setattr(config, "AUTH_ENFORCE", True)
    monkeypatch.setattr(auth_router, "limit", lambda *a, **k: None)
    monkeypatch.setattr(farmer_router, "limit", lambda *a, **k: None)
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        with SessionLocal() as db:
            for crop in ("rice", "soybean", "cotton"):
                db.add(Farm(farmer_name=f"Demo {crop}", crop=crop, sowing_date=clock.today() - timedelta(days=50),
                            district="Bhandara", lat=21.17, lon=79.65, area_acres=2.0, is_demo=True))
            db.commit()
        assert c.post("/api/auth/demo", json={"role": "farmer"}).status_code == 200
        yield c


def farm_id(crop: str) -> int:
    with SessionLocal() as db:
        return db.scalar(select(Farm.id).where(Farm.crop == crop, Farm.user_id.is_(None)))


def test_samples_are_named_in_the_visitors_language(demo):
    """The caption was the class id with the underscores taken out: English on
    a Marathi screen, and "rice_brown_spot" to a screen reader."""
    kb = get_kb()
    names = {r["true_class"]: r["name"] for r in demo.get("/api/samples?crop=rice&lang=mr").json()}
    assert names["rice_brown_spot"] == tr(kb.targets["rice_brown_spot"]["names"], "mr")
    assert names["rice_bacterial_leaf_blight"] == tr(kb.targets["rice_bacterial_leaf_blight"]["names"], "mr")
    # A class the model splits finer than the knowledge base takes its target's name.
    assert names["rice_leaf_blast"] == tr(kb.targets["rice_blast"]["names"], "mr")
    assert not any("_" in n for n in names.values())


def test_healthy_samples_are_named_too(demo):
    assert [r["name"] for r in demo.get("/api/samples?crop=cotton&lang=en").json()] == ["Healthy Cotton"]


def test_each_sample_is_credited_to_the_set_it_came_from(demo):
    """Every sample used to be "an ICAR test photo". Cotton and soybean have no
    ICAR photos at all."""
    rice = {r["true_class"]: r for r in demo.get("/api/samples?crop=rice").json()}
    assert rice["rice_brown_spot"]["source_name"] == "ICAR"
    assert rice["rice_leaf_blast"]["source_name"] == "Crop Diseases"
    assert rice["rice_bacterial_leaf_blight"]["source_name"] == "Crops mix"
    assert [r["source_name"] for r in demo.get("/api/samples?crop=soybean").json()] == ["MH-SoyaHealthVision"]
    # A set with no mount is not served, and was never ICAR.
    assert len(demo.get("/api/samples").json()) == len(PHOTOS)


def _rows() -> dict[str, int]:
    with SessionLocal() as db:
        return {m.__name__: db.scalar(select(func.count()).select_from(m))
                for m in (Problem, Diagnosis, Advisory, Case, FollowUp, Observation)}


@pytest.mark.parametrize("crop", ["rice", "soybean"])
def test_a_tapped_sample_opens_an_answer_and_saves_nothing(demo, crop):
    """A shared demo field is read-only, so a visitor could look at the samples
    but never see one checked. The example goes through the same model, prior
    and gate, and is returned and forgotten."""
    sample = demo.get(f"/api/samples?crop={crop}&lang=hi").json()[0]
    r = demo.get(f"/api/farms/{farm_id(crop)}/example", params={"url": sample["url"], "lang": "hi"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["problem_id"] is None and out["image_url"] == sample["url"]
    assert out["example"] == {"url": sample["url"], "source_name": sample["source_name"],
                              "true_name": sample["name"]}
    assert out["is_stub"] is True   # the labelled stub here: the label travels with the answer
    assert out["gate"]["outcome"] in ("advise", "clarify", "escalate")
    assert "case" not in out and "followup" not in out
    assert _rows() == {k: 0 for k in _rows()}


def test_an_advised_example_carries_the_whole_advice(demo, monkeypatch):
    monkeypatch.setattr(vision, "SCENARIO_ORDER", ("clear",))
    sample = demo.get("/api/samples?crop=soybean").json()[0]
    out = demo.get(f"/api/farms/{farm_id('soybean')}/example", params={"url": sample["url"], "lang": "mr"}).json()
    assert out["gate"]["outcome"] == "advise" and out["advisory"]["name"]
    assert _rows() == {k: 0 for k in _rows()}


def test_the_doubt_doctor_on_an_example_answers_and_records_nothing(demo, monkeypatch):
    monkeypatch.setattr(vision, "SCENARIO_ORDER", ("torn",))   # the stub's "torn" asks a question
    sample = demo.get("/api/samples?crop=rice").json()[0]
    out = demo.get(f"/api/farms/{farm_id('rice')}/example", params={"url": sample["url"]}).json()
    assert out["gate"]["outcome"] == "clarify", out
    cue = out["clarify"]["cue_id"]
    ask = f"/api/farms/{farm_id('rice')}/example/answer"
    yes = demo.get(ask, params={"cue_id": cue, "answer": "yes", "lang": "mr"}).json()
    assert yes["outcome"] == "advise" and yes["problem_id"] is None and yes["advisory"]["name"]
    no = demo.get(ask, params={"cue_id": cue, "answer": "no"}).json()
    assert no["outcome"] == "advise" and no["resolved_target"] != yes["resolved_target"]
    assert demo.get(ask, params={"cue_id": cue, "answer": "unknown"}).json()["outcome"] == "escalate"
    # Another crop's question is not this field's to answer.
    assert demo.get(f"/api/farms/{farm_id('soybean')}/example/answer",
                    params={"cue_id": cue, "answer": "yes"}).status_code == 422
    assert _rows() == {k: 0 for k in _rows()}


def test_an_example_is_dosed_at_the_fields_own_states_seed_rate(demo, monkeypatch):
    """The example card is what a farmer there would be told. It left the state
    out, so a Maharashtra field's seed treatment was worked out for another
    state's seed rate."""
    from app import services  # noqa: PLC0415
    from app.engine import advisory  # noqa: PLC0415

    states = []
    real = advisory.compose
    monkeypatch.setattr(services.advisory_engine, "compose",
                        lambda *a, **k: states.append(a[4] if len(a) > 4 else k.get("state")) or real(*a, **k))
    fid = farm_id("rice")
    with SessionLocal() as db:
        db.get(Farm, fid).state = "Maharashtra"
        db.commit()
    url = demo.get("/api/samples?crop=rice").json()[0]["url"]
    monkeypatch.setattr(vision, "SCENARIO_ORDER", ("clear",))
    assert demo.get(f"/api/farms/{fid}/example", params={"url": url}).json()["advisory"]
    monkeypatch.setattr(vision, "SCENARIO_ORDER", ("torn",))
    cue = demo.get(f"/api/farms/{fid}/example", params={"url": url}).json()["clarify"]["cue_id"]
    assert demo.get(f"/api/farms/{fid}/example/answer", params={"cue_id": cue, "answer": "yes"}).json()["advisory"]
    assert states == ["Maharashtra", "Maharashtra"]


def test_an_example_that_would_go_to_an_expert_does_not_say_one_will(demo, monkeypatch):
    """An example is sent nowhere. The gate's own message for a saved case ends
    "An expert will look at your photo", which on an example is not true."""
    from app import services  # noqa: PLC0415

    monkeypatch.setattr(vision, "SCENARIO_ORDER", ("unsure",))   # the stub's "unsure" will not guess
    sample = demo.get("/api/samples?crop=rice").json()[0]
    for lang in ("en", "hi", "mr"):
        out = demo.get(f"/api/farms/{farm_id('rice')}/example", params={"url": sample["url"], "lang": lang}).json()
        assert out["gate"]["outcome"] == "escalate", out
        reason = out["gate"]["reason"]
        assert reason in services.EXAMPLE_WHY
        assert out["message"] == services.example_message(reason, lang)
        assert out["message"] != services.msg(reason, lang)
        if lang == "en":
            assert "An expert will" not in out["message"] and "would look" in out["message"]
    assert _rows() == {k: 0 for k in _rows()}


def test_a_cant_tell_on_an_example_does_not_say_an_expert_will_look(demo, monkeypatch):
    from app import services  # noqa: PLC0415

    monkeypatch.setattr(vision, "SCENARIO_ORDER", ("torn",))
    sample = demo.get("/api/samples?crop=rice").json()[0]
    cue = demo.get(f"/api/farms/{farm_id('rice')}/example", params={"url": sample["url"]}).json()["clarify"]["cue_id"]
    out = demo.get(f"/api/farms/{farm_id('rice')}/example/answer",
                   params={"cue_id": cue, "answer": "unknown", "lang": "en"}).json()
    assert out["outcome"] == "escalate"
    assert out["message"] == services.example_message("ANSWER_DID_NOT_DISCRIMINATE", "en")
    assert "An expert will" not in out["message"]


@pytest.mark.parametrize("lang", ["en", "hi", "mr"])
def test_no_example_message_carries_the_promise_a_saved_case_makes(lang):
    """Every reason that sends a saved photo to an expert, said of an example:
    the promise sentence that ends the saved message is never in it."""
    import re  # noqa: PLC0415

    from app import services  # noqa: PLC0415

    for code, text in services.MESSAGES.items():
        if "expert" not in text["en"]:
            continue
        promise = [x for x in re.split(r"(?<=[.।;])\s+", services.msg(code, lang)) if x][-1]
        said = services.example_message(code, lang)
        assert promise not in said, (code, said)
        assert said.endswith(tr(services.EXAMPLE_THEN, lang))


@pytest.mark.parametrize("url", [
    "/samples/../../../backend/app/config.py",
    "/samples-more/../icar_640/rice_brown_spot/0.jpg",
    "/samples/../paddy_640/rice_brown_spot/9.jpg",
    "/uploads/anything.jpg",
    "/samples-more/mh_soya/soybean_rust/3.jpg",   # a real sample, but soybean's: not this rice field's
])
def test_only_a_sample_the_strip_offers_is_checked(demo, url):
    assert demo.get(f"/api/farms/{farm_id('rice')}/example", params={"url": url}).status_code == 404


def test_a_signed_out_visitor_gets_no_example(demo):
    demo.post("/api/auth/logout")
    r = demo.get(f"/api/farms/{farm_id('rice')}/example", params={"url": "/samples/rice_brown_spot/0.jpg"})
    assert r.status_code in (401, 403, 404)


def test_a_neighbours_field_on_the_demo_line_gives_no_example(demo):
    """The seeded neighbours are on the demo line but are somebody's fields: a
    visitor reads the shared four, not theirs. The farm guard in front of every
    /api/farms/{id} route says so (app.auth.can_open_farm)."""
    from app.models import User  # noqa: PLC0415

    with SessionLocal() as db:
        owner = User(role="farmer", name="Neighbouring farmers", is_demo=True)
        db.add(owner)
        db.flush()
        f = Farm(farmer_name="Neighbour", crop="rice", sowing_date=clock.today() - timedelta(days=50),
                 district="Bhandara", lat=21.18, lon=79.66, area_acres=1.0, is_demo=True, user_id=owner.id)
        db.add(f)
        db.commit()
        fid = f.id
    for path in (f"/api/farms/{fid}/example?url=/samples/rice_brown_spot/0.jpg",
                 f"/api/farms/{fid}/example/answer?cue_id=x&answer=yes"):
        assert demo.get(path).status_code in (403, 404)


def test_one_demo_visitors_examples_do_not_spend_anothers(demo, monkeypatch):
    """Every "Try the demo" visitor is the same demo user. Counted per user,
    the allowance was one bucket for the whole stall, so one busy visitor
    turned everybody else's taps into 429s."""
    monkeypatch.setattr(farmer_router, "limit", real_limit)
    url = demo.get("/api/samples?crop=rice").json()[0]["url"]
    path = f"/api/farms/{farm_id('rice')}/example"
    # Counted before the sample list is read, so even taps on nothing count.
    codes = [demo.get(path, params={"url": "/samples/none.jpg"}).status_code for _ in range(31)]
    assert codes[:30] == [404] * 30 and codes[30] == 429
    assert demo.get(path, params={"url": url}).status_code == 429
    with TestClient(app) as other:
        assert other.post("/api/auth/demo", json={"role": "farmer"}).status_code == 200
        assert other.get(path, params={"url": url}).status_code == 200


def test_the_example_limit_is_counted_before_the_sample_list_is_read(demo, monkeypatch):
    def full(*a, **k):
        raise HTTPException(429, "too many")

    monkeypatch.setattr(farmer_router, "limit", full)
    monkeypatch.setattr(farmer_router, "sample_items", lambda *a, **k: pytest.fail("read every sample first"))
    assert demo.get(f"/api/farms/{farm_id('rice')}/example", params={"url": "/samples/x.jpg"}).status_code == 429
