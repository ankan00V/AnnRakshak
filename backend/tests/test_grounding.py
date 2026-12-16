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
