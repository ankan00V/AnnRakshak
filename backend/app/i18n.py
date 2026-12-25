# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Languages for farmers across India.

English, Hindi and Marathi are authored by hand in the knowledge base (the
PS is Maharashtra's). Seven more are in the menu: Bengali, Tamil, Telugu,
Kannada, Malayalam, Gujarati and Punjabi. They are machine translated ONCE
from the approved English (IndicTrans2, Bhashini or Sarvam-Translate;
translate_i18n.py), placeholders protected, and saved to kb/i18n/<lang>.json:
a reviewable, committed translation memory (English source -> translation).
Nothing is translated on the request path; a string missing from memory shows
in English.

Odia has a memory too and is not in the menu (LANGS): our voice provider
has no Odia voice yet. A farmer who types Odia to
Krishi is still answered in it (TEXT_LANGS).

Never machine translated: pesticide verdicts (app.engine.labelcheck), which
stay exactly as authored — English in the new languages until reviewed.
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

from app.config import KB_DIR

# Odia ("od") is switched off for now: Bhashini, the voice provider, does not
# answer Odia speech requests (every attempt hung past 60 s), and a language the
# app cannot read aloud should not be offered. Its translations stay in
# kb/i18n/od.json and frontend/landing/src/locales/od.json; adding "od" back
# here and in frontend/landing/src/lib/i18n.ts restores it.
LANGS = ("en", "hi", "mr", "bn", "ta", "te", "kn", "ml", "gu", "pa")
AUTHORED = ("en", "hi", "mr")
MACHINE = tuple(x for x in LANGS if x not in AUTHORED)
TEXT_LANGS = (*LANGS, "od")
"""The eleven languages Krishi reads and answers in writing. Odia is among
them: Bhashini translates Odia text; only its speech is off, so an Odia answer
is shown and not read aloud."""
NATIVE_NAMES = {
    "en": "English", "hi": "हिन्दी", "mr": "मराठी", "bn": "বাংলা", "ta": "தமிழ்", "te": "తెలుగు",
    "kn": "ಕನ್ನಡ", "ml": "മലയാളം", "gu": "ગુજરાતી", "pa": "ਪੰਜਾਬੀ", "od": "ଓଡ଼ିଆ",
}
ENGLISH_NAMES = {
    "en": "English", "hi": "Hindi", "mr": "Marathi", "bn": "Bengali", "ta": "Tamil", "te": "Telugu",
    "kn": "Kannada", "ml": "Malayalam", "gu": "Gujarati", "pa": "Punjabi", "od": "Odia",
}
MEMORY_DIR = KB_DIR / "i18n"
PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
"""{crop}, and {dep:+.0f} with a format spec — both must survive translation untouched."""


def same_placeholders(source: str, translated: str) -> bool:
    return sorted(PLACEHOLDER.findall(source)) == sorted(PLACEHOLDER.findall(translated))


@lru_cache
def memory(lang: str) -> dict[str, str]:
    """English -> translation. An entry whose placeholders don't match the
    English is dropped (the English shows instead): a mangled {name} would
    otherwise break the sentence, or the request that formats it."""
    f = MEMORY_DIR / f"{lang}.json"
    if lang in AUTHORED or not f.exists():
        return {}
    strings = json.loads(f.read_text(encoding="utf-8")).get("strings", {})
    return {en: t for en, t in strings.items() if isinstance(t, str) and same_placeholders(en, t)}


def lookup(english: str, lang: str) -> str | None:
    """A pest or disease name comes from the hand-written glossary first: the
    machine translation of a bare name has no sentence around it to say what
    it is (glossary.json)."""
    if not english:
        return None
    return (glossary_name(english, lang) if lang not in AUTHORED else None) or memory(lang).get(english)


AI_REVIEWER = re.compile(
    r"\bAI\b|claude|anthropic|gpt|openai|gemini|\bbard\b|copilot|llm|llama|mistral|mixtral|gemma|qwen|"
    r"deepseek|groq|sarvam|indictrans|ai4bharat|bhashini|\bnllb\b|google|\bbing\b|deepl|yandex|"
    r"microsoft|azure|\bmt\b|machine|back-translat|\bmodel\b|\bbot\b|chatbot|automat|\bauto\b",
    re.I)
"""A reviewer name that is a model, not a person. An AI reading its own
back-translation is a check, not a review: it cannot tell a Tamil farmer's
word for "weed killer" from a dictionary's, and twice it approved a line that
said the opposite of the English. So its pass never unlocks a pesticide
warning, whatever the file says.

The list carries the engines this project itself translates with (Sarvam,
IndicTrans2, Bhashini) and the one Krishi runs on (Groq), since those are the
names most likely to end up in --reviewer when a sheet was filled by a
machine, as well as the common translation services and chat models. The
short ones are whole words, so a surname such as Botre or Automkar is not
caught."""


ROLE_WORDS = frozenset({
    "native", "speaker", "speakers", "reviewer", "reviewers", "review", "reviewed", "translator", "human",
    "person", "someone", "anonymous", "unknown", "team", "expert", "language", "the", "a", "an", "of", "by",
    "and", "na", "none", "odiya", "oriya", "bangla", *(n.lower() for n in ENGLISH_NAMES.values()),
    # "native speaker (ta)": a language code says which language, not who.
    *TEXT_LANGS,
})
"""Words that say what a reviewer is, not who. "native speaker" was the old
default review_translations.py wrote on every import, whoever or whatever had
filled the sheet in; three marks in Bengali and Punjabi carried it from an AI
reading pass. A label made only of these words names nobody."""


def is_native_review(reviewer: str | None) -> bool:
    """A person approved the line: a name, not a role and not a model.
    "S. Murugan, native Tamil speaker" counts; "native speaker" does not."""
    if not reviewer or AI_REVIEWER.search(reviewer):
        return False
    words = re.findall(r"[^\W\d_]+", reviewer.lower())
    return any(w not in ROLE_WORDS for w in words)


@lru_cache
def reviewed(lang: str) -> frozenset[str]:
    """English lines a native speaker has approved or corrected for `lang`
    (review_translations.py --import --reviewer NAME).

    A line counts only when the file also says who approved it and that
    someone is a person: a "reviewed" entry with no name, or an AI's name,
    is ignored. Lines that were once marked by an AI pass kept showing the
    machine Tamil of "Do not spray this" as if a farmer's neighbour had read
    it."""
    f = MEMORY_DIR / f"{lang}.json"
    if lang in AUTHORED or not f.exists():
        return frozenset()
    data = json.loads(f.read_text(encoding="utf-8"))
    by = data.get("reviewed_by") or {}
    return frozenset(x for x in data.get("reviewed") or [] if is_native_review(by.get(x)))


def lookup_reviewed(english: str, lang: str) -> str | None:
    """A translation only once a native speaker has approved it. For text where
    a mistranslation could hurt someone — a pesticide warning — an unchecked
    machine translation is worse than English, so until review this returns
    None and the caller shows the English."""
    return lookup(english, lang) if english in reviewed(lang) else None


# --------------------------------------------------------------------------
# Machine translation (offline job, not the request path)
# --------------------------------------------------------------------------

def marker(i: int) -> str:
    """What a placeholder is replaced with while a translator has the sentence.

    It was `<0>`, which reads as punctuation: the models delete it, or turn it
    into a bare `0`. Measured over the five strings that kept failing, `<0>`
    survived none of four and `XX0XX` survived all four — a run of capitals is
    a word to a translator, and words come back. The difference is not
    cosmetic: "near <0>°C, frost can form" came back as "near 0°C", which is a
    frost warning with the wrong number in it."""
    return f"XX{i}XX"


DASH = re.compile(r"\s*\u2014\s*")
"""The em-dash goes to the translator as a comma.

It is an English typographic device; Bengali, Tamil and the rest break a
clause with a comma or a danda. Three ways of carrying the dash itself were
tried and all of them lost: left alone it comes back as a hyphen welded
between two words ("মাঠ থাকে-কেবল"); repaired afterwards it cannot be told
from a real compound, and the repair turned "বেগুনি-দাগযুক্ত" (purple-stained)
into a dash while leaving the glued one; sent as a marker it survives four
times in five, and lands mid-clause when it does — "সংক্রামিত গাছগুলিকে —
দাঁড়িয়ে রাখবেন না", the dash between the verb and its object.

A comma has none of those failures. The clause breaks where it should, in
punctuation the script actually uses."""


BRAND = "AnnRakshak"
"""The app's name is a word to a translator, and it translated it.

"AnnRakshak only warns you about wrong sprays" came back from Bengali as
"the inspector only warns you"; elsewhere "the undercover". Where it was not
translated it was transliterated, differently in every language and sometimes
differently in the same one — অন্নরক্ষক, அன்னரக்ஷக், అన్న రక్షక్ as two words,
and in Malayalam അൻ രക്ഷക്, which is the English "Ann" and not the anna it is
named for. The authored Hindi and Marathi settled this long ago: all forty-two
of their strings keep the name in Latin inside the sentence. So it travels as
a marker and comes back spelled the way the people who named it spell it."""


NUMBER = re.compile(r"(?<![X\d.,])\d+(?:[.,:]\d+)*(?:\s*[-\u2013]\s*\d+(?:[.,:]\d+)*)?(?![\dX])")
"""A number, a range or a time as written: 3, 1.5, 18,000-20,000, 06:00."""

NUM = "#"
"""The prefix that marks a protected number in the names list."""


GLOSSARY_FILE = MEMORY_DIR.parent / "glossary.json"
_GLOSSARY = json.loads(GLOSSARY_FILE.read_text(encoding="utf-8"))
GLOSSARY: dict[str, dict[str, str]] = _GLOSSARY["terms"]
"""Farming terms the translators read as everyday words, with the term each
language's extension services use (kb/glossary.json). "Fall armyworm" came
back as the autumn armyworm, "sucking pests" as pulling pests, "tillering" (a
rice plant putting out new shoots) as ploughing, "rice blast" as an explosion
and "aphids" as rabbits. A term travels as a marker, like a number, and its
word is put back after."""
NAMES_ONLY: dict[str, dict[str, str]] = _GLOSSARY["names_only"]
"""Names too common as plain words to swap inside a sentence ("wilt" is also a
verb); used only where the whole text is the name."""
GLOSS = re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(t) for t in sorted(GLOSSARY, key=len, reverse=True))
                   + r")(?![\w-])", re.I)


_TA_SIGN = {"அ": "", "ஆ": "ா", "இ": "ி", "ஈ": "ீ", "உ": "ு", "ஊ": "ூ", "எ": "ெ", "ஏ": "ே", "ஐ": "ை", "ஒ": "ொ", "ஓ": "ோ"}


def _join_ta(word: str, suf: str) -> str | None:
    if suf[0] in _TA_SIGN:
        sign, rest = _TA_SIGN[suf[0]], suf[1:]
        if word.endswith("ம்"):
            return word[:-2] + "த்த" + sign + rest   # பருவம் + இல் -> பருவத்தில்
        if word.endswith("்") or word.endswith("ு"):
            return word[:-1] + sign + rest           # கதிர் + இன் -> கதிரின்
        return word + "ய" + sign + rest              # அசுவினி + ஐ -> அசுவினியை
    if suf == "க்கு":
        if word.endswith("ம்"):
            return word[:-2] + "த்துக்கு"
        if word.endswith("்") and not word.endswith("ய்"):
            return word[:-1] + "ுக்கு"               # கதிர் + க்கு -> கதிருக்கு
        return word + "க்கு"
    return None


def _join_kn(word: str, suf: str) -> str | None:
    if word.endswith("ಗಳು"):                         # ತೆನೆಗಳು + ನಲ್ಲಿ -> ತೆನೆಗಳಲ್ಲಿ
        stem = word[:-1]
        return stem + {"ಅನ್ನು": "ನ್ನು", "ನಲ್ಲಿ": "ಲ್ಲಿ", "ನ": "", "ದ": "", "ಗೆ": "ಿಗೆ", "ಕ್ಕೆ": "ಿಗೆ"}.get(suf, None) \
            if suf in ("ಅನ್ನು", "ನಲ್ಲಿ", "ನ", "ದ", "ಗೆ", "ಕ್ಕೆ") else None
    last = word[-1]
    if last in "ೆಿೇೀ":                              # ಒಣಗುವಿಕೆ + ಅನ್ನು -> ಒಣಗುವಿಕೆಯನ್ನು
        end = {"ಅನ್ನು": "ಯನ್ನು", "ವನ್ನು": "ಯನ್ನು", "ನಲ್ಲಿ": "ಯಲ್ಲಿ", "ನ": "ಯ", "ದ": "ಯ", "ಯ": "ಯ", "ಗೆ": "ಗೆ", "ಕ್ಕೆ": "ಗೆ"}
        return word + end[suf] if suf in end else None
    if "\u0c95" <= last <= "\u0cb9":                 # ರೋಗ + ಅನ್ನು -> ರೋಗವನ್ನು
        end = {"ಅನ್ನು": "ವನ್ನು", "ವನ್ನು": "ವನ್ನು", "ನಲ್ಲಿ": "ದಲ್ಲಿ", "ನ": "ದ", "ದ": "ದ", "ಗೆ": "ಕ್ಕೆ", "ಕ್ಕೆ": "ಕ್ಕೆ"}
        return word + end[suf] if suf in end else None
    return None


def _join_te(word: str, suf: str) -> str | None:
    if word.endswith("ం"):
        return word + suf if suf == "లో" else None   # పొలం + లో -> పొలంలో
    return word + suf


def _join_bn(word: str, suf: str) -> str | None:
    if suf == "এর":
        return word + ("ের" if "\u0995" <= word[-1] <= "\u09b9" else "র")  # শীষ -> শীষের, গুটি -> গুটির
    if suf == "কে":
        return word + suf
    return None


_ENDINGS = {
    "ta": ("ஐ|இல்|இன்|க்கு|ஆல்|உடன்|இலிருந்து|ஆக|இலும்|ஐயும்|உம்", _join_ta),
    "kn": ("ಅನ್ನು|ವನ್ನು|ನಲ್ಲಿ|ನ|ಗೆ|ದ|ಕ್ಕೆ|ಯ", _join_kn),
    "te": ("ను|లో|కు|ని|తో", _join_te),
    "gu": ("ને|માં|નો|ની|નું|થી|ના|નાં", lambda w, s: w + s),
    "bn": ("এর|কে", _join_bn),
}


@lru_cache
def _ending_pattern(lang: str) -> re.Pattern | None:
    if lang not in _ENDINGS:
        return None
    words = sorted({w[lang] for w in GLOSSARY.values() if w.get(lang)}, key=len, reverse=True)
    return re.compile("(" + "|".join(re.escape(w) for w in words) + ") (" + _ENDINGS[lang][0] + r")(?=[\s,.;:!?—)'\"]|$)")


def join_endings(text: str, lang: str) -> str:
    """A glossary word travels as a marker, so the translator writes the case
    ending after it as a word of its own: 'கதிர் இன்' for கதிரின், 'ರೋಗ ಅನ್ನು'
    for ರೋಗವನ್ನು. The ending is joined back on by the language's own rule;
    one with no safe rule is left as it came."""
    pat = _ending_pattern(lang)
    if not pat or not text:
        return text

    def join(m: re.Match) -> str:
        joined = _ENDINGS[lang][1](m.group(1), m.group(2))
        return joined if joined else m.group(0)

    return pat.sub(join, text)


def glossary_name(english: str, lang: str) -> str | None:
    """The hand-written word for a text that is exactly one glossary name."""
    key = english.strip().lower()
    return (GLOSSARY.get(key) or NAMES_ONLY.get(key) or {}).get(lang)


def protect(text: str, lang: str | None = None) -> tuple[str, list[str]]:
    """Every placeholder, the app's name and every number travels as a marker.

    Numbers were left to the translator until the translations were checked
    number by number (18 Nov 2026): "18,000-20,000 eggs" came back from
    Malayalam as 1,000 and from Punjabi as 000, a "25-30 q/ha" yield came back
    as the service's own masking token "<ID 1>", and "3 days" as the word
    three. A dose or a threshold that changes in translation is the worst
    error this app can make, so a number now goes through untouched."""
    names = PLACEHOLDER.findall(text)
    out = DASH.sub(", ", text)
    for i, n in enumerate(names):
        out = out.replace("{" + n + "}", marker(i), 1)
    for _ in range(out.count(BRAND)):
        names.append(BRAND)
        out = out.replace(BRAND, marker(len(names) - 1), 1)

    def number(m: re.Match) -> str:
        names.append(NUM + m.group(0))
        return marker(len(names) - 1)

    def term(m: re.Match) -> str:
        word = GLOSSARY[m.group(0).lower()].get(lang or "")
        if not word:
            return m.group(0)
        names.append(NUM + word)  # put back as written, like a number
        return marker(len(names) - 1)

    out = GLOSS.sub(term, out)
    return NUMBER.sub(number, out), names


def restore(text: str, names: list[str]) -> str | None:
    """Put the placeholders back; None if the translation lost or duplicated one.

    Both marker shapes are accepted: the memory holds eight thousand strings
    translated with the older `<0>`, and a re-run must not have to redo them.
    Bhashini drops the '>' of a marker followed by a word ('<6 acres' for
    '<6> acres') and spaces the capitals out ('XX 0 XX'); both are repaired
    first rather than losing the whole line."""
    text = re.sub(r"<(\d+)(?!\d|>)", r"<\1>", text)
    text = re.sub(r"X\s*X\s*(\d+)\s*X\s*X", r"XX\1XX", text)
    for i, n in enumerate(names):
        hits = text.count(marker(i)) + text.count(f"<{i}>")
        if hits != 1:
            return None
        back = BRAND if n == BRAND else n[len(NUM):] if n.startswith(NUM) else "{" + n + "}"
        text = text.replace(marker(i), back).replace(f"<{i}>", back)
    text = re.sub(r"\s{2,}", " ", text).strip()
    if LEAKED.search(text):
        return None  # the service's own masking token, or ours, left in the sentence
    return text


LEAKED = re.compile(r"<[^<>]{0,24}>|XX\s*\d+\s*XX")
"""What a translation must never show a farmer: a masking token left behind."""

RUNAWAY = re.compile(r"(\b\S{2,}\b)(?:[\s,]+\1){3,}")
"""A word said four times running. The engine sometimes loops: a Malayalam
line about late nitrogen came back with "nitrogen" forty-five times."""


def runaway(source: str, text: str) -> bool:
    """A translation that loops, or is far longer than its English."""
    return bool(RUNAWAY.search(text) and not RUNAWAY.search(source)) or len(text) > 3 * len(source) + 40


UNIT_BOUND = re.compile(r"\{[^{}]*\}\s*(?:km|mm|cm|kg|ml|°C|%|acres?|ha)\b")
"""A placeholder that means nothing without the unit standing next to it."""


def kept_order(out: str, count: int) -> bool:
    """Whether the markers came back in the order they went out.

    Word order is the translator's business and reordering is usually right —
    Gujarati and Malayalam put the verb last. But a sentence like "{name} on a
    {crop} farm {km} km from you" pins each placeholder to the words beside
    it, and a model that moves one without the other produces "{crop}
    kilometres away": every marker present, every count correct, and the
    number is a crop. Where a placeholder is bound to a unit, order is the one
    cheap signal that the pairing survived."""
    seen = [int(m.group(1) or m.group(2)) for m in re.finditer(r"XX(\d+)XX|<(\d+)>", out)]
    order = [i for i in seen if i < count]   # brand markers ride after the placeholders
    return order == sorted(order) and len(order) == count


SPELLING = {
    "bn": {"\u09ae\u09b0\u09b8\u09c1\u09ae": "\u09ae\u09b0\u09b6\u09c1\u09ae"},  # season: both are correct, pick one
    "pa": {"\u0a21\u0a3c": "\u0a5c"},  # Bhashini writes the letter rra as dda with a dot, which is not a letter
    "od": {"\u0b2f\u0b3c": "\u0b5f",  # the letter yya, written as ya with a dot
           "\u0b15 \"\u0b23": "\u0b15\u0b23",  # "what" came back split by a quotation mark
           " |": "\u0964"},  # the full stop, typed as a vertical bar
}
"""One spelling per word, where a language has more than one correct one.

The translator wrote "season" two ways and both reached the same screen: the
title said \u09ae\u09b0\u09b6\u09c1\u09ae and the line under it \u09ae\u09b0\u09b8\u09c1\u09ae. Neither is wrong, which
is why nothing flagged it; a farmer reading one screen should still see one
word. The majority form wins, and the map is here rather than hidden in a
regex so a native reviewer can overrule it."""


def house_spelling(out: str, lang: str) -> str:
    for variant, preferred in SPELLING.get(lang, {}).items():
        out = out.replace(variant, preferred)
    return out


def _finished(text: str, out: str, names: list[str], lang: str) -> str | None:
    """A translator's answer made ready to show, or None when it cannot be:
    a marker lost, shuffled away from its unit, or an engine that looped."""
    holes = sum(1 for n in names if n != BRAND and not n.startswith(NUM))
    if holes > 1 and UNIT_BOUND.search(text) and not kept_order(out, holes):
        return None  # shuffled: better in English than with the wrong number
    out = house_spelling(tidy(text, out), lang)
    if runaway(text, out):
        return None  # a looping engine: better in English than forty repeats
    return join_endings(restore(out, names) or "", lang) or None if names else out


def machine_translate(text: str, lang: str) -> str | None:
    from app import voice  # noqa: PLC0415  (Sarvam, key pool)

    if not text.strip() or not re.search(r"[A-Za-z]", text):
        return text  # numbers, units, symbols: nothing to translate
    safe, names = protect(text, lang)
    try:
        out = voice.translate(safe, "en", lang, accept=lambda x: bool(_finished(text, x, names, lang)))
    except Exception:  # noqa: BLE001  one failed string must not stop the batch
        return None
    return _finished(text, out, names, lang)


SENTENCE_END = re.compile(r"[.।॥|!?]+\s*$")


VISARGA = "\u0903\u0983\u0a03\u0a83\u0b03\u0c03\u0c83\u0d03"
"""The visarga of Devanagari, Bengali, Gurmukhi, Gujarati, Odia, Telugu, Kannada
and Malayalam. It looks like a colon and Bhashini writes it for one ('ফসলঃ' for
'Crop:'), but it is a letter, so the label reads as a misspelt word."""
_VISARGA_AS_COLON = re.compile(f"[{VISARGA}](?=\\s|$|\\{{|<)")


def colons(source: str, out: str) -> str:
    """Give back the colons a translator turned into visargas — only as many
    as the source had, and only at a word's end, so a real visarga inside a
    word (দুঃখ) is never touched."""
    n = source.count(":")
    return _VISARGA_AS_COLON.sub(":", out, count=n) if n else out


def tidy(source: str, out: str) -> str:
    """Translators end a lone word or label with a full stop (Bengali 'আজ।' for
    'today'); keep the source's own ending instead. And colons written as a
    visarga are colons again."""
    out = colons(source, out.strip())
    if not SENTENCE_END.search(source.strip()):
        out = SENTENCE_END.sub("", out).rstrip()
    return out


def translate_many(strings: list[str], lang: str, workers: int = 6, progress=None) -> dict[str, str]:
    done: dict[str, str] = {}

    def one(s: str):
        return s, machine_translate(s, lang)

    with ThreadPoolExecutor(workers) as pool:
        for i, (src, out) in enumerate(pool.map(one, strings), 1):
            if out:
                done[src] = out
            if progress and i % 50 == 0:
                progress(i, len(strings))
    return done


# --------------------------------------------------------------------------
# Dates in the farmer's language
# --------------------------------------------------------------------------

MONTHS = {
    "en": "January February March April May June July August September October November December",
    "hi": "जनवरी फ़रवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर",
    "mr": "जानेवारी फेब्रुवारी मार्च एप्रिल मे जून जुलै ऑगस्ट सप्टेंबर ऑक्टोबर नोव्हेंबर डिसेंबर",
    "bn": "জানুয়ারি ফেব্রুয়ারি মার্চ এপ্রিল মে জুন জুলাই আগস্ট সেপ্টেম্বর অক্টোবর নভেম্বর ডিসেম্বর",
    "ta": "ஜனவரி பிப்ரவரி மார்ச் ஏப்ரல் மே ஜூன் ஜூலை ஆகஸ்ட் செப்டம்பர் அக்டோபர் நவம்பர் டிசம்பர்",
    "te": "జనవరి ఫిబ్రవరి మార్చి ఏప్రిల్ మే జూన్ జూలై ఆగస్టు సెప్టెంబర్ అక్టోబర్ నవంబర్ డిసెంబర్",
    "kn": "ಜನವರಿ ಫೆಬ್ರವರಿ ಮಾರ್ಚ್ ಏಪ್ರಿಲ್ ಮೇ ಜೂನ್ ಜುಲೈ ಆಗಸ್ಟ್ ಸೆಪ್ಟೆಂಬರ್ ಅಕ್ಟೋಬರ್ ನವೆಂಬರ್ ಡಿಸೆಂಬರ್",
    "ml": "ജനുവരി ഫെബ്രുവരി മാർച്ച് ഏപ്രിൽ മേയ് ജൂൺ ജൂലൈ ഓഗസ്റ്റ് സെപ്റ്റംബർ ഒക്ടോബർ നവംബർ ഡിസംബർ",
    "gu": "જાન્યુઆરી ફેબ્રુઆરી માર્ચ એપ્રિલ મે જૂન જુલાઈ ઑગસ્ટ સપ્ટેમ્બર ઑક્ટોબર નવેમ્બર ડિસેમ્બર",
    "pa": "ਜਨਵਰੀ ਫ਼ਰਵਰੀ ਮਾਰਚ ਅਪ੍ਰੈਲ ਮਈ ਜੂਨ ਜੁਲਾਈ ਅਗਸਤ ਸਤੰਬਰ ਅਕਤੂਬਰ ਨਵੰਬਰ ਦਸੰਬਰ",
}
"""Month names as written in each language (the CLDR forms): a translated
sentence must not carry 'September' or 'Jun' in English."""


def month_name(month: int, lang: str) -> str:
    return (MONTHS.get(lang) or MONTHS["en"]).split()[month - 1]


def local_date(d, lang: str, *, year: bool = True) -> str:
    """'28 June 2026' / '28 जून 2026' — day, month name, year in every language
    (English keeps its short month)."""
    m = month_name(d.month, lang)
    if lang == "en":
        m = m[:3]
    return f"{d.day} {m}" + (f" {d.year}" if year else "")
