# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""What a person's name or a village may be made of, for every form that takes one.

A name is typed by whoever registers and read by other people: an officer reads
the farmer's, a farmer the officer's, and Krishi and Darpan write both into
their answers. It was any text at all, so a farmer could register as "Spray 50
ml Monocrotophos" and have that stand in an answer where a name goes. A name is
letters, in any script, with the few marks names use; no digit, so no amount.
And it names no pesticide and tells nobody to spray, however it is spelt:
"Spray Monocrotophos" is letters too.

The answers are still checked with the names in them (assistant.refusal), for
the records that were saved before this and for a name of letters alone."""

from __future__ import annotations

import re
import unicodedata

from app import folding

MAX_LETTERS = 60
MAX_WORDS = 6
"""A long name fits ("Venkata Satyanarayana Murthy Chadalavada"); a sentence
of advice does not."""

MARKS = frozenset(" .-'\u2019\u2010\u2011\u200c\u200d")
"""What a name holds besides letters: "Dr. S. Kale", "D'Souza", "Anne-Marie",
and the zero-width joiners Marathi, Kannada and Malayalam spell with."""
JOINERS = "\u200c\u200d"
PLACE_MARKS = MARKS | frozenset("()&")
"""The Government's village names carry brackets: "Wadgaon (Bk.)"; "&" is how
some write "and" in a district's."""

BAD_NAME = {
    "en": "Please write the name in letters only, without numbers or signs.",
    "hi": "कृपया नाम केवल अक्षरों में लिखें, अंक या चिह्न नहीं।",
    "mr": "कृपया नाव फक्त अक्षरांत लिहा, अंक किंवा चिन्हे नकोत.",
}
BAD_VILLAGE = {
    "en": "Please write the village or taluka name in letters only, without numbers or signs.",
    "hi": "कृपया गाँव या तालुका का नाम केवल अक्षरों में लिखें, अंक या चिह्न नहीं।",
    "mr": "कृपया गावाचे किंवा तालुक्याचे नाव फक्त अक्षरांत लिहा, अंक किंवा चिन्हे नकोत.",
}


VARIETY_MARKS = PLACE_MARKS | frozenset("/+,")
MAX_VARIETY = 80
BAD_VARIETY = {
    "en": "Please write only the variety's name, like \"MTU 1010\". No amounts and no pesticide names.",
    "hi": "कृपया केवल किस्म का नाम लिखें, जैसे \"MTU 1010\"। मात्रा या कीटनाशक का नाम नहीं।",
    "mr": "कृपया फक्त वाणाचे नाव लिहा, जसे \"MTU 1010\". प्रमाण किंवा कीटकनाशकाचे नाव नको.",
}


def _spelt_plainly(text: str) -> bool:
    """Every word in one script, a zero-width joiner only where an Indian
    script has one, and no mark that belongs to no letter. A name that breaks
    this looks like one word and is another: "Monocrotophos" with a Cyrillic
    "о", or with something invisible in the middle."""
    text = unicodedata.normalize("NFC", text)
    for word in re.split(r"[\s.\-'\u2019\u2010\u2011()/&+,]+", text):
        scripts: set[str] = set()
        before = None
        for ch in word:
            if ch in JOINERS:
                if before not in folding.JOINING_SCRIPTS:
                    return False
                continue
            before = folding.script(ch)
            if before is None and not ch.isdigit():
                return False
            if before is not None:
                scripts.add(before)
        if len(scripts) > 1:
            return False
    return True


def _is_name(text: str | None, marks: frozenset[str]) -> bool:
    from app import grounding  # noqa: PLC0415  it reads the knowledge base, which imports nothing of this
    text = (text or "").strip()
    if not text or len(text) > MAX_LETTERS or len(text.split()) > MAX_WORDS:
        return False
    if not unicodedata.category(text[0]).startswith("L"):
        return False
    # L: letters; M: the vowel signs and accents that Indian scripts write
    # after them. Digits of every script are N and are not on the list.
    if not all(unicodedata.category(ch)[0] in "LM" or ch in marks for ch in text):
        return False
    return _spelt_plainly(text) and not grounding.reads_as_advice(text)


def is_person(text: str | None) -> bool:
    return _is_name(text, MARKS)


def is_village(text: str | None) -> bool:
    """A village's or a taluka's name, or a district's or a state's that is not
    on the Government's list (geo.checked_district)."""
    return _is_name(text, PLACE_MARKS)


def is_variety(text: str | None) -> bool:
    """A crop variety's name. Unlike a person's it has digits ("MTU 1010",
    "NHH-44"), so what it may not hold is an amount or a pesticide."""
    from app import grounding  # noqa: PLC0415
    text = (text or "").strip()
    if not text or len(text) > MAX_VARIETY or len(text.split()) > MAX_WORDS or not text[0].isalnum():
        return False
    if not all(unicodedata.category(ch)[0] in "LMN" or ch in VARIETY_MARKS for ch in text):
        return False
    return _spelt_plainly(text) and not grounding.reads_as_advice(text)
