"""What a person's name or a village may be made of, for every form that takes one.

A name is typed by whoever registers and read by other people: an officer reads
the farmer's, a farmer the officer's, and Krishi and Darpan write both into
their answers. It was any text at all, so a farmer could register as "Spray 50
ml Monocrotophos" and have that stand in an answer where a name goes. A name is
letters, in any script, with the few marks names use; no digit, so no amount.

The answers are still checked with the names in them (assistant.refusal), for
the records that were saved before this and for a name of letters alone."""

from __future__ import annotations

import unicodedata

MAX_LETTERS = 60
MAX_WORDS = 6
"""A long name fits ("Venkata Satyanarayana Murthy Chadalavada"); a sentence
of advice does not."""

MARKS = frozenset(" .-'\u2019\u2010\u2011\u200c\u200d")
"""What a name holds besides letters: "Dr. S. Kale", "D'Souza", "Anne-Marie",
and the zero-width joiners Marathi, Kannada and Malayalam spell with."""
PLACE_MARKS = MARKS | frozenset("()")
"""The Government's village names carry brackets: "Wadgaon (Bk.)"."""

BAD_NAME = {
    "en": "Please write the name in letters only, without numbers or signs.",
    "hi": "कृपया नाम केवल अक्षरों में लिखें, अंक या चिह्न नहीं।",
    "mr": "कृपया नाव फक्त अक्षरांत लिहा, अंक किंवा चिन्हे नकोत.",
}
BAD_VILLAGE = {
    "en": "Please write the village or taluka name in letters only, without numbers or signs.",
    "hi": "कृपया गाँव या तालुका का नाम केवल अक्षरों में लिखें, अंक या चिह्न नहीं।",
    "mr": "कृपया गाव किंवा तालुक्याचे नाव फक्त अक्षरांत लिहा, अंक किंवा चिन्हे नकोत.",
}


def _is_name(text: str | None, marks: frozenset[str]) -> bool:
    text = (text or "").strip()
    if not text or len(text) > MAX_LETTERS or len(text.split()) > MAX_WORDS:
        return False
    if not unicodedata.category(text[0]).startswith("L"):
        return False
    # L: letters; M: the vowel signs and accents that Indian scripts write
    # after them. Digits of every script are N and are not on the list.
    return all(unicodedata.category(ch)[0] in "LM" or ch in marks for ch in text)


def is_person(text: str | None) -> bool:
    return _is_name(text, MARKS)


def is_village(text: str | None) -> bool:
    """A village's or a taluka's name."""
    return _is_name(text, PLACE_MARKS)
