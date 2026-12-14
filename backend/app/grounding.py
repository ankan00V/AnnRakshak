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

  * Numbers. Every number in the answer is one the evidence holds. A number the
    farmer typed may be repeated ("in the next 3 days"), but never a dose: an
    amount with a unit ("5 ml", "2 g", "10%") counts only when a lookup gave it.
    The digits inside a marker ("<<person 37>>") count for neither side.
  * Amounts in words. "five ml per litre" has no digit to check, so any amount
    written in words is refused unless the evidence says it in the same words.
  * Pesticides, by ingredient and by trade name. Every one India has a record
    of (backend/kb/pesticide_names.json: CIB&RC's register, the DPPQS
    consumption returns, the banned and restricted lists, and the trade names
    the Kisan Call Centre's answers use), with near spellings ("chloropyriphos")
    caught too. One the evidence does not name is refused, banned or not.
  * Pest and disease names. Any the app knows, in any of its languages, must be
    one a lookup returned or the farmer's own records hold. "Your rice has
    blast" from a description of brown spots is the model diagnosing from
    words, which the app never does.
"""

from __future__ import annotations

import json
import re
from difflib import SequenceMatcher
from functools import lru_cache

from app.config import KB_DIR
from app.kb import KB

UNITS = (r"(?:ml|millilit(?:er|re)s?|mg|g|gm|gms|grams?|kg|kgs|kilos?|kilograms?|lit(?:er|re)s?|l|ltr|"
         r"%|percent|per\s*cent|ppm|cc|मिली|मिलीलीटर|मि\.ली\.?|ग्राम|ग्रॅम|किलो|किग्रा|लीटर|लिटर|प्रतिशत|टक्के)")
NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
# An amount: a number with a unit after it. Only the lookups may give one.
DOSE = re.compile(rf"\d+(?:[.,]\d+)?\s*{UNITS}(?![a-z])", re.I)
# Amounts in words, in English, Hindi and Marathi, as farmers and models write them.
NUMBER_WORDS = ("one two three four five six seven eight nine ten eleven twelve fifteen twenty thirty forty fifty "
                "hundred half quarter ek do teen char chaar paanch panch pach chhe saat aath nau das bees pachas "
                "sau aadha ardha एक दो तीन चार पाँच पांच छह सात आठ नौ दस बीस पचास सौ आधा दोन पाच सहा नऊ दहा "
                "वीस पन्नास शंभर अर्धा").split()
WORDED_DOSE = re.compile(rf"(?<![\wऀ-ॿ])(?:{'|'.join(map(re.escape, NUMBER_WORDS))})"
                         rf"(?:[\s-]+(?:{'|'.join(map(re.escape, NUMBER_WORDS))}))*\s+{UNITS}(?![a-z])", re.I)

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

def numbers(text: str) -> set[float]:
    out = set()
    for n in NUMBER.findall(text or ""):
        try:
            out.add(round(float(n.replace(",", ".")), 3))
        except ValueError:
            continue
    return out


# A stand-in for a name, a village or the farmer's own detail ("<<person 37>>",
# "<<place of field 1>>"): the model is sent these instead of the values
# (app.assistant.Private). Its digits only tell markers apart.
MARKER = re.compile(r"<<[^<>]*>>")


def unmarked(text: str) -> str:
    """`text` without its markers. "<<person 37>>" in a Darpan lookup once
    made "There are 37 open cases" grounded: people() numbers every user and
    village, so a lookup listing a few farmers made any number pass."""
    return MARKER.sub(" ", text or "")


def numbers_grounded(answer: str, evidence: str, question: str = "") -> bool:
    """Every number in `answer` is in the evidence, or is one the farmer typed
    that is not an amount. A marker's number is neither."""
    have = numbers(unmarked(evidence)) | numbers(DOSE.sub(" ", unmarked(question)))
    return numbers(unmarked(answer)) <= have


def worded_amounts_grounded(answer: str, evidence: str) -> bool:
    answer, evidence = unmarked(answer), unmarked(evidence)
    low_evidence = " ".join((evidence or "").lower().split())
    return all(" ".join(m.group(0).lower().split()) in low_evidence for m in WORDED_DOSE.finditer(answer or ""))


# --------------------------------------------------------------------------
# Pesticides
# --------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _lexicon_file() -> tuple[tuple[str, ...], tuple[tuple[str, tuple[str, ...]], ...]]:
    try:
        data = json.loads((KB_DIR / "pesticide_names.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return (), ()
    return (tuple(data.get("ingredients", [])),
            tuple((b["name"], tuple(b.get("spellings", []))) for b in data.get("brands", [])))


@lru_cache(maxsize=4)
def _lexicon(kb_id: int) -> tuple[dict[str, str], dict[str, list[str]]]:
    """(every spelling -> the pesticide it names, first letter -> one-word
    spellings to compare near spellings against)."""
    kb = _KB_REF[kb_id]
    ingredients, brands = _lexicon_file()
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
    names = {k: v for k, v in names.items() if len(k) >= MIN_NAME}
    by_letter: dict[str, list[str]] = {}
    for k in names:
        if " " not in k and len(k) >= NEAR_MIN and k.isascii():
            by_letter.setdefault(k[0], []).append(k)
    return names, by_letter


_KB_REF: dict[int, KB] = {}


def _register(kb: KB) -> int:
    _KB_REF[id(kb)] = kb
    return id(kb)


def pesticides_named(kb: KB, text: str, near: bool = True) -> set[str]:
    """The pesticides `text` names, each as its own spelling in the lexicon:
    exact names of any length and, with `near`, near spellings of one-word
    names. The evidence is read exactly (it is the app's own spelling); an
    answer is read with near spellings, so a misspelt name is still caught."""
    names, by_letter = _lexicon(_register(kb))
    padded = _padded(text)
    found = {n for n in names if f" {n} " in padded}
    for w in set(padded.split()) if near else ():
        if w in names or len(w) < NEAR_MIN or not w.isascii():
            continue
        near = [n for n in by_letter.get(w[0], []) if abs(len(n) - len(w)) <= 3
                and SequenceMatcher(None, w, n).ratio() >= NEAR]
        found.update(near)
    return found


def _same_pesticide(a: str, b: str, names: dict[str, str]) -> bool:
    if a == b or names.get(a) == names.get(b):
        return True
    return " " not in a and " " not in b and SequenceMatcher(None, a, b).ratio() >= NEAR


def pesticides_grounded(kb: KB, answer: str, evidence: str) -> bool:
    """Every pesticide the answer names, the evidence names too."""
    names, _ = _lexicon(_register(kb))
    said = pesticides_named(kb, answer)
    if not said:
        return True
    have = pesticides_named(kb, evidence, near=False)
    return all(any(_same_pesticide(s, h, names) for h in have) for s in said)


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

def why_not(kb: KB, answer: str, evidence: str, question: str = "") -> str | None:
    """None when `answer` says nothing the evidence does not; otherwise what it
    added, for the log. Markers are taken out of all three first: they stand
    for names, and are filled in only after this check."""
    answer, evidence, question = unmarked(answer), unmarked(evidence), unmarked(question)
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
