# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Krishi, the in-app helper: finds the right answer for how farmers actually
ask (English, Hindi, Marathi, and romanised Hinglish / Minglish), answers
from the farm's own data where the question is about today, and says so
instead of guessing when a question is outside the app."""

import pytest

from app import clock, config, krishi
from app.engine import agroweather
from app.i18n import LANGS
from app.models import Alert, Problem
from sqlalchemy import select
from app.db import SessionLocal
from tests.test_weather import NOW, bundle, humid, storm, world  # noqa: F401  (fixture)

# (question, screen the farmer is on, topic Krishi must pick; None = "I didn't understand")
CASES = [
    ("can i spray today", "weather", "spray_now"),
    ("spray kab karu", None, "spray_now"),
    ("फवारणी कधी करू", None, "spray_now"),
    ("क्या आज दवा छिड़क सकते हैं", None, "spray_now"),
    ("will it rain tomorrow", None, "weather_now"),
    ("aaj barish hogi kya", None, "weather_now"),
    ("पाऊस कधी येणार", None, "weather_now"),
    ("should i give water to my crop", None, "irrigate_now"),
    ("पाणी कधी द्यायचे", None, "irrigate_now"),
    ("how to check disease on leaf", None, "scan_photo"),
    ("पत्तों पर पीले धब्बे हैं क्या करूँ", None, "scan_photo"),
    ("पानांवर ठिपके आले आहेत", None, "scan_photo"),
    ("which medicine to spray for blast", None, "which_pesticide"),
    ("कौन सी दवा डालूँ", None, "which_pesticide"),
    ("how do i change language", None, "language"),
    ("bhasha kaise badle", None, "language"),
    ("what did the expert say", None, "my_cases"),
    ("expert ka jawab aaya kya", None, "my_cases"),
    ("how to add another farm", None, "switch_farm"),
    ("दुसरे शेत जोडायचे आहे", None, "switch_farm"),
    ("what is the bell icon", None, "notices"),
    ("how to get notifications on phone", None, "notifications"),
    ("where do i enter trap count", None, "traps"),
    ("what does 80% sure mean", "result", "confidence"),
    ("why is it asking me question", "result", "doubt_question"),
    ("how long will expert take", "result", "expert_wait"),
    ("why chemical hidden", "result", "advice_ladder"),
    ("is this pesticide safe", "spray", "never_safe"),
    ("check my pesticide bottle", None, "spray_check"),
    ("video call", None, "live_check"),
    ("कापूस पिकासाठी चालते का", None, "crop_support"),
    ("i didn't get the otp", "login", "no_code"),
    ("code nahi aaya", "login", "no_code"),
    ("why email not sms", "signup", "signup_email"),
    ("i am agriculture officer which account", "signup", "signup_role"),
    ("what is soil health card", None, "soil_card"),
    ("कौन सा रोग आ सकता है", None, "risks_now"),
    ("आज काय करायचे", None, "today"),
    ("how old is my crop", None, "my_farm"),
    ("who can see my data", None, "privacy"),
    ("app not opening no internet", None, "offline"),
    ("urea kitna dalna", None, "fertilizer"),
    ("what is the price of onion in market", None, "not_app"),
    ("namaste", None, "greeting"),
    ("asdf qwerty", None, None),
    # a farmer describing a sick crop wants to find out what it is — not the forecast
    ("mere harvest pe konsi bimari lag gayi h mujhe pata nhi chal raha", None, "diagnose_problem"),
    ("mere harvest ko shayd roots rot huyi hai", None, "diagnose_problem"),
    ("mai bohot confused hu apne harvest ko leke", None, "diagnose_problem"),
    ("I checked its not maydis leaf blight, I feel its root rot", None, "diagnose_problem"),
    ("which pests could come this week", None, "risks_now"),
]


def test_knowledge_base_is_complete():
    assert krishi.validate(krishi.load()) == []


@pytest.mark.parametrize(("question", "screen", "want"), CASES)
def test_finds_the_right_topic(question, screen, want):
    ranked = krishi.index().rank(question, screen)
    got = ranked[0][0] if ranked and ranked[0][1] >= krishi.MATCH_MIN else None
    assert got == want, ranked[:3]


@pytest.fixture()
def krishi_world(world, monkeypatch):  # noqa: F811
    c, _ = world
    monkeypatch.setattr(clock, "now", lambda: NOW)
    # Offline and repeatable: no live translator or language model in tests
    # (a test that wants one patches it in itself).
    from app import llm, voice

    def offline(*a, **k):
        raise RuntimeError("no network in tests")
    monkeypatch.setattr(voice, "translate", offline)
    monkeypatch.setattr(llm, "_chat", lambda *a, **k: None)
    return c


def test_hello_offers_questions_for_the_screen(krishi_world):
    c = krishi_world
    h = c.get("/api/krishi/hello?lang=mr&screen=weather").json()
    assert h["text"].startswith("नमस्कार") and [s["id"] for s in h["suggestions"]][:2] == ["spray_now", "irrigate_now"]
    for lang in LANGS:  # every language has its greeting and chips
        h = c.get(f"/api/krishi/hello?lang={lang}&screen=home").json()
        assert h["text"] and len(h["suggestions"]) == 4 and all(s["text"] for s in h["suggestions"])


def test_authored_answer_with_a_button(krishi_world):
    r = krishi_world.post("/api/krishi/ask", json={"text": "पत्तों पर पीले धब्बे हैं क्या करूँ", "lang": "hi",
                                                   "screen": "home"}).json()
    assert r["topic"] == "scan_photo" and "जाँच" in r["text"] and r["go"] == [{"to": "/app/scan", "label": "जाँच खोलें"}]
    assert r["suggestions"] and all(s["id"] != "scan_photo" for s in r["suggestions"])


def test_chip_tap_answers_that_topic(krishi_world):
    r = krishi_world.post("/api/krishi/ask", json={"topic": "photo_tips", "lang": "en"}).json()
    assert r["topic"] == "photo_tips" and len(r["steps"]) == 4


def test_spray_now_answers_from_the_forecast(krishi_world, monkeypatch):
    b = bundle(hour=lambda t, row: (storm(t, row), humid(t, row)))
    monkeypatch.setattr(agroweather, "bundle", lambda lat, lon: b)
    r = krishi_world.post("/api/krishi/ask", json={"text": "can I spray now", "lang": "en", "farm_id": 1}).json()
    assert r["topic"] == "spray_now" and r["text"].startswith(("No", "You can", "Yes"))
    assert any("Spray check" in s for s in r["steps"]) and r["go"][0]["to"] == "/app/weather"


def test_weather_and_today_from_the_farm(krishi_world, monkeypatch):
    b = bundle(hour=humid)
    monkeypatch.setattr(agroweather, "bundle", lambda lat, lon: b)
    c = krishi_world
    with SessionLocal() as db:
        db.add(Alert(farm_id=1, target="rice_blast", trigger="weather", level="high", reason={"en": "x"},
                     tasks={"en": ["Look at 10 leaves for eye-shaped spots"]}, issued_on=NOW.date()))
        db.commit()
    w = c.post("/api/krishi/ask", json={"text": "पाऊस कधी येणार", "lang": "mr", "farm_id": 1}).json()
    assert w["topic"] == "weather_now" and "°C" in w["text"] and "आर्द्रता" in w["text"]
    t = c.post("/api/krishi/ask", json={"topic": "today", "lang": "en", "farm_id": 1}).json()
    assert t["text"].startswith("Today for your Rice") and any("eye-shaped" in s for s in t["steps"])


def test_cases_and_farm_answers(krishi_world):
    c = krishi_world
    none = c.post("/api/krishi/ask", json={"topic": "my_cases", "lang": "en", "farm_id": 1}).json()
    assert "haven't reported" in none["text"]
    with SessionLocal() as db:
        db.add(Problem(farm_id=1, target="rice_blast", status="open"))
        db.commit()
    some = c.post("/api/krishi/ask", json={"topic": "my_cases", "lang": "en", "farm_id": 1}).json()
    assert some["steps"] and "Rice blast" in some["steps"][0]
    f = c.post("/api/krishi/ask", json={"topic": "my_farm", "lang": "en", "farm_id": 1}).json()
    assert "Age: 80 days" in f["text"] and "Bhandara" in f["text"] and "Rice" in f["text"]


def test_live_answer_needs_a_farm_the_caller_may_open(krishi_world, monkeypatch):
    c = krishi_world
    r = c.post("/api/krishi/ask", json={"topic": "spray_now", "lang": "en"}).json()
    assert "Open one of your fields" in r["text"]
    monkeypatch.setattr(config, "AUTH_ENFORCE", True)  # signed out: farm 1 is not theirs
    r = c.post("/api/krishi/ask", json={"topic": "my_farm", "lang": "en", "farm_id": 1}).json()
    assert "Open one of your fields" in r["text"] and "Bhandara" not in r["text"]


def test_says_so_instead_of_guessing(krishi_world):
    r = krishi_world.post("/api/krishi/ask", json={"text": "asdf qwerty", "lang": "en", "screen": "spray"}).json()
    assert r["topic"] is None and "1800-180-1551" in r["text"] and r["suggestions"][0]["id"] == "spray_check"


def test_never_names_a_pesticide():
    """Authored answers point to the photo check and Spray check; none recommends a product."""
    import re

    products = re.compile(r"mancozeb|tricyclazole|imidacloprid|chlorpyrifos|carbendazim|propiconazole", re.I)
    for t in krishi.load()["topics"]:
        for lang, text in t.get("answer", {}).items():
            if t["id"] != "spray_check":  # 'for example Mancozeb' shows what to type, not what to buy
                assert not products.search(text), (t["id"], lang)


# --------------------------------------------------------------------------
# Krishi as a personal assistant: the farmer's own details, and only theirs
# --------------------------------------------------------------------------

def test_a_number_that_is_not_in_the_farmer_s_own_rows_is_refused():
    from app.kb import get_kb
    kb = get_kb()
    sheet = "Field 1: Rice, 3.0 acres, sown 01 Jul 2026, 80 days ago."
    assert krishi.grounded(kb, "You have 3.0 acres of rice, sown 80 days ago.", sheet)
    assert krishi.grounded(kb, "You have 3 acres of rice.", sheet)         # same number, said plainly
    assert krishi.grounded(kb, "Sown on 1 July 2026.", sheet)              # "1" for "01"
    assert not krishi.grounded(kb, "You have 5 acres of rice.", sheet)     # invented area
    assert not krishi.grounded(kb, "It was sown 45 days ago.", sheet)      # invented age
    assert krishi.grounded(kb, "Your rice is doing well.", sheet)          # no numbers to check


def test_a_personal_answer_may_not_add_a_pesticide_or_a_disease():
    """The personal answer's check used to compare numbers only, so
    "Spray imidacloprid in field 1" passed against a sheet that names no
    pesticide, and so did a diagnosis the farmer's rows do not hold."""
    from app.kb import get_kb
    kb = get_kb()
    sheet = "Field 1: Rice, 3.0 acres. Field 1 problem: Rice blast — waiting for an expert."
    assert not krishi.grounded(kb, "Spray imidacloprid in field 1.", sheet)
    assert not krishi.grounded(kb, "Your rice has brown spot.", sheet)
    assert krishi.grounded(kb, "Field 1 has rice blast, waiting for an expert.", sheet)


def test_the_facts_sheet_holds_only_the_signed_in_farmer_s_fields(monkeypatch):
    """The boundary that matters: Krishi builds its answer from the rows of the
    user it was handed, so another farmer's field cannot appear in it."""
    from datetime import timedelta

    from app.db import Base, SessionLocal, engine
    from app.kb import get_kb
    from app.models import Farm, FarmerProfile, User

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        mine = User(name="Sunita", role="farmer", email="sunita@example.com", phone="9800000001")
        theirs = User(name="Ramesh", role="farmer", email="ramesh@example.com", phone="9800000002")
        db.add_all([mine, theirs])
        db.flush()
        db.add_all([
            FarmerProfile(user_id=mine.id, district="Bhandara", village="Pauni",
                          consent_at=NOW, total_land_acres=3),
            Farm(user_id=mine.id, farmer_name="Sunita", crop="rice", sowing_date=NOW.date() - timedelta(days=80),
                 district="Bhandara", village="Pauni", lat=21.17, lon=79.65, area_acres=2, lang="mr"),
            Farm(user_id=theirs.id, farmer_name="Ramesh", crop="cotton", sowing_date=NOW.date() - timedelta(days=40),
                 district="Yavatmal", village="Ner", lat=20.4, lon=78.1, area_acres=9, lang="mr"),
        ])
        db.commit()
        mine_farms = list(db.scalars(select(Farm).where(Farm.user_id == mine.id)).all())
        sheet, private = krishi.facts(db, get_kb(), db.get(User, mine.id), mine_farms, "en")

    assert "<<name>>" in sheet and "2.0 acres" in sheet
    for own in ("Sunita", "sunita@example.com", "9800000001", "Pauni"):
        assert own not in sheet, f"the farmer's {own} would be sent to the model"
    assert private.fill("<<name>> of <<place of field 1>>") == "Sunita of Pauni, Bhandara"
    for leak in ("Ramesh", "Yavatmal", "Ner", "9.0 acres", "ramesh@example.com", "9800000002"):
        assert leak not in sheet and leak not in private.values.values(), f"another farmer's {leak} reached the answer"


def test_no_personal_answer_without_a_signed_in_farmer():
    from app.kb import get_kb
    from app.db import SessionLocal

    with SessionLocal() as db:
        assert krishi.facts(db, get_kb(), None, [], "en")[0] == ""
        assert krishi._personal(db, get_kb(), None, [], "how much land do I have", "en", "home") is None


def test_a_machine_language_question_is_also_read_in_english(monkeypatch):
    """Malayalam 'how old is my crop' matched nothing on its own words and the
    model was down: Krishi said it didn't understand. Scored on the words and
    their English translation together, it finds the farm answer offline."""
    from app import cache, voice
    q = "എന്റെ വിളയുടെ പ്രായം എത്ര?"
    monkeypatch.setattr(cache, "get_json", lambda key: None)
    monkeypatch.setattr(cache, "set_json", lambda *a, **k: None)
    monkeypatch.setattr(voice, "translate", lambda text, s, t: "What is the age of my crop?")
    fused = krishi._fused_rank(krishi.index(), q, "ml", "home")
    assert fused[0][0] == "my_farm" and fused[0][1] >= krishi.CONFIDENT

    def down(*a):
        raise RuntimeError("translator down")
    monkeypatch.setattr(voice, "translate", down)
    assert krishi._fused_rank(krishi.index(), q, "ml", "home") == []  # the native score stands alone


def test_every_groq_key_down_means_no_model_not_an_error(monkeypatch):
    """All keys limited or down: None, so Krishi uses its own matcher; the keys
    that failed sit out instead of costing every question its timeout."""
    from app import llm
    monkeypatch.setattr(llm, "GROQ_API_KEYS", ["g1", "g2"])
    monkeypatch.setattr(llm, "_benched", {})
    calls: list[str] = []
    monkeypatch.setattr(llm, "_groq", lambda m, *, key, **k: calls.append(key) or None)
    assert llm._chat([{"role": "user", "content": "q"}], max_tokens=10, temperature=0) is None
    assert sorted(calls) == ["g1", "g2"]
    calls.clear()
    assert llm._chat([{"role": "user", "content": "q"}], max_tokens=10, temperature=0) is None
    assert calls == []  # both sit out now
    assert all(k not in ("g1", "g2") for k in llm._benched)  # tracked by hash, never by raw key


def test_krishi_answers_in_the_language_the_farmer_wrote(krishi_world, monkeypatch):
    """The app's language is a default, not a lock: English typed with the app
    in Bengali gets English; romanised Hindi gets romanised Hindi (numbers
    kept); an Indian script gets that language."""
    from app import llm
    c = krishi_world
    en = c.post("/api/krishi/ask", json={"text": "how do I check a sick plant", "lang": "bn", "screen": "home"}).json()
    assert en["lang"] == "en" and en["text"].startswith("Tap Scan")
    ta = c.post("/api/krishi/ask", json={"text": "பயிரின் புகைப்படம் எப்படி எடுப்பது", "lang": "en"}).json()
    assert ta["lang"] == "ta"

    monkeypatch.setattr(llm, "restyle", lambda q, lines, lang: [f"roman:{x}" for x in lines])
    hi = c.post("/api/krishi/ask", json={"text": "bimar paudhe ki jaanch kaise karu", "lang": "en",
                                         "screen": "home"}).json()
    assert hi["lang"] == "hi" and hi["text"].startswith("roman:") and "जाँच" in hi["speak"]


def test_a_restyle_that_changes_a_number_is_refused(monkeypatch):
    from app import llm
    monkeypatch.setattr(llm, "_chat", lambda *a, **k: '{"lines": ["aaj 30 degree hai"]}')
    assert llm.restyle("aaj weather kya h", ["अभी 28°C है"], "hi") is None
    monkeypatch.setattr(llm, "_chat", lambda *a, **k: '{"lines": ["abhi 28°C hai"]}')
    assert llm.restyle("aaj weather kya h", ["अभी 28°C है"], "hi") == ["abhi 28°C hai"]



def test_groq_keys_take_turns_and_a_limited_one_steps_aside(monkeypatch):
    from app import llm
    monkeypatch.setattr(llm, "GROQ_API_KEYS", ["k1", "k2", "k3"])
    monkeypatch.setattr(llm, "_benched", {})
    used: list[str] = []

    def groq(m, *, key, **k):
        used.append(key)
        return None if key == "k2" else "ok"  # k2 has hit its limit
    monkeypatch.setattr(llm, "_groq", groq)
    for _ in range(4):
        assert llm._chat([{"role": "user", "content": "q"}], max_tokens=5, temperature=0) == "ok"
    assert set(used) == {"k1", "k2", "k3"} and used.count("k2") == 1  # tried once, then sat out



def test_a_follow_up_is_read_with_the_question_before_it(krishi_world, monkeypatch):
    """ "nhi ye nhi h" alone means nothing; after a list of likely diseases it
    means "then find out what my crop has". The router gets the chat so far."""
    from app import llm
    seen: list[str | None] = []
    monkeypatch.setattr(llm, "route", lambda q, topics, before=None: seen.append(before) or "diagnose_problem")
    r = krishi_world.post("/api/krishi/ask", json={"text": "nhi ye nhi h", "lang": "hi", "farm_id": 1,
                                                   "prev_text": "mere harvest pe konsi bimari lag gayi",
                                                   "prev_topic": "risks_now"}).json()
    assert r["topic"] == "diagnose_problem"
    assert seen and "risks_now" in seen[0] and "konsi bimari" in seen[0]


def test_a_romanised_answer_keeps_disease_names_exact(monkeypatch):
    """The rewrite into English letters never touches a pest or disease name:
    each is held out and put back as its English name."""
    from app import llm
    from app.kb import get_kb
    kb = get_kb()
    hi_name = next(t["names"]["hi"] for k, t in kb.targets.items() if k == "maize_maydis_leaf_blight")
    lines = ["अभी मौसम इनके पक्ष में है:", f"{hi_name} — अधिक जोखिम"]

    def rewrite(messages, **k):  # a model that would mangle the name if it could see it
        body = messages[1]["content"].split("Answer lines:\n", 1)[1].splitlines()
        return '{"lines": ["Abhi weather inke favour mein hai:", "' + body[1].split(" — ")[0] + ' — high risk"]}'
    monkeypatch.setattr(llm, "_chat", rewrite)
    out = krishi._restyle_keeping_names(kb, "kaunsi bimari aa sakti hai", lines, "hi")
    assert out and out[1].startswith("Maydis leaf blight") and hi_name not in out[1]


class _Status:
    """A Groq reply with only a status code: a refusal, no body worth reading."""

    def __init__(self, code: int):
        self.status_code = code
        self.text = ""

    def json(self):
        return {"error": {"message": "refused"}}


@pytest.mark.parametrize("code", [400, 404, 413, 422])
def test_a_request_groq_refuses_benches_no_key(monkeypatch, code):
    """A prompt too long, or one Groq will not take, is refused the same way by
    every key: it is given up after one try, and no key sits out for it. It
    used to bench all twelve keys in one call and silence Krishi and Darpan
    for everyone for a minute."""
    import httpx
    from app import llm
    monkeypatch.setattr(llm, "GROQ_API_KEYS", ["k1", "k2", "k3"])
    monkeypatch.setattr(llm, "_benched", {})
    calls: list[int] = []
    monkeypatch.setattr(httpx, "post", lambda *a, **k: (calls.append(1), _Status(code))[1])
    assert llm._chat([{"role": "user", "content": "q"}], max_tokens=5, temperature=0) is None
    assert calls == [1] and llm._benched == {}
    calls.clear()
    tools = [{"type": "function", "function": {"name": "brief", "parameters": {"type": "object", "properties": {}}}}]
    if code != 400:  # a 400 from the tool loop has its own recovery, tested in test_assistant
        assert llm.chat_tools([{"role": "user", "content": "q"}], tools) is None
        assert calls == [1] and llm._benched == {}


@pytest.mark.parametrize("code", [401, 429, 500, 503])
def test_a_key_that_is_limited_or_down_steps_aside_and_the_next_is_tried(monkeypatch, code):
    import httpx
    from app import llm
    monkeypatch.setattr(llm, "GROQ_API_KEYS", ["k1", "k2"])
    monkeypatch.setattr(llm, "_benched", {})
    calls: list[int] = []
    monkeypatch.setattr(httpx, "post", lambda *a, **k: (calls.append(1), _Status(code))[1])
    assert llm._chat([{"role": "user", "content": "q"}], max_tokens=5, temperature=0) is None
    assert len(calls) == 2 and len(llm._benched) == 2


def test_a_hung_model_service_is_given_up_for_everybody(monkeypatch):
    """Silence from two keys is the service and not a key: the other ten are
    not each waited out, and the next question does not ask at all."""
    import httpx
    from app import llm
    monkeypatch.setattr(llm, "GROQ_API_KEYS", [f"k{i}" for i in range(12)])
    monkeypatch.setattr(llm, "_benched", {})
    monkeypatch.setattr(llm, "_down_until", 0.0)
    calls: list[int] = []

    def hang(*a, **k):
        calls.append(1)
        raise httpx.ConnectTimeout("silence")
    monkeypatch.setattr(httpx, "post", hang)
    ask = [{"role": "user", "content": "q"}]
    assert llm._chat(ask, max_tokens=5, temperature=0) is None
    assert len(calls) == llm.SILENT_KEYS and not llm.enabled() and llm.configured()
    assert llm._chat(ask, max_tokens=5, temperature=0) is None
    assert len(calls) == llm.SILENT_KEYS


def test_every_call_in_a_question_shares_one_allowance_of_time(monkeypatch):
    from app import llm
    monkeypatch.setattr(llm, "GROQ_API_KEYS", ["k1"])
    monkeypatch.setattr(llm, "_benched", {})
    monkeypatch.setattr(llm, "_down_until", 0.0)
    given: list[float] = []
    monkeypatch.setattr(llm, "_groq", lambda m, *, timeout, **k: given.append(timeout) or "ok")
    with llm.one_question(3):
        assert llm._chat([], max_tokens=5, temperature=0) == "ok"
        with llm.one_question(60):          # opened again inside: the first one's time still runs
            assert llm._chat([], max_tokens=5, temperature=0) == "ok"
    assert all(t <= 3 for t in given)
    with llm.one_question(0.1):
        assert llm._chat([], max_tokens=5, temperature=0) is None


def test_no_database_connection_is_held_while_the_model_is_asked():
    from sqlalchemy import text
    from app.db import SessionLocal, lending, let_go
    with SessionLocal() as db, lending(db):
        db.execute(text("select 1"))
        assert db.in_transaction()
        let_go()
        assert not db.in_transaction()
