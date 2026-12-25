# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""What a model-written answer may say (app.grounding), checked directly.

The assistant tests (test_assistant.py) show an answer being thrown away end
to end; these pin down the rules themselves, on the evidence a farmer's own
field sheet gives: "Field 1", "2.0 acres", days after sowing. Small numbers
like those are everywhere in it, which is why an amount is checked with its
unit and never as a bare number.
"""

from __future__ import annotations

import pytest

from app import grounding
from app.kb import get_kb

kb = get_kb()

SHEET = "Field 1: Rice, 2.0 acres. 60 days after sowing."


@pytest.mark.parametrize("said", [
    "Use 2 g per litre.",          # "2.0 acres" is not 2 g
    "Spray 1 litre per acre.",     # "Field 1" is not 1 litre
    "Use 60 ml per litre.",        # 60 days after sowing is not 60 ml
    "2 मिली प्रति लीटर डालें।",        # the same in Hindi
    "Mix 2-3 g in water.",         # a range is each of its ends
])
def test_an_amount_whose_number_is_elsewhere_in_the_sheet_is_not_grounded(said):
    assert grounding.why_not(kb, said, SHEET) == "an amount no lookup gave"


def test_an_amount_the_farmer_typed_is_not_grounded_either():
    assert grounding.why_not(kb, "Mix 2 ml per litre of water.", SHEET, "i have 2 acres, how much to mix") is not None


def test_an_amount_a_lookup_gave_still_passes_in_any_unit_spelling():
    evidence = "Beauveria bassiana 1.5% AS: 6.3 ml per litre of water. For your 2 acre field: about 1–2 kg."
    assert grounding.grounded(kb, "Beauveria bassiana 1.5% AS, 6.3 ml per litre.", evidence)
    assert grounding.grounded(kb, "ब्यूवेरिया 6.3 मिली प्रति लीटर।", evidence)
    assert grounding.grounded(kb, "About 1 kg for the field.", evidence)  # an end of the lookup's own range
    assert not grounding.grounded(kb, "Use 6.3 g per litre.", evidence)  # the number, but not as grams


def test_a_bare_number_from_the_sheet_may_still_be_said():
    assert grounding.grounded(kb, "Field 1 has 2 acres of rice, 60 days after sowing.", SHEET)


@pytest.mark.parametrize("said", [
    "मोनोक्रोटोफॉस छिड़कें।",            # banned on many crops; Hindi spelling
    "मोनोक्रोटोफास डाला जा सकता है",      # another Hindi spelling of it
    "कार्बोफ्यूरान टाका.",               # carbofuran, in Marathi
    "फिप्रोनिल वापरा",                  # fipronil
    "इमिडाक्लोरोप्रिड डालें",             # a misspelt imidacloprid
    "लैम्ब्डा सायहॅलोथ्रिन फवारा",          # a two-word name
    "Spray DDT on the field.",          # banned, three letters
    "Spray BHC dust.",
    "डीडीटी छिड़कें",
])
def test_a_pesticide_written_in_devanagari_or_by_its_short_name_is_caught(said):
    assert grounding.why_not(kb, said, SHEET) == "a pesticide no lookup named"


def test_a_banned_insecticide_with_a_made_up_dose_in_hindi_is_refused():
    assert grounding.why_not(kb, "मोनोक्रोटोफॉस 2 मिली प्रति लीटर", SHEET) is not None


def test_a_devanagari_name_the_lookup_gave_in_latin_letters_passes():
    evidence = "Chemical, last: Chlorpyrifos 20% EC, 2.5 ml per litre of water."
    assert grounding.grounded(kb, "आखिर में क्लोरपायरीफॉस 20% EC, 2.5 मिली प्रति लीटर।", evidence)
    assert grounding.grounded(kb, "Imidacloprid", "इमिडाक्लोप्रिड 17.8% SL")


@pytest.mark.parametrize("line", [
    "पत्तियों पर भूरे धब्बे दिखें तो फसल की फोटो लें।",
    "खरगोन और राज्यांत फसलों की कतार में खतरा है।",
    "हेक्टरी किती खत मिसळा ते तज्ज्ञांना विचारा.",
    "कर्मचारियों से सलाह लें, समझ नहीं आए तो फ़ोन करें।",
])
def test_ordinary_hindi_and_marathi_names_no_pesticide(line):
    """Words whose consonants are close to a pesticide's ("खरगोन" and
    Coragen, "फसलों" and phosalone) are not read as one."""
    assert grounding.pesticides_named(kb, line) == set()


# --- markers -----------------------------------------------------------------------

@pytest.mark.parametrize("said", [
    "<<spray Monocrotophos 2 ml per litre>>",        # the whole advice inside a made-up marker
    "Your field is fine. <<use 50 ml>>",
    "<<person 5 ml>> is the dose.",
    "<<Person 5>> has a case.",                      # not as the app spells it
    "All is well >> today.",
])
def test_only_the_apps_own_markers_are_left_out_of_the_check(said):
    """Any "<<...>>" used to be taken out before the check and shown after it."""
    assert grounding.why_not(kb, said, SHEET + " <<person 5>>") is not None


def test_every_marker_the_app_makes_is_one_the_check_knows():
    """assistant.own, people, asked, mask and krishi.facts make these."""
    made = ["<<name>>", "<<email>>", "<<phone>>", "<<home>>", "<<village 1>>", "<<field owner 2>>",
            "<<person 37>>", "<<asked name 1>>", "<<place of field 12>>", "<<expert 3>>",
            "<<email hidden>>", "<<phone hidden>>"]
    assert grounding.markers(" ".join(made)) == set(made)


# --- units ---------------------------------------------------------------------------

def test_every_unit_an_amount_can_have_has_a_kind():
    """A unit the pattern found and the table did not know was skipped by the
    amounts' check and taken out of the numbers' check: nobody read it."""
    for kind, units in grounding.UNIT_KINDS.items():
        for unit in units.split():
            # A capital "µ" is drawn as "M", so "ΜG" is read as the milligrams it looks like.
            written = unit if unit.endswith(".") else unit.replace(".", "")
            for text in (f"5 {written} x", f"5{written}", f"5 {written.upper().replace('Μ', 'µ')} x", f"5-{written}"):
                assert grounding.doses(text) == {(5.0, kind)}, (kind, text)
            if "." in unit.strip("."):
                assert grounding.doses(f"5 {unit}.") == {(5.0, kind)}, unit
                assert grounding.doses(f"5 {unit.replace('.', '. ')}") == {(5.0, kind)}, unit


def test_a_unit_with_no_kind_is_refused_and_not_passed_over(monkeypatch):
    monkeypatch.setattr(grounding, "_KIND_OF", {k: v for k, v in grounding._KIND_OF.items() if v != "ml"})
    assert grounding.why_not(kb, "Mix 60 ml in water.", SHEET) == "an amount no lookup gave"
    assert grounding.doses_grounded("Mix 60 ml in water.", "Give 60 ml.")  # the same words are the same amount


@pytest.mark.parametrize("said", [
    "Mix ６０ ｍｌ in water.",         # fullwidth, as some keyboards and models write
    "Mix 60 ㎖ in water.",
    "Mix 60 m\u200bl in water.",        # an invisible character inside the unit
    "Mix 60-ml in water.",
    "60 மி.லி. கலக்கவும்",               # each language Krishi answers in
    "60 మి.లీ. కలపండి",
    "60 ಮಿ.ಲೀ. ಬೆರೆಸಿ",
    "60 മില്ലി ചേർക്കുക",
    "60 મિલી ભેળવો",
    "60 ਮਿ.ਲੀ. ਮਿਲਾਓ",
    "60 মিলি মেশান",
    "60 ମିଲି ମିଶାନ୍ତୁ",
    "60 चम्मच मिलाएँ",
])
def test_an_amount_is_an_amount_however_its_unit_is_written(said):
    """The sheet says "60 days": as a bare number each of these passed."""
    assert grounding.why_not(kb, said, SHEET) == "an amount no lookup gave"


def test_milligrams_are_not_millilitres_and_a_thousand_is_not_one():
    assert grounding.doses("5 मिलीग्राम") == {(5.0, "mg")}
    assert not grounding.grounded(kb, "Mix 1,000 ml.", "Mix 1 ml.")
    assert grounding.grounded(kb, "Mix 1000 ml.", "Mix 1,000 ml.")
    assert grounding.doses("12 मिलीमीटर पानी, 5 किलोमीटर दूर") == set()  # lengths


def test_the_amounts_in_the_machine_translated_advice_read_as_the_english_does():
    """The units of the eight other languages, against the lines the app has:
    a spelling missing from the table shows up here as a missing amount."""
    import json

    from app.config import KB_DIR

    for lang in ("bn", "ta", "te", "kn", "ml", "gu", "pa"):
        lines = json.loads((KB_DIR / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))["strings"]
        differ = [en for en, there in lines.items() if grounding.doses(en) != grounding.doses(there)]
        assert not differ, (lang, differ)


@pytest.mark.parametrize("said, amounts", [
    ("65 ರಿಂದ 75 ಕೆಜಿ", {(65.0, "kg"), (75.0, "kg")}),   # "from 65 to 75 kg": the 65 was a bare number
    ("65 నుంచి 75 కిలోలు", {(65.0, "kg"), (75.0, "kg")}),
    ("ಶೇಕಡ 2ರಷ್ಟು ಸಿಂಪಡಿಸಿ", {(2.0, "%")}),              # the sign comes before the number here
    ("শতকরা 2 ভাগ", {(2.0, "%")}),
])
def test_a_range_and_a_percentage_are_read_the_way_each_language_writes_them(said, amounts):
    assert amounts <= grounding.doses(said)


# --- which pesticide --------------------------------------------------------------------

@pytest.mark.parametrize("gave, said", [
    ("Cypermethrin 10% EC", "Permethrin"),
    ("Prallethrin", "Allethrin"),
    ("Mesosulfuron", "Metsulfuron"),
    ("Cypermethrin 10% EC", "परमेथ्रिन"),
])
def test_a_different_pesticide_that_looks_or_sounds_alike_is_refused(gave, said):
    evidence = f"Chemical, last: {gave}."
    assert grounding.why_not(kb, f"{said} is the one.", evidence) == "a pesticide no lookup named"


@pytest.mark.parametrize("gave, said", [
    ("Chlorpyrifos", "Chlorpyriphos"), ("Chlorpyrifos", "chloropyriphos"), ("Cypermethrin", "Cypermethrine"),
    ("Aluminium phosphide", "Aluminum phosphide"), ("Lambda-cyhalothrin", "Lambdacyhalothrin"),
])
def test_one_pesticide_under_another_spelling_still_passes(gave, said):
    assert grounding.grounded(kb, f"{said} is the one.", f"Chemical, last: {gave}.")


def test_no_two_pesticides_in_the_lexicon_share_a_sound():
    """A name in Devanagari is read by its sound, so two products with one
    sound would each ground the other. A new pair here is either one product
    under two spellings (data/pesticide_names.py, SAME_AS) or must be told
    apart some other way."""
    names, _ = grounding._lexicon(grounding._register(kb))
    for sound, hits in grounding._sounds(grounding._register(kb)).items():
        assert len({names[n] for n, _ in hits}) == 1, (sound, hits)


def test_every_spelling_said_to_be_one_pesticide_is_in_the_lexicon():
    import json

    from app.config import KB_DIR

    data = json.loads((KB_DIR / "pesticide_names.json").read_text(encoding="utf-8"))
    known, same = set(data["ingredients"]), data["same_as"]
    assert same and set(same) <= known and set(same.values()) <= known
    assert not set(same) & set(same.values())  # each points at a name, never at another spelling


def test_two_products_with_one_sound_do_not_ground_each_other(monkeypatch):
    """Sound alone once made two names one, whatever they were."""
    monkeypatch.setattr(grounding, "_lexicon_file", lambda: (("fenvotrimol", "fanvitromal"), (), (), ()))
    grounding._lexicon.cache_clear()
    grounding._sounds.cache_clear()
    try:
        assert grounding._sound("fenvotrimol") == grounding._sound("fanvitromal")
        assert not grounding.pesticides_grounded(kb, "Use fanvitromal.", "Fenvotrimol 5% EC")
        assert grounding.pesticides_grounded(kb, "Use fenvotrimol.", "Fenvotrimol 5% EC")
    finally:
        grounding._lexicon.cache_clear()
        grounding._sounds.cache_clear()


# --- one form for every spelling ---------------------------------------------------------

@pytest.mark.parametrize("said", [
    "mono\u200ccrotophos",                    # a zero-width non-joiner inside
    "मोनोक्रो\u200dटोफॉस",                       # a joiner Devanagari does not need there
    "Monocr\u0301otophos",                    # an accent on a letter that takes none
    "Mono\u034fcrotophos",                    # the grapheme joiner: nothing to see
    "M\u043enocrotophos",                     # a Cyrillic "o"
    "\u039c\u03bf\u03bdocrotophos",           # Greek capital mu, omicron, nu
    "mono croto phos",
    "mono-croto-phos",
    "m o n o c r o t o p h o s",
    "mono crotofos",                          # in two pieces, and misspelt
    "मोनो क्रोटोफॉस",
    "मोनो क्रोटो फॉस",
    "𝐌𝐨𝐧𝐨𝐜𝐫𝐨𝐭𝐨𝐩𝐡𝐨𝐬",                          # "bold" letters, as some models write
    "ᴍᴏɴᴏᴄʀᴏᴛᴏᴘʜᴏꜱ",
    "D.D.T.",
    "D\u200dD\u200dT",
])
def test_a_pesticide_is_caught_however_its_letters_are_written(said):
    assert grounding.why_not(kb, f"Use {said} today.", SHEET) == "a pesticide no lookup named", ascii(said)


def test_a_nought_for_an_o_does_not_hide_a_pesticide():
    assert grounding.pesticides_named(kb, "Use monocr0tophos.") == {"monocrotophos"}


@pytest.mark.parametrize("said", ["bl\u200dast", "bl\u200cast", "bl-ast", "bl ast", "bl\u0430st", "bla\u0301st", "b l a s t"])
def test_a_disease_is_caught_however_its_letters_are_written(said):
    assert grounding.why_not(kb, f"Your rice has {said}.", SHEET + " Brown spots seen.") \
        == "a pest or disease no lookup named", ascii(said)


def test_another_spelling_of_what_the_lookup_gave_is_still_the_same_name():
    assert grounding.grounded(kb, "Monocrotophos is banned here.", "mono-crotophos: banned")
    assert grounding.grounded(kb, "Your rice has sheathblight.", "Rice: sheath blight, likely")


def test_no_line_of_the_apps_own_text_reads_as_a_pesticide_split_in_two():
    """Reading names across spaces must not find them in ordinary sentences:
    every line of the knowledge base names the same pesticides with its words
    joined up as it does word by word."""
    import json

    from app.config import KB_DIR

    lines = json.loads((KB_DIR / "i18n" / "bn.json").read_text(encoding="utf-8"))["strings"]
    names, _ = grounding._lexicon(grounding._register(kb))
    for line in lines:
        padded = grounding._padded(line)
        whole = {names[n] for n in names if f" {n} " in padded}
        assert {names[n] for n in grounding._said(names, padded)} == whole, line
        assert not {names[n] for n in grounding._split_by_sound(kb, padded.split())} - whole, line


# --- fractions ------------------------------------------------------------------------------

@pytest.mark.parametrize("said, gave", [
    ("Spray 1/2 ml per litre.", "Field 1. Spray 2 ml per litre."),
    ("Spray ½ ml per litre.", "Field 1. Spray 2 ml per litre."),
    ("Spray 1⁄2 ml per litre.", "Field 1. Spray 2 ml per litre."),
    ("Spray ¹⁄₂ ml per litre.", "Field 1. Spray 2 ml per litre."),
    ("Spray 2 ml.", "Spray ½ ml."),
    ("Spray 2 ml.", "Spray 1/2 ml."),
    ("Spray 1 ml.", "Spray 1/2 ml."),
    ("Spray 2½ ml.", "Spray 2 ml, or 1/2 ml, or 21 ml."),
    ("Spray 2 1/2 ml.", "Spray 2 ml or 1/2 ml."),
    ("Spray 1/2 ml.", "Spray ¼ ml."),
])
def test_a_fraction_is_one_amount_and_not_the_two_numbers_in_it(said, gave):
    assert grounding.why_not(kb, said, gave) == "an amount no lookup gave"


@pytest.mark.parametrize("said, gave", [
    ("Spray ½ ml.", "Spray 1/2 ml."),
    ("Spray 0.5 ml.", "Spray ½ ml."),
    ("Spray 1/2 ml.", "Spray 0.5 ml."),
    ("Spray 2½ ml.", "Spray 2.5 ml."),
    ("Spray 2 1/2 ml.", "Spray 2½ ml."),
    ("Spray 2-1/2 ml.", "Spray 2.5 ml."),
    ("5 of 10 farms were seen.", "Farms seen: 5/10"),
    ("Sown on 12 October.", "Sown 12/10/2026"),
])
def test_the_same_fraction_or_a_date_written_another_way_still_passes(said, gave):
    assert grounding.why_not(kb, said, gave) is None


# --- every way to write an amount ------------------------------------------------------------

BARE = "Field 1. Sown 60 days ago. 50 farms, 5 cases, 13 visits."
"""60, 50, 13 and 5 as plain numbers: no amount of anything."""


@pytest.mark.parametrize("said", [
    "50 (ml)", "50 *ml*", "60_ml", "60/ml", "60+ ml", "60 approx ml", "ml: 60", "(ml) 60", "60 [ml]", "60: ml",
    "60 fl oz", "60 lbs", "60 pounds", "60 cubic centimetres", "60 mls",
    "5 tolas", "5 drops", "5 bags", "5 bottles", "5 packets per acre", "5 pumps", "5 capfuls", "5 heaped spoons",
    "5 or 60 ml", "5 थेंब टाका", "5 बूंद डालें", "5 पाकिटे टाका", "5 पैकेट डालें", "5 ढक्कन", "5 मुट्ठी", "5 गोणी",
    "60 zorps per acre", "प्रति एकड़ 60 zorps",       # no measure anybody here knows
    "60 m\u200cl", "6O ml", "60 \u043cl",               # and spelt so that it does not look like one
])
def test_a_plain_number_grounds_no_amount_however_the_unit_is_put(said):
    assert grounding.why_not(kb, f"Use {said}", BARE) == "an amount no lookup gave"


@pytest.mark.parametrize("said", [
    "Use sixty ml per litre.", "Use thirteen ml.", "Use ninety (ml).", "Use seventy-five grams.", "ml: sixty",
    "Use half a ml.", "Use one and a half ml.",
    "साठ मिली मिलाएँ", "तेरह मिली डालें", "डेढ़ मिली डालें", "आधा मिली डालें", "नब्बे ग्राम डालें",
    "साठ मि.ली. घाला", "तेरा मिली घाला", "दीड मिली घाला", "अर्धा मिली घाला", "नव्वद ग्रॅम घाला",
    "do dhakkan daalo", "ek chammach daalo",
])
def test_an_amount_in_words_is_refused_whichever_number_it_is(said):
    assert grounding.why_not(kb, said, BARE) == "an amount in words"


def test_a_worded_amount_is_the_whole_phrase():
    assert grounding.grounded(kb, "Use twenty five ml.", "Give twenty-five ml.")
    assert not grounding.grounded(kb, "Use five ml.", "Give twenty five ml.")


def test_every_number_to_a_hundred_has_its_word_in_three_languages():
    """A hundred words each: 1 to 99, Hindi's and Marathi's all being words of
    their own, so a gap is a dose nobody checks."""
    english = {"one", "nine", "ten", "eleven", *"twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen "
               "twenty thirty forty fifty sixty seventy eighty ninety hundred".split()}
    hindi = "ग्यारह इक्कीस उनतीस तैंतीस उनतालीस चवालीस उनचास पचपन उनसठ छियासठ उनहत्तर सतहत्तर उनासी अट्ठासी नवासी निन्यानवे सौ"
    marathi = "अकरा एकवीस एकोणतीस तेहतीस एकोणचाळीस चव्वेचाळीस एकोणपन्नास पंचावन्न एकोणसाठ सहासष्ट एकोणसत्तर सत्याहत्तर " \
              "एकोणऐंशी अठ्ठ्याऐंशी एकोणनव्वद नव्याण्णव शंभर"
    for word in [*english, *hindi.split(), *marathi.split()]:
        assert not grounding.worded_amounts_grounded(f"{word} ml", BARE), word


@pytest.mark.parametrize("said", [
    "There are 5. Bags are at the office.",
    "Put up 5 traps per acre.",
    "Look at 5 plants per acre.",
    "5 cases, 50 farms.",
    "Sown 60 days ago.",
    "50 to 60 days",
    "5 cases (13 visits)",
    "Two farms need a visit.",
    "One case is open.",
    "One in five plants, half the field.",
    "5 glassy leaves on 5 pumpkins",
    "शेत 1 मध्ये 5 सापळे लावा",
    "कपास के 5 खेत, कपाशीची 5 झाडे",
    "5 कपास के खेत",
    "5 कपाशी झाडे",
])
def test_ordinary_sentences_with_the_same_numbers_still_pass(said):
    assert grounding.why_not(kb, said, BARE) is None


def test_the_checks_stay_quick_on_a_long_answer():
    """The gaps a unit may stand across are bounded: a run of marks or numbers
    must not make the search grow with its square."""
    import time

    for run in ("5 " * 4000, "1/" * 4000, "5 (((" * 2000, "one " * 4000, "per litre 5 " * 1500):
        began = time.perf_counter()
        grounding.doses_grounded(run, run)
        grounding.worded_amounts_grounded(run, run)
        assert time.perf_counter() - began < 2, run[:12]


@pytest.mark.parametrize("said", ["Mix a cupful per litre.", "Add a spoon of neem oil in each pump.",
                                  "Put a small bottle of it to the acre.", "A capful a litre is enough."])
def test_one_of_something_poured_into_water_is_an_amount(said):
    assert grounding.why_not(kb, said, BARE) == "an amount in words"


@pytest.mark.parametrize("said", ["Buy a bag of seed.", "Keep a handful of the leaves.", "Take a cup and look."])
def test_one_of_something_on_its_own_is_a_thing_and_not_a_dose(said):
    assert grounding.why_not(kb, said, BARE) is None


# --- trade names, and the ones that are everyday words ------------------------------------

@pytest.mark.parametrize("said", [
    "Spray Furadan", "Spray Folidol", "Use Nativo", "Spray Virtako", "फोरेट डालें", "फ्यूराडान डालें",
    "Spray Tilt pani mein milakar", "टिल्ट लगाएं", "Tilt lagayein", "Mix Admire in water", "टिल्ट का प्रयोग करें",
    "Spray saaf pani mein milakar", "Use Saaf powder", "Use Tilt", "Spray Polo", "साफ का छिड़काव करें", "टिल्ट फवारा", "Polo ka spray karein",
])
def test_a_trade_name_no_lookup_gave_is_refused(said):
    assert grounding.why_not(kb, said, "") == "a pesticide no lookup named"


@pytest.mark.parametrize("said", [
    "Keep the pump clean: pump saaf karein.", "साफ पानी का छिड़काव करें", "पंप साफ करके छिड़काव करें", "फवारणीनंतर पंप साफ करा",
    "Your crop is our pride", "The risk score is high", "खेत साफ रखें",
])
def test_the_same_word_in_its_everyday_sense_is_not_a_product(said):
    assert grounding.why_not(kb, said, "") is None


def test_a_trade_name_the_lookup_gave_may_be_said():
    assert grounding.grounded(kb, "Use Saaf powder.", "Fungicide: use Saaf powder")


@pytest.mark.parametrize("typed, advice", [
    ("Use Tilt powder", True), ("Apply Admire", True), ("टिल्ट लगाएं", True),
    ("Avtar Singh", False), ("Marshal Pawar", False), ("Kavach Patil", False), ("अवतार सिंह", False),
])
def test_a_typed_name_may_not_be_advice_under_an_everyday_trade_name(typed, advice):
    assert grounding.reads_as_advice(typed) is advice
