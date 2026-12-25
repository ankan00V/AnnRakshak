# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""One form for every way the same word can be written.

A word is compared in several places: an answer against its evidence, a typed
name against the pesticides. Text that looks the same to a reader can be
spelt in ways a comparison does not see: an invisible joiner in the middle of
"monocrotophos", an accent nobody asked for, a Cyrillic "о" among Latin
letters, a nought for an "o". Each used to be a word the check had never heard
of, which passed. Both sides of every comparison go through `folded`, so they
are one word. It is for comparing only: nothing folded is shown or stored."""

from __future__ import annotations

import re
import unicodedata

# Letters of other alphabets, and phonetic ones, that are drawn like an
# English letter, by the letter they are read as. Read after decomposition and
# lower-casing, so "Ё" is here as "е".
_LOOKS_LIKE = {
    "a": "аαɑᴀ", "b": "вьβʙ", "c": "сϲᴄ", "d": "ԁđɖᴅ", "e": "еєεҽəᴇ", "f": "ғƒꜰ", "g": "ɡԍցɢ",
    "h": "һнհħʜ", "i": "іıɩιɪӏ", "j": "јϳʝᴊ", "k": "кκқᴋ", "l": "łʟɭ", "m": "мᴍ", "n": "пηոɳɴ",
    "o": "оοσօøөᴏ", "p": "рρᴘ", "q": "ԛզ", "r": "гʀɾ", "s": "ѕꜱʂ", "t": "тτᴛ", "u": "υսʉμᴜ", "v": "νѵᴠ",
    "w": "ԝωшᴡ", "x": "хχ", "y": "уγүʏ", "z": "ᴢʐ",
}
_LETTERS = str.maketrans({look: letter for letter, looks in _LOOKS_LIKE.items() for look in looks})
# Greek capitals look like other letters than their small forms do ("Μ", "μ").
_CAPITALS = str.maketrans("ΑΒΕΖΗΙΚΜΝΟΡΤΥΧ", "abezhikmnoptyx")
# Marks that belong to no script and may be put on any letter: accents, the
# grapheme joiner, variation selectors. The vowel signs of Indian scripts are
# letters' own and stay.
_LOOSE_MARKS = re.compile("[\u0300-\u036f\u1ab0-\u1aff\u1dc0-\u1dff\u20d0-\u20ff\ufe00-\ufe0f\ufe20-\ufe2f"
                          "\U000e0100-\U000e01ef]")
# An Indian vowel sign or virama hanging on a Latin letter spells nothing.
_STRAY_SIGN = re.compile("(?<=[a-z])[\u0900-\u0903\u093a-\u094f\u0951-\u0957\u0962\u0963"
                         "\u0981-\u0983\u09bc-\u09cd\u0a01-\u0a03\u0a3c-\u0a4d\u0a81-\u0a83\u0abc-\u0acd"
                         "\u0b01-\u0b03\u0b3c-\u0b4d\u0b82\u0bbe-\u0bcd\u0c00-\u0c04\u0c3e-\u0c4d"
                         "\u0c81-\u0c83\u0cbc-\u0ccd\u0d00-\u0d03\u0d3b-\u0d4d]+")
_DIGIT_IN_WORD = re.compile(r"(?<=[a-z])[01345]+(?=[a-z])")
_DIGIT_LETTERS = str.maketrans("01345", "oleas")


def folded(text: str | None) -> str:
    """`text` as it is compared: lower case, compatibility forms as the plain
    letters they stand for ("ｍｌ", "㎖" -> "ml"), nothing invisible, no accent,
    and a letter drawn like an English one as that letter (_LOOKS_LIKE)."""
    text = unicodedata.normalize("NFKD", text or "").translate(_CAPITALS)
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(ch for ch in _LOOSE_MARKS.sub("", text) if unicodedata.category(ch) != "Cf")
    text = _STRAY_SIGN.sub("", text.translate(_LETTERS))
    return unicodedata.normalize("NFC", text)


def spelt_out(text: str) -> str:
    """Folded text with a digit standing for a letter inside a word read as the
    letter ("monocr0tophos"). For names only: an amount written into its
    neighbours ("add5ml") must still be found as one."""
    return _DIGIT_IN_WORD.sub(lambda m: m.group(0).translate(_DIGIT_LETTERS), text)


def script(ch: str) -> str | None:
    """The script a letter or mark belongs to ("LATIN", "DEVANAGARI"), or None
    for one that belongs to none."""
    if unicodedata.category(ch)[0] not in "LM" or _LOOSE_MARKS.match(ch):
        return None
    return unicodedata.name(ch, "?").split()[0]


JOINING_SCRIPTS = frozenset({"DEVANAGARI", "BENGALI", "GURMUKHI", "GUJARATI", "ORIYA", "TAMIL", "TELUGU", "KANNADA",
                             "MALAYALAM", "SINHALA", "ARABIC"})
"""The scripts whose spelling uses the zero-width joiners ("ಬೀದರ್\u200c", "र्\u200dया")."""
