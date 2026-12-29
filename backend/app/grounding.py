# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""What a model-written answer may say: only what the app's own lookups said.

Krishi and Darpan let a language model phrase answers (app.assistant,
krishi._personal). A model is very willing to add a number, a pesticide or a
diagnosis of its own, and its instructions saying "never" are not a guarantee,
so every answer is checked here before anyone reads it. One that fails is
dropped and the caller's fixed answer is shown instead.

Five things are checked, each against the evidence: what the lookups returned
and the app's own instructions — never the farmer's question. A farmer who
types "can I mix 5 ml chlorpyrifos per litre?" must not get the 5 ml or the
chlorpyrifos back as if the app had said them.

  * Amounts. Every amount with a unit in the answer ("5 ml", "2 g", "10%",
    "1 litre") must be an amount the evidence gives: the same number with a
    unit of the same kind ("मिली" is "ml"). A bare number elsewhere in the
    evidence does not do: a field sheet says "Field 1" and "2.0 acres", and
    "use 2 g per litre" or "spray 1 litre per acre" once passed on them. An
    amount whose unit has no kind counts as given by nothing, never skipped.
    A fraction is one number ("1/2 ml" is 0.5 ml, and 2 ml does not give it).
  * Numbers. Every other number in the answer is one the evidence holds. A
    number the farmer typed may be repeated ("in the next 3 days"), never as
    an amount. The digits inside a marker ("<<person 37>>") count for neither
    side; a "<<...>>" the app did not make is the model's own writing, and an
    answer with one is refused.
  * Amounts in words. "five ml per litre" has no digit to check, so any amount
    written in words is refused unless the evidence says it in the same words.
  * Pesticides, by ingredient and by trade name. Every one India has a record
    of (backend/kb/pesticide_names.json: CIB&RC's register, the DPPQS
    consumption returns, the banned and restricted lists with their short
    names such as DDT, and the trade names the Kisan Call Centre's answers
    use), with near spellings ("chloropyriphos") caught too, and in Devanagari
    as Hindi and Marathi write them ("मोनोक्रोटोफॉस"): the model answers in
    those languages. One the evidence does not name is refused, banned or not.
    Which spellings are one product is a list in that file (same_as), not a
    guess from how alike they are: evidence of cypermethrin grounds no
    permethrin.
    A trade name the KCC answers do not use, or an ingredient whose name is
    too short to tell apart from ordinary words in Devanagari ("फोरेट"), is
    not known this way: those rest on the model's instructions alone.
  * Pest and disease names. Any the app knows, in any of its languages, must be
    one a lookup returned or the farmer's own records hold. "Your rice has
    blast" from a description of brown spots is the model diagnosing from
    words, which the app never does.

All of it is compared in one folded form (app.folding), so a name or a unit
spelt to look the same -- an invisible joiner inside it, a Cyrillic letter, a
space in the middle -- is the same one here.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable
from difflib import SequenceMatcher
from functools import lru_cache

from app import folding
from app.config import KB_DIR
from app.kb import KB

# Every way a unit is written, under the one kind it measures: "5 मिली" is the
# same amount as "5 ml", "2 gm" as "2 g". Checked by kind, so "2 acres" never
# stands in for "2 g". Krishi answers in eleven languages, and an amount
# written with a unit missing here is checked only as a bare number, so each
# language's own spellings are listed. A "." inside a spelling is a break that
# may be written or not ("मि.ली", "मि. ली", "मिली"); one at its end must be there
# ("लि." is litre, "लि" begins "लिए").
UNIT_KINDS = {
    "ml": ("ml mls m.l cc c.c milli.liter milli.liters milli.litre milli.litres cubic.centimetre cubic.centimetres cubic.centimeter cubic.centimeters cm3 "
           "मि.ली मि.लि मिली.लीटर मिली.लिटर मिलि.लीटर मिलि.लिटर एम.एल মি.লি মিলি.লিটার এম.এল மி.லி மில்லி எம்.எல் "
           "మి.లీ మి.లి మిల్లి మిల్లీ ఎం.ఎల్ ಮಿ.ಲೀ ಮಿ.ಲಿ ಎಂ.ಎಲ್ മി.ലി മില്ലി എം.എൽ મિ.લી મિ.લિ એમ.એલ "
           "ਮਿ.ਲੀ ਮਿ.ਲਿ ਐਮ.ਐਲ ମି.ଲି ଏମ.ଏଲ"),
    "mg": ("mg milli.gram milli.grams मि.ग्रा मि.ग्रॅ मिली.ग्राम मिलि.ग्राम मिली.ग्रॅम मिलि.ग्रॅम মি.গ্রা মিলি.গ্রাম "
           "மி.கி மில்லி.கிராம் మి.గ్రా మిల్లి.గ్రా మిల్లీ.గ్రా ಮಿ.ಗ್ರಾಂ ಮಿಲಿ.ಗ್ರಾಂ മി.ഗ്രാം മില്ലി.ഗ്രാം "
           "મિ.ગ્રા મિલિ.ગ્રામ મિલી.ગ્રામ ਮਿ.ਗ੍ਰਾ ਮਿਲੀ.ਗ੍ਰਾਮ ਮਿਲਿ.ਗ੍ਰਾਮ ମି.ଗ୍ରା ମିଲି.ଗ୍ରାମ"),
    "µg": "μg mcg microgram micrograms",
    "µl": "μl microliter microliters microlitre microlitres",
    "g": ("g gm gms gram grams gramme grammes ग्राम ग्रॅम ग्रैम ग्रा. গ্রাম গ্রা. கிராம் గ్రా ಗ್ರಾಂ ಗ್ರಾಮ್ ഗ്രാം ഗ്രാമ "
          "ગ્રામ ગ્રા. ਗ੍ਰਾਮ ਗ੍ਰਾ. ଗ୍ରାମ ଗ୍ରା."),
    "kg": ("kg kgs k.g kilo kilos kilogram kilograms किलो किलो.ग्राम कि.ग्रा कि.ग्रॅ के.जी কেজি কিলো কি.গ্রা கிலோ கி.கி "
           "కిలో కి.గ్రా కే.జీ ಕೆ.ಜಿ ಕಿಲೋ ಕಿ.ಗ್ರಾಂ കിലോ കി.ഗ്രാം કિલો કિ.ગ્રા કે.જી ਕਿਲੋ ਕਿ.ਗ੍ਰਾ ਕੇ.ਜੀ "
           "କିଲୋ କି.ଗ୍ରା କେ.ଜି"),
    "l": ("l lt ltr ltrs liter liters litre litres लीटर लिटर लि. ली. লিটার லிட்டர் லிட்டர లీటర లీటర్ ಲೀಟರ್ ಲಿಟರ್ "
          "ലിറ്റർ ലിറ്റര ലിറ്ററ લિટર લીટર ਲੀਟਰ ਲਿਟਰ ଲିଟର"),
    "%": ("% pct percent per.cent प्रतिशत फीसदी टक्के टक्का शेकडा শতাংশ শতকরা சதவீத சதவிகித శాతం శాతా ಪ್ರತಿಶತ ಶೇಕಡಾ ಶೇಕಡ ಶೇ. ശതമാന ટકા "
          "ਪ੍ਰਤੀਸ਼ਤ ਫੀਸਦੀ ପ୍ରତିଶତ"),
    "ppm": "ppm p.p.m पी.पी.एम পি.পি.এম பி.பி.எம் పి.పి.ఎం ಪಿ.ಪಿ.ಎಂ പി.പി.എം પી.પી.એમ ਪੀ.ਪੀ.ਐਮ ପି.ପି.ଏମ",
    "teaspoon": "tsp teaspoon teaspoons tea.spoon tea.spoons",
    "tablespoon": "tbsp tablespoon tablespoons table.spoon table.spoons",
    "spoon": ("spoon spoons spoonful spoonfuls teaspoonful teaspoonfuls tablespoonful tablespoonfuls chammach chamach chamcha chamche "
              "चम्मच चमचा चमचे চামচ ஸ்பூன் கரண்டி స్పూన్ చెంచా ಚಮಚ സ്പൂൺ ચમચી ચમચા "
              "ਚਮਚ ଚାମଚ"),
    "cup": "cup cups cupful cupfuls कप",
    "oz": "oz ounce ounces",
    "fl oz": "fl.oz fluid.oz fluid.ounce fluid.ounces",
    "lb": "lb lbs pound pounds",
    "pint": "pint pints",
    "quart": "quart quarts",
    "gallon": "gallon gallons",
    "tonne": "ton tons tonne tonnes टन",
    "quintal": "quintal quintals क्विंटल कुंतल",
    "tola": "tola tolas तोला तोले तोळा तोळे",
    # What is to hand instead of a measure. How much is in one is anybody's
    # guess, which is why an amount in them is checked as any other.
    "drop": "drop drops droplet droplets बूंद बूँद थेंब",
    "pinch": "pinch pinches चुटकी चिमूट चिमटी",
    "handful": "handful handfuls fistful fistfuls मुट्ठी मूठ मुठी",
    "glass": "glass glasses glassful गिलास ग्लास",
    "bottle": "bottle bottles vial vials बोतल बाटली बाटल्या",
    "packet": "packet packets pack packs sachet sachets pouch pouches पैकेट पाकीट पाकिट पुड़िया पुडी पुड्या",
    "bag": "bag bags sack sacks बोरी बोरियां गोणी पोते पोती थैली थैला पिशवी",
    "tin": "tin tins jar jars jug jugs mug mugs डिब्बा डब्बा डबा",
    "bucket": "bucket buckets बाल्टी बादली",
    "drum": "drum drums barrel barrels ड्रम",
    "pump": "pump pumps knapsack knapsacks पंप पम्प",
    "tank": "tank tanks tankful tankfuls टंकी टाकी",
    "cap": "cap caps capful capfuls lid lids dhakkan jhakan ढक्कन झाकण झाकणे",
    "scoop": "scoop scoops squirt squirts splash splashes dash dashes dollop dollops",
    "dose": "dose doses डोज डोस खुराक मात्रा",
    "part": "part parts portion portions measure measures unit units हिस्सा हिस्से भाग",
    "tablet": "tablet tablets pill pills गोली गोलियां गोळी गोळ्या",
}


# A fraction as one character ("½", or "¹⁄₂") stands against the whole number
# before it: made into plain digits as they are, "5½" is "51⁄2".
_BEFORE_FRACTION = re.compile("(?<=\\d)(?=[\u00b2\u00b3\u00b9\u2070\u2074-\u2079\u00bc-\u00be\u2150-\u215f\u2189])")
# "1/2", and "2 1/2" or "2-1/2" with a whole number in front. Not a date
# (12/10/2026), whose slashes divide nothing.
_FRACTION = re.compile(r"(?<![\d/⁄∕.,])(?:(?P<whole>\d+)(?P<gap>\s+|\s?-\s?))?(?P<a>\d+(?:\.\d+)?)\s?[/⁄∕÷]\s?"
                       r"(?P<b>\d+(?:\.\d+)?)(?![\d]|\.\d|\s?[/⁄∕]\s?\d)")


def _one_number(m: re.Match) -> str:
    """A fraction as the one number it is. Read as two, "spray 1/2 ml" was
    grounded by a lookup that gave 2 ml, and "spray 2 ml" by one that gave
    half: four times the dose."""
    a, b, whole, gap = float(m["a"]), float(m["b"]), m["whole"], m["gap"] or ""
    if not b:
        return m.group(0)
    if whole and a < b:
        return f"{int(whole) + a / b:.3f}"
    return f"{(whole or '') + gap}{a / b:.3f}"


def _unfractioned(text: str | None) -> str:
    """Text as the amounts are read, its fractions still written as they were:
    "５ ｍｌ", "5 ㎖" and "5 ML" are all "5 ml", and nothing invisible, no
    accent and no borrowed letter stands inside a unit (folding.folded). Hindi's
    dot under a letter goes too: half the keyboards leave it out."""
    text = folding.folded(_BEFORE_FRACTION.sub(" ", text or "")).replace("\u093c", "")
    return re.sub(r"(?<=\d)o(?![a-z])", "0", text)


def _plain(text: str | None) -> str:
    """Text as the amounts are read, each fraction one number."""
    return _FRACTION.sub(_one_number, _unfractioned(text))


def _unit_key(unit: str) -> str:
    return re.sub(r"[.\s]", "", _plain(unit))


def _unit_pattern(spelling: str) -> str:
    """One spelling of UNIT_KINDS as a pattern (its dots are explained there)."""
    spelling = _plain(spelling)
    end = r"\." if spelling.endswith(".") else ""
    return r"[.\s]{0,2}".join(re.escape(part) for part in spelling.strip(".").split(".")) + end


def _either(words: str) -> str:
    """Any of these words, longest first, spelt as _plain spells them."""
    return "(?:" + "|".join(re.escape(w) for w in sorted(set(_plain(words).split()), key=lambda w: (-len(w), w))) + ")"


_KIND_OF = {_unit_key(u): kind for kind, units in UNIT_KINDS.items() for u in units.split()}
# Made from the table, so a unit the pattern finds always has a kind. Longest
# first: "मिलीग्राम" is milligrams, not "मिली" with something after it.
UNITS = "(?:" + "|".join(_unit_pattern(u) for u in sorted(
    (u for units in UNIT_KINDS.values() for u in units.split()), key=lambda u: (-len(u), u))) + ")"
# What may not follow a unit: more of a Latin word, or "metre", which makes
# "मिली" and "किलो" lengths (5 mm of rain, a case 5 km away), not doses; or the
# rest of "कपास" and "कपाशी", cotton, which begin as a cup does.
_UNIT_END = r"(?![a-z])(?!मीटर|মিটার|மீட்டர்|మీటర|ಮೀಟರ್|മീറ്റ|મીટર|ਮੀਟਰ|ମିଟର|ा[सश])"
# No letter, mark or digit before: the start of a word. \w alone leaves out
# the vowel signs of Indian scripts.
_WORD_START = r"(?<![\w\u0900-\u0d7f])"
_WORD_END = r"(?![\w\u0900-\u0d7f])"
# A number as it is written: "1,000" and "1,00,000" are one number each, and
# "2,5" is a decimal.
_N = r"(?:[1-9]\d{0,2}(?:,\d{2,3})*,\d{3}(?:\.\d+)?(?!\d)|\d+(?:[.,]\d+)?)"
NUMBER = re.compile(_N)
_DASH = r"\-\u2010-\u2015\u2212"
# What may stand between a number and its unit: "60 ml", "60-ml", "60 (ml)",
# "60 *ml*", "60+ ml", "60/ml". A full stop or a comma only when nothing but
# the unit is on its other side ("There are 5. Bags are at the office."), but for
# a colon or dots, which end no sentence.
_GAP = rf"(?:[\s{_DASH}()\[\]{{}}*_~+/|=\"'\u2018-\u201d`\u2022\u00b7]|:|\.{{2,}}|[.,;](?=\S)){{0,8}}"
# And in words: "60 approx ml", "5 heaped spoons", "5 or so bags".
_LOOSELY = (r"(?:" + _either("approx approximately about around nearly roughly or so more less full heaped heaping "
                             "level flat small big large medium plastic standard whole extra लगभग करीब तकरीबन सुमारे "
                             "अंदाजे साधारण भर भरकर भरून छोटे छोटी छोटा बड़े बड़ी बड़ा मोठे मोठी मोठा लहान")
            + _WORD_END + _GAP + "){0,3}")
_TO = rf"\s*(?:[{_DASH}~]|to|se|ते|से|থেকে|முதல்|నుండి|నుంచి|ನಿಂದ|ರಿಂದ|മുതൽ|થી|ਤੋਂ|ରୁ)\s*"
# An amount: a number, or a range ("1–2", "1 to 2"), with a unit after it.
# Only the lookups may give one. Read from _plain text.
DOSE = re.compile(rf"(?P<lo>{_N})(?:{_TO}(?P<hi>{_N}))?{_GAP}{_LOOSELY}(?P<unit>{UNITS}){_UNIT_END}")
# "2 or 60 ml": two amounts, of which only the second has its unit. Looked for
# in an answer; evidence has to say each of them itself.
_EITHER_DOSE = re.compile(rf"(?P<lo>{_N})\s*{_either('or and या और किंवा आणि व x ×')}\s*(?P<hi>{_N}){_GAP}{_LOOSELY}"
                          rf"(?P<unit>{UNITS}){_UNIT_END}")
# "ml: 60", "(ml) 60": the unit first, as a table or a label has it.
_UNIT_FIRST = re.compile(rf"{_WORD_START}(?P<unit>{UNITS}){_UNIT_END}(?P<between>[\s{_DASH}()\[\]*_=:.]{{0,6}})"
                         rf"(?P<lo>{_N})(?:{_TO}(?P<hi>{_N}))?(?P<after>\s*\S*)")
# "ಶೇಕಡ 2ರಷ್ಟು", "শতকরা 2 ভাগ": the word for per cent that stands before its
# number and never after it.
_HEADS_ITS_NUMBER = frozenset(_unit_key(u) for u in "ಶೇಕಡಾ ಶೇಕಡ ಶೇ. শতকরা शेकडा".split())
_NOT_ITS_NUMBER = frozenset(_plain("per a an each every one the in / प्रति हर एक दर").split())
_RATE = rf"(?:\s*/\s*|\s+{_either('per a an each every प्रति हर दर')}{_WORD_END}\s*)"
_FIELD_OR_WATER = _either("acre acres hectare hectares ha bigha guntha litre litres liter liters l ltr pump tank "
                          "एकड़ एकर हेक्टेयर हेक्टर बीघा बिघा गुंठा गुंठे लीटर लिटर पंप टंकी टाकी") + _WORD_END
_WORDS = r"(?P<unit>[^\s\d.,;:!?()/]+(?:\s[^\s\d.,;:!?()/]+)?)"
# "5 zorps per acre", "per litre 5 zorps": a number, a word that is no unit
# this table knows, and what it is spread over. Something is being measured
# out, and a measure nobody here can read is not passed as a bare number.
_UNREAD = (re.compile(rf"(?P<lo>{_N})(?:{_TO}(?P<hi>{_N}))?[\s{_DASH}(]+{_WORDS}\)?{_RATE}{_FIELD_OR_WATER}"),
           re.compile(rf"{_WORD_START}{_either('per each every प्रति हर दर')}\s+{_FIELD_OR_WATER}[\s,:]+"
                      rf"(?P<lo>{_N})(?:{_TO}(?P<hi>{_N}))?[\s{_DASH}(]+{_WORDS}"))
_COUNTED = frozenset(_plain(
    "lakh lakhs crore thousand hundred adult adults spot spots call calls equivalents km metre metres meter meters "
    "leaf leaves head heads sample samples row rows lure lures nest nests worm worms caterpillar caterpillars "
    "लाख हजार सौ शंभर किमी मीटर वयस्क प्रौढ धब्बे ठिपके पत्ते पाने इल्लियां इल्ली सूंडी अळी कीट कीटक मित्रकीटक कार्ड "
    "trap traps plant plants seedling seedlings spray sprays perch perches card cards times farm farms field fields "
    "case cases day days person people farmer farmers worker workers hour hours minute minutes rupee rupees egg eggs "
    "larva larvae insect insects moth moths pest pests hill hills time rs mm inch inches "
    "cm plot plots से पौधों पत्तियां अंडे अंडों चिपचिपे चिकट झाडांवर सापळ्यांचे ट्रैप जाल पौधे पौधा बार दिन घंटे रुपये सापळा सापळे झाडे रोपे वेळा दिवस तास रुपये अळ्या अंडी").split())
"""What a field has a number of that nobody pours, checked as bare numbers."""

# Amounts in words, in English, Hindi and Marathi, as farmers and models write
# them. Complete to a hundred: "sixty" and "thirteen" were not here, and "use
# sixty ml per litre" passed as a sentence with no number in it.
NUMBER_WORDS = _plain(
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen twenty thirty forty fourty fifty sixty seventy eighty ninety hundred thousand dozen couple half "
    "quarter third "
    # Hindi and Marathi in Latin letters.
    "ek do teen char chaar paanch panch pach paach chhe chhah saha saat sat aath aat nau das daha bees vees tees tis "
    "chalis chaalis chalees pachas pachaas pannas saath sattar assi nabbe sau shambhar gyarah barah terah chaudah "
    "pandrah solah satrah atharah unnis pachis pachchis dedh dhai adhai aadha adha ardha pav paav "
    # Hindi.
    "एक दो तीन चार पाँच पांच छह छः छ सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह पन्द्रह सोलह सत्रह अठारह उन्नीस बीस "
    "इक्कीस बाईस बाइस तेईस तेइस चौबीस पच्चीस छब्बीस सत्ताईस सत्ताइस अट्ठाईस अठाईस अट्ठाइस उनतीस उन्तीस तीस इकतीस "
    "इकत्तीस बत्तीस तैंतीस तेंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस उन्तालीस चालीस इकतालीस बयालीस तैंतालीस "
    "चवालीस चौवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन "
    "अट्ठावन अठावन उनसठ साठ इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर "
    "पचहत्तर छिहत्तर सतहत्तर अठहत्तर उनासी उन्यासी अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी "
    "अठासी नवासी नब्बे इक्यानवे बानवे तिरानवे चौरानवे पचानवे पंचानवे छियानवे सत्तानवे अट्ठानवे अठानवे निन्यानवे सौ "
    "हज़ार डेढ़ ढाई अढ़ाई सवा साढ़े पौन पौना पौने आधा आधी आधे चौथाई पाव दर्जन "
    # Marathi.
    "दोन पाच सहा नऊ दहा अकरा बारा तेरा चौदा पंधरा सोळा सतरा अठरा एकोणीस वीस एकवीस बावीस तेवीस चोवीस पंचवीस सव्वीस "
    "सत्तावीस अठ्ठावीस अठ्ठावीस अट्ठावीस एकोणतीस एकतीस तेहतीस तेहेतीस चौतीस पस्तीस सदतीस अडतीस एकोणचाळीस चाळीस "
    "एक्केचाळीस बेचाळीस त्रेचाळीस चव्वेचाळीस चौवेचाळीस पंचेचाळीस शेहेचाळीस सेहेचाळीस सत्तेचाळीस अठ्ठेचाळीस अट्ठेचाळीस "
    "एकोणपन्नास पन्नास एक्कावन्न एकावन्न बावन्न त्रेपन्न चोपन्न पंचावन्न छप्पन्न सत्तावन्न अठ्ठावन्न अट्ठावन्न एकोणसाठ "
    "एकसष्ट बासष्ट त्रेसष्ट चौसष्ट पासष्ट सहासष्ट सदुसष्ट अडुसष्ट एकोणसत्तर एक्काहत्तर एकाहत्तर बाहत्तर त्र्याहत्तर "
    "चौऱ्याहत्तर पंच्याहत्तर शहात्तर सत्याहत्तर अठ्ठ्याहत्तर अठ्याहत्तर एकोणऐंशी ऐंशी एक्क्याऐंशी एक्याऐंशी ब्याऐंशी "
    "त्र्याऐंशी चौऱ्याऐंशी पंच्याऐंशी शहाऐंशी सत्त्याऐंशी सत्याऐंशी अठ्ठ्याऐंशी अठ्याऐंशी एकोणनव्वद नव्वद एक्क्याण्णव "
    "एक्याण्णव ब्याण्णव त्र्याण्णव चौऱ्याण्णव पंच्याण्णव शहाण्णव सत्त्याण्णव सत्याण्णव अठ्ठ्याण्णव अठ्याण्णव नव्याण्णव "
    "शंभर शे दीड अडीच सव्वा साडे पाऊण पावणे अर्धा अर्धी अर्धे डझन").split()
_IN_WORDS = rf"{_either(' '.join(NUMBER_WORDS))}{_WORD_END}"
_IN_WORDS = rf"{_IN_WORDS}(?:[\s{_DASH}]+(?:{_either('and a aur और आणि व')}\s+){{0,2}}{_IN_WORDS}){{0,6}}"
WORDED_DOSE = re.compile(rf"{_WORD_START}(?P<words>{_IN_WORDS})(?:\s+{_either('a an of')}{_WORD_END})?{_GAP}{_LOOSELY}"
                         rf"(?P<unit>{UNITS}){_UNIT_END}")
_WORDED_UNIT_FIRST = re.compile(rf"{_WORD_START}(?P<unit>{UNITS}){_UNIT_END}\s*[:=(\[{_DASH}][\s({{\[]*"
                                rf"(?P<words>{_IN_WORDS})")

# "A cupful per litre", "a spoon of neem oil in each pump": one of something,
# with no number in it at all. Only where it is spread over water or a field:
# "a bag of seed" on its own is a thing and not a dose.
_ONE_OF = re.compile(rf"{_WORD_START}(?P<words>an?)\s+{_LOOSELY}(?P<unit>{UNITS}){_UNIT_END}"
                     rf"(?:\s+of(?:\s+[^\s\d.,;:!?]+){{1,4}}?)?"
                     rf"(?:{_RATE}|\s+(?:in|to|for)\s+(?:(?:a|an|one|each|every|the)\s+)?){_FIELD_OR_WATER}")

MIN_NAME = 5
"""Shorter names are not checked: too many are parts of ordinary words."""
NEAR = 0.86
"""How alike two spellings must be to be the same pesticide ("chloropyriphos"
and "chlorpyriphos" are; "malathion" and "mancozeb" are not)."""
NEAR_MIN = 7
"""Only names this long are matched by spelling: short ones are too alike."""


def _norm(text: str) -> str:
    from app.krishi import normalise  # noqa: PLC0415  one normaliser for the app
    return normalise(folding.spelt_out(folding.folded(text)))


def _padded(text: str) -> str:
    return f" {_norm(text)} "


MIN_SPLIT = 5
"""The shortest name looked for across the spaces and hyphens of an answer."""


def _said(names: Iterable[str], padded: str) -> list[str]:
    """Which of `names` the text holds, whole words of it, however the words
    are divided: "mono-croto phos" says monocrotophos and "sheathblight" says
    sheath blight. Only from the start of one word to the end of another, so
    a name is never found inside a longer one."""
    words = padded.split()
    run, starts, ends, at = "".join(words), set(), set(), 0
    for w in words:
        starts.add(at)
        at += len(w)
        ends.add(at)

    def split(name: str) -> bool:
        name = name.replace(" ", "")
        at = run.find(name) if len(name) >= MIN_SPLIT else -1
        while at >= 0:
            if at in starts and at + len(name) in ends:
                return True
            at = run.find(name, at + 1)
        return False

    return [n for n in names if f" {n} " in padded or split(n)
            or (len(n) == 3 and f" {' '.join(n)} " in padded)]  # "D.D.T."


# --------------------------------------------------------------------------
# Numbers
# --------------------------------------------------------------------------

def _value(n: str) -> float:
    grouped = re.fullmatch(r"[1-9]\d{0,2}(?:,\d{2,3})*,\d{3}(?:\.\d+)?", n)
    return round(float(n.replace(",", "") if grouped else n.replace(",", ".")), 3)


def numbers(text: str) -> set[float]:
    return {_value(n) for n in NUMBER.findall(_plain(text))}


# A stand-in for a name, a village or the farmer's own detail ("<<person 37>>",
# "<<place of field 1>>"): the model is sent these instead of the values
# (app.assistant.Private). Only the markers the app itself makes, spelt exactly:
# any "<<...>>" used to count, so a model that wrote "<<spray monocrotophos
# 2 ml per litre>>" had it taken out before the check and shown after it.
MARKER = re.compile(r"<<(?:(?:person|village|expert|place of field|field owner|asked name) \d+"
                    r"|name|email|phone|home|email hidden|phone hidden)>>")


def markers(*texts: str) -> set[str]:
    """The app's own markers in `texts`."""
    return {m for t in texts for m in MARKER.findall(t or "")}


def unmarked(text: str) -> str:
    """`text` without its markers, whose digits only tell them apart.
    "<<person 37>>" in a Darpan lookup once made "There are 37 open cases"
    grounded: people() numbers every user and village, so a lookup listing a
    few farmers made any number pass."""
    return MARKER.sub(" ", text or "")


def _kind(unit: str) -> str:
    key = _unit_key(unit)
    return _KIND_OF.get(key, f"unknown: {key}")


def _amounts(text: str, *, answer: bool = False) -> tuple[set[tuple[float, str]], str]:
    """(every amount in `text` as (number, kind of unit), the rest of it).

    Found one way of writing after another, each taken out before the next is
    looked for, so that no number is read twice. What is taken out is left out
    of the check of the bare numbers, so nothing is taken without being an
    amount."""
    out: set[tuple[float, str]] = set()
    rest = _plain(text)

    def take(m: re.Match) -> str:
        out.update((_value(n), _kind(m["unit"])) for n in (m["lo"], m["hi"]) if n)
        return " \n "

    def unit_first(m: re.Match) -> str:
        before = m.string[:m.start()].split()
        if before and before[-1].strip("(*_") in _NOT_ITS_NUMBER | _WORDS_FOR_NUMBERS or m.string[:m.start()].endswith("/"):
            return m.group(0)      # "per litre: 3 sprays", "in one litre (5 minutes)"
        if not _value(m["lo"]):
            return m.group(0)      # "CC0" is a licence
        # Side by side with nothing between them, only a measure that heads
        # its own number: "ml 60 per acre", not "empty the bag 2 times".
        if _unit_key(m["unit"]) not in _HEADS_ITS_NUMBER and not re.search(
                rf"[{_DASH}:=()\[\]]", m["between"]) and not re.fullmatch(
                r"\s*(?:per|/|प्रति|[.,;)]*)", m["after"]):
            return m.group(0)
        take(m)
        return f" \n {m['after']}"

    if answer:
        rest = _EITHER_DOSE.sub(take, rest)
    return out, _UNIT_FIRST.sub(unit_first, DOSE.sub(take, rest))


def _unread(text: str) -> set[tuple[float, str]]:
    """Every amount in a measure this table does not know, as (number, its
    words). What a field has a number of ("5 traps per acre") is no measure."""
    rest = _amounts(text)[1]
    return {(_value(n), m["unit"]) for pattern in _UNREAD for m in pattern.finditer(rest)
            if not _COUNTED & set(m["unit"].split()) for n in (m["lo"], m["hi"]) if n}


_WORDS_FOR_NUMBERS = frozenset(NUMBER_WORDS)


def doses(text: str) -> set[tuple[float, str]]:
    """Every amount in `text` as (number, kind of unit): "6.3 ml" and "6.3
    मिली" are both (6.3, "ml"); a range ("1–2 ml") is each of its ends."""
    return _amounts(text)[0]


def _outside_doses(text: str) -> set[float]:
    return {_value(n) for n in NUMBER.findall(_amounts(text)[1])}


def _divided(text: str) -> set[float]:
    """The two numbers of every "5/10" in `text` that measures nothing: "5/10
    farms inspected" is evidence for "5 of 10 farms". Those of "1/2 ml" are
    evidence for nothing but a half."""
    out: set[float] = set()
    plain = _unfractioned(text)
    for m in _FRACTION.finditer(plain):
        if not _amounts("1" + plain[m.end():][:40])[0] - _amounts(plain[m.end():][:40])[0]:
            out.update((_value(m["a"]), _value(m["b"])))
    return out


def doses_grounded(answer: str, evidence: str) -> bool:
    """Every amount in `answer` is one the evidence gives as an amount: the
    same number with a unit of the same kind. One in a measure this cannot
    read has to stand in the evidence in the same words."""
    answer, evidence = unmarked(answer), unmarked(evidence)
    return _amounts(answer, answer=True)[0] <= doses(evidence) and _unread(answer) <= _unread(evidence)


def numbers_grounded(answer: str, evidence: str, question: str = "") -> bool:
    """Every number in `answer` that is not part of an amount is in the
    evidence, or is one the farmer typed that is not an amount. A marker's
    number is neither. Amounts are checked whole (doses_grounded)."""
    evidence = unmarked(evidence)
    have = numbers(evidence) | _divided(evidence) | _outside_doses(unmarked(question))
    return _outside_doses(unmarked(answer)) <= have


def _worded_amounts(text: str) -> set[tuple[str, str]]:
    """Every amount written in words, as (the words, kind of unit)."""
    text = _plain(text)
    found = [*WORDED_DOSE.finditer(text), *_WORDED_UNIT_FIRST.finditer(text), *_ONE_OF.finditer(text)]
    return {(" ".join(re.split(rf"[\s{_DASH}]+", m["words"])), _kind(m["unit"])) for m in found}


def worded_amounts_grounded(answer: str, evidence: str) -> bool:
    """The whole phrase, not a part of a longer one: a lookup's "twenty five
    ml" holds the words "five ml", and does not say five."""
    return _worded_amounts(unmarked(answer)) <= _worded_amounts(unmarked(evidence))


# --------------------------------------------------------------------------
# Pesticides
# --------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _lexicon_file() -> tuple[tuple[str, ...], tuple[tuple[str, tuple[str, ...]], ...],
                             tuple[tuple[str, str, tuple[str, ...]], ...], tuple[tuple[str, str], ...]]:
    try:
        data = json.loads((KB_DIR / "pesticide_names.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return (), (), (), ()
    return (tuple(data.get("ingredients", [])),
            tuple((b["name"], tuple(b.get("spellings", []))) for b in data.get("brands", [])),
            tuple((s["name"], s.get("stands_for", s["name"]), tuple(s.get("spellings", [])))
                  for s in data.get("short_names", [])),
            tuple(data.get("same_as", {}).items()))


@lru_cache(maxsize=1)
def _short_sounds() -> tuple[tuple[str, tuple[str, ...]], ...]:
    try:
        data = json.loads((KB_DIR / "pesticide_names.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    return tuple((n, tuple(ss)) for n, ss in data.get("devanagari", {}).items())


@lru_cache(maxsize=4)
def _lexicon(kb_id: int) -> tuple[dict[str, str], dict[str, list[str]]]:
    """(every spelling -> the pesticide it names, first letter -> one-word
    spellings to compare near spellings against)."""
    kb = _KB_REF[kb_id]
    ingredients, brands, short, same_as = _lexicon_file()
    names: dict[str, str] = {}
    for n in ingredients:
        names.setdefault(_norm(n), _norm(n))
    for pid, p in kb.pesticides.items():
        if pid.startswith("_") or not isinstance(p, dict):
            continue
        own = _norm(p["name"].split("%")[0].rstrip("0123456789. "))
        for n in [p["name"], *p.get("aliases", [])]:
            names.setdefault(_norm(n), own or _norm(n))
    for brand, spellings in brands:
        for s in spellings:
            names[_norm(s)] = f"brand:{brand}"
    # The sources spell one pesticide several ways ("chlorpyriphos"). Which
    # spellings are one is a list read by hand, never worked out from how alike
    # they look or sound: permethrin is not cypermethrin.
    for spelling, name in same_as:
        names[_norm(spelling)] = names.get(_norm(name), _norm(name))
    names = {k: v for k, v in names.items() if len(k) >= MIN_NAME}
    # DDT, BHC, HCH: banned, and called by three letters. Too short for the
    # rule above, so they come from their own list, with the long name each
    # stands for: "DDT" and "dichloro diphenyl trichloroethane" are one.
    for name, stands_for, spellings in short:
        for s in (name, *spellings):
            names[_norm(s)] = _norm(stands_for)
        names.setdefault(_norm(stands_for), _norm(stands_for))
    # And ingredients too short to know by their sound, written out ("फोरेट").
    for name, spellings in _short_sounds():
        for s in spellings:
            names[_norm(s)] = names.get(_norm(name), _norm(name))
    by_letter: dict[str, list[str]] = {}
    for k in names:
        if " " not in k and len(k) >= NEAR_MIN and k.isascii():
            by_letter.setdefault(k[0], []).append(k)
    return names, by_letter


@lru_cache(maxsize=1)
def _everyday() -> dict[str, str]:
    """Trade names that are also everyday words ("Saaf" is clean, "Tilt",
    "Score"): every spelling -> its brand."""
    try:
        data = json.loads((KB_DIR / "pesticide_names.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {_norm(s): f"brand:{b['name']}" for b in data.get("everyday_brands", []) for s in b.get("spellings", [])}


# Where a product stands: straight after the order to use it, or straight
# before its amount, its kind or "ka spray". "Spray Saaf", "Saaf 2 g", "साफ का
# छिड़काव"; not "saaf paani", "pump saaf karein" or "spray a clean leaf".
_ORDER = frozenset("""spray spraying sprayed use using used apply applying applied try buy put give add mix pour take
    chhidak chidak chhidke chhidko dalo daalo dale daale dalein daalein lagao lagaye lagayein lagaen lagaein vapra vapara favara
    phavara mara ghya kharida khareedein छिड़कें छिडकें छिड़को फवारा फवारावे वापरा वापरावे डालें डालो डाले लगाएं लगाएँ लगाओ लगाये
    मारा टाका घ्या द्या खरीदें""".split())
_AFTER_NAME = re.compile(r"^(?:\d|(?:powder|fungicide|insecticide|pesticide|spray|dawa|dava|दवा|औषध|पावडर|पाउडर|बुरशीनाशक|"
                         r"कीटकनाशक|कीटनाशक|फफूंदनाशक)$)")
_OF = frozenset("of ka ki ke ko cha chi che का की के को चा ची चे the some".split())
_SPRAY_WORD = re.compile(r"^(?:spray|chhid|chid|favar|phavar|vapar|vapra|lag[ae]|dal|daal|istemal|istamal|upyog|prayog|use$|"
                         r"छिड़क|छिडक|फवार|वापर|डाल|लगा|लावा|टाका|मारा|इस्तेमाल|उपयोग|प्रयोग)")
_IN = frozenset("mein me mai main में मे madhe मध्ये".split())
_CLEANED = frozenset("pani paani water पानी पाणी pump tank पंप टंकी kar karo karke karein kare karen करें करके करो करा करून "
                     "hath haath हाथ हात kapda kapde कपड़े कपडे".split())


def everyday_asked(text: str) -> str | None:
    """The everyday-word trade name a question asks about ("can I use saaf on
    blast"), as it is written there."""
    words = _padded(text).split()
    return next((w for i, w in enumerate(words) if w in _everyday() and _everyday_named(words[max(0, i - 2):i + 3])), None)


def _everyday_named(words: list[str]) -> set[str]:
    """The everyday words in `words` that stand where a product stands, each
    as its brand."""
    out: set[str] = set()
    for i, w in enumerate(words):
        brand = _everyday().get(w)
        if not brand:
            continue
        after = words[i + 1:i + 3]
        # Only "saaf" has a clean to be: "spray Tilt pani mein milakar" is a
        # product in water. "Spray saaf pani mein" could be either, and is
        # taken for the product.
        if brand == "brand:Saaf" and after and after[0] in _CLEANED and not (len(after) > 1 and after[1] in _IN):
            continue
        before = words[max(0, i - 2):i]
        ordered = bool(before) and (before[-1] in _ORDER or (before[-1] in _OF and len(before) > 1 and before[0] in _ORDER))
        amount = bool(after) and (bool(_AFTER_NAME.match(after[0])) or bool(_SPRAY_WORD.match(after[0]))
                                  or (after[0] in _OF and len(after) > 1 and bool(_SPRAY_WORD.match(after[1]))))
        if ordered or amount:
            out.add(brand)
    return out


_KB_REF: dict[int, KB] = {}


def _register(kb: KB) -> int:
    _KB_REF[id(kb)] = kb
    return id(kb)


# --------------------------------------------------------------------------
# Pesticides written in Devanagari
#
# Krishi's model answers in Hindi and Marathi, and writes a pesticide as it is
# said: "मोनोक्रोटोफॉस". The lexicon is in Latin letters (its sources are), so
# a name in Devanagari is compared by its sound: both spellings are reduced to
# their consonants, in one Latin spelling ("monocrotophos" and "मोनोक्रोटोफॉस"
# are both "mnkrtfs"). Vowels are left out because the two scripts write them
# differently ("chlorpyrifos" / "क्लोरपायरीफॉस").
# --------------------------------------------------------------------------

_CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l", "ळ": "l", "व": "v",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h", "क़": "q", "ख़": "kh", "ग़": "g", "ज़": "z", "ड़": "r", "ढ़": "rh",
    "फ़": "f", "ऱ": "r", "य़": "y",
}
# Vowels, vowel signs and marks: only what stands for a consonant matters
# (the nasal "ं" before a consonant, "ृ" for "ri"); the virama and the nukta
# are nothing of their own, and the rest is a vowel.
_SIGNS = {"ं": "n", "ँ": "n", "ः": "h", "ृ": "ri", "ऋ": "ri", "्": "", "़": "", "\u200d": "", "\u200c": ""}
_DEVANAGARI = re.compile(r"[\u0900-\u097f]")

MIN_SOUND = 5
"""Names whose consonants are fewer than this are not looked for in
Devanagari: "फोरेट" (phorate) sounds like a dozen ordinary words ("फेरीत").
Measured on every Hindi and Marathi line the app has, a word with five or
more matched only real pesticide names."""
NEAR_SOUND = 7
"""Only sounds this long are matched nearly: a misspelling
("इमिडाक्लोरोप्रिड") or a Marathi ending ("ट्रायसायक्लाझोलचा")."""


def _latin(word: str) -> str:
    """A Devanagari word in Latin letters, consonants exact, vowels roughly."""
    out = []
    for ch in unicodedata.normalize("NFC", word):
        if ch in _CONSONANTS:
            out.append(_CONSONANTS[ch])
        elif ch in _SIGNS:
            out.append(_SIGNS[ch])
        elif _DEVANAGARI.match(ch):
            out.append("a")  # any other vowel or vowel sign
        elif ch.isascii() and ch.isalpha():
            out.append(ch.lower())
    return "".join(out)


_SOUNDS = (("ph", "f"), ("chl", "kl"), ("chr", "kr"), ("ch", "c"), ("ck", "k"), ("qu", "kv"))


def _sound(latin: str) -> str:
    """The consonants of a Latin spelling, as they sound: "c" before e, i, y
    is "s" (cypermethrin, सायपरमेथ्रिन), "x" and Marathi's "क्झ" are one sound
    (thiamethoxam, थायामेथोक्झाम), "z" is Hindi's "ज" and Marathi's "झ"."""
    w = re.sub(r"[^a-z]", "", latin.lower())
    for a, b in _SOUNDS:
        w = w.replace(a, b)
    w = re.sub(r"c(?=[eiy])", "s", w).replace("c", "k").replace("q", "k").replace("x", "ks").replace("z", "j")
    w = w.replace("w", "v").replace("h", "")
    w = re.sub(r"m(?=[pb])", "n", w)
    w = re.sub(r"^ps", "s", w)  # the p of pseudomonas is not said
    w = re.sub(r"[aeiouy]", "", w).replace("ks", "x").replace("kj", "x")
    return re.sub(r"(.)\1+", r"\1", w)


@lru_cache(maxsize=4)
def _sounds(kb_id: int) -> dict[str, tuple[tuple[str, int], ...]]:
    """sound -> (lexicon spelling, how many words it has), for every Latin
    spelling whose sound is long enough to tell apart (MIN_SOUND)."""
    names, _ = _lexicon(kb_id)
    out: dict[str, set[tuple[str, int]]] = {}
    for n in names:
        if not n.isascii():
            continue
        s = _sound(n.replace(" ", ""))
        if len(s) >= MIN_SOUND:
            out.setdefault(s, set()).add((n, len(n.split())))
    return {s: tuple(sorted(v)) for s, v in out.items()}


def _nearest(word: str, others: Iterable[str], longer: int) -> list[str]:
    """The spellings nearest to `word`: at least NEAR alike, the same first
    letter, at most `longer` letters longer or shorter. Only the closest, all
    of them when several are: "cypermethrine" is cypermethrin misspelt, and
    not also permethrin, which is a different insecticide a little less like it."""
    alike = {o: SequenceMatcher(None, word, o).ratio() for o in others
             if o[0] == word[0] and abs(len(o) - len(word)) <= longer}
    best = max(alike.values(), default=0.0)
    return [o for o, r in alike.items() if r == best] if best >= NEAR else []


def _devanagari_named(kb: KB, words: list[str], near: bool) -> set[str]:
    """The lexicon's names that Devanagari words in `words` say. A run of up
    to three words is read together ("लैम्ब्डा सायहॅलोथ्रिन"), but only as a
    name with at least that many words: three ordinary words in a row can
    sound like one long name."""
    sounds = _sounds(_register(kb))
    found: set[str] = set()
    for i, w in enumerate(words):
        if not _DEVANAGARI.search(w):
            continue
        for size in (1, 2, 3):
            run = words[i:i + size]
            if len(run) < size or not all(_DEVANAGARI.match(x) for x in run):
                break
            s = _sound(_latin("".join(run)))
            if len(s) < MIN_SOUND:
                continue
            found.update(n for n, n_words in sounds.get(s, ()) if n_words >= size)
            if near and size == 1 and len(s) >= NEAR_SOUND and s not in sounds:
                found.update(n for other in _nearest(s, (o for o in sounds if len(o) >= NEAR_SOUND), 2)
                             for n, _ in sounds[other])
    return found


def _split_by_sound(kb: KB, words: list[str]) -> set[str]:
    """One-word names an answer writes in pieces and not quite as the lexicon
    does ("mono crotofos", "मोनो क्रोटो फॉस"): two to four words in a row that
    together sound exactly like one, long enough to be no accident."""
    sounds = _sounds(_register(kb))
    found: set[str] = set()
    for i in range(len(words)):
        for size in (2, 3, 4):
            run = "".join(words[i:i + size])
            if i + size > len(words) or not run.isalpha() and not _DEVANAGARI.search(run):
                break
            s = _sound(_latin(run))
            if len(s) >= NEAR_SOUND:
                found.update(n for n, n_words in sounds.get(s, ()) if n_words < size)
    return found


def pesticides_named(kb: KB, text: str, near: bool = True) -> set[str]:
    """The pesticides `text` names, each as its own spelling in the lexicon:
    exact names of any length, names in Devanagari by their sound and, with
    `near`, near spellings of one-word names. The evidence is read exactly
    (it is the app's own spelling); an answer is read with near spellings, so
    a misspelt name is still caught."""
    names, by_letter = _lexicon(_register(kb))
    padded = _padded(text)
    found = set(_said(names, padded))
    found |= _devanagari_named(kb, padded.split(), near)
    if near:
        found |= _split_by_sound(kb, padded.split())
    for w in set(padded.split()) if near else ():
        if w in names or len(w) < NEAR_MIN or not w.isascii():
            continue
        found.update(_nearest(w, by_letter.get(w[0], []), 3))
    return found


def pesticides_grounded(kb: KB, answer: str, evidence: str) -> bool:
    """Every pesticide the answer names, the evidence names too: the same one
    in the lexicon, under whichever spelling. Two names that only look or
    sound alike are two pesticides (permethrin is no answer to a lookup that
    gave cypermethrin)."""
    names, _ = _lexicon(_register(kb))
    said = {names[n] for n in pesticides_named(kb, answer)} | _everyday_named(_padded(answer).split())
    if not said:
        return True
    gave = {names[n] for n in pesticides_named(kb, evidence, near=False)} | _everyday_named(_padded(evidence).split())
    return said <= gave


_ALSO_NAMES = frozenset({"brand:Karate", "brand:Solomon", "brand:Alika", "brand:Tata Manik", "brand:Matador"})
"""Trade names that people are called too: Karate is a Marathi surname. An
answer with one in it is still checked once the name is written in."""
_SPRAYING = re.compile(rf"{_WORD_START}(?:spray|chhidak|chidak|favar|phavar|छिड़क|छिडक|फवार)")
_POURED = frozenset({"ml", "l", "mg", "kg", "%", "spoon", "drop"})
"""Kinds of unit a name is never made of. "Gram" is left out: it is how many a
village's name ends ("Das Gram")."""


def reads_as_advice(text: str) -> bool:
    """Whether a typed name is really advice: a pesticide, an amount, or the
    order to spray. For names.py, which every form that takes a name asks."""
    from app.kb import get_kb  # noqa: PLC0415
    kb = get_kb()
    names, _ = _lexicon(_register(kb))
    if {names[n] for n in pesticides_named(kb, text, near=False)} - _ALSO_NAMES or _everyday_named(_padded(text).split()):
        return True
    return bool(_SPRAYING.search(_plain(text)) or doses(text) or _unread(text)
                or {kind for _, kind in _worded_amounts(text)} & _POURED)


# --------------------------------------------------------------------------
# Pests and diseases
# --------------------------------------------------------------------------

@lru_cache(maxsize=4)
def _target_names(kb_id: int) -> dict[str, frozenset[str]]:
    """Every name a pest or disease goes by -> the targets it can mean. Names
    that are only a common word ("rust", "करपा") name nothing on their own."""
    from app import cropqa  # noqa: PLC0415  cropqa imports the model, which imports nothing of this
    kb = _KB_REF[kb_id]
    generic = {_norm(w) for w in cropqa.GENERIC}
    crop_words = {_norm(w) for ws in cropqa.CROP_WORDS.values() for w in ws}
    out: dict[str, set[str]] = {}
    for tid, aliases in cropqa._aliases(cropqa._register(kb)).items():
        for a in map(_norm, aliases):
            if len(a) < MIN_NAME or a in crop_words or (len(a.split()) == 1 and a in generic):
                continue
            out.setdefault(a, set()).add(tid)
    return {a: frozenset(t) for a, t in out.items()}


def targets_named(kb: KB, text: str) -> list[frozenset[str]]:
    """Each pest or disease name in `text`, as the targets it can mean. A
    longer name wins over the shorter one inside it ("leaf blast" over "blast")."""
    known = _target_names(_register(kb))
    out: list[frozenset[str]] = []
    taken: list[str] = []
    for a in sorted(_said(known, _padded(text)), key=lambda a: (-len(a), a)):
        if not any(f" {a} " in f" {t} " for t in taken):
            out.append(known[a])
            taken.append(a)
    return out


def targets_grounded(kb: KB, answer: str, evidence: str) -> bool:
    """Every pest or disease the answer names is one the evidence names."""
    said = targets_named(kb, answer)
    if not said:
        return True
    have: set[str] = set().union(*targets_named(kb, evidence)) if evidence else set()
    return all(tids & have for tids in said)


# --------------------------------------------------------------------------
# All of it
# --------------------------------------------------------------------------

def why_not(kb: KB, answer: str, evidence: str, question: str = "") -> str | None:
    """None when `answer` says nothing the evidence does not; otherwise what it
    added, for the log. The app's own markers are taken out of all three first:
    they stand for names, and what they are filled with is checked where it is
    known (assistant.refusal). Anything else in "<<...>>" is the model's own
    writing, and is refused whatever it says. Each check reads the text in one
    folded form (folding.folded), so no spelling of a name or a unit that looks
    the same to a reader is a different one here."""
    answer, evidence, question = (unmarked(t) for t in (answer, evidence, question))
    if re.search("<<|>>", folding.folded(answer)):
        return "a marker the app did not make"
    if not doses_grounded(answer, evidence):
        return "an amount no lookup gave"
    if not numbers_grounded(answer, evidence, question):
        return "a number no lookup gave"
    if not worded_amounts_grounded(answer, evidence):
        return "an amount in words"
    if not pesticides_grounded(kb, answer, evidence):
        return "a pesticide no lookup named"
    if not targets_grounded(kb, answer, evidence):
        return "a pest or disease no lookup named"
    return None


def grounded(kb: KB, answer: str, evidence: str, question: str = "") -> bool:
    return why_not(kb, answer, evidence, question) is None
