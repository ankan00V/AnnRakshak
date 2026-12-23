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
            written = unit if unit.endswith(".") else unit.replace(".", "")
            for text in (f"5 {written} x", f"5{written}", f"5 {written.upper()} x", f"5-{written}"):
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
        assert len(differ) <= 1, (lang, differ)  # Kannada writes one percentage as "ಶೇಕಡ 2"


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
