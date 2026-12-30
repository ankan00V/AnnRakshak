# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Krishi and Darpan answer questions about pests and diseases from the
advisories (app.cropqa), and stay out of the way of questions about the app.

Every answer here is the knowledge base's own words in a template, so the
tests check two things: that the right pest is found from the way people
actually ask, and that nothing reaches the farmer that the advisory does not
say — no chemical in an organic answer, no diagnosis from a description.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import clock
from app import cropqa, darpan, geo, krishi
from app.db import Base, SessionLocal, engine
from app.engine import advisory, labelcheck
from app.kb import get_kb, tr
from app.main import app
from app.models import Alert, Farm, Problem

kb = get_kb()


def ask(text: str, lang: str = "en", farm=None, topic=None) -> dict:
    return krishi.answer(None, kb, text=text, topic=topic, screen="home", lang=lang, farm=farm)


@pytest.mark.parametrize("lang, text, target", [
    ("en", "how do i control stem borer in rice organically", "rice_yellow_stem_borer"),
    ("en", "what is rice blast", "rice_blast"),
    ("hi", "धान में तना छेदक का जैविक उपाय", "rice_yellow_stem_borer"),
    ("mr", "कापसावरील पांढरी माशी कशी नियंत्रित करावी", "cotton_whitefly"),
    ("hi", "कपास में गुलाबी सुंडी", "cotton_pink_bollworm"),
    ("hi", "dhan me tana chhedak ka ilaj", "rice_yellow_stem_borer"),
    ("en", "fall armyworm maize what to spray", "maize_fall_armyworm"),
    ("en", "blast", "rice_blast"),
    ("en", "brown spot rice what to do", "rice_brown_spot"),
])
def test_a_named_pest_is_found_however_it_is_asked(lang, text, target):
    out = ask(text, lang)
    assert out["topic"].startswith(f"crop:{target}:"), (text, out["topic"])


def test_an_organic_answer_names_no_chemical_and_shows_every_level():
    out = ask("how do i control stem borer in rice organically")
    adv = advisory.compose(kb, "rice_yellow_stem_borer", "en")
    said = " ".join([out["text"], *out["steps"]])
    for r in adv["ladder"]:
        if r["tier"] == "chemical":
            assert r["product"] not in said
    assert adv["organic"][0]["product"] in said          # registered by CIB&RC
    assert "Agniastra" in said and "not a registered pesticide" in said  # natural farming, labelled
    assert any("Trichogramma" in s for s in out["steps"])  # the PAU step, sourced


def test_what_to_do_puts_the_chemical_last_with_the_spray_check():
    """"What can I spray" asks what to do, not for the chemical alone: the
    field and biological steps come first, the chemical last."""
    out = ask("what can I spray on cotton whitefly")
    steps = out["steps"]
    chem = next(i for i, s in enumerate(steps) if s.startswith("Chemical"))
    assert any("Spray check" in s for s in steps[chem:])
    assert out["text"].startswith("What to do about Whitefly")
    assert steps[0].startswith("In the field") and chem > 0


def test_a_description_lists_candidates_and_never_diagnoses():
    """Krishi cannot tell a disease from words. A description gets the problems
    whose signs read like it, each with its signs, and a photo to decide."""
    out = ask("my rice leaves have brown spots with grey centres")
    assert out["topic"].endswith(":symptoms")
    names = {tr(kb.targets[t]["names"], "en") for t in ("rice_blast", "rice_brown_spot")}
    assert all(any(s.startswith(n) for s in out["steps"]) for n in names)
    assert "photo" in out["steps"][-1].lower()
    said = " ".join(out["steps"])
    for p in kb.pesticides.values():
        assert p["name"] not in said  # no product for a problem nobody has named


@pytest.mark.parametrize("text", ["leaf spot", "stem borer"])
def test_a_name_on_more_than_one_crop_asks_which(text):
    assert ask(text)["topic"] == "crop:need_crop"


def test_the_farmers_own_crop_settles_an_ambiguous_name():
    farm = Farm(farmer_name="x", crop="maize", sowing_date=clock.today() - timedelta(days=30), district="Pune",
                lat=18.5, lon=73.8, area_acres=2)
    assert ask("stem borer", farm=farm)["topic"].startswith("crop:maize_stem_borer:")


def test_a_product_question_gets_the_registers_verdict():
    out = ask("can i use mancozeb on rice blast")
    ing = kb.match_pesticide("mancozeb")
    assert out["steps"] == [labelcheck.check(kb, ing, "rice", "rice_blast", "en")["message"]]
    assert out["go"][0]["to"] == "/app/spray"


def test_a_recipe_is_the_preparations_own_with_its_label():
    out = ask("how to make neemastra")
    prep = kb.homemade["neemastra"]
    assert out["topic"] == "prep:neemastra"
    assert prep["recipe"]["en"][0] in out["steps"]
    assert any("not a registered pesticide" in s for s in out["steps"])
    assert any(prep["recipe_source"] in s for s in out["steps"])


def test_a_chip_opens_the_same_pest_another_way():
    first = ask("what is rice blast")
    chip = next(c for c in first["suggestions"] if c["id"].endswith(":organic"))
    again = ask("", topic=chip["id"])
    assert again["topic"] == "crop:rice_blast:organic" and again["steps"]


@pytest.mark.parametrize("text, topic", [
    ("how do I take a photo of a sick plant", "scan_photo"),
    ("will it rain tomorrow", "weather_now"),
    ("how does the app work", "what_is_app"),
])
def test_questions_about_the_app_still_get_the_apps_answers(text, topic):
    assert ask(text)["topic"] == topic


def test_neem_inside_a_preparation_name_is_not_a_product():
    assert labelcheck.named(kb, cropqa.product_named(kb, "neemastra for whitefly")) == ([], "neemastra")
    assert kb.match_pesticide(cropqa.product_named(kb, "can i use mancozeb")) == kb.match_pesticide("mancozeb")
    # The longer name wins: "neem oil" is the preparation, not the "neem" EC in it.
    assert labelcheck.named(kb, cropqa.product_named(kb, "can i spray neem oil"))[1] == "neem_oil"
    assert cropqa.prep_named(kb, "निंबोळी तेल फवारू शकतो का") == "neem_oil"
    assert cropqa.prep_named(kb, "निंबोळी अर्क कसा बनवायचा") == "nske_5"


def _card_asks():
    """Every home preparation every card lists, as a farmer would name it."""
    return [(tid, h["prep"]) for tid, adv in sorted(kb.advisories.items())
            for h in adv.get("homemade") or []]


@pytest.mark.parametrize("tid, prep", _card_asks())
def test_krishi_answers_a_preparation_the_card_lists_as_the_spray_screen_does(tid, prep):
    """Krishi read "neem oil" as the registered Azadirachtin EC and told a
    farmer not to spray it on soybean rust, whose card gives neem oil; on
    brown planthopper it said "no objection" to the EC. Asked about any
    preparation a card lists, Krishi now gives the Spray screen's own answer."""
    t = kb.targets[tid]
    word = kb.homemade[prep]["aliases"][0]
    for lang in ("en", "mr"):
        screen = labelcheck.check(kb, word, t["crop"], tid, lang)
        assert screen["code"] == "HOMEMADE_LISTED" and not screen["is_veto"], (tid, prep)
        out = cropqa.product_answer(kb, cropqa.product_named(kb, f"can i spray {word}"), tid, lang)
        assert out["steps"] == [screen["message"]], (tid, prep, lang, out["steps"])
        assert screen["product"] in out["text"]
    # And from the question itself, when it names the pest.
    q = f"can i spray {word} on {tr(t['names'], 'en')} {tr(kb.crops[t['crop']]['names'], 'en')}"
    out = cropqa.answer(kb, q, "en")
    assert out["topic"] == f"crop:{tid}:product", (q, out["topic"])
    assert out["steps"] == [labelcheck.check(kb, word, t["crop"], tid, "en")["message"]], q


def test_krishi_no_longer_vetoes_neem_oil_on_soybean_rust():
    out = cropqa.answer(kb, "can I spray neem oil on Soybean rust", "en")
    assert out["topic"] == "crop:soybean_rust:product"
    assert out["steps"][0].startswith("This is made at home") and "Neem oil" in out["text"]
    bph = cropqa.answer(kb, "can i spray neem oil on rice brown planthopper", "en")
    assert "Azadirachtin" not in bph["text"] and bph["steps"][0].startswith("This is made at home")


# --- Darpan -------------------------------------------------------------------

@pytest.fixture()
def officer_world(monkeypatch):
    monkeypatch.setattr(geo, "locate", lambda state, district, village=None, **_: {"lat": 21.17, "lon": 79.65})
    Base.metadata.drop_all(bind=engine)
    with TestClient(app):
        with SessionLocal() as db:
            for i, district in enumerate(("Bhandara", "Bhandara", "Gondia")):
                db.add(Farm(farmer_name=f"F{i}", crop="rice", sowing_date=clock.today() - timedelta(days=50),
                            district=district, village=f"V{i}", lat=21.17, lon=79.65, area_acres=2, is_demo=True))
            db.commit()
            farms = db.query(Farm).all()
            now = clock.now()
            for f, days in ((farms[0], 1), (farms[1], 2), (farms[0], 9)):
                db.add(Problem(farm_id=f.id, target="rice_blast", status="open", opened_at=now - timedelta(days=days)))
            db.add(Alert(farm_id=farms[2].id, target="rice_blast", trigger="weather", level="high", reason={},
                         tasks={"en": ["Check the leaves"]}, issued_on=clock.today()))
            db.commit()
        yield


def test_darpan_answers_a_named_disease_with_its_own_counts(officer_world):
    with SessionLocal() as db:
        out = darpan.answer(db, kb, text="blast in bhandara", demo=True, officer=None)
    assert out["intent"] == "pest"
    text = " ".join(out["lines"])
    assert out["lines"][0].startswith("In Bhandara: Rice blast")
    assert "Reported: 2 this week against 1 the week before — up." in text
    assert "Gondia" not in text  # the alert there is outside the district asked about
    assert any(g["to"].startswith("/officer/advisories?target=rice_blast") for g in out["go"])


def test_darpan_says_what_to_advise_organic_first(officer_world):
    with SessionLocal() as db:
        out = darpan.answer(db, kb, text="करपा", demo=True, officer=None)
    lines = out["lines"]
    organic = next(i for i, l in enumerate(lines) if l.startswith("Registered organic"))
    chem = next(i for i, l in enumerate(lines) if l.startswith("Chemical"))
    assert organic < chem


def test_darpan_asks_which_crop_for_a_name_on_two(officer_world):
    with SessionLocal() as db:
        out = darpan.answer(db, kb, text="stem borer", demo=True, officer=None)
    assert out["intent"] == "pest" and "Which crop" in out["lines"][0]


# --- amounts for the farmer's own field ----------------------------------------

def test_every_cure_gives_the_amount_for_the_farmers_field():
    """The standard dose and the same thing for this field. The only ones left
    per unit are a cotton seed treatment (cotton has no single seed rate: a
    hybrid pouch to 4 kg an acre), a seedling root dip, and a seed product whose
    dose is the printed label's."""
    without = []
    for tid in kb.advisories:
        a = advisory.compose(kb, tid, "en", 2.0)
        for x in [*a["organic"], *[r for r in a["ladder"] if r["tier"] == "chemical"], *a["homemade"]]:
            if not x.get("for_field"):
                without.append((tid, x.get("use"), x.get("dose")))
    assert all(tid.startswith("cotton_") and use == "seed" or use in ("root_dip",) or "label" in (dose or "")
               for tid, use, dose in without), without
    assert len(without) <= 6  # soybean charcoal rot's ipconazole + metalaxyl seed dose is the label's too


def test_field_amounts_scale_with_the_field_and_keep_the_standard_dose():
    one = advisory.compose(kb, "rice_yellow_stem_borer", "en", 1.0)
    three = advisory.compose(kb, "rice_yellow_stem_borer", "en", 3.0)
    agni1 = next(h for h in one["homemade"] if h["prep"] == "agniastra")
    agni3 = next(h for h in three["homemade"] if h["prep"] == "agniastra")
    assert agni1["dose"] == agni3["dose"] and "6 to 8 litres in 200 litres" in agni1["dose"]
    assert "6–8 litres in 200 litres of water" in agni1["for_field"]
    assert "18–24 litres in 600 litres of water" in agni3["for_field"]
    gran = next(r for r in three["ladder"] if r.get("ingredient") == "chlorantraniliprole_0_4gr")
    assert "12 kg" in gran["for_field"]


def test_a_seed_treatment_is_worked_out_for_the_whole_sowing():
    a = advisory.compose(kb, "rice_blast", "en", 2.5)
    seed = next(o for o in a["organic"] if o["use"] == "seed")
    assert seed["dose"] == "10 g per kg of seed."
    assert "about 20 kg of seed, so 200 g (at 8 kg of seed an acre)" in seed["for_field"]


def test_krishi_gives_the_field_amount_when_a_field_is_open():
    farm = Farm(farmer_name="x", crop="maize", sowing_date=clock.today() - timedelta(days=30), district="Pune",
                lat=18.5, lon=73.8, area_acres=3)
    out = ask("how to control fall armyworm", farm=farm)
    reg = next(s for s in out["steps"] if s.startswith("Registered organic"))
    assert "6.3 ml per litre of water. For your 3 acre field: about 3.8 litres in 600 litres of water." in reg
    recipe = ask("how to make agniastra", farm=farm)
    assert any("For your 3 acre field: 18–24 litres in 600 litres of water" in s for s in recipe["steps"])


# --- every language Krishi claims ----------------------------------------------

def test_odia_is_read_as_odia():
    assert krishi.register("ଧାନରେ କାଣ୍ଡ ଛେଦକ", "en") == ("od", False)


def test_a_pest_named_in_its_own_language_is_found_through_the_word_endings():
    """"தண்டு துளைப்பதை" is how a Tamil question says the name the memory has
    as "மஞ்சள் தண்டுத் துளைப்பான்": the endings change the last letters."""
    assert cropqa._same_word("தண்டு", "தண்டுத்") and cropqa._same_word("துளைப்பதை", "துளைப்பான்")
    assert not cropqa._same_word("white", "whitefly")
    hits = cropqa.find(kb, "நெல்லில் மஞ்சள் தண்டு துளைப்பதை எப்படி கட்டுப்படுத்துவது")
    assert hits and hits[0][0] == "rice_yellow_stem_borer"


def test_a_split_english_name_is_still_the_name():
    assert cropqa.find(kb, "white fly on cotton")[0][0] == "cotton_whitefly"


@pytest.mark.parametrize("lang, text, english", [
    ("bn", "ধানের মাজরা পোকা জৈব উপায়ে কীভাবে দমন করব?", "How can rice stem borer be controlled biologically?"),
    ("od", "ଚାଉଳରେ ଥିବା କାଣ୍ଡ ଛେଦକକୁ ଜୈବିକ ଉପାୟରେ ମୁଁ କିପରି ନିୟନ୍ତ୍ରଣ କରିପାରିବି?",
     "How can I control stem borer in rice organically?"),
    ("pa", "ਨਰਮੇ ਵਿੱਚ ਚਿੱਟੀ ਮੱਖੀ, ਮੈਨੂੰ ਕੀ ਛਿੜਕਾਅ ਕਰਨਾ ਚਾਹੀਦਾ ਹੈ?", "White fly in cotton, what should I spray?"),
])
def test_a_question_in_another_language_is_answered_in_it(monkeypatch, lang, text, english):
    """Names and cues are written in English, Hindi and Marathi; a question in
    any other language is also read in English, and answered in its own."""
    from app import cache
    monkeypatch.setattr(cache, "get_json", lambda key: None)
    monkeypatch.setattr(cache, "set_json", lambda *a, **k: None)
    monkeypatch.setattr(krishi.voice, "translate", lambda t, s, d: english)
    out = ask(text, lang)
    assert out["topic"].startswith("crop:") and out["lang"] == lang
    # The heading is in the farmer's script, and so is the field step's own
    # label; the pesticide lines follow the reviewed-only rule
    # (test_pesticide_lines_in_a_machine_language_are_reviewed_or_english).
    letters = [c for c in out["text"] if c.isalpha()]
    assert sum(not c.isascii() for c in letters) / len(letters) > 0.6, out["text"]
    assert not out["steps"][0][0].isascii(), out["steps"][0]


@pytest.mark.parametrize("lang", ["bn", "ta", "te", "kn", "ml", "gu", "pa", "od"])
def test_a_dose_unit_reads_in_order_in_every_language(lang):
    """"3 g per litre of water" is put together as the number and then this
    fragment: the fragment must name the unit, in the language's letters."""
    for unit in ("g", "ml"):
        frag = tr(advisory.UNIT_WORDS[unit], lang)
        assert frag != advisory.UNIT_WORDS[unit]["en"] and not any(c.isascii() and c.isalpha() for c in frag)


# --- the way farmers really ask (the gap review's reproductions) ----------------

def field(crop: str, acres: float = 2.5) -> Farm:
    return Farm(farmer_name="x", crop=crop, sowing_date=clock.today() - timedelta(days=40), district="Pune",
                lat=18.5, lon=73.8, area_acres=acres, state="Maharashtra")


CHEMICAL_WORDS = ("Chemical", "रसायन")


@pytest.mark.parametrize("crop, lang, text, target", [
    ("rice", "hi", "blast ki dawa kya hai", "rice_blast"),
    ("rice", "mr", "करपा साठी औषध काय आहे", "rice_blast"),
    ("rice", "mr", "करपा वर उपाय काय आहे", "rice_blast"),
    ("cotton", "hi", "गुलाबी सुंडी का उपाय क्या है", "cotton_pink_bollworm"),
    ("cotton", "en", "what is the best spray for pink bollworm", "cotton_pink_bollworm"),
    ("cotton", "en", "what is the medicine for whitefly", "cotton_whitefly"),
])
def test_asking_for_the_remedy_gets_what_to_do_not_what_it_looks_like(crop, lang, text, target):
    """"Dawa kya hai" / "उपाय काय आहे" is the commonest way to ask what to do.
    It used to get the symptoms (the identify answer) and no remedy at all."""
    out = ask(text, lang, farm=field(crop))
    assert out["topic"] == f"crop:{target}:control", (text, out["topic"])
    assert any(s.startswith(CHEMICAL_WORDS) for s in out["steps"])


@pytest.mark.parametrize("text, how", [
    ("what is the chemical for blast", "chemical"),
    ("what is the organic treatment for blast", "organic"),
    ("what is rice blast", "identify"),
    ("blast ke lakshan kya hai", "identify"),
])
def test_what_is_still_means_identify_when_nothing_asks_for_a_remedy(text, how):
    assert ask(text, farm=field("rice"))["topic"] == f"crop:rice_blast:{how}"


@pytest.mark.parametrize("crop, lang, text, target", [
    ("cotton", "mr", "गुलाबी बोंडअळीसाठी फवारणी कोणती", "cotton_pink_bollworm"),
    ("cotton", "hi", "सफेद मक्खी के लिए कौन सी दवा", "cotton_whitefly"),
    ("cotton", "en", "which spray for whitefly", "cotton_whitefly"),
    ("cotton", "mr", "पांढऱ्या माशीवर काय फवारावे", "cotton_whitefly"),
])
def test_a_spray_or_medicine_question_still_gets_the_ipm_ladder_in_order(crop, lang, text, target):
    """"Spray", "दवा" and "फवारणी" ask what to do: the cultural and biological
    steps first, the chemical last, as PS 26131 asks. Only "chemical" /
    "रासायनिक" asks for the chemical alone."""
    out = ask(text, lang, farm=field(crop))
    assert out["topic"] == f"crop:{target}:control", out["topic"]
    chem = next(i for i, s in enumerate(out["steps"]) if s.startswith(CHEMICAL_WORDS))
    assert chem >= 2  # a field step and an organic step come before it


@pytest.mark.parametrize("crop, lang, text, theirs", [
    ("soybean", "en", "whitefly", "cotton_whitefly"),
    ("rice", "en", "white fly", "cotton_whitefly"),
    ("soybean", "mr", "पांढरी माशी", "cotton_whitefly"),
    ("soybean", "en", "tudtude", "rice_brown_planthopper"),
    ("soybean", "en", "mahu", "maize_aphid"),
    ("rice", "en", "what to do for pink bollworm", "cotton_pink_bollworm"),
    ("maize", "en", "black arm on stem", "cotton_bacterial_blight"),
    ("cotton", "en", "downy mildew", "maize_downy_mildew"),
])
def test_another_crops_pest_is_never_answered_with_its_chemicals_for_this_field(crop, lang, text, theirs):
    """A soybean farmer typing "whitefly" was told how many ml of a cotton
    insecticide to buy for their own acreage, which the Spray check then
    vetoed on soybean. Now: whose pest it is, and a photo."""
    out = ask(text, lang, farm=field(crop))
    assert out["topic"].endswith(":other_crop"), (text, out["topic"])
    said = " ".join([out["text"], *out["steps"]])
    assert not any(w in said for w in CHEMICAL_WORDS) and "2.5" not in said
    assert any(c["id"] == f"crop:{theirs}:control" for c in out["suggestions"])
    # The chip opens that crop's advice, without this field's amounts.
    opened = ask("", lang, farm=field(crop), topic=f"crop:{theirs}:control")
    assert opened["steps"] and not any("For your" in s or "आपके" in s or "तुमच्या" in s for s in opened["steps"])


@pytest.mark.parametrize("crop, lang, text, target", [
    ("maize", "hi", "मक्का में डाउनी मिल्ड्यू", "maize_downy_mildew"),
    ("maize", "mr", "डाउनी मिल्ड्यू", "maize_downy_mildew"),
    ("rice", "hi", "डाउनी मिल्ड्यू का इलाज", "rice_downy_mildew"),
    ("maize", "hi", "रस्ट का इलाज", "maize_common_rust"),
    ("maize", "mr", "रस्ट", "maize_common_rust"),
    ("maize", "en", "spodoptera", "maize_fall_armyworm"),
    ("soybean", "en", "spodoptera", "soybean_tobacco_caterpillar"),
])
def test_another_crops_word_for_a_problem_this_crop_has_too_gets_this_crops_advice(crop, lang, text, target):
    """"डाउनी मिल्ड्यू" and "रस्ट" are in soybean's Hindi and Marathi names
    only. On a maize field they were answered "listed for soybean, the app
    has no advice for it on maize", though maize has both of its own."""
    out = ask(text, lang, farm=field(crop))
    assert out["topic"] == f"crop:{target}:control", (text, out["topic"])


@pytest.mark.parametrize("crop, lang, text", [
    ("cotton", "hi", "रस्ट का इलाज"),
    ("rice", "mr", "रस्ट"),
    ("cotton", "hi", "पोटैशियम की कमी"),
])
def test_a_problem_this_crop_does_not_have_is_still_said_to_be_another_crops(crop, lang, text):
    out = ask(text, lang, farm=field(crop))
    assert out["topic"].endswith(":other_crop"), (text, out["topic"])


@pytest.mark.parametrize("crop, lang, text", [
    ("rice", "hi", "पोटैशियम कितना डालें"),
    ("cotton", "mr", "पोटॅशियम किती द्यावे"),
])
def test_a_word_a_name_only_glosses_is_not_the_name(crop, lang, text):
    """"पोटाश (पोटैशियम) की कमी": the bracket glosses potash, so "पोटैशियम"
    alone — a fertiliser question — is not soybean's potassium shortage."""
    out = ask(text, lang, farm=field(crop))
    assert not (out.get("topic") or "").startswith("crop:soybean_potassium_deficiency"), out.get("topic")


def test_spodoptera_with_no_crop_asks_which():
    assert ask("spodoptera")["topic"] == "crop:need_crop"


def test_a_crop_named_in_the_question_with_another_crops_pest_says_whose_it_is():
    assert ask("whiteflies on soybean")["topic"] == "crop:cotton_whitefly:other_crop"


def test_wilting_is_a_description_not_cottons_wilt():
    out = ask("my plants are wilting", farm=field("rice"))
    assert not (out.get("topic") or "").startswith("crop:cotton_wilt")


@pytest.mark.parametrize("crop, text, target", [
    ("cotton", "karpa", "cotton_bacterial_blight"),
    ("maize", "makyavar karpa", "maize_turcicum_leaf_blight"),
    ("rice", "kapsavar karpa", "cotton_bacterial_blight"),
    (None, "karpa", "rice_blast"),
    (None, "करपा", "rice_blast"),
])
def test_karpa_is_the_blight_of_the_crop_it_is_on(crop, text, target):
    """करपा (blight) is in a name on every crop; in Latin letters it used to be
    rice blast whatever the crop."""
    out = ask(text, "mr", farm=field(crop) if crop else None)
    assert out["topic"].startswith(f"crop:{target}:"), (text, out["topic"])


@pytest.mark.parametrize("crop, lang, text, targets", [
    ("maize", "en", "armyworm", {"maize_fall_armyworm"}),
    ("maize", "en", "how to control armyworm", {"maize_fall_armyworm"}),
    ("cotton", "en", "bollworm", {"cotton_pink_bollworm", "cotton_american_bollworm"}),
    ("cotton", "en", "how to control bollworm", {"cotton_pink_bollworm", "cotton_american_bollworm"}),
    ("cotton", "en", "aphid", {"cotton_aphid"}),
    (None, "en", "aphids on maize", {"maize_aphid"}),
    ("rice", "en", "planthopper", {"rice_brown_planthopper"}),
    ("rice", "en", "BPH", {"rice_brown_planthopper"}),
    ("rice", "en", "hopper burn", {"rice_brown_planthopper"}),
    ("rice", "en", "smut", {"rice_false_smut"}),
    ("soybean", "en", "semilooper", {"soybean_tobacco_caterpillar"}),
    ("soybean", "en", "tobacco caterpillar", {"soybean_tobacco_caterpillar"}),
    ("cotton", "mr", "बोंडअळी", {"cotton_pink_bollworm", "cotton_american_bollworm"}),
    ("cotton", "hi", "सुंडी", {"cotton_pink_bollworm", "cotton_american_bollworm"}),
    ("rice", "mr", "खोडकिड्यासाठी काय करावे", {"rice_yellow_stem_borer", "rice_white_stem_borer"}),
    ("rice", "mr", "खोडकिडा", {"rice_yellow_stem_borer", "rice_white_stem_borer"}),
    ("rice", "mr", "तुडतुडे", {"rice_brown_planthopper"}),
    ("cotton", "mr", "पांढऱ्या माशीवर काय फवारावे", {"cotton_whitefly"}),
    ("cotton", "hi", "सफेद मक्खियों का इलाज", {"cotton_whitefly"}),
])
def test_everyday_english_names_and_inflected_marathi_are_understood_offline(crop, lang, text, targets):
    """With no language model these all got "Sorry, I didn't understand"."""
    out = ask(text, lang, farm=field(crop) if crop else None)
    assert out["topic"] and out["topic"].split(":")[1] in targets, (text, out["topic"])


def test_american_bollworm_is_not_also_the_pink_one():
    assert cropqa.find(kb, "American bollworm", "cotton") == [("cotton_american_bollworm", 1.0)]


@pytest.mark.parametrize("crop, text", [
    ("cotton", "leaves twisted after weedicide spray"),
    ("soybean", "tiny white insects on leaves"),
    ("rice", "red leaves"),
    ("soybean", "sesame seed spots on leaves"),
    ("maize", "black spots on stem"),
    ("rice", "brown spots on rice leaves"),
    ("cotton", "leaves turning red"),
    ("rice", "leaves drying from the tip"),
    ("soybean", "yellow patches on leaves"),
    ("cotton", "sticky leaves with black coating"),
    ("rice", "dead heart in the plants"),
    ("maize", "holes in the leaves and sawdust in the whorl"),
])
def test_a_description_never_names_exactly_one_problem(crop, text, monkeypatch):
    """One name under "many look alike" reads as a diagnosis from words. A
    description gets two or more candidates, or none and a photo. The signs
    are made to give one candidate only, as they did for "leaves twisted
    after weedicide spray": most of these phrases match several, and would
    pass whether or not a lone candidate is named."""
    signs = cropqa.symptoms
    monkeypatch.setattr(cropqa, "symptoms", lambda kb, text, crop: signs(kb, text, crop)[:1])
    out = ask(text, farm=field(crop))
    topic = out.get("topic") or ""
    if topic.endswith(":symptoms"):
        names = [s for s in out["steps"][:-1]]
        assert len(names) >= 2, (text, names)
        assert len(out["suggestions"]) >= 2
    elif topic == "crop:need_photo":
        assert not out["suggestions"] and "photo" in out["text"].lower()
    else:
        # Anything else is an app topic or nothing; never one problem's advice,
        # which is a diagnosis from words however it is worded.
        assert not topic.startswith("crop:") and not topic.startswith("prep:"), (text, topic)


@pytest.mark.parametrize("crop, lang, text", [
    ("rice", "en", "my plants are wilting"),
    ("cotton", "en", "leaves twisted after weedicide spray"),
    ("soybean", "hi", "पौधे मुरझा रहे हैं"),
])
def test_a_plant_described_with_no_model_is_sent_to_a_photo_not_misunderstood(crop, lang, text):
    """With no language model these got "Sorry, I didn't understand": the
    words matched no sign, so nothing named anything. They were understood;
    only a photo can say which problem it is. Hindi's "मुरझा" (wilting) used
    to be no sign at all; it now reads against the signs, which list two."""
    out = ask(text, lang, farm=field(crop))
    topic = out["topic"] or ""
    assert topic == "crop:need_photo" or (topic.endswith(":symptoms") and len(out["suggestions"]) >= 2), (
        text, topic)


@pytest.mark.parametrize("text", ["the weather is drying", "सब सूख रहा है"])
def test_words_about_no_plant_are_not_sent_to_a_photo(text):
    """Only a plant described goes to the photo: "drying" said of the weather
    stays with the app's own topics."""
    assert cropqa.answer(kb, text, "en", field("rice")) is None


def test_a_lone_candidate_is_not_named():
    out = cropqa._symptoms_or_photo(kb, "x", ["cotton_leaf_reddening"], "en")
    assert out["topic"] == "crop:need_photo" and "Leaf reddening" not in out["text"]


@pytest.mark.parametrize("text, code", [
    ("can I use monocrotophos on whitefly", "NOT_IN_RECORDS"),   # banned, and not in the KB
    ("can I use Confidor on whitefly", "NOT_IN_RECORDS"),         # a trade name
    ("can I use Xyzgold on whitefly", "NOT_IN_RECORDS"),          # a word nobody knows
    ("is mancozeb good for whitefly", "WRONG_CLASS"),             # no cue word, a fungicide on an insect
    ("which spray for whitefly, can I use acetamiprid", None),
    ("can I use mancozeb on leaf reddening", "WRONG_CLASS"),      # a disorder: crashed before
])
def test_a_product_question_gets_the_spray_checks_verdict_whatever_the_product(text, code):
    """"Can I use X on Y" once dropped an unknown product, or one asked without
    a cue word, and printed the full ladder with a different chemical — read
    as a yes. Krishi and the Spray check now give the same answer."""
    out = ask(text, farm=field("cotton"))
    tid = out["topic"].split(":")[1]
    assert out["topic"].endswith(":product"), (text, out["topic"])
    asked = cropqa.product_asked(kb, text)
    screen = labelcheck.check(kb, asked, "cotton", tid, "en")
    assert out["steps"][0] == screen["message"]
    assert code is None or screen["code"] == code, screen["code"]
    assert not any(s.startswith("Chemical") for s in out["steps"])


def test_an_unknown_product_keeps_the_farmers_spelling():
    out = ask("can I use 2,4-D on whitefly", farm=field("cotton"))
    assert "2,4-D" in out["text"]


@pytest.mark.parametrize("text", ["can i spray now", "can i use it on whitefly", "can I spray today on cotton",
                                  "पांढऱ्या माशीवर काय फवारू शकतो"])
def test_a_question_with_no_product_is_not_a_product_question(text):
    out = cropqa.answer(kb, text, "en", field("cotton")) or {}
    assert not (out.get("topic") or "").endswith(":product") and out.get("topic") != "crop:product"


@pytest.mark.parametrize("crop, lang, text, target", [
    ("cotton", "en", "should I spray in the evening for whitefly", "cotton_whitefly"),
    ("rice", "en", "can I spray after rain on blast", "rice_blast"),
    ("cotton", "en", "can we spray during flowering against pink bollworm", "cotton_pink_bollworm"),
    ("rice", "en", "can I spray twice for blast", "rice_blast"),
    ("rice", "en", "can I spray 2 times for blast", "rice_blast"),
    ("cotton", "en", "can I use water for whitefly", "cotton_whitefly"),
    ("cotton", "en", "can I use urea for whitefly", "cotton_whitefly"),
    ("cotton", "en", "can I use drone for whitefly", "cotton_whitefly"),
    ("cotton", "en", "can I use the app for whitefly", "cotton_whitefly"),
    ("cotton", "hi", "kya hum sham ko chhidak sakte safed makhi par", "cotton_whitefly"),
    ("cotton", "hi", "safed makhi par subah chhidak sakte", "cotton_whitefly"),
    ("cotton", "hi", "सफेद मक्खी पर शाम को छिड़क सकते", "cotton_whitefly"),
    ("cotton", "hi", "सफेद मक्खी पर ड्रोन से छिड़क सकते", "cotton_whitefly"),
    ("cotton", "mr", "पांढऱ्या माशीवर संध्याकाळी फवारू शकतो", "cotton_whitefly"),
    ("cotton", "mr", "पांढऱ्या माशीवर पावसानंतर फवारू शकतो", "cotton_whitefly"),
    ("cotton", "mr", "pandhri mashi var sandhyakali favaru shakto", "cotton_whitefly"),
])
def test_asking_when_or_how_to_spray_gets_the_ladder_not_a_check_on_a_made_up_product(crop, lang, text, target):
    """"Should I spray in the evening for whitefly" was answered "Spray check:
    in evening ... I do not have a record of this product", and "sham ko
    chhidak sakte" with "ko" as the product. A time, a method or a tool is
    not a product: the farmer gets what to do, safest first."""
    out = ask(text, lang, farm=field(crop))
    assert out["topic"] == f"crop:{target}:control", (text, out["topic"])


@pytest.mark.parametrize("crop, lang, text, target, step", [
    ("cotton", "en", "can I use pheromone trap for pink bollworm", "cotton_pink_bollworm", "trap"),
    ("rice", "en", "can I use trichogramma for stem borer", "rice_yellow_stem_borer", "Trichogramma"),
    ("cotton", "hi", "गुलाबी सुंडी के लिए फेरोमोन ट्रैप इस्तेमाल कर सकते", "cotton_pink_bollworm", None),
    ("rice", "hi", "धान के तना छेदक पर ट्राइकोग्रामा इस्तेमाल कर सकते", "rice_yellow_stem_borer", None),
    ("cotton", "mr", "गुलाबी बोंडअळीसाठी कामगंध सापळे वापरू शकतो", "cotton_pink_bollworm", None),
    ("cotton", "mr", "गुलाबी बोंडअळीसाठी ट्रायकोग्रामा वापरू शकतो", "cotton_pink_bollworm", None),
])
def test_a_step_the_ladder_gives_is_never_answered_ask_an_expert(crop, lang, text, target, step):
    """The pink bollworm ladder gives pheromone traps and the stem borer one
    Trichogramma cards; asked "can I use" them, Krishi said it had no record
    and to ask an expert, against its own advice and the IPM order."""
    out = ask(text, lang, farm=field(crop))
    assert out["topic"] == f"crop:{target}:control", (text, out["topic"])
    said = " ".join([out["text"], *out["steps"]])
    assert "do not have a record" not in said and "रिकॉर्ड" not in said
    assert step is None or step.lower() in said.lower()


@pytest.mark.parametrize("lang, text, asked", [
    ("en", "can I use Xyzgold on whitefly", "Xyzgold"),
    ("en", "can I use xyz gold 25 ec on whitefly", "xyz gold 25 ec"),
    ("hi", "safed makhi par xyzgold ko chhidak sakte", "xyzgold"),
    ("hi", "kya hum xyzgold chhidak sakte safed makhi par", "xyzgold"),
    ("mr", "पांढऱ्या माशीवर झायगोल्ड फवारू शकतो", "झायगोल्ड"),
])
def test_a_product_nobody_has_a_record_of_still_gets_the_spray_checks_verdict(lang, text, asked):
    out = ask(text, lang, farm=field("cotton"))
    assert out["topic"] == "crop:cotton_whitefly:product", (text, out["topic"])
    assert cropqa.product_asked(kb, text) == asked
    assert out["steps"][0] == labelcheck.check(kb, asked, "cotton", "cotton_whitefly", lang)["message"]


@pytest.mark.parametrize("crop, lang, text, wanted", [
    ("cotton", "en", "after spraying imidacloprid my cotton leaves turned red", "symptoms"),
    ("cotton", "en", "I sprayed chlorpyrifos last week, now the leaves are yellow with spots", "symptoms"),
    ("rice", "hi", "mancozeb spray kiya phir bhi patte par dhabbe", "photo"),
    ("rice", "en", "I already used tricyclazole for blast, what else can I do", "crop:rice_blast:control"),
    ("cotton", "en", "whitefly is still there after spraying imidacloprid, what to do", "crop:cotton_whitefly:control"),
    ("cotton", "hi", "कपास पर इमिडाक्लोप्रिड छिड़का फिर भी सफेद मक्खी है", "crop:cotton_whitefly:control"),
    ("cotton", "mr", "इमिडाक्लोप्रिड फवारले तरीही पांढरी माशी आहे", "crop:cotton_whitefly:control"),
])
def test_a_product_already_used_is_not_taken_for_a_spray_check(crop, lang, text, wanted):
    """Any product named, with no "can I use", became the question: "after
    spraying imidacloprid my cotton leaves turned red" got "which pest do you
    want to use imidacloprid for?", and "I already used tricyclazole for
    blast, what else" a spray check of tricyclazole. The farmer said what was
    done; the answer is about what is seen now, or the ladder."""
    out = ask(text, lang, farm=field(crop))
    topic = out["topic"] or ""
    assert not topic.endswith(":product") and topic != "crop:product", (text, topic)
    if wanted == "symptoms":
        assert topic.endswith(":symptoms") and len(out["suggestions"]) >= 2, (text, topic)
    elif wanted == "photo":
        assert topic in ("crop:need_photo",) or topic.endswith(":symptoms"), (text, topic)
    else:
        assert topic == wanted, (text, topic)


@pytest.mark.parametrize("text, tid", [
    ("imidacloprid", None),
    ("imidacloprid for whitefly", "cotton_whitefly"),
    ("is imidacloprid good for whitefly", "cotton_whitefly"),
    ("can imidacloprid be used on whitefly", "cotton_whitefly"),
    ("can I use imidacloprid, I already sprayed neem", None),
    ("इमिडाक्लोप्रिड सफेद मक्खी पर डाल सकते हैं", "cotton_whitefly"),
])
def test_a_product_asked_about_still_gets_the_spray_check(text, tid):
    out = ask(text, "hi" if not text.isascii() else "en", farm=field("cotton"))
    assert out["topic"] == (f"crop:{tid}:product" if tid else "crop:product"), (text, out["topic"])


@pytest.mark.parametrize("crop, lang, text, targets", [
    ("maize", "hi", "मक्का में सुंडी लगी है क्या करें", {"maize_fall_armyworm", "maize_stem_borer"}),
    ("maize", "hi", "sundi lagi hai", {"maize_fall_armyworm", "maize_stem_borer"}),
    ("maize", "mr", "मक्यावर अळी आली आहे काय करावे", {"maize_fall_armyworm", "maize_stem_borer"}),
    ("rice", "hi", "धान में सुंडी", {"rice_yellow_stem_borer", "rice_leaf_folder"}),
    ("cotton", "hi", "सुंडी", {"cotton_pink_bollworm", "cotton_american_bollworm"}),
])
def test_a_word_for_any_caterpillar_is_this_crops_caterpillars_and_a_photo(crop, lang, text, targets):
    """"सुंडी" is any caterpillar; it was cotton's bollworms on every field, so
    a maize farmer was told the app has no advice for pink bollworm on maize.
    Two of this crop's, side by side, and a photo to tell which."""
    out = ask(text, lang, farm=field(crop))
    assert out["topic"].endswith(":symptoms"), (text, out["topic"])
    assert {c["id"].split(":")[1] for c in out["suggestions"]} == targets


def test_a_word_for_any_caterpillar_on_soybean_is_its_leaf_eaters():
    out = ask("सोयाबीन में सुंडी", "hi", farm=field("soybean"))
    assert out["topic"] == "crop:soybean_tobacco_caterpillar:control", out["topic"]


def test_a_word_for_any_caterpillar_with_no_crop_asks_which_crop():
    assert ask("सुंडी", "hi")["topic"] == "crop:need_crop"


def test_a_named_caterpillar_of_another_crop_is_still_said_to_be_that_crops():
    assert ask("गुलाबी सुंडी", "hi", farm=field("maize"))["topic"] == "crop:cotton_pink_bollworm:other_crop"


@pytest.mark.parametrize("text", ["downy mildew", "bacterial blight", "aphid", "sheath blight"])
def test_a_name_shared_by_crops_asks_which_crop(text):
    assert ask(text)["topic"] == "crop:need_crop", text


def test_hindi_doses_end_once():
    out = ask("blast ki dawa kya hai", "hi", farm=field("rice"))
    assert not any("।." in s for s in out["steps"])


# --- pesticide lines in the machine-translated languages ------------------------

def test_pesticide_lines_in_a_machine_language_are_reviewed_or_english(monkeypatch):
    """No native speaker has approved the Tamil of these lines: they reach a
    Tamil farmer in English, with one line saying why — never the machine's
    "spray cheque" or "neem-leaf root juice"."""
    from app import i18n
    monkeypatch.setattr(cropqa, "lookup_reviewed", lambda en, lang: None)
    out = cropqa.answer(kb, "what to do for whitefly", "ta", field("cotton"))
    en = cropqa.answer(kb, "what to do for whitefly", "en", field("cotton"))
    for line in en["steps"]:
        if line.startswith(("Chemical", "Registered organic", "Made at home", "Natural farming", "Before buying",
                            "Do not:")):
            assert line in out["steps"], line
    assert out["steps"][-1] == tr(cropqa.TEXT["s_in_english"], "ta")
    assert "காசோலை" not in " ".join(out["steps"])
    assert i18n.lookup("Before buying, check the bottle in Spray check.", "ta")  # there is a machine one, unused


def test_a_reviewed_translation_is_used_once_approved(monkeypatch):
    monkeypatch.setattr(cropqa, "lookup_reviewed", lambda en, lang: f"«{en}»")
    out = cropqa.answer(kb, "what to do for whitefly", "ta", field("cotton"))
    assert any(s.startswith("«Chemical, last:") for s in out["steps"])
    assert tr(cropqa.TEXT["s_in_english"], "ta") not in out["steps"]


def test_a_product_answer_in_a_machine_language_is_not_half_tamil(monkeypatch):
    monkeypatch.setattr(cropqa, "lookup_reviewed", lambda en, lang: None)
    out = cropqa.answer(kb, "can I use mancozeb on whitefly", "ta", field("cotton"))
    assert out["text"].startswith("Spray check: ")
    assert out["steps"][0].isascii()


def test_a_recipes_quantities_in_a_machine_language_are_reviewed_or_english(monkeypatch):
    monkeypatch.setattr(cropqa, "lookup_reviewed", lambda en, lang: None)
    out = cropqa.answer(kb, "how to make neemastra", "ta")
    assert kb.homemade["neemastra"]["recipe"]["en"][0] in out["steps"]
    assert out["steps"][-1] == tr(cropqa.TEXT["s_in_english"], "ta")
    hindi = cropqa.answer(kb, "how to make neemastra", "hi")
    assert tr(cropqa.TEXT["s_in_english"], "hi") not in hindi["steps"]  # written by hand: nothing to label


# --- signs are more than a colour --------------------------------------------------------

@pytest.mark.parametrize("said, crop, first", [
    ("brown spots on rice leaves", "rice", "rice_brown_spot"),        # was a brown butterfly
    ("पत्तों पर भूरे धब्बे", "rice", "rice_brown_spot"),
    ("leaves turning red", "cotton", "cotton_leaf_reddening"),         # was the whitefly
    ("पत्तियाँ लाल हो रही हैं", "cotton", "cotton_leaf_reddening"),       # was the spray-window help
    ("tiny white insects under leaves", "cotton", "cotton_whitefly"),
    ("dead heart in young plants", "rice", "rice_yellow_stem_borer"),
])
def test_a_description_is_matched_on_what_was_seen_not_on_its_colour(said, crop, first):
    assert cropqa.symptoms(kb, said, crop)[0][0] == first
    out = cropqa.answer(kb, said, "en", SimpleNamespace(crop=crop, area_acres=1, state="Maharashtra", id=1))
    assert out["topic"] == f"crop:{first}:symptoms"


def test_insects_on_a_crop_with_no_such_pest_get_a_photo_not_a_leaf_spot():
    farm = SimpleNamespace(crop="soybean", area_acres=1, state="Maharashtra", id=1)
    assert cropqa.answer(kb, "tiny white insects on leaves", "en", farm)["topic"] == "crop:need_photo"


@pytest.mark.parametrize("asked, product", [
    ("will Zorbex work on whitefly", "Zorbex"), ("Zorbex for whitefly", "Zorbex"), ("can I use saaf on whitefly", "saaf"),
    ("does Furadan kill whitefly", "Furadan"),
])
def test_a_product_is_never_dropped_from_the_answer(asked, product):
    farm = SimpleNamespace(crop="cotton", area_acres=1, state="Maharashtra", id=1)
    out = cropqa.answer(kb, asked, "en", farm)
    assert out["topic"] == "crop:cotton_whitefly:product" and product in out["text"]


@pytest.mark.parametrize("asked", ["treatment for whitefly", "tretment for whitefly", "medicine for whitefly",
                                   "will rain help whitefly", "traps for whitefly"])
def test_a_word_that_is_no_product_is_not_called_one(asked):
    farm = SimpleNamespace(crop="cotton", area_acres=1, state="Maharashtra", id=1)
    assert not cropqa.answer(kb, asked, "en", farm)["topic"].endswith(":product")
