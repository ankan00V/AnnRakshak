"""What a model-written answer may say: only what the app's own lookups said.

Krishi and Darpan let a language model phrase answers (app.assistant,
krishi._personal). A model is very willing to add a number, a pesticide or a
diagnosis of its own, and its instructions saying "never" are not a guarantee,
so every answer is checked here before anyone reads it. One that fails is
dropped and the caller's fixed answer is shown instead.

Four things are checked, each against the evidence: what the lookups returned
and the app's own instructions — never the farmer's question. A farmer who
types "can I mix 5 ml chlorpyrifos per litre?" must not get the 5 ml or the
chlorpyrifos back as if the app had said them.

  * Amounts. Every amount with a unit in the answer ("5 ml", "2 g", "10%",
    "1 litre") must be an amount the evidence gives: the same number with a
    unit of the same kind ("मिली" is "ml"). A bare number elsewhere in the
    evidence does not do: a field sheet says "Field 1" and "2.0 acres", and
    "use 2 g per litre" or "spray 1 litre per acre" once passed on them. An
    amount whose unit has no kind counts as given by nothing, never skipped.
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
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable
from difflib import SequenceMatcher
from functools import lru_cache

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
    "ml": ("ml mls m.l cc c.c milli.liter milli.liters milli.litre milli.litres "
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
    "l": ("l lt ltr ltrs liter liters litre litres लीटर लिटर लि. ली. লিটার லிட்டர் లీటర లీటర్ ಲೀಟರ್ ಲಿಟರ್ "
          "ലിറ്റർ ലിറ്റര ലിറ്ററ લિટર લીટર ਲੀਟਰ ਲਿਟਰ ଲିଟର"),
    "%": ("% pct percent per.cent प्रतिशत फीसदी टक्के टक्का শতাংশ சதவீத சதவிகித శాతం శాతా ಪ್ರತಿಶತ ശതമാന ટકા "
          "ਪ੍ਰਤੀਸ਼ਤ ਫੀਸਦੀ ପ୍ରତିଶତ"),
    "ppm": "ppm p.p.m पी.पी.एम পি.পি.এম பி.பி.எம் పి.పి.ఎం ಪಿ.ಪಿ.ಎಂ പി.പി.എം પી.પી.એમ ਪੀ.ਪੀ.ਐਮ ପି.ପି.ଏମ",
    "teaspoon": "tsp teaspoon teaspoons tea.spoon tea.spoons",
    "tablespoon": "tbsp tablespoon tablespoons table.spoon table.spoons",
    "spoon": ("spoon spoons spoonful spoonfuls चम्मच चमचा चमचे চামচ ஸ்பூன் கரண்டி స్పూన్ చెంచా ಚಮಚ സ്പൂൺ ચમચી ચમચા "
              "ਚਮਚ ଚାମଚ"),
    "cap": "capful capfuls ढक्कन झाकण",
    "cup": "cup cups कप",
    "oz": "oz ounce ounces",
    "gallon": "gallon gallons",
    "tonne": "ton tons tonne tonnes टन",
}


def _plain(text: str | None) -> str:
    """Text as the amounts are read: "５ ｍｌ", "5 ㎖" and "5 ML" are all
    "5 ml" (NFKC), and nothing invisible stands between a number and its unit."""
    text = unicodedata.normalize("NFKC", text or "").casefold()
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cf")


def _unit_key(unit: str) -> str:
    return re.sub(r"[.\s]", "", _plain(unit))


def _unit_pattern(spelling: str) -> str:
    """One spelling of UNIT_KINDS as a pattern (its dots are explained there)."""
    spelling = _plain(spelling)
    end = r"\." if spelling.endswith(".") else ""
    return r"[.\s]{0,2}".join(re.escape(part) for part in spelling.strip(".").split(".")) + end


_KIND_OF = {_unit_key(u): kind for kind, units in UNIT_KINDS.items() for u in units.split()}
# Made from the table, so a unit the pattern finds always has a kind. Longest
# first: "मिलीग्राम" is milligrams, not "मिली" with something after it.
UNITS = "(?:" + "|".join(_unit_pattern(u) for u in sorted(
    (u for units in UNIT_KINDS.values() for u in units.split()), key=lambda u: (-len(u), u))) + ")"
# What may not follow a unit: more of a Latin word, or "metre", which makes
# "मिली" and "किलो" lengths (5 mm of rain, a case 5 km away), not doses.
_UNIT_END = r"(?![a-z])(?!मीटर|মিটার|மீட்டர்|మీటర|ಮೀಟರ್|മീറ്റ|મીટર|ਮੀਟਰ|ମିଟର)"
# A number as it is written: "1,000" and "1,00,000" are one number each, and
# "2,5" is a decimal.
_N = r"(?:[1-9]\d{0,2}(?:,\d{2,3})*,\d{3}(?:\.\d+)?(?!\d)|\d+(?:[.,]\d+)?)"
NUMBER = re.compile(_N)
_DASH = r"\-\u2010-\u2015\u2212"
# An amount: a number, or a range ("1–2", "1 to 2"), with a unit after it.
# Only the lookups may give one. Read from _plain text.
DOSE = re.compile(rf"(?P<lo>{_N})(?:\s*(?:[{_DASH}~]|to|से|ते|থেকে|முதல்|నుండి|ನಿಂದ|മുതൽ|થી|ਤੋਂ|ରୁ)\s*(?P<hi>{_N}))?"
                  rf"[\s{_DASH}]*(?P<unit>{UNITS}){_UNIT_END}")
# Amounts in words, in English, Hindi and Marathi, as farmers and models write them.
NUMBER_WORDS = ("one two three four five six seven eight nine ten eleven twelve fifteen twenty thirty forty fifty "
                "hundred half quarter ek do teen char chaar paanch panch pach chhe saat aath nau das bees pachas "
                "sau aadha ardha एक दो तीन चार पाँच पांच छह सात आठ नौ दस बीस पचास सौ आधा दोन पाच सहा नऊ दहा "
                "वीस पन्नास शंभर अर्धा").split()
WORDED_DOSE = re.compile(rf"(?<![\wऀ-ॿ])(?:{'|'.join(map(re.escape, NUMBER_WORDS))})"
                         rf"(?:[\s-]+(?:{'|'.join(map(re.escape, NUMBER_WORDS))}))*\s+{UNITS}{_UNIT_END}")

MIN_NAME = 5
"""Shorter names are not checked: too many are parts of ordinary words."""
NEAR = 0.86
"""How alike two spellings must be to be the same pesticide ("chloropyriphos"
and "chlorpyriphos" are; "malathion" and "mancozeb" are not)."""
NEAR_MIN = 7
"""Only names this long are matched by spelling: short ones are too alike."""


def _norm(text: str) -> str:
    from app.krishi import normalise  # noqa: PLC0415  one normaliser for the app
    return normalise(text)


def _padded(text: str) -> str:
    return f" {_norm(text)} "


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


def doses(text: str) -> set[tuple[float, str]]:
    """Every amount in `text` as (number, kind of unit): "6.3 ml" and "6.3
    मिली" are both (6.3, "ml"); a range ("1–2 ml") is each of its ends.

    A unit with no kind is an amount of its own unknown kind, never skipped:
    numbers_grounded leaves amounts to this check, so one passed over here was
    checked nowhere."""
    out = set()
    for m in DOSE.finditer(_plain(text)):
        key = _unit_key(m.group("unit"))
        kind = _KIND_OF.get(key, f"unknown: {key}")
        out.update((_value(n), kind) for n in (m.group("lo"), m.group("hi")) if n)
    return out


def _outside_doses(text: str) -> set[float]:
    return numbers(DOSE.sub(" ", _plain(text)))


def doses_grounded(answer: str, evidence: str) -> bool:
    """Every amount in `answer` is one the evidence gives as an amount: the
    same number with a unit of the same kind."""
    return doses(unmarked(answer)) <= doses(unmarked(evidence))


def numbers_grounded(answer: str, evidence: str, question: str = "") -> bool:
    """Every number in `answer` that is not part of an amount is in the
    evidence, or is one the farmer typed that is not an amount. A marker's
    number is neither. Amounts are checked whole (doses_grounded)."""
    have = numbers(unmarked(evidence)) | _outside_doses(unmarked(question))
    return _outside_doses(unmarked(answer)) <= have


def worded_amounts_grounded(answer: str, evidence: str) -> bool:
    answer, evidence = _plain(unmarked(answer)), " ".join(_plain(unmarked(evidence)).split())
    return all(" ".join(m.group(0).split()) in evidence for m in WORDED_DOSE.finditer(answer))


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
    by_letter: dict[str, list[str]] = {}
    for k in names:
        if " " not in k and len(k) >= NEAR_MIN and k.isascii():
            by_letter.setdefault(k[0], []).append(k)
    return names, by_letter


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
        if not _DEVANAGARI.match(w):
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


def pesticides_named(kb: KB, text: str, near: bool = True) -> set[str]:
    """The pesticides `text` names, each as its own spelling in the lexicon:
    exact names of any length, names in Devanagari by their sound and, with
    `near`, near spellings of one-word names. The evidence is read exactly
    (it is the app's own spelling); an answer is read with near spellings, so
    a misspelt name is still caught."""
    names, by_letter = _lexicon(_register(kb))
    padded = _padded(text)
    found = {n for n in names if f" {n} " in padded}
    found |= _devanagari_named(kb, padded.split(), near)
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
    said = {names[n] for n in pesticides_named(kb, answer)}
    return not said or said <= {names[n] for n in pesticides_named(kb, evidence, near=False)}


# --------------------------------------------------------------------------
# Pests and diseases
# --------------------------------------------------------------------------

@lru_cache(maxsize=4)
def _target_names(kb_id: int) -> dict[str, frozenset[str]]:
    """Every name a pest or disease goes by -> the targets it can mean. Names
    that are only a common word ("rust", "करपा") name nothing on their own."""
    from app import cropqa  # noqa: PLC0415  cropqa imports the model, which imports nothing of this
    kb = _KB_REF[kb_id]
    crop_words = {_norm(w) for ws in cropqa.CROP_WORDS.values() for w in ws}
    out: dict[str, set[str]] = {}
    for tid, aliases in cropqa._aliases(cropqa._register(kb)).items():
        for a in aliases:
            if len(a) < MIN_NAME or a in crop_words or (len(a.split()) == 1 and a in cropqa.GENERIC):
                continue
            out.setdefault(a, set()).add(tid)
    return {a: frozenset(t) for a, t in out.items()}


def targets_named(kb: KB, text: str) -> list[frozenset[str]]:
    """Each pest or disease name in `text`, as the targets it can mean. A
    longer name wins over the shorter one inside it ("leaf blast" over "blast")."""
    padded = _padded(text)
    out: list[frozenset[str]] = []
    taken: list[str] = []
    for a, tids in sorted(_target_names(_register(kb)).items(), key=lambda kv: -len(kv[0])):
        if f" {a} " in padded and not any(f" {a} " in f" {t} " for t in taken):
            out.append(tids)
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

def _readable(text: str) -> str:
    """Fullwidth letters as ordinary ones, and no invisible character inside a
    word ("mono\u00adcrotophos"), or a name would not be read as itself. The
    joiners stay: Devanagari spells with them."""
    return "".join(ch for ch in unicodedata.normalize("NFKC", text)
                   if unicodedata.category(ch) != "Cf" or ch in "\u200c\u200d")


def why_not(kb: KB, answer: str, evidence: str, question: str = "") -> str | None:
    """None when `answer` says nothing the evidence does not; otherwise what it
    added, for the log. The app's own markers are taken out of all three first:
    they stand for names, and what they are filled with is checked where it is
    known (assistant.refusal). Anything else in "<<...>>" is the model's own
    writing, and is refused whatever it says."""
    answer, evidence, question = (_readable(unmarked(t)) for t in (answer, evidence, question))
    if "<<" in answer or ">>" in answer:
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
