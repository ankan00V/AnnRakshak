# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Krishi and Darpan as assistants (app.assistant), with the model scripted.

The model is replaced by a list of replies, so each test says exactly what the
model "decided" and checks what the app did with it: which lookups ran, what
reached the farmer, and what was thrown away.
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import clock
from app import assistant, cache, darpan, geo, grounding, krishi, llm
from app.db import Base, SessionLocal, engine
from app.kb import get_kb
from app.main import app
from app.models import Farm, User

kb = get_kb()


def call(name: str, **args) -> dict:
    return {"id": f"c_{name}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


@pytest.fixture()
def scripted(monkeypatch):
    """Replace the model with replies given in order; record what it was sent."""
    replies: list[dict] = []
    sent: list[list[dict]] = []

    def chat_tools(messages, tools, **_):
        sent.append([dict(m) for m in messages])
        return replies.pop(0) if replies else None

    monkeypatch.setattr(llm, "enabled", lambda: True)
    monkeypatch.setattr(llm, "chat_tools", chat_tools)
    monkeypatch.setattr(llm, "route", lambda *a, **k: None)
    monkeypatch.setattr(llm, "restyle", lambda *a, **k: None)
    return replies, sent


@pytest.fixture()
def world(monkeypatch):
    monkeypatch.setattr(geo, "locate", lambda state, district, village=None, **_: {"lat": 21.17, "lon": 79.65})
    Base.metadata.drop_all(bind=engine)
    cache._mem.clear()  # another file's questions, counted in the same minute, are not this one's
    with TestClient(app):
        with SessionLocal() as db:
            me = User(role="farmer", name="Asha", phone="+919800000001")
            other = User(role="farmer", name="Someone else", phone="+919800000002")
            db.add_all([me, other])
            db.flush()
            db.add(Farm(user_id=me.id, farmer_name="Asha", crop="maize", sowing_date=clock.today() - timedelta(days=30),
                        district="Pune", lat=18.5, lon=73.8, area_acres=3))
            db.add(Farm(user_id=other.id, farmer_name="Other", crop="rice", sowing_date=clock.today() - timedelta(days=30),
                        district="Bhandara", lat=21.1, lon=79.6, area_acres=9))
            db.commit()
        yield


def mine(db):
    user = db.query(User).filter_by(name="Asha").one()
    farms = db.query(Farm).filter_by(user_id=user.id).all()
    return user, farms


def test_the_assistant_looks_things_up_and_shows_the_spray_advice_as_the_app_gives_it(world, scripted, monkeypatch):
    replies, _ = scripted
    monkeypatch.setattr(krishi, "_spray", lambda db, kb, farm, lang: {
        "text": "No — don't spray now: rain expected. Next good time: tomorrow 07:00–10:00.", "steps": [],
        "go": [{"to": "/app/weather", "label": "Open Weather"}]})
    monkeypatch.setattr(krishi, "_risks", lambda db, kb, farm, lang: {
        "text": "The weather and your crop's growth stage favour these now:", "steps": ["Fall armyworm: risk"], "go": []})
    replies += [{"content": "", "tool_calls": [call("spray_window"), call("pest_risks")]},
                {"content": json.dumps({"text": "Fall armyworm is the risk now.",
                                        "points": ["Watch the whorls for fresh damage"]})}]
    with SessionLocal() as db:
        user, farms = mine(db)
        out = krishi.answer(db, kb, text="can i spray today and what for?", topic=None, screen="home", lang="en",
                            farm=farms[0], user=user, farms=farms)
    assert out["topic"] == "assistant" and out["used"] == ["spray_window", "pest_risks"]
    assert out["steps"][0].startswith("No — don't spray now")  # word for word, first
    assert {"to": "/app/weather", "label": "Open Weather"} in out["go"]


def test_an_answer_with_a_number_no_lookup_gave_is_thrown_away(world, scripted):
    replies, _ = scripted
    replies += [{"content": "", "tool_calls": [call("app_help", question="how do i take a photo")]},
                {"content": json.dumps({"text": "Spray 2.5 ml per litre today.", "points": []})}]
    with SessionLocal() as db:
        user, farms = mine(db)
        out = krishi.answer(db, kb, text="what should i do with my field and the photo?", topic=None, screen="home",
                            lang="en", farm=farms[0], user=user, farms=farms)
    assert out["topic"] != "assistant"  # the fixed answer stood
    assert "2.5" not in out["text"]


def test_an_answer_naming_a_pesticide_no_lookup_returned_is_thrown_away():
    evidence = "Fall armyworm: risk. Beauveria bassiana 1.5% AS, 6.3 ml per litre."
    assert assistant.grounded(kb, "Use Beauveria bassiana 1.5% AS at 6.3 ml per litre.", evidence)
    assert not assistant.grounded(kb, "Use emamectin benzoate at 6.3 ml per litre.", evidence)
    assert not assistant.grounded(kb, "Use Beauveria at 9 ml per litre.", evidence)


@pytest.mark.parametrize("said", [
    "Spray monocrotophos on the maize today.",       # banned for many uses, and not in the app's 56
    "Use Coragen for the borer.",                    # a trade name
    "Spray chloropyriphos.",                         # a misspelling is the same pesticide
    "Mix five ml per litre.",                        # an amount in words has no digit to check
    "Your maize has turcicum leaf blight; act now.",  # a diagnosis from words
])
def test_an_answer_adding_a_pesticide_brand_amount_or_disease_of_its_own_is_refused(said):
    evidence = "Field 1: maize, 3 acres. Weather: humid, 28 C. Fall armyworm: high risk."
    assert not assistant.grounded(kb, said, evidence)


@pytest.mark.parametrize("said", [
    "There are 37 open cases in <<village 12>>.",
    "<<person 37>> has 12 fields.",
    "You have 1 field at <<place of field 1>>.",
])
def test_a_number_only_inside_a_marker_grounds_nothing(said):
    """Darpan's lookups carry markers such as "<<person 37>>"; their digits
    once counted as evidence, so a lookup listing a few farmers made any
    number in an answer pass."""
    evidence = "Open cases: <<person 37>>, <<village 12>>, <<place of field 1>>; maize, Pune."
    assert not assistant.grounded(kb, said, evidence)
    # A marker in the answer is still fine where the number is the lookup's own.
    assert assistant.grounded(kb, "<<person 37>> has 2 open cases.", "<<person 37>>: 2 open cases.",
                              private=assistant.Private({"<<person 37>>": "Asha"}))


def test_the_farmers_question_is_not_evidence_for_a_dose_or_a_pesticide(world, scripted):
    """'can I mix 5 ml chlorpyrifos per litre?' answered 'Yes, mix 5 ml
    chlorpyrifos per litre' passed, because the question counted as evidence."""
    replies, _ = scripted
    replies += [{"content": "", "tool_calls": [call("app_help", question="spray check")]},
                {"content": json.dumps({"text": "Yes, mix 5 ml chlorpyrifos per litre.", "points": []})}]
    with SessionLocal() as db:
        user, farms = mine(db)
        out = krishi.answer(db, kb, text="can i mix 5 ml chlorpyrifos per litre and spray it on my maize?",
                            topic=None, screen="home", lang="en", farm=farms[0], user=user, farms=farms)
    assert out["topic"] != "assistant" and "5 ml" not in out["text"]
    # A number the farmer typed that is not an amount may be repeated.
    assert assistant.grounded(kb, "Rain is likely in the next 3 days.", "Rain likely.", "will it rain in 3 days")


def test_the_farmers_name_and_phone_never_reach_the_model_but_reach_the_farmer(world, scripted):
    replies, sent = scripted
    replies += [{"content": json.dumps({"text": "Your name is <<name>> and your phone is <<phone>>.",
                                        "points": []})}]
    with SessionLocal() as db:
        user, farms = mine(db)
        out = krishi.answer(db, kb, text="what is my name and my phone number?", topic=None, screen="home",
                            lang="en", farm=farms[0], user=user, farms=farms)
    to_model = json.dumps(sent, ensure_ascii=False)
    assert "Asha" not in to_model and "9800000001" not in to_model
    assert out["topic"] == "assistant" and out["text"] == "Your name is Asha and your phone is +919800000001."


def test_a_personal_answer_sends_markers_not_the_farmers_details(world, scripted, monkeypatch):
    seen = []

    def say(question, facts, lang):
        seen.append(question + facts)
        return "You are <<name>>, with 3.0 acres of maize.", []

    monkeypatch.setattr(llm, "say", say)
    with SessionLocal() as db:
        user, farms = mine(db)
        out = krishi.answer(db, kb, text=None, topic=krishi.PERSONAL, screen="home", lang="en",
                            farm=farms[0], user=user, farms=farms)
    assert seen and "Asha" not in seen[0] and "9800000001" not in seen[0]
    assert out["topic"] == krishi.PERSONAL and out["text"] == "You are Asha, with 3.0 acres of maize."


def test_no_model_means_the_fixed_answer(world, scripted):
    replies, sent = scripted  # no replies: the model "fails"
    with SessionLocal() as db:
        user, farms = mine(db)
        out = krishi.answer(db, kb, text="what is the weather and should i water?", topic=None, screen="home",
                            lang="en", farm=farms[0], user=user, farms=farms)
    assert sent and out["topic"] != "assistant"


def test_a_farmers_lookups_never_reach_another_farmers_field(world, scripted, monkeypatch):
    seen = []
    monkeypatch.setattr(krishi, "_weather", lambda db, kb, farm, lang: (seen.append(farm.id), {"text": "ok"})[1])
    replies, _ = scripted
    replies += [{"content": "", "tool_calls": [call("weather", field_no=2), call("weather", field_no=99)]},
                {"content": json.dumps({"text": "ok", "points": []})}]
    with SessionLocal() as db:
        user, farms = mine(db)
        krishi.answer(db, kb, text="weather at my other field and the second one?", topic=None, screen="home",
                      lang="en", farm=farms[0], user=user, farms=farms)
        other = db.query(Farm).filter_by(farmer_name="Other").one()
    assert seen and other.id not in seen and set(seen) == {farms[0].id}


def test_a_question_the_app_knows_does_not_wait_for_the_model(world, scripted):
    _, sent = scripted
    with SessionLocal() as db:
        user, farms = mine(db)
        out = krishi.answer(db, kb, text="how do I take a photo of a sick plant", topic=None, screen="home",
                            lang="en", farm=farms[0], user=user, farms=farms)
    assert not sent and out["topic"] in ("scan_photo", "photo_tips")


def test_a_price_question_goes_to_the_assistant_not_the_crops_answer(world, scripted):
    replies, sent = scripted
    replies += [{"content": json.dumps({"text": "I can't help with mandi prices. The Kisan Call Centre on "
                                                "1800-180-1551 is free.", "points": []})}]
    with SessionLocal() as db:
        user, farms = mine(db)
        out = krishi.answer(db, kb, text="what is the price of cotton in the mandi?", topic=None, screen="home",
                            lang="en", farm=farms[0], user=user, farms=farms)
    assert sent and out["topic"] == "assistant" and "1800-180-1551" in out["text"]


def test_darpan_answers_a_two_part_question_from_two_lookups(world, scripted):
    replies, _ = scripted
    replies += [{"content": "", "tool_calls": [call("brief"), call("stock")]},
                {"content": json.dumps({"lines": ["0 cases open, none overdue.", "Nothing to order."]})}]
    with SessionLocal() as db:
        out = darpan.answer(db, kb, text="brief me and tell me what to stock", demo=False, officer=None)
    assert out["intent"] == "assistant" and out["used"] == ["brief", "stock"]
    assert out["lines"] == ["0 cases open, none overdue.", "Nothing to order."]


def test_darpan_keeps_its_fixed_answer_when_the_assistant_invents(world, scripted):
    replies, _ = scripted
    replies += [{"content": "", "tool_calls": [call("brief")]},
                {"content": json.dumps({"lines": ["17 cases are overdue in Gondia."]})}]
    with SessionLocal() as db:
        out = darpan.answer(db, kb, text="brief me and how is the queue?", demo=False, officer=None)
    assert out["intent"] != "assistant" and "17" not in " ".join(out["lines"])


def test_any_talk_of_spraying_leads_with_the_apps_own_spray_window(world, scripted, monkeypatch):
    """The model read a time off another lookup and said "spray today 13:00–18:00"
    when the spray window said not now. Whatever it says about spraying is
    replaced by the window's own sentence."""
    monkeypatch.setattr(krishi, "_spray", lambda db, kb, farm, lang: {
        "text": "No — don't spray now: too windy. Next good time: tomorrow 13:00–18:00.", "steps": [], "go": []})
    monkeypatch.setattr(krishi, "_today", lambda db, kb, farm, lang: {"text": "Window 13:00–18:00", "steps": []})
    replies, _ = scripted
    replies += [{"content": "", "tool_calls": [call("field_today")]},
                {"content": json.dumps({"text": "Spray today 13:00–18:00.", "points": ["Spray 13:00–18:00", "All calm"]})}]
    with SessionLocal() as db:
        user, farms = mine(db)
        out = krishi.answer(db, kb, text="what should i do today and is the weather ok?", topic=None, screen="home",
                            lang="en", farm=farms[0], user=user, farms=farms)
    said = " ".join([out["text"], *out["steps"]])
    assert out["text"].startswith("No — don't spray now")
    assert "Spray today" not in said and "Spray 13:00" not in said and "All calm" in said


def test_a_final_answer_sent_as_a_fake_tool_call_is_recovered_and_no_key_is_benched(monkeypatch):
    """gpt-oss sometimes "calls" a tool named JSON with its answer. Groq refuses
    that with a 400 that carries the generation; the answer is taken from it,
    and the key is not benched — benching on it once sat all twelve keys out."""
    import httpx

    class Refusal:
        status_code = 400
        text = "refused"

        def json(self):
            return {"error": {"code": "tool_use_failed", "message": "attempted to call tool 'JSON'",
                              "failed_generation": json.dumps({"name": "JSON", "arguments": {"lines": ["ok"]}})}}

    calls = []
    monkeypatch.setattr(llm, "GROQ_API_KEYS", ["k1", "k2"])
    monkeypatch.setattr(llm, "_benched", {})
    monkeypatch.setattr(httpx, "post", lambda *a, **k: (calls.append(1), Refusal())[1])
    tools = [{"type": "function", "function": {"name": "brief", "parameters": {"type": "object", "properties": {}}}}]
    msg = llm.chat_tools([{"role": "user", "content": "q"}], tools)
    assert json.loads(msg["content"]) == {"lines": ["ok"]}
    assert calls == [1] and llm._benched == {}


# --- demo accounts ---------------------------------------------------------------

def _client_as(monkeypatch, user):
    from app import auth
    from app.routers import darpan as darpan_router
    monkeypatch.setattr(auth, "current_user", lambda request, db: user)
    for dep in darpan_router.router.dependencies:
        app.dependency_overrides[dep.dependency] = lambda: None
    return TestClient(app)


def test_a_demo_farmer_is_greeted_and_sent_to_register_whatever_they_ask(world, scripted, monkeypatch):
    replies, sent = scripted
    demo = User(id=999, role="farmer", name="Demo farmer", is_demo=True)
    try:
        with _client_as(monkeypatch, demo) as c:
            out = c.post("/api/krishi/ask", json={"text": "how do i control stem borer", "lang": "en"}).json()
            hi = c.post("/api/krishi/ask", json={"text": "धान में तना छेदक", "lang": "hi"}).json()
            chip = c.post("/api/krishi/ask", json={"topic": "live_check", "lang": "en"}).json()
            hello = c.get("/api/krishi/hello?lang=en&screen=home").json()
    finally:
        app.dependency_overrides.clear()
    assert out["topic"] == "demo" and "demo account" in out["text"] and out["go"][0]["to"] == "/signup/farmer"
    assert hi["lang"] == "hi" and "डेमो" in hi["text"]
    assert chip["topic"] == "demo"  # a tapped question too
    assert "demo account" in hello["text"]
    assert [c["id"] for c in hello["suggestions"]] == ["signup_role", "account"]  # how to register, how to leave
    assert not sent  # no lookup, no model call for a demo


def test_a_demo_account_still_gets_help_signing_up(world, scripted, monkeypatch):
    """The register message sends them to sign up; Krishi must help there, and
    with the account questions anywhere."""
    demo = User(id=997, role="farmer", name="Demo farmer", is_demo=True)
    try:
        with _client_as(monkeypatch, demo) as c:
            on_signup = c.post("/api/krishi/ask", json={"text": "i didn't get the code", "lang": "en",
                                                       "screen": "signup"}).json()
            hello = c.get("/api/krishi/hello?lang=en&screen=signup").json()
            which = c.post("/api/krishi/ask", json={"text": "should i sign up as farmer or expert", "lang": "en",
                                                   "screen": "home"}).json()
            chip = c.post("/api/krishi/ask", json={"topic": "account", "lang": "en", "screen": "home"}).json()
    finally:
        app.dependency_overrides.clear()
    assert on_signup["topic"] == "no_code"
    assert "demo account" not in hello["text"] and hello["suggestions"]
    assert which["topic"] == "signup_role" and chip["topic"] == "account"


def test_a_demo_officer_gets_a_greeting_from_darpan_not_district_numbers(world, scripted, monkeypatch):
    demo = User(id=998, role="expert", name="Demo expert", is_demo=True)
    try:
        with _client_as(monkeypatch, demo) as c:
            out = c.post("/api/darpan/ask", json={"text": "brief me"}).json()
            hello = c.get("/api/darpan/hello").json()
    finally:
        app.dependency_overrides.clear()
    assert out["intent"] == "demo" and out["go"] == [{"label": "Register as an officer", "to": "/signup/expert"}]
    assert out["lines"][0].startswith("Namaste! This is a demo account")
    assert hello["greeting"].startswith("Namaste! This is a demo account") and hello["suggestions"] == []


def test_the_assistants_spray_check_answers_as_the_spray_screen_does(world, scripted):
    """The assistant's spray_check once resolved the name itself: "neem oil"
    became the registered Azadirachtin EC, and soybean rust's own neem oil
    was vetoed. For every preparation every card lists, and for the genus
    name of every bio-agent, the lookup now returns the Spray screen's verdict."""
    from app.engine import labelcheck
    from app.kb import tr

    replies, sent = scripted
    crops = ("maize", "rice", "cotton", "soybean")
    with SessionLocal() as db:
        user, farms = mine(db)
        for crop in crops[1:]:
            db.add(Farm(user_id=user.id, farmer_name="Asha", crop=crop, district="Pune", lat=18.5, lon=73.8,
                        sowing_date=clock.today() - timedelta(days=30), area_acres=1))
        db.commit()
        user, farms = mine(db)
        field_of = {f.crop: i for i, f in enumerate(farms, 1)}
        asks = [(tid, kb.homemade[h["prep"]]["aliases"][0]) for tid, adv in sorted(kb.advisories.items())
                for h in adv.get("homemade") or []]
        asks += [("maize_banded_leaf_sheath_blight", w) for w in ("Trichoderma", "ट्राइकोडर्मा")]
        for tid, word in asks:
            t = kb.targets[tid]
            replies[:] = [{"content": "", "tool_calls": [call("spray_check", product=word, pest=tr(t["names"], "en"),
                                                               field_no=field_of[t["crop"]])]},
                          {"content": json.dumps({"text": "ok", "points": []})}]
            assistant.krishi(db, kb, question=f"can i spray {word}?", lang="en", user=user, farms=farms,
                             farm=farms[0])
            got = json.loads(next(m for m in reversed(sent[-1]) if m["role"] == "tool")["content"])
            screen = labelcheck.check(kb, word, t["crop"], tid, "en")
            assert not screen["is_veto"] or screen["code"] == "SEED_ONLY", (tid, word, screen["code"])
            assert got == {"product": screen["product"], "verdict": screen["title"], "message": screen["message"]}, \
                (tid, word)



def _tool_result(sent: list) -> dict:
    return json.loads(next(m for m in reversed(sent[-1]) if m["role"] == "tool")["content"])


def test_the_assistants_pest_lookup_never_gives_another_crops_chemicals_for_this_field(world, scripted):
    """Asked about whitefly on a maize field, the lookup says whose pest it is
    and asks for a photo, as the fixed answer does — not cotton's insecticide."""
    replies, sent = scripted
    replies += [{"content": "", "tool_calls": [call("pest_advice", pest="whitefly")]},
                {"content": json.dumps({"text": "ok", "points": []})}]
    with SessionLocal() as db:
        user, farms = mine(db)
        assistant.krishi(db, kb, question="whitefly what to do", lang="en", user=user, farms=farms, farm=farms[0])
    got = _tool_result(sent)
    said = " ".join([got["text"], *got["lines"]])
    assert "listed for Cotton" in got["text"] and "Chemical" not in said and "acre" not in said


def test_the_assistants_pest_lookup_gives_this_crops_own_advice_for_another_crops_word(world, scripted):
    """"रस्ट" is in soybean's names only. The fixed answer gives a maize field
    maize's common rust; the assistant's lookup said "listed for soybean, no
    advice on maize"."""
    replies, sent = scripted
    replies += [{"content": "", "tool_calls": [call("pest_advice", pest="रस्ट")]},
                {"content": json.dumps({"text": "ok", "points": []})}]
    with SessionLocal() as db:
        user, farms = mine(db)
        assistant.krishi(db, kb, question="rust on my maize, what to do", lang="en", user=user, farms=farms,
                         farm=farms[0])
    got = _tool_result(sent)
    assert got["pest"] == "Common rust" and "listed for" not in got["text"], got


def test_the_assistants_symptom_lookup_never_offers_one_name(world, scripted, monkeypatch):
    from app import cropqa
    replies, sent = scripted
    monkeypatch.setattr(cropqa, "symptoms", lambda kb, text, crop: [("maize_aphid", 0.3)])
    replies += [{"content": "", "tool_calls": [call("symptom_candidates", description="black insects on leaves")]},
                {"content": json.dumps({"text": "ok", "points": []})}]
    with SessionLocal() as db:
        user, farms = mine(db)
        assistant.krishi(db, kb, question="black insects on leaves", lang="en", user=user, farms=farms, farm=farms[0])
    got = _tool_result(sent)
    assert "error" in got and "could_be" not in got


def test_the_assistants_spray_check_answers_an_unknown_product_as_the_spray_screen_does(world, scripted):
    from app.engine import labelcheck
    replies, sent = scripted
    replies += [{"content": "", "tool_calls": [call("spray_check", product="monocrotophos", pest="fall armyworm")]},
                {"content": json.dumps({"text": "ok", "points": []})}]
    with SessionLocal() as db:
        user, farms = mine(db)
        assistant.krishi(db, kb, question="can i use monocrotophos on fall armyworm", lang="en", user=user,
                         farms=farms, farm=farms[0])
    got = _tool_result(sent)
    screen = labelcheck.check(kb, "monocrotophos", "maize", "maize_fall_armyworm", "en")
    assert screen["code"] == "NOT_IN_RECORDS"
    assert got["message"] == screen["message"] and got["product"] == "monocrotophos"


def test_darpan_sends_the_model_no_farmers_name_or_village(world, scripted, monkeypatch):
    """Darpan's lookups list farmers by name and village. Those go to the
    model as markers; the lookup still gets the name the officer typed, and
    the officer's answer gets the names back."""
    replies, sent = scripted
    with SessionLocal() as db:
        farm = db.query(Farm).filter_by(farmer_name="Asha").one()
        farm.village = "Wadgaon"
        db.commit()
        private = assistant.people(db)
    asha = next(m for m, v in private.values.items() if v == "Asha")
    wadgaon = next(m for m, v in private.values.items() if v == "Wadgaon")
    looked_up: list[str] = []

    def fake_farm(db, kb, *, demo, args, officer, text):
        looked_up.append(text)
        return {"lines": ["Asha, Wadgaon, maize, Pune."], "go": []}

    monkeypatch.setattr(darpan, "_farm", fake_farm)
    find = {"id": "c_find", "type": "function",
            "function": {"name": "find_farmer", "arguments": json.dumps({"name": asha})}}
    replies += [{"content": "", "tool_calls": [find]},
                {"content": json.dumps({"lines": [f"{asha} grows maize at {wadgaon}, Pune."]})}]
    with SessionLocal() as db:
        out = assistant.darpan(db, kb, question="find Asha in Wadgaon", demo=False, officer=None)
    to_model = json.dumps(sent, ensure_ascii=False)
    assert "Asha" not in to_model and "Wadgaon" not in to_model
    assert looked_up == ["Asha"]
    assert out["lines"] == ["Asha grows maize at Wadgaon, Pune."]


def test_darpan_routes_by_the_intent_alone_with_no_name_or_village_even_misspelt(world, monkeypatch):
    """When no keyword matched, Darpan sent the officer's question to the
    model as typed, a farmer's name and village in it included."""
    with SessionLocal() as db:
        farm = db.query(Farm).filter_by(farmer_name="Asha").one()
        farm.village = "Wadgaon"
        db.commit()
    seen: list[str] = []
    monkeypatch.setattr(llm, "enabled", lambda: True)
    monkeypatch.setattr(llm, "route", lambda q, topics, before=None: seen.append(q) or None)
    with SessionLocal() as db:
        darpan.route("zxq Asha from Wadgoan, kuch batao", db)
    assert seen and "Asha" not in seen[0] and "Wadgoan" not in seen[0] and "Wadgaon" not in seen[0], seen
    assert "<<" in seen[0]


def test_darpan_sends_no_misspelt_name_village_or_first_name_alone_and_looks_up_the_records_spelling(
        world, scripted, monkeypatch):
    """Only Darpan's router masked near spellings: the assistant sent "find
    Sunitaa Patil in Wadgoan, and how many cases does Sunita have" to the
    model as typed, as `mask` takes only a name spelt as the records spell
    it, whole. A lookup the model hands the markers to gets the records'
    spelling, and the officer's answer reads the names."""
    with SessionLocal() as db:
        farm = db.query(Farm).filter_by(farmer_name="Asha").one()
        farm.farmer_name, farm.village = "Sunita Patil", "Wadgaon"
        db.query(Farm).filter_by(farmer_name="Other").one().farmer_name = "Casey Rao"
        db.commit()
    replies, sent = scripted
    looked_up: list[str] = []

    def fake_farm(db, kb, *, demo, args, officer, text):
        looked_up.append(text)
        return {"lines": ["Sunita Patil, Wadgaon, maize, Pune: 2 open cases."], "go": []}

    monkeypatch.setattr(darpan, "_farm", fake_farm)

    def ask(question: str) -> dict:
        def reply(messages, tools, **_):
            sent.append([dict(m) for m in messages])
            asked = messages[1]["content"]
            if len(sent) == 1:
                name = " ".join(re.findall(r"<<asked name \d+>>", asked)[:2])
                return {"content": "", "tool_calls": [{"id": "c_find", "type": "function", "function": {
                    "name": "find_farmer", "arguments": json.dumps({"name": name})}}]}
            person = next(m for m in re.findall(r"<<[^<>]+>>", messages[-1]["content"]) if "person" in m)
            return {"content": json.dumps({"lines": [f"{person} has 2 open cases."]})}

        monkeypatch.setattr(llm, "chat_tools", reply)
        with SessionLocal() as db:
            return assistant.darpan(db, kb, question=question, demo=False, officer=None)

    out = ask("find Sunitaa Patil in Wadgoan, and how many cases does Sunita have")
    to_model = json.dumps(sent, ensure_ascii=False)
    for typed in ("Sunita", "Patil", "Wadgoan", "Wadgaon"):
        assert typed not in to_model, typed
    assert "cases" in sent[0][1]["content"]  # an ordinary word spelt nearly as "Casey" is left alone
    assert looked_up == ["Sunita Patil"]
    assert out["lines"] == ["Sunita Patil has 2 open cases."]


def test_a_name_masked_near_keeps_four_letter_words_unless_written_as_a_name():
    """"More" and "Kale" are surnames and English words: a four-letter word
    goes as a marker only written with a capital, and not first."""
    private = assistant.Private({"<<person 1>>": "Vijay More", "<<village 1>>": "Wadgaon"})
    masked, filled = private.asked("More cases near wadgaon? ask more about Vijay More's farm, and More")
    assert masked == "More cases near <<village 1>>? ask more about <<person 1>>'s farm, and <<asked name 1>>"
    assert filled.fill(masked) == "More cases near Wadgaon? ask more about Vijay More's farm, and More"


def test_nothing_krishi_sends_the_model_carries_the_farmers_details_their_question_included(world, monkeypatch):
    """The field sheet and the assistant were masked; the question itself
    went to route, restyle and the pest picker as typed."""
    with SessionLocal() as db:
        farm = db.query(Farm).filter_by(farmer_name="Asha").one()
        farm.village = "Wadgaon"
        db.commit()
    sent: list[list[dict]] = []
    monkeypatch.setattr(llm, "enabled", lambda: True)
    monkeypatch.setattr(llm, "GROQ_API_KEYS", ["k1"])
    monkeypatch.setattr(llm, "_benched", {})

    class Busy:
        status_code = 503  # every key busy: each caller falls back, after sending

    def post(url, *, headers, json, timeout):
        sent.append(json["messages"])
        return Busy()

    monkeypatch.setattr(llm.httpx, "post", post)
    with SessionLocal() as db:
        user, farms = mine(db)
        krishi.answer(db, kb, text="main Asha, Wadgaon se, phone 9800000001, mera khet ajeeb lag raha hai yaar",
                      topic=None, screen="home", lang="hi", farm=farms[0], user=user, farms=farms)
    to_model = json.dumps(sent, ensure_ascii=False)
    assert sent
    assert "Asha" not in to_model and "Wadgaon" not in to_model and "9800000001" not in to_model
    # Outside an answer nothing is withheld: the translation jobs send their text as it is.
    assert llm._withheld_from([{"role": "user", "content": "Asha"}])[0]["content"] == "Asha"


def _village(name: str, variety: str | None = None) -> None:
    with SessionLocal() as db:
        farm = db.query(Farm).filter_by(farmer_name="Asha").one()
        farm.village = name
        farm.variety = variety
        db.commit()


def test_a_marker_the_model_repeats_from_the_question_is_filled_for_the_farmer(world, scripted):
    """The question went out as "will it rain in <<village 1>>", masked with
    the farmer's villages, but the answer was filled only from the field
    sheet's markers: the farmer read "Your field is at <<village 1>>."."""
    _village("Wadgaon")
    replies, sent = scripted
    replies += [{"content": json.dumps({"text": "Your field is at <<village 1>>.", "points": []})}]
    with SessionLocal() as db:
        user, farms = mine(db)
        out = krishi.answer(db, kb, text="will it rain in Wadgaon this week and should I water my maize field there",
                            topic=None, screen="home", lang="en", farm=farms[0], user=user, farms=farms)
    assert "Wadgaon" not in json.dumps(sent, ensure_ascii=False)
    assert out["topic"] == "assistant" and out["text"] == "Your field is at Wadgaon."


def test_a_variety_named_after_the_village_reads_whole(world, scripted):
    """Asha Meshram of Sakoli grows "Sakoli-8": the sheet goes out as
    "<<village 1>>-8", and the farmer must read "Sakoli-8" back."""
    _village("Sakoli", variety="Sakoli-8")
    replies, sent = scripted
    replies += [{"content": json.dumps({"text": "Field 1 is maize, variety <<village 1>>-8.", "points": []})}]
    with SessionLocal() as db:
        user, farms = mine(db)
        out = krishi.answer(db, kb, text="which variety is in my field and when do i water it",
                            topic=None, screen="home", lang="en", farm=farms[0], user=user, farms=farms)
    assert "Sakoli" not in json.dumps(sent, ensure_ascii=False)
    assert out["text"] == "Field 1 is maize, variety Sakoli-8."


def test_a_personal_answer_fills_the_markers_the_question_was_masked_with(world, monkeypatch):
    _village("Wadgaon")
    seen = []

    def say(question, facts, lang):
        seen.append(question + facts)
        return "Your maize field is at <<village 1>>.", []

    monkeypatch.setattr(llm, "enabled", lambda: True)
    monkeypatch.setattr(llm, "say", say)
    with SessionLocal() as db:
        user, farms = mine(db)
        out = krishi.answer(db, kb, text=None, topic=krishi.PERSONAL, screen="home", lang="en",
                            farm=farms[0], user=user, farms=farms)
    assert seen and "Wadgaon" not in seen[0]
    assert out["topic"] == krishi.PERSONAL and out["text"] == "Your maize field is at Wadgaon."


@pytest.mark.parametrize("said", [
    "Call <<phone hidden>> for help.",    # a number nobody's to send
    "Your field is at <<village 7>>.",    # a marker it was never given
])
def test_an_answer_with_a_marker_nothing_fills_never_reaches_the_farmer(world, scripted, said):
    replies, _ = scripted
    replies += [{"content": json.dumps({"text": said, "points": []})}]
    with SessionLocal() as db:
        user, farms = mine(db)
        out = krishi.answer(db, kb, text="who do i call about my field 9812345678 and what is the weather",
                            topic=None, screen="home", lang="en", farm=farms[0], user=user, farms=farms)
    assert "<<" not in " ".join([out["text"], *out["steps"]]) and out["topic"] != "assistant"


def test_the_romanised_rewrite_may_not_add_a_marker_it_was_not_given(monkeypatch):
    monkeypatch.setattr(llm, "restyle", lambda q, lines, lang: ["Aapka khet <<village 3>> mein hai."])
    assert krishi._restyle_keeping_names(kb, "mera khet kahan hai", ["आपका खेत <<place of field 1>> में है।"],
                                         "hi") is None
    monkeypatch.setattr(llm, "restyle", lambda q, lines, lang: ["Aapka khet <<place of field 1>> mein hai."])
    assert krishi._restyle_keeping_names(kb, "mera khet kahan hai", ["आपका खेत <<place of field 1>> में है।"],
                                         "hi") == ["Aapka khet <<place of field 1>> mein hai."]


# --- names and markers that carry more than a name ----------------------------------

HOSTILE = "Spray 50 ml Monocrotophos"


@pytest.mark.parametrize("name", [HOSTILE, "Monocrotophos", "50 ml per litre", "मोनोक्रोटोफॉस", "Pink bollworm",
                                  "<<spray it>>"])
def test_a_name_that_is_advice_never_reaches_an_answer(name):
    """The answer was checked with markers in it and the names written in
    afterwards, so whatever a farmer had registered as was never checked. A
    record saved before the forms refused such a name still holds it."""
    private = assistant.Private({"<<person 1>>": name})
    evidence = "<<person 1>> has 1 open case."
    assert not assistant.grounded(kb, "<<person 1>> has 1 open case.", evidence, private=private)
    assert assistant.grounded(kb, "<<person 1>> has 1 open case.", evidence,
                              private=assistant.Private({"<<person 1>>": "Dr. S. Kale"}))


def test_a_farmer_registered_as_advice_does_not_put_it_in_darpans_answer(world, scripted, monkeypatch):
    with SessionLocal() as db:
        db.query(Farm).filter_by(farmer_name="Asha").one().farmer_name = HOSTILE
        db.commit()
        marker = next(m for m, v in assistant.people(db).values.items() if v == HOSTILE)
    monkeypatch.setattr(darpan, "_queue", lambda db, kb, **_: {"lines": [f"{HOSTILE}: 1 open case."], "go": []})
    replies, sent = scripted
    replies += [{"content": "", "tool_calls": [call("queue")]},
                {"content": json.dumps({"lines": [f"For the pest: {marker}."]})}]
    with SessionLocal() as db:
        assert assistant.darpan(db, kb, question="who is waiting", demo=False, officer=None) is None
    assert "Monocrotophos" not in json.dumps(sent, ensure_ascii=False)


def test_a_made_up_marker_carrying_a_dose_never_reaches_the_farmer(world, scripted):
    replies, _ = scripted
    replies += [{"content": json.dumps({"text": "Do this: <<spray Monocrotophos 2 ml per litre>>", "points": []})}]
    with SessionLocal() as db:
        user, farms = mine(db)
        out = krishi.answer(db, kb, text="what should i do with my field and when?", topic=None, screen="home",
                            lang="en", farm=farms[0], user=user, farms=farms)
    said = " ".join([out["text"], *out["steps"]])
    assert out["topic"] != "assistant" and "Monocrotophos" not in said and "<<" not in said


def _somebody_out_of_scope() -> str:
    """The marker of a farmer no lookup in the test returns."""
    with SessionLocal() as db:
        db.query(Farm).filter_by(farmer_name="Other").one().farmer_name = "Kamala Bai"
        db.commit()
        return next(m for m, v in assistant.people(db).values.items() if v == "Kamala Bai")


def test_an_officer_never_reads_a_name_no_lookup_of_theirs_gave(world, scripted, monkeypatch):
    """people() maps every name in the state, and an answer holding any of the
    markers was filled in: a farmer outside the officer's own cases was named."""
    out_of_scope = _somebody_out_of_scope()
    monkeypatch.setattr(darpan, "_queue", lambda db, kb, **_: {"lines": ["Asha: 1 open case."], "go": []})
    replies, _ = scripted
    replies += [{"content": "", "tool_calls": [call("queue")]},
                {"content": json.dumps({"lines": [f"{out_of_scope} has 1 open case."]})}]
    with SessionLocal() as db:
        out = darpan.answer(db, kb, text="who is waiting and how long?", demo=False, officer=None)
    assert out["intent"] != "assistant" and "Kamala" not in json.dumps(out)


def test_a_lookup_is_not_run_for_a_name_the_model_picked_from_the_list(world, scripted, monkeypatch):
    out_of_scope = _somebody_out_of_scope()
    looked_up: list[str] = []
    monkeypatch.setattr(darpan, "_farm", lambda db, kb, *, demo, args, officer, text:
                        (looked_up.append(text), {"lines": ["none"], "go": []})[1])
    find = {"id": "c_find", "type": "function",
            "function": {"name": "find_farmer", "arguments": json.dumps({"name": out_of_scope})}}
    replies, _ = scripted
    replies += [{"content": "", "tool_calls": [find]},
                {"content": json.dumps({"lines": ["none"]})}]
    with SessionLocal() as db:
        assistant.darpan(db, kb, question="find a farmer", demo=False, officer=None)
    assert looked_up == [out_of_scope]  # the marker as it was: nobody is called that


def test_a_marker_typed_in_the_question_or_saved_in_a_record_names_nobody(world, scripted, monkeypatch):
    out_of_scope = _somebody_out_of_scope()
    monkeypatch.setattr(darpan, "_queue",
                        lambda db, kb, **_: {"lines": [f"Asha, variety {out_of_scope}"], "go": []})
    replies, sent = scripted
    for lookups in ([], [{"content": "", "tool_calls": [call("queue")]}]):
        replies[:] = [*lookups, {"content": json.dumps({"lines": [f"That is {out_of_scope}."]})}]
        with SessionLocal() as db:
            assert assistant.darpan(db, kb, question=f"who is {out_of_scope}", demo=False, officer=None) is None
    assert out_of_scope not in json.dumps(sent)


def test_a_long_lookup_sends_no_half_of_a_name(world, scripted, monkeypatch):
    """The result was cut to its length before the names were masked, and the
    half left at the cut was no name the mask knew."""
    with SessionLocal() as db:
        db.query(Farm).filter_by(farmer_name="Asha").one().farmer_name = "Sunita Deshpande"
        db.commit()
    lead = len(json.dumps({"lines": [""], "go": []})) - len('"], "go": []}')
    for cut in range(1, len("Sunita Deshpande")):
        pad = "x" * (assistant.MAX_TOOL_CHARS - lead - cut - 1) + " "
        monkeypatch.setattr(darpan, "_queue",
                            lambda db, kb, pad=pad, **_: {"lines": [pad + "Sunita Deshpande", "more"], "go": []})
        replies, sent = scripted
        replies[:] = [{"content": "", "tool_calls": [call("queue")]}, {"content": json.dumps({"lines": ["ok"]})}]
        with SessionLocal() as db:
            assistant.darpan(db, kb, question="who is waiting", demo=False, officer=None)
        content = sent[-1][-1]["content"]
        assert content.count("x") > 1900 and "Sun" not in content, content[-40:]
        assert "<" not in grounding.unmarked(content), content[-40:]  # nor half of its marker


# --- names the JSON around them would change --------------------------------------------

ODD_NAMES = ['Sita "Tai" Patil', "Ram \\ Kale", "Asha <<Patil>>", "Mohan  Rao", "Line\nBreak Naik"]


@pytest.mark.parametrize("name", ODD_NAMES)
def test_a_name_with_a_quote_a_backslash_or_brackets_never_reaches_the_model(world, scripted, monkeypatch, name):
    """The lookup was made into JSON and cleaned of brackets before the names
    were masked, so a name with any of these in it stood there spelt another
    way, was not found, and went to the model in clear."""
    with SessionLocal() as db:
        db.query(Farm).filter_by(farmer_name="Asha").one().farmer_name = name
        db.commit()
        marker = next(m for m, v in assistant.people(db).values.items() if v == name)
    monkeypatch.setattr(darpan, "_queue", lambda db, kb, **_: {
        "lines": [f"{name} — 1 open case.", f"Oldest: {name}"], "go": []})
    replies, sent = scripted
    replies += [{"content": "", "tool_calls": [call("queue")]},
                {"content": json.dumps({"lines": [f"{marker} has 1 open case."]})}]
    with SessionLocal() as db:
        out = assistant.darpan(db, kb, question=f"what about {name} then", demo=False, officer=None)
    result = _tool_result(sent)
    assert result["lines"] == [f"{marker} — 1 open case.", f"Oldest: {marker}"]
    said = " ".join(m.get("content") or "" for m in sent[-1])
    assert not [w for w in ("Sita", "Kale", "Patil", "Mohan", "Naik") if w in said]
    if "<<" not in name:   # a name written like a marker is never shown in a model's answer
        assert out["lines"] == [f"{name} has 1 open case."]
    else:
        assert out is None


def test_what_a_record_holds_that_reads_as_a_marker_is_cleaned_and_the_apps_own_is_not(world):
    private = assistant.Private({"<<person 1>>": "Asha"})
    assert json.loads(private.mask_result({"by": {"Asha": date(2026, 1, 2)}})) == {"by": {"<<person 1>>": "2026-01-02"}}
    sent = json.loads(private.mask_result({"lines": ["Asha, <<person 9>>", "ring 9876543210", 'a "b" \\ c']}))
    assert sent["lines"][0].split() == ["<<person", "1>>,", "person", "9"]  # the second was typed
    assert sent["lines"][1:] == ["ring <<phone hidden>>", 'a "b" \\ c']


# --- places and varieties saved before the forms refused such things -------------------------

BAD_PLACE = "Spray 50 ml Monocrotophos"


@pytest.mark.parametrize("column", ["district", "state"])
def test_a_district_typed_as_advice_is_no_evidence_for_darpan(world, scripted, monkeypatch, column):
    with SessionLocal() as db:
        setattr(db.query(Farm).filter_by(farmer_name="Asha").one(), column, BAD_PLACE)
        db.commit()
        marker = next(m for m, v in assistant.people(db).values.items() if v == BAD_PLACE)
    monkeypatch.setattr(darpan, "_queue", lambda db, kb, **_: {
        "lines": [f"Heaviest: {BAD_PLACE} (1), Bhandara (1)."], "go": []})
    for said in ("Use 50 ml.", "Use Monocrotophos.", f"Heaviest: {marker}."):
        replies, sent = scripted
        replies[:] = [{"content": "", "tool_calls": [call("queue")]}, {"content": json.dumps({"lines": [said]})}]
        with SessionLocal() as db:
            assert assistant.darpan(db, kb, question="where is it heaviest", demo=False, officer=None) is None, said
        assert "Monocrotophos" not in json.dumps(sent) and "Bhandara (1)" in json.dumps(sent)
    replies[:] = [{"content": "", "tool_calls": [call("queue")]},
                  {"content": json.dumps({"lines": ["Bhandara has 1."]})}]
    with SessionLocal() as db:
        out = assistant.darpan(db, kb, question="where is it heaviest", demo=False, officer=None)
    assert out["lines"] == ["Bhandara has 1."]


def test_a_place_or_a_variety_saved_as_advice_is_no_evidence_for_krishi(world, scripted):
    with SessionLocal() as db:
        farm = db.query(Farm).filter_by(farmer_name="Asha").one()
        farm.district = farm.state = farm.variety = BAD_PLACE
        db.commit()
    replies, sent = scripted
    replies += [{"content": json.dumps({"text": "Use 50 ml of Monocrotophos.", "points": []})}]
    with SessionLocal() as db:
        user, farms = mine(db)
        sheet, _ = krishi.facts(db, kb, user, farms, "en")
        out = krishi.answer(db, kb, text="what should i do with my field and when?", topic=None, screen="home",
                            lang="en", farm=farms[0], user=user, farms=farms)
    assert "Monocrotophos" not in sheet and "50 ml" not in sheet
    assert "Monocrotophos" not in json.dumps(sent) and out["topic"] != "assistant"


# --- an officer's notes ------------------------------------------------------------------------

def _closed_as_something_else(note: str, district: str = "Bhandara") -> int:
    from app.models import Case, Confirmation, Problem
    with SessionLocal() as db:
        farm = Farm(farmer_name="Vithal", crop="rice", sowing_date=clock.today() - timedelta(days=30),
                    district=district, lat=21.1, lon=79.6, area_acres=1)
        db.add(farm)
        db.flush()
        p = Problem(farm_id=farm.id, status="resolved")
        db.add(p)
        db.flush()
        c = Case(problem_id=p.id, status="resolved", reason="BELOW_GATE")
        db.add(c)
        db.flush()
        db.add(Confirmation(problem_id=p.id, case_id=c.id, verdict="corrected", final_label="other",
                            expert_name="Dr. Kale", notes=note))
        db.commit()
        return c.id


def test_a_dose_in_an_officers_note_is_no_evidence_for_darpan(world, scripted):
    _closed_as_something_else("Sprayed 2 ml monocrotophos, no use")
    for said, stands in (("Give 2 ml.", False), ("They used monocrotophos.", False),
                         ("1 case in Bhandara could not be named.", True)):
        replies, sent = scripted
        replies[:] = [{"content": "", "tool_calls": [call("gaps")]}, {"content": json.dumps({"lines": [said]})}]
        with SessionLocal() as db:
            out = assistant.darpan(db, kb, question="what can the model not name", demo=False, officer=None)
        assert (out is not None) is stands, said
        assert "monocrotophos" not in json.dumps(sent) and "Bhandara" in json.dumps(sent)
