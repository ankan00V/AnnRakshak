# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The officer and the farmer on one case: what the farmer does reaches the
officer, what the officer asks comes back answered, whom to ring today, and
what speaks for and against each likely cause (app.talk, app.evidence,
office.today_list)."""
# ruff: noqa: F811  (the sign-in fixtures are imported from test_auth and used as arguments)

from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi import Response
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import auth, clock, desk, evidence, services, talk
from app.config import UPLOAD_DIR
from app.db import SessionLocal
from app.kb import get_kb
from app.main import app
from app.models import (Case, CaseMessage, CaseOpinion, Confirmation, Diagnosis, Farm, FarmerContact, FollowUp,
                        Observation, Problem, SprayLog, User)
from tests.photos import jpeg, leaf
from tests.test_auth import client, mail  # noqa: F401  (fixtures)
from tests.test_officer_desk import _officer

CUE = "blast_vs_brown_spot"


def _signed_in(user_id: int) -> TestClient:
    c = TestClient(app)
    with SessionLocal() as db:
        r = Response()
        auth.start_session(db, db.get(User, user_id), r, "test")
        db.commit()
    name, value = r.headers["set-cookie"].split(";")[0].split("=", 1)
    c.cookies.set(name, value.strip('"'))
    return c


class World:
    """An officer with a farmer's case on their desk, and both signed in."""

    def __init__(self):
        self.told: list[tuple[int, str]] = []
        self.officer_id = _officer("Dr. Kale", "kale@kvk.test")
        self.officer = _signed_in(self.officer_id)
        with SessionLocal() as db:
            u = User(role="farmer", name="Sunita", email="sunita@example.com", phone="+919876500001", lang="hi")
            db.add(u)
            db.flush()
            f = Farm(user_id=u.id, farmer_name="Sunita", crop="rice", district="Bhandara", village="Mohadi",
                     lang="hi", phone="+919876500001", sowing_date=clock.today() - timedelta(days=50),
                     lat=21.17, lon=79.65)
            db.add(f)
            db.commit()
            self.farm_id, farmer_id = f.id, u.id
        self.farmer = _signed_in(farmer_id)
        self.problem_id, self.case_id = self.case()

    def case(self, target: str | None = "rice_blast", *, assigned: bool = True, reason="BELOW_FLOOR",
             outcome="escalate", gate="BELOW_FLOOR") -> tuple[int, int]:
        with SessionLocal() as db:
            p = Problem(farm_id=self.farm_id, target=target, status="open")
            db.add(p)
            db.flush()
            db.add(Diagnosis(problem_id=p.id, gate_outcome=outcome, gate_reason=gate, confidence=0.4,
                             topk=[{"target": "rice_blast", "confidence": 0.41},
                                   {"target": "rice_brown_spot", "confidence": 0.38}],
                             model_version="test", is_stub=False))
            c = Case(problem_id=p.id, reason=reason, assigned_to=self.officer_id if assigned else None,
                     response_due_at=services.office_deadline(services.office_now(), 8))
            db.add(c)
            db.commit()
            return p.id, c.id

    def due(self, problem_id: int | None = None, *, ago: int = 0) -> int:
        with SessionLocal() as db:
            fu = FollowUp(problem_id=problem_id or self.problem_id, due_on=clock.today() - timedelta(days=ago))
            db.add(fu)
            db.commit()
            return fu.id

    def says(self, response: str, *, fu: int | None = None, **form):
        r = self.farmer.post(f"/api/followups/{fu or self.due()}", data={"response": response, "lang": "hi"} | form)
        assert r.status_code == 200, r.text
        return r.json()

    def bundle(self, who=None, case_id=None) -> dict:
        r = (who or self.officer).get(f"/api/cases/{case_id or self.case_id}")
        assert r.status_code == 200, r.text
        return r.json()

    def ask(self, question="spread", **body) -> dict:
        r = self.officer.post(f"/api/cases/{self.case_id}/ask", json={"question": question} | body)
        assert r.status_code == 201, r.text
        return r.json()[-1]

    def answer(self, qid: int, *, files=None, **form):
        return self.farmer.post(f"/api/problems/{self.problem_id}/questions/{qid}",
                                data={"lang": "hi"} | form, files=files)

    def row(self) -> Case:
        with SessionLocal() as db:
            return db.get(Case, self.case_id)

    def today(self, who=None) -> list[dict]:
        return (who or self.officer).get("/api/officials/today").json()["items"]


@pytest.fixture()
def w(client, mail, monkeypatch):
    world = World()
    monkeypatch.setattr(desk, "_spawn", lambda items: world.told.extend((i[1], i[2]) for i in items))
    yield world


# --------------------------------------------------------------------------
# What the farmer does reaches the case
# --------------------------------------------------------------------------

def test_worse_reaches_the_officer_holding_the_case(w):
    """The farmer said it was getting worse while the officer had the case open.
    The case kept its place, its deadline and its face, and nobody was told."""
    other = w.case(target="rice_brown_spot")[1]
    with SessionLocal() as db:   # the other case has waited longer
        db.get(Case, other).created_at = clock.now() - timedelta(hours=9)
        db.commit()
    assert [c["id"] for c in w.officer.get("/api/cases").json()] == [other, w.case_id]
    out = w.says("got_worse", note="पत्ते काले हो गए")
    assert out["case"]["id"] == w.case_id   # the same case, not a second one
    assert w.told == [(w.officer_id, "got_worse")]
    rows = w.officer.get("/api/cases").json()
    assert [c["id"] for c in rows] == [w.case_id, other]
    assert rows[0]["news"] == "got_worse" and rows[0]["news_unread"] is True
    assert w.today()[0]["kind"] == "worse" and w.today()[0]["case_id"] == w.case_id
    b = w.bundle()
    assert b["news"]["news_unread"] and b["farmer_report"][-1]["answer"] == "पत्ते काले हो गए"
    assert w.bundle()["news"]["news_unread"] is False   # read, once it has been opened


def test_a_photo_sent_with_worse_keeps_the_models_first_view(w):
    """The photo is kept as a reading with no guesses, and the officer's list of
    likely causes went empty the moment the farmer sent more to judge by."""
    r = w.farmer.post(f"/api/followups/{w.due()}", data={"response": "got_worse"},
                      files={"image": ("a.jpg", jpeg(leaf(3)), "image/jpeg")})
    assert r.status_code == 200, r.text
    b = w.bundle()
    assert [h["id"] for h in b["model"]["hypotheses"]] == ["rice_blast", "rice_brown_spot"]
    assert len(b["photos"]) == 1


def test_worse_on_another_photo_of_the_same_disease_goes_to_the_case_in_hand(w):
    with SessionLocal() as db:
        p = Problem(farm_id=w.farm_id, target="rice_blast", status="open")
        db.add(p)
        db.commit()
        second = p.id
    out = w.says("got_worse", fu=w.due(second), note="फैल रहा है")
    assert out["case"]["id"] == w.case_id
    with SessionLocal() as db:
        assert len(db.scalars(select(Case)).all()) == 1
    assert w.bundle()["farmer_report"][-1]["answer"] == "फैल रहा है"


def test_better_offers_to_close_the_case_and_gives_no_verdict(w):
    assert w.officer.post(f"/api/cases/{w.case_id}/close-better").status_code == 422   # nobody said so
    w.says("improved")
    assert w.told == [(w.officer_id, "improved")]
    assert w.today()[0]["kind"] == "better"
    assert w.bundle()["says_better"] is True
    assert w.officer.post(f"/api/cases/{w.case_id}/close-better").status_code == 200
    with SessionLocal() as db:
        c = db.get(Case, w.case_id)
        assert c.status == "resolved" and c.resolved_by == w.officer_id
        assert db.scalar(select(Confirmation.id)) is None
        assert db.get(Problem, w.problem_id).status == "resolved"
    row = w.officer.get("/api/cases?status=resolved").json()[0]
    assert row["closed_better"] is True and row["verdict"] is None
    assert w.officer.post(f"/api/cases/{w.case_id}/close-better").status_code == 409


def test_better_then_worse_is_not_better(w):
    w.says("improved")
    w.says("got_worse")
    assert w.bundle()["says_better"] is False
    assert w.officer.post(f"/api/cases/{w.case_id}/close-better").status_code == 422


def test_sprays_are_on_the_case_and_on_the_field(w):
    with SessionLocal() as db:
        db.add(SprayLog(farm_id=w.farm_id, product="Tricyclazole 75 WP", sprayed_at=clock.now()))
        db.commit()
    want = [{"product": "Tricyclazole 75 WP", "on": clock.today().isoformat()}]
    assert w.bundle()["sprays"] == want
    assert w.officer.get(f"/api/officials/farms/{w.farm_id}").json()["sprays"] == want


def test_not_done_yet_is_not_a_treatment_that_failed(w):
    """Two answers of "the same" send a case to an officer. From a field nobody
    had sprayed, they said the advice was not working."""
    with SessionLocal() as db:
        db.get(Case, w.case_id).status = "resolved"
        db.commit()
    first = w.says("no_change", treated="no")
    assert "case" not in first and first["next_followup"]
    second = w.says("no_change", fu=first["next_followup"]["id"], treated="yes")
    assert "case" not in second   # the first one tells us nothing about the treatment
    third = w.says("no_change", fu=second["next_followup"]["id"], treated="partly")
    assert third["case"]["reason"] == "FOLLOWUP_NO_CHANGE"
    totals = w.officer.get("/api/officials/followups").json()["totals"]
    assert (totals["not_tried"], totals["no_change"]) == (1, 0)   # the later two are not due yet


# --------------------------------------------------------------------------
# Asking, and being answered
# --------------------------------------------------------------------------

def test_a_question_goes_out_in_the_farmers_language_and_comes_back_to_the_same_desk(w):
    m = w.ask("spread")
    assert m["waiting"] and m["seen_at"] is None
    assert w.officer.get("/api/cases").json() == []   # set down until the farmer answers
    home = w.farmer.get(f"/api/farms/{w.farm_id}/home?lang=hi").json()["questions"]
    assert home[0]["question"] == talk.READY["spread"]["text"]["hi"]
    assert [c["key"] for c in home[0]["choices"]] == ["few", "half", "most"]
    assert w.answer(home[0]["id"], answer="half").status_code == 200
    assert w.told == [(w.officer_id, "replied")]
    row = w.officer.get("/api/cases").json()[0]
    assert row["news"] == "replied" and row["waiting_on_farmer"] == 0 and row["assigned_to"] == w.officer_id
    said = w.bundle()["conversation"][0]
    assert (said["answer"], said["answer_name"], said["waiting"]) == ("half", "About half", False)
    assert w.farmer.get(f"/api/farms/{w.farm_id}/home").json()["questions"] == []
    assert w.answer(m["id"], answer="few").json()["detail"]["code"] == "question_closed"


def test_waiting_on_the_farmer_does_not_run_down_the_desks_clock(w):
    """A case set aside kept its old deadline, so it came back already late and
    the sweep handed it to a colleague."""
    w.ask("water")
    c = w.row()
    assert c.snoozed_until > services.office_now() + timedelta(hours=talk.ASK_WAIT_HOURS - 1)
    assert c.response_due_at > c.snoozed_until
    r = w.officer.post(f"/api/cases/{w.case_id}/snooze", json={"hours": 24})
    assert r.status_code == 200 and w.row().response_due_at > w.row().snoozed_until
    with SessionLocal() as db:
        _officer("Colleague", "c@kvk.test")
        later = w.row().snoozed_until + timedelta(minutes=5)
        assert services.sweep_overdue_cases(db, now=later)["moved"] == 0
    assert w.row().assigned_to == w.officer_id


def test_a_photo_that_was_asked_for_lands_on_the_same_case(w):
    m = w.ask("photo_under")
    assert w.answer(m["id"]).status_code == 422   # it asked for a photo
    r = w.answer(m["id"], files={"image": ("a.jpg", jpeg(leaf(5)), "image/jpeg")})
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        assert len(db.scalars(select(Case)).all()) == 1 and len(db.scalars(select(Problem)).all()) == 1
    b = w.bundle()
    said = b["conversation"][0]
    assert said["photo"] in b["photos"] and said["answer"] == "photo"
    assert w.officer.get(said["photo"]).status_code == 200
    assert b["model"]["hypotheses"], "the first reading is still there"


def test_a_photo_the_model_cannot_read_is_still_an_answer(w, monkeypatch):
    monkeypatch.setattr(services, "read_photo", lambda *a, **k: 1 / 0)
    m = w.ask("photo_field")
    assert w.answer(m["id"], files={"image": ("a.jpg", jpeg(leaf(5)), "image/jpeg")}).status_code == 200
    assert w.bundle()["conversation"][0]["reading"] is None


def test_an_officers_own_words(w, monkeypatch):
    monkeypatch.setattr(services, "translate_note", lambda text, lang, source: (f"[{lang}] {text}", True))
    assert w.officer.post(f"/api/cases/{w.case_id}/ask", json={"question": "own", "text": " "}).status_code == 422
    m = w.ask("own", text="Which variety of paddy is this?")
    q = w.farmer.get(f"/api/problems/{w.problem_id}?lang=hi").json()["questions"][0]
    assert q["question"] == "[hi] Which variety of paddy is this?" and q["kind"] == "words"
    assert w.answer(m["id"], text="  ").status_code == 422
    assert w.answer(m["id"], text="स्वर्णा").status_code == 200
    assert w.bundle()["conversation"][0]["answer_text"].endswith("स्वर्णा")


def test_only_the_farmer_answers_and_only_their_own_question(w):
    m = w.ask("spread")
    url = f"/api/problems/{w.problem_id}/questions/{m['id']}"
    assert w.officer.post(url, data={"answer": "few"}).status_code in (403, 404)
    other_problem, _ = w.case()
    assert w.farmer.post(f"/api/problems/{other_problem}/questions/{m['id']}",
                         data={"answer": "few"}).status_code == 404
    assert w.answer(m["id"], answer="yes").status_code == 422   # not one of its answers


def test_the_verdict_ends_the_questions(w):
    m = w.ask("spread")
    r = w.officer.post(f"/api/cases/{w.case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_blast", "expert_name": "x", "reasons": ["photo", "visit"]})
    assert r.status_code == 200, r.text
    assert w.farmer.get(f"/api/farms/{w.farm_id}/home").json()["questions"] == []
    assert w.answer(m["id"], answer="few").status_code == 409
    assert w.bundle()["verdict"]["reasons"] == ["photo", "visit"]
    assert w.officer.post(f"/api/cases/{w.case_id}/ask", json={"question": "water"}).status_code == 409


def test_a_question_taken_back_brings_the_case_back(w):
    m = w.ask("spread")
    assert w.officer.post(f"/api/cases/{w.case_id}/ask", json={"question": "spread"}).status_code == 409
    r = w.officer.post(f"/api/cases/{w.case_id}/ask/{m['id']}/withdraw")
    assert r.status_code == 200 and r.json()[0]["withdrawn"]
    assert w.row().snoozed_until is None
    assert w.officer.post(f"/api/cases/{w.case_id}/ask/{m['id']}/withdraw").status_code == 409


def test_every_ready_question_and_answer_is_written_in_every_language():
    from app.i18n import LANGS

    want = set(LANGS) - {"od"}
    for key, q in talk.READY.items():
        assert set(q["text"]) == want, key
        assert set(q.get("choices", ())) <= set(talk.CHOICES), key
    for key, names in talk.CHOICES.items():
        assert set(names) == want, key
    assert set(talk.ASKED) == want
    for kind in talk.NEWS + desk.TO_A_COLLEAGUE:
        for part in ("title", "body"):
            text = desk.T[f"{kind}_{part}"]
            assert set(text) == want
            for lang, said in text.items():
                said.format(crop="c", place="p", id=1, when="w")
                assert ("#{id}" in said) == (part == "body"), (kind, part, lang)


# --------------------------------------------------------------------------
# Seen, rung, visited
# --------------------------------------------------------------------------

def test_the_officer_sees_whether_the_farmer_opened_it(w):
    m = w.ask("spread")
    w.officer.get(f"/api/problems/{w.problem_id}")
    assert w.officer.post(f"/api/problems/{w.problem_id}/seen").json() == {"seen": False}   # not theirs to read
    assert w.farmer.post(f"/api/problems/{w.problem_id}/seen").json() == {"seen": True}
    assert w.bundle()["conversation"][0]["seen_at"] and m["seen_at"] is None
    w.officer.post(f"/api/cases/{w.case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_blast", "expert_name": "x"})
    assert w.bundle()["verdict"]["seen_at"] is None
    w.farmer.post(f"/api/problems/{w.problem_id}/seen")
    assert w.bundle()["verdict"]["seen_at"]


def test_a_verdict_nobody_opened_is_on_todays_list_until_somebody_rings(w):
    w.officer.post(f"/api/cases/{w.case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_blast", "expert_name": "x"})
    assert w.today() == []
    with SessionLocal() as db:
        db.scalar(select(Confirmation)).told_at = clock.now() - timedelta(days=3)
        db.commit()
    assert [i["kind"] for i in w.today()] == ["unseen"]
    r = w.officer.post(f"/api/officials/farms/{w.farm_id}/contacts",
                       json={"kind": "call", "outcome": "no_answer", "case_id": w.case_id})
    assert r.status_code == 201 and [i["kind"] for i in w.today()] == ["unseen"]
    r = w.officer.post(f"/api/officials/farms/{w.farm_id}/contacts", json={"kind": "call", "note": "told by phone"})
    assert r.json()[0]["note"] == "told by phone" and r.json()[0]["by"] == "Dr. Kale"
    assert w.today() == []


def test_a_call_is_written_down_only_by_whoever_the_field_is_work_for(w):
    colleague = _signed_in(_officer("Colleague", "c@kvk.test"))
    url = f"/api/officials/farms/{w.farm_id}/contacts"
    assert colleague.post(url, json={"kind": "call"}).status_code == 403
    assert "case" not in colleague.post(url, json={"kind": "call"}).text   # the farm's own door says no
    unplaced = w.case(assigned=False)[1]   # now they may read the field, and still not ring it
    assert colleague.post(url, json={"kind": "call"}).status_code == 403
    # Nor write the farmer's answer for them, nor read what others were told.
    fu = w.due(ago=5)
    assert colleague.post(f"/api/officials/followups/{fu}/answer", json={"response": "improved"}).status_code == 403
    assert not [i for i in w.today(colleague) if i["kind"] == "silent"]
    w.officer.post(url, json={"kind": "call", "note": "his son is ill"})
    assert "his son is ill" not in colleague.get(f"/api/officials/farms/{w.farm_id}").text
    assert "his son is ill" not in colleague.get(f"/api/cases/{unplaced}").text
    assert w.bundle()["contacts"][0]["note"] == "his son is ill"
    assert w.officer.post(url, json={"kind": "visit", "case_id": 9999}).status_code == 422
    assert w.officer.post(url, json={"kind": "visit", "case_id": unplaced}).status_code == 201


def test_a_silent_farmer_is_rung_and_their_answer_written_down(w):
    with SessionLocal() as db:
        db.get(Case, w.case_id).status = "resolved"
        db.commit()
    fu = w.due(ago=5)
    item = w.today()[0]
    assert (item["kind"], item["followup_id"]) == ("silent", fu)
    dossier = w.officer.get(f"/api/officials/farms/{w.farm_id}").json()
    assert [f["id"] for f in dossier["followups_due"]] == [fu]
    r = w.officer.post(f"/api/officials/followups/{fu}/answer",
                       json={"response": "got_worse", "treated": "yes", "note": "Spots on every leaf"})
    assert r.status_code == 200 and r.json()["case_id"]
    with SessionLocal() as db:
        row = db.get(FollowUp, fu)
        assert (row.response, row.treated, row.recorded_by) == ("got_worse", "yes", w.officer_id)
        assert db.scalar(select(FarmerContact)).outcome == "reached"
        case = db.get(Case, r.json()["case_id"])
        assert case.reason == "FOLLOWUP_WORSE"
        assert db.scalar(select(Observation.answer).where(Observation.kind == "field_note")) == "Spots on every leaf"
    assert w.officer.post(f"/api/officials/followups/{fu}/answer",
                          json={"response": "improved"}).status_code == 409


def test_an_answer_the_officer_writes_down_is_not_news_to_them(w):
    r = w.officer.post(f"/api/officials/followups/{w.due(ago=4)}/answer", json={"response": "improved"})
    assert r.status_code == 200
    assert w.told == [] and w.bundle()["news"]["news_unread"] is False and w.bundle()["says_better"]


def test_a_question_left_two_days_is_somebody_to_ring(w):
    w.ask("spread")
    assert w.today() == []
    with SessionLocal() as db:
        db.scalar(select(CaseMessage)).asked_at = clock.now() - timedelta(days=2, hours=1)
        db.commit()
    assert [i["kind"] for i in w.today()] == ["no_reply"]


def test_todays_list_is_only_the_officers_own_farmers(w):
    w.says("got_worse")
    w.due(w.case(target="rice_brown_spot")[0], ago=6)
    assert w.today()
    assert w.today(_signed_in(_officer("Colleague", "c@kvk.test"))) == []


def test_what_came_of_an_officers_verdicts(w):
    w.officer.post(f"/api/cases/{w.case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_blast", "expert_name": "x"})
    after = w.officer.get("/api/officials/today").json()["after"]
    assert (after["given"], after["not_due"]) == (1, 1)
    with SessionLocal() as db:
        fu = db.scalar(select(FollowUp))
        fu_id = fu.id
    w.says("no_change", fu=fu_id, treated="no")
    after = w.officer.get("/api/officials/today").json()["after"]
    assert (after["not_tried"], after["no_change"], after["not_due"]) == (1, 0, 0)


# --------------------------------------------------------------------------
# A second opinion
# --------------------------------------------------------------------------

def test_a_second_opinion_reads_the_case_and_changes_nothing_on_it(w):
    assert w.bundle()["may_ask_colleague"] is False
    assert w.officer.post(f"/api/cases/{w.case_id}/opinion", json={}).status_code == 409   # nobody to ask
    cid = _officer("Dr. Rao", "rao@kvk.test")
    colleague = _signed_in(cid)
    assert colleague.get(f"/api/cases/{w.case_id}").status_code == 404
    r = w.officer.post(f"/api/cases/{w.case_id}/opinion", json={"note": "Blast or brown spot?"})
    assert r.status_code == 201 and w.told == [(cid, "opinion")]
    assert w.officer.post(f"/api/cases/{w.case_id}/opinion", json={}).status_code == 409   # one at a time
    seen = w.bundle(colleague)
    assert seen["advising"] and seen["farm"]["phone"] is None and seen["opinions"][0]["note"] == "Blast or brown spot?"
    assert [i["kind"] for i in w.today(colleague)] == ["opinion"]
    for path, body in (("resolve", {"verdict": "confirmed", "final_label": "rice_blast", "expert_name": "x"}),
                       ("snooze", {}), ("ask", {"question": "water"}), ("close-better", None), ("take", None)):
        assert colleague.post(f"/api/cases/{w.case_id}/{path}", json=body).status_code == 404, path
    oid = seen["opinions"][0]["id"]
    say = f"/api/cases/{w.case_id}/opinion/{oid}"
    assert w.officer.post(say, json={"label": "rice_blast"}).status_code == 404   # not asked of them
    assert colleague.post(say, json={"label": "cotton_bollworm"}).status_code == 422
    assert colleague.post(say, json={"label": "rice_brown_spot", "note": "Round spots"}).status_code == 200
    assert w.told[-1] == (w.officer_id, "opinion_back")
    b = w.bundle()
    assert b["opinions"][0]["label"] == "rice_brown_spot" and b["verdict"] is None
    assert [i["kind"] for i in w.today()] == ["opinion_back"]
    assert w.row().assigned_to == w.officer_id


def test_an_adviser_sees_that_cases_photographs_until_they_have_answered(w):
    from app.models import ExpertProfile

    w.says("got_worse")   # so there is something to ask about
    m = w.ask("photo_close")
    w.answer(m["id"], files={"image": ("a.jpg", jpeg(leaf(5)), "image/jpeg")})
    mine = w.bundle()["photos"][0]
    other_problem, _ = w.case()
    with SessionLocal() as db:
        name = "0" * 32 + ".jpg"
        (UPLOAD_DIR / name).write_bytes(jpeg(leaf(6)))
        db.add(Diagnosis(problem_id=other_problem, topk=[], gate_outcome="escalate", gate_reason="x",
                         confidence=0, model_version="t", is_stub=False, image_path=name))
        db.commit()
    cid = _officer("Dr. Rao", "rao@kvk.test")
    colleague = _signed_in(cid)
    w.officer.post(f"/api/cases/{w.case_id}/opinion", json={})
    oid = w.bundle(colleague)["opinions"][0]["id"]
    assert colleague.get(mine).status_code == 200
    assert w.officer.get(f"/media/{name}").status_code == 200
    assert colleague.get(f"/media/{name}").status_code == 404   # another problem on the same farm
    with SessionLocal() as db:
        db.get(ExpertProfile, cid).verified = False
        db.commit()
    assert colleague.get(mine).status_code == 404
    with SessionLocal() as db:
        db.get(ExpertProfile, cid).verified = True
        db.commit()
    assert colleague.post(f"/api/cases/{w.case_id}/opinion/{oid}", json={"label": "rice_blast"}).status_code == 200
    assert colleague.get(mine).status_code == 404 and colleague.get(f"/api/cases/{w.case_id}").status_code == 404


def test_an_officer_who_leaves_is_not_waited_on(w):
    from app import office

    cid = _officer("Dr. Rao", "rao@kvk.test")
    w.officer.post(f"/api/cases/{w.case_id}/opinion", json={})
    with SessionLocal() as db:
        office.set_verified(db, cid, False)
        assert db.scalar(select(CaseOpinion.id)) is None


# --------------------------------------------------------------------------
# What speaks for and against each likely cause
# --------------------------------------------------------------------------

def test_nothing_is_chosen_for_the_officer_when_the_model_was_unsure(w):
    ev = w.bundle()["evidence"]
    assert [c["target"] for c in ev["candidates"]] == ["rice_blast", "rice_brown_spot"]
    assert ev["suggested"] is None
    sure = w.case(outcome="advise", gate="OK", reason="AI_AUDIT")[1]
    assert w.bundle(case_id=sure)["evidence"]["suggested"] == "rice_blast"


def test_the_farmers_field_check_speaks_for_one_cause_and_against_the_other(w):
    kb = get_kb()
    cue = kb.cue_for("rice_blast", "rice_brown_spot")
    ev = w.bundle()["evidence"]
    assert ev["ask"][0]["key"] == f"cue:{cue['id']}"
    m = w.ask(ev["ask"][0]["key"])
    assert w.answer(m["id"], answer="yes").status_code == 200
    ev = w.bundle()["evidence"]
    yes = cue["yes_means"]
    no = next(t for t in cue["pair"] if t != yes)
    field = {c["target"]: [s["supports"] for s in c["signs"] if s["source"] == "field"] for c in ev["candidates"]}
    assert field == {yes: [True], no: [False]}
    assert list(ev["ruled_out"]) == [no]
    assert f"cue:{cue['id']}" not in [a["key"] for a in ev["ask"]]


def test_can_not_tell_speaks_for_nothing(w):
    m = w.ask(w.bundle()["evidence"]["ask"][0]["key"])
    w.answer(m["id"], answer="unknown")
    ev = w.bundle()["evidence"]
    assert ev["ruled_out"] == {} and not [s for c in ev["candidates"] for s in c["signs"] if s["source"] == "field"]


def test_a_field_check_for_another_crop_is_refused(w):
    kb = get_kb()
    cue = next(c for c in kb.cues if kb.targets[c["pair"][0]]["crop"] == "cotton")
    assert w.officer.post(f"/api/cases/{w.case_id}/ask", json={"question": f"cue:{cue['id']}"}).status_code == 422


def test_a_case_confirmed_down_the_road_counts_and_one_far_away_does_not(w):
    with SessionLocal() as db:
        for lat, name in ((21.19, "near"), (22.9, "far")):
            f = Farm(farmer_name=name, crop="rice", district="Bhandara", lat=lat, lon=79.65,
                     sowing_date=clock.today() - timedelta(days=50))
            db.add(f)
            db.flush()
            p = Problem(farm_id=f.id, target="rice_blast")
            db.add(p)
            db.flush()
            c = Case(problem_id=p.id, status="resolved", reason="BELOW_GATE")
            db.add(c)
            db.flush()
            db.add(Confirmation(case_id=c.id, problem_id=p.id, verdict="confirmed", final_label="rice_blast",
                                expert_name="x"))
        db.commit()
    signs = {c["target"]: c["signs"] for c in w.bundle()["evidence"]["candidates"]}
    assert [(s["count"], s["km"]) for s in signs["rice_blast"] if s["source"] == "nearby"] == [(1, 2)]
    assert not [s for s in signs["rice_brown_spot"] if s["source"] == "nearby"]


def test_the_case_page_never_waits_for_the_weather(w, monkeypatch):
    def network(*a, **k):
        raise AssertionError("the case page went to the network for the weather")

    monkeypatch.setattr(services, "fetch_window", network)
    assert w.bundle()["evidence"]["candidates"]


def _export(w) -> dict:
    from app import erasure

    with SessionLocal() as db:
        return erasure.export_account(db, db.scalar(select(User).where(User.role == "farmer", User.name == "Sunita")))


def test_everything_said_goes_with_the_farmer(w):
    """Asked, answered, rung and discussed: all of it is about them."""
    _officer("Dr. Rao", "rao@kvk.test")
    m = w.ask("photo_close")
    w.answer(m["id"], files={"image": ("a.jpg", jpeg(leaf(7)), "image/jpeg")}, text="मेरे खेत में")
    w.officer.post(f"/api/cases/{w.case_id}/opinion", json={"note": "Sunita's field"})
    w.officer.post(f"/api/officials/farms/{w.farm_id}/contacts", json={"kind": "call", "note": "son answered"})
    copy = _export(w)
    assert copy["expert_questions"][0]["your_words"] == "मेरे खेत में"
    assert copy["calls_and_visits"][0]["note"] == "son answered"
    assert copy["second_opinions"][0]["note"] == "Sunita's field"
    from app import erasure

    with SessionLocal() as db:
        name = db.scalar(select(CaseMessage.image_path))
        assert (UPLOAD_DIR / name).exists()
        erasure.erase_account(db, db.scalar(select(User).where(User.role == "farmer", User.name == "Sunita")))
        for model in (CaseMessage, CaseOpinion, FarmerContact):
            assert db.scalar(select(model.id)) is None
        assert not (UPLOAD_DIR / name).exists()


def test_every_message_to_an_officer_can_be_worded(client, monkeypatch):
    """A line that names something its sender never passes raises in the thread
    that sends it, where nobody is watching: four of them did."""
    case = SimpleNamespace(id=7, problem_id=0, response_due_at=None)
    with SessionLocal() as db:
        for why in desk.KINDS:
            for lang in ("en", "hi", "mr", "bn", "ta", "te", "kn", "ml", "gu", "pa"):
                m = desk.message(db, case, why, lang, services.office_now())
                assert m["title"] and m["body"] and "{" not in m["title"] + m["body"]


def test_the_same_question_is_not_offered_twice(client):
    """Two field checks can ask the farmer the same thing about different pairs."""
    kb = get_kb()
    farm = SimpleNamespace(crop="rice")
    asked = evidence._to_ask(kb, farm, ["rice_sheath_blight", "rice_blast", "rice_bacterial_leaf_blight"], set(), "en")
    assert len({a["question"] for a in asked}) == len(asked) > 0


# --------------------------------------------------------------------------
# What a review of all this found
# --------------------------------------------------------------------------

def test_a_case_back_from_the_laboratory_is_back_because_it_got_worse(w):
    """'Better' from before the sample went stood on the case, and Today listed
    a crop that was getting worse as one that had recovered."""
    w.says("improved")
    with SessionLocal() as db:
        db.get(Case, w.case_id).status = "pending_lab"
        db.commit()
    w.told.clear()
    w.says("got_worse")
    assert w.row().status == "open" and w.row().reason == "FOLLOWUP_WORSE"
    assert [i["kind"] for i in w.today()] == ["worse"]
    assert w.bundle()["news"]["news"] == "got_worse"
    assert w.told == [(w.officer_id, "got_worse")]


def test_answering_the_officer_does_not_lose_a_worsening_crop_its_place(w):
    q = w.ask("spread")
    w.says("got_worse")
    w.bundle()                       # the officer has read it
    assert w.answer(q["id"], answer="half").status_code == 200
    assert w.row().news_kind == "got_worse"
    assert talk.is_unread(w.row())   # and there is something new to read
    assert [i["kind"] for i in w.today()] == ["worse"]
    w.says("improved")
    assert [i["kind"] for i in w.today()] == ["better"]


def test_better_is_not_urgent_whatever_the_case_was_opened_for(w):
    with SessionLocal() as db:
        db.get(Case, w.case_id).reason = "FOLLOWUP_WORSE"
        db.commit()
    older = w.case(target="rice_brown_spot")[1]
    with SessionLocal() as db:
        db.get(Case, older).created_at = clock.now() - timedelta(hours=9)
        db.commit()
    assert w.officer.get("/api/cases").json()[0]["id"] == w.case_id
    w.says("improved")
    assert w.officer.get("/api/cases").json()[0]["id"] == older


def _ask_colleague(w, who=None, case_id=None):
    return (who or w.officer).post(f"/api/cases/{case_id or w.case_id}/opinion", json={"note": "The margin?"})


def test_a_supervisor_who_is_asked_is_shown_where_to_say_it(w):
    boss = _officer("Dr. Rao", "rao@kvk.test", supervisor=True)
    assert _ask_colleague(w).status_code == 201
    b = w.bundle(_signed_in(boss))
    assert b["advising"] is False and b["my_opinion_asked"] is True
    assert w.bundle()["my_opinion_asked"] is False


def test_an_adviser_who_becomes_the_holder_is_not_waited_on(w):
    rao = _officer("Dr. Rao", "rao@kvk.test")
    _ask_colleague(w)
    with SessionLocal() as db:
        services.place_case(db, db.get(Case, w.case_id), rao)
        db.commit()
        assert db.scalars(select(CaseOpinion)).all() == []
    assert _ask_colleague(w, _signed_in(rao)).status_code == 201


def test_a_view_nobody_gave_in_two_days_is_asked_of_somebody_else(w):
    first, second = _officer("Dr. Rao", "rao@kvk.test"), _officer("Dr. Iyer", "iyer@kvk.test")
    _ask_colleague(w)
    assert _ask_colleague(w).status_code == 409
    with SessionLocal() as db:
        op = db.scalar(select(CaseOpinion))
        was, op.asked_at = op.asked_to, clock.now() - timedelta(hours=49)
        db.commit()
    assert _ask_colleague(w).status_code == 201
    with SessionLocal() as db:
        assert [o.asked_to for o in db.scalars(select(CaseOpinion))] == [({first, second} - {was}).pop()]


def test_the_view_goes_to_the_desk_the_case_is_on_now(w):
    rao, iyer = _officer("Dr. Rao", "rao@kvk.test"), _officer("Dr. Iyer", "iyer@kvk.test")
    _ask_colleague(w)
    with SessionLocal() as db:
        op = db.scalar(select(CaseOpinion))
        adviser, holder = op.asked_to, ({rao, iyer} - {op.asked_to}).pop()
        services.place_case(db, db.get(Case, w.case_id), holder)
        db.commit()
        opinion = op.id
    w.told.clear()
    r = _signed_in(adviser).post(f"/api/cases/{w.case_id}/opinion/{opinion}", json={"label": "rice_blast"})
    assert r.status_code == 200, r.text
    assert w.told == [(holder, "opinion_back")]
    assert [i["kind"] for i in w.today(_signed_in(holder))] == ["opinion_back"]


def test_asking_a_colleague_takes_a_case_nobody_had(w):
    _officer("Dr. Rao", "rao@kvk.test")
    with SessionLocal() as db:
        db.get(Case, w.case_id).assigned_to = None
        db.commit()
    assert _ask_colleague(w).status_code == 201
    assert w.row().assigned_to == w.officer_id


def test_a_photo_for_a_question_closed_meanwhile_leaves_no_file(w, monkeypatch):
    """The verdict landed while the model was reading the photo."""
    q = w.ask("photo_close")
    reading = talk._reading

    def verdict_first(db, *a):
        out = reading(db, *a)
        with SessionLocal() as other:
            other.get(Case, w.case_id).status = "resolved"
            other.commit()
        return out
    monkeypatch.setattr(talk, "_reading", verdict_first)
    before = set(UPLOAD_DIR.glob("*.jpg"))
    r = w.answer(q["id"], files={"image": ("a.jpg", jpeg(leaf()), "image/jpeg")})
    assert r.status_code == 409
    assert set(UPLOAD_DIR.glob("*.jpg")) == before


def test_a_case_waiting_on_the_farmer_does_not_reach_a_new_desk_late(w):
    rao = _officer("Dr. Rao", "rao@kvk.test")
    w.ask("spread")
    with SessionLocal() as db:
        services.reassign_case(db, db.get(Case, w.case_id), rao)
        db.commit()
    assert w.row().response_due_at > w.row().snoozed_until


def test_weather_still_to_come_is_no_sign_of_what_is_on_the_leaf(w, monkeypatch):
    from app.engine.weather import Day, Window

    today = clock.today()
    days = [Day(today + timedelta(days=i), 50 if i <= 0 else 97, 24, 28, 0) for i in range(-7, 7)]
    monkeypatch.setattr(services, "weather_for", lambda *a, **k: Window(days, "test", clock.now()))
    for c in w.bundle()["evidence"]["candidates"]:
        assert not any(s["source"] == "weather" and s["supports"] for s in c["signs"])


def test_an_answer_counts_from_when_it_was_given(w):
    """The question was already open when the verdict came, and was answered on
    another photo of the same disease."""
    due = w.due(ago=1)
    r = w.officer.post(f"/api/cases/{w.case_id}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_blast", "expert_name": "Dr. Kale", "basis": ["photo"]})
    assert r.status_code == 200, r.text
    after = w.officer.get("/api/officials/today").json()["after"]
    assert after["given"] == 1 and after["got_worse"] == 0
    other = w.case(target="rice_blast")[0]
    with SessionLocal() as db:
        db.get(FollowUp, due).problem_id = other
        db.commit()
    w.says("got_worse", fu=due)
    assert w.officer.get("/api/officials/today").json()["after"]["got_worse"] == 1


def test_a_photo_sent_to_the_officer_is_not_an_older_models_reading(w):
    from app import redecide

    q = w.ask("photo_field")
    assert w.answer(q["id"], files={"image": ("a.jpg", jpeg(leaf()), "image/jpeg")}).status_code == 200
    with SessionLocal() as db:
        assert redecide.stale(db, "test") == []
        assert redecide._newest_diagnosis(db, w.problem_id).model_version == "test"
        assert redecide._photos(db, w.problem_id) == []


def test_a_question_read_on_the_home_page_is_opened(w):
    q = w.ask("spread")
    url = f"/api/problems/{w.problem_id}/questions/{q['id']}/seen"
    officer = w.officer.post(url)      # looking at the field reads nothing for the farmer
    assert officer.status_code >= 400 or officer.json() == {"seen": False}
    assert w.bundle()["conversation"][0]["seen_at"] is None
    assert w.farmer.post(url).json() == {"seen": True}
    assert w.bundle()["conversation"][0]["seen_at"]


def test_a_case_closed_on_the_farmers_word_says_so(w):
    w.says("improved")
    assert w.bundle()["closed_better"] is None
    assert w.officer.post(f"/api/cases/{w.case_id}/close-better").status_code == 200
    assert w.bundle()["closed_better"]["by"] == "Dr. Kale"
