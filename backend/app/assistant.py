# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Krishi and Darpan as assistants: they look things up, then answer.

Before this, each question was matched to one kind of answer — the weather, a
pest, an app topic — and a question with two parts ("can I spray my rice today,
and what for?") or one that fitted no kind got half an answer or none. Here the
language model is given the app's own lookups as tools, decides which a
question needs, reads what they return, and answers in the user's language.

What it may say is fenced, because a farmer acts on it:

  * Every lookup reads this app's records and knowledge base and nothing else,
    through the same functions the screens use. A farmer's lookups see only
    that farmer's fields (the router resolves them from the session); an
    officer's see only what Darpan already shows them.
  * The answer is checked before anyone sees it (app.grounding): every number,
    amount, pesticide (by ingredient or trade name, banned or not) and pest or
    disease name in it must be one the lookups returned. The farmer's question
    is not evidence: "can I mix 5 ml chlorpyrifos?" must not come back as the
    app's own "mix 5 ml chlorpyrifos". An answer that fails is dropped and the
    caller's fixed answer is given instead — the same answer the app gave
    before any of this existed.
  * The farmer's name, email, phone and village never reach the model. They
    are swapped for markers in everything it is sent (`Private`), and the
    server writes them back into the answer after the check. Darpan's lookups
    name farmers, villages and officers; those go out as markers too (`people`).
  * Only a marker this request's own question or lookups held is written back,
    and the answer is checked once more with the names in it (`refusal`): a
    name is what somebody typed when they registered, and "Spray 50 ml
    Monocrotophos" typed there is still not advice.
  * No model, a timeout, a malformed reply: None, and the fixed answer stands.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import cached_property
from typing import Callable

from app import clock, grounding, llm
from app.kb import KB, tr

log = logging.getLogger("annrakshak.assistant")

MAX_ROUNDS = 3
"""Lookups, then an answer: three rounds covers "check the weather and the
pest, then answer" without letting a confused model loop."""
MAX_TOOL_CHARS = 2000
"""What one lookup may hand back to the model; the rest is cut, not summarised."""


@dataclass
class Tool:
    name: str
    description: str
    params: dict           # JSON schema properties
    required: list[str]
    fn: Callable[..., dict]  # -> {"text"/"lines"/"steps"/..., "go": [...]}
    verbatim: bool = False
    """The lookup's own sentence is shown to the user as it is, first, and the
    model is told not to restate it: a spray or water instruction is too
    important to be paraphrased ("not now, tomorrow 13:00" once came back as
    "spray 13:00–18:00")."""

    def spec(self) -> dict:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description,
            "parameters": {"type": "object", "properties": self.params, "required": self.required}}}


def _one_spaced(text: str) -> str:
    return " ".join(text.lower().split())


def _hidden(text: str) -> str:
    """`text` with any phone or email left over (one a lookup printed) out of
    it: nobody's to send."""
    return EMAIL.sub("<<email hidden>>", PHONE.sub("<<phone hidden>>", text))


NEAR_NAME = 0.8
"""How alike a typed word and a name's word must be to be the name."""

PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
WORD = re.compile(r"(?<![\w\u0900-\u097f])(?:[^\W\d_]|[\u0900-\u097f])+(?![\w\u0900-\u097f])")
"""A typed word, Devanagari's vowel signs inside it (\\w alone splits "सुनीता"
at each one)."""


@dataclass
class Private:
    """The farmer's own details that the model is never sent: marker -> value.

    Groq is a provider outside India. Krishi used to send the farmer's name,
    sign-in email, phone and village with every personal question, whether it
    needed them or not. Now each goes out as a marker ("<<name>>"), the model
    may use the marker where the value belongs, and `fill` writes the value
    back once the answer has passed its check — so "what is my phone number"
    is still answered, without the number leaving the server."""
    values: dict[str, str]

    @cached_property
    def _pattern(self) -> tuple[re.Pattern | None, dict[str, str]]:
        """One pattern for every value, longest first, and value -> marker.
        Darpan's Private holds every name and village in the state, and a
        pattern per value per message cost a quarter of a second each time
        (Python keeps only 512 compiled patterns, so each was compiled again)."""
        by_value: dict[str, str] = {}
        for marker, value in sorted(self.values.items(), key=lambda kv: -len(kv[1])):
            # As it is saved, and as `plain` leaves it: a question has been
            # through that before it is masked.
            for spelt in (value or "", plain(value)):
                if len(spelt.strip()) >= 3:
                    by_value.setdefault(_one_spaced(spelt), marker)
        if not by_value:
            return None, by_value
        # Longest first: a village inside a longer place name is replaced as
        # part of the longer one. A name saved with two spaces is the same
        # name in a line that has one.
        alts = "|".join(r"\s+".join(map(re.escape, v.split())) for v in sorted(by_value, key=len, reverse=True))
        return re.compile(rf"(?<!\w)(?:{alts})(?!\w)", re.I), by_value

    def _swapped(self, text: str, between: Callable[[str], str]) -> str:
        """`text` with each value as its marker, and `between` done to the rest."""
        pattern, by_value = self._pattern
        out, at = [], 0
        for m in pattern.finditer(text) if pattern is not None else ():
            out += [between(text[at:m.start()]), by_value.get(_one_spaced(m.group(0)), " ")]
            at = m.end()
        return "".join([*out, between(text[at:])])

    def mask(self, text: str) -> str:
        """The app's own text, or a question `plain` has cleaned: the markers
        already in it stay as they are."""
        parts = re.split(f"({grounding.MARKER.pattern})", text)
        return _hidden("".join(part if i % 2 else self._swapped(part, str) for i, part in enumerate(parts)))

    def mask_result(self, result: object) -> str:
        """What a lookup returned, as the JSON the model is sent.

        Each string is masked while it is as the records hold it, then what is
        left of it is cleaned of anything written like a marker (`plain`), and
        only then is the whole made into JSON. It was masked last, over the
        JSON: a farmer saved as Sita "Tai" Patil, Ram \\ Kale or
        Asha <<Patil>> stood in there with its quotes escaped or its brackets
        gone, was no name `mask` knew, and went to the model as it was."""
        def walk(x: object) -> object:
            if isinstance(x, dict):
                return {walk(str(k)): walk(v) for k, v in x.items()}
            if isinstance(x, (list, tuple, set, frozenset)):
                return [walk(v) for v in x]
            if x is None or isinstance(x, (bool, int, float)):
                return x
            return self._swapped(str(x), plain)
        return _hidden(json.dumps(walk(result), ensure_ascii=False))

    @cached_property
    def _words(self) -> dict[str, str]:
        """Each held value's own words, lower case -> as the records spell
        them: "Sunita" and "Patil" of "Sunita Patil"."""
        words: dict[str, str] = {}
        for value in self.values.values():
            for w in re.findall(r"\w+", value or ""):
                if len(w) >= 4 and not w.isdigit():
                    words.setdefault(w.lower(), w)
        return words

    @cached_property
    def _alike(self) -> dict[tuple[str, int], list[str]]:
        """The held words of five letters or more by (first letter, length):
        a near spelling keeps its first letter ("Sunitaa", "Wadgoan"), as the
        pesticide names' near spellings do (grounding), and a question is
        compared with a few hundred words, not every name in the state."""
        out: dict[tuple[str, int], list[str]] = {}
        for w in self._words:
            if len(w) >= 5:
                out.setdefault((w[0], len(w)), []).append(w)
        return out

    def asked(self, text: str, ordinary: Collection[str] = ()) -> tuple[str, "Private"]:
        """A typed question with every held name and village in it as a marker,
        however it was typed, and the markers that fill it.

        An officer types "find Sunitaa Patil in Wadgoan, and how many cases
        does Sunita have": no value is there as the records spell it, and
        `mask` sent all three to the model. Here a word that is a held name's
        or village's own word ("Sunita" alone, a surname alone), or is spelt
        nearly as one ("Sunitaa", "Wadgoan"), goes as a marker standing for
        that word as the records spell it, so a lookup the model passes it to
        gets "Sunita" or "Wadgaon" and finds them.

        A four-letter word is taken only exactly, and only written with a
        capital not at the start ("Asha", not "more" or "More cases?": More
        and Kale are surnames too). A word in `ordinary`, the asking screen's
        own vocabulary ("cases" is spelt nearly as "Casey"), is never taken
        as a near spelling."""
        text = self.mask(text)
        words, alike = self._words, self._alike
        keep = {w.lower() for w in ordinary}
        extra: dict[str, str] = {}
        marker_of: dict[str, str] = {}

        def held(word: str, first: bool) -> str | None:
            low = word.lower()
            if low in words and (len(low) >= 5 or (word[0].isupper() and not first)):
                return words[low]
            if len(low) < 5 or low in keep:
                return None
            for n in range(len(low) - 2, len(low) + 3):
                for w in alike.get((low[0], n), ()):
                    s = SequenceMatcher(None, low, w)
                    if s.quick_ratio() >= NEAR_NAME and s.ratio() >= NEAR_NAME:
                        return words[w]
            return None

        seen = [False]  # a word came before: a capital is then a name's

        def swap(m: re.Match) -> str:
            first, seen[0] = not seen[0], True
            as_spelt = held(m.group(0), first)
            if as_spelt is None:
                return m.group(0)
            if as_spelt not in marker_of:
                marker_of[as_spelt] = f"<<asked name {len(marker_of) + 1}>>"
                extra[marker_of[as_spelt]] = as_spelt
            return marker_of[as_spelt]

        out: list[str] = []
        for part in re.split(f"({grounding.MARKER.pattern})", text):  # a marker is left as it is
            if grounding.MARKER.fullmatch(part):
                seen[0] = True
            else:
                part = WORD.sub(swap, part)
            out.append(part)
        return "".join(out), Private({**self.values, **extra})

    def mask_near(self, text: str, ordinary: Collection[str] = ()) -> str:
        """`asked`, the text alone: for a model that is sent the question and
        whose reply names nobody (Darpan's router)."""
        return self.asked(text, ordinary)[0]

    def fill(self, text: str) -> str:
        return grounding.MARKER.sub(lambda m: self.values.get(m.group(0), m.group(0)), text)

    def given(self, text: str, *sources: str) -> "Private":
        """The markers in `text` whose values this request's own question and
        lookups (`sources`) held: the marker itself, or one whose value has it
        whole ("<<village 1>>" where the sheet gave "<<place of field 1>>",
        which is that village and its district).

        Darpan's Private holds every name in the state, and `fill` wrote back
        whichever the model put in its answer: an officer could read the name
        of a farmer no lookup had shown them."""
        shown = grounding.markers(*sources) & self.values.keys()

        def held(marker: str) -> bool:
            value = re.compile(rf"(?<!\w){re.escape(self.values[marker])}(?!\w)", re.I)
            return marker in shown or any(value.search(self.values[m]) for m in shown if self.values[marker])

        return Private({m: self.values[m] for m in grounding.markers(text) & self.values.keys() if held(m)})

    def joined(self, other: "Private") -> "Private":
        """Both sets of markers. One answer must mask and fill with the same
        set: Krishi masked the question with the villages (`own`) and filled
        the answer from the field sheet's markers (`krishi.facts`), so a model
        repeating "<<village 1>>" from the question reached the farmer as it was."""
        return Private({**self.values, **other.values})

    def unfilled(self, *texts: str) -> bool:
        """Whether a marker, or anything written like one, is left in `texts`
        once filled: one the model made up, or "<<phone hidden>>" for a number
        nobody's to send. An answer with one is refused; the farmer never
        reads a marker."""
        return any("<<" in x or ">>" in x for x in (self.fill(t or "") for t in texts))


NO_PRIVATE = Private({})

CONTACT = frozenset({"<<email>>", "<<phone>>"})
"""The markers whose values are digits and addresses, checked by a code sent to
them when they were saved, and only ever the asker's own."""


def plain(text: str) -> str:
    """Text somebody typed, or a record holds, with nothing in it that reads as
    a marker. An officer who types "who is <<person 5>>" would otherwise have
    been told, and a village saved as "<<person 5>>" would have named them."""
    return re.sub(r"<<+|>>+", " ", text or "")


def refusal(kb: KB, answer: str, evidence: str, question: str = "", private: Private = NO_PRIVATE) -> str | None:
    """Why this answer may not be shown, or None when it may. `answer`,
    `evidence` and `question` are as the model saw them, with markers.

      * Nothing in it that the evidence does not hold (app.grounding).
        `question` lets a number the farmer typed be repeated, never an amount.
      * No marker but those the question or the evidence held (Private.given):
        any other is a name the model picked out of the state's whole list.
      * Still nothing the evidence does not hold once the names are written in.
        The evidence keeps its markers here, so a name can carry no amount,
        pesticide or diagnosis of its own into the answer."""
    why = grounding.why_not(kb, answer, evidence, question)
    if why:
        return why
    given = private.given(answer, question, evidence)
    if grounding.markers(answer) - given.values.keys():
        return "a marker no lookup gave"
    named = Private({m: v for m, v in given.values.items() if m not in CONTACT}).fill(answer)
    why = grounding.why_not(kb, named, evidence, question) if named != answer else None
    return f"a name with {why}" if why else None


def grounded(kb: KB, answer: str, evidence: str, question: str = "", private: Private = NO_PRIVATE) -> bool:
    """Whether the answer may be shown (refusal), the reason logged if not."""
    why = refusal(kb, answer, evidence, question, private)
    if why:
        log.info("assistant answer dropped: %s", why)
    return why is None


def _typed_places(places: Iterable[str | None]) -> set[str]:
    """The districts and states somebody typed, which are not on the
    Government's list. Those on it are sent as they are, for the model has to
    reason about them; one typed by hand was once "Spray 50 ml Monocrotophos",
    and as part of a lookup's line that was evidence for the dose. As a marker
    it is evidence of nothing, and is checked when it is written in (refusal)."""
    from app import geo  # noqa: PLC0415
    return {p for p in places if p and not geo.is_official(p)}


def own(db, user, farms) -> Private:
    """The signed-in farmer's own name, sign-in email, phone and villages, as
    markers, for everything Krishi sends the model while answering them
    (llm.withholding) — their question included, which may name them."""
    if user is None:
        return NO_PRIVATE
    from app.models import FarmerProfile  # noqa: PLC0415
    values = {"<<name>>": user.name or "", "<<email>>": user.email or "", "<<phone>>": user.phone or ""}
    prof = db.get(FarmerProfile, user.id) if db is not None else None
    villages = [prof.village if prof else None, *(f.village for f in farms or [])]
    villages += sorted(_typed_places(p for x in [prof, *(farms or [])] if x for p in (x.district, x.state)))
    for i, v in enumerate(dict.fromkeys(v for v in villages if v), 1):
        values[f"<<village {i}>>"] = v
    names = {f.farmer_name for f in farms or [] if f.farmer_name and f.farmer_name != user.name}
    for i, n in enumerate(sorted(names), 1):
        values[f"<<field owner {i}>>"] = n
    return Private({k: v for k, v in values.items() if v})


def people(db) -> Private:
    """Every farmer's and officer's name and every village the records hold,
    as markers, for Darpan: its lookups list farmers by name and village
    ("find Sunita", the queue, the officers' load), and none of that is sent
    to the model. The officer's answer gets the names back after its check,
    and a name the officer typed reaches the lookup as the records spell it
    (Private.asked, run).

    Every name, not only those the officer's lookups can return: a name typed
    in a question is the officer's to send, not the model's to read, whoever
    it is. One pattern masks them all (Private._pattern)."""
    from sqlalchemy import select  # noqa: PLC0415
    from app.models import Farm, FarmerProfile, User  # noqa: PLC0415
    names = {n for (n,) in db.execute(select(User.name)).all() if n}
    names |= {n for (n,) in db.execute(select(Farm.farmer_name)).all() if n}
    villages = {v for (v,) in db.execute(select(Farm.village)).all() if v}
    villages |= {v for (v,) in db.execute(select(FarmerProfile.village)).all() if v}
    for table in (Farm, FarmerProfile):
        villages |= _typed_places(p for row in db.execute(select(table.district, table.state).distinct()) for p in row)
    values: dict[str, str] = {}
    for i, n in enumerate(sorted(names), 1):
        values[f"<<person {i}>>"] = n
    for i, v in enumerate(sorted(villages - names), 1):
        values[f"<<village {i}>>"] = v
    return Private(values)


CONJUNCTIONS = (" and ", " aur ", " ani ", " आणि ", " और ", " also ", " bhi ", " तसेच ", " then ", " plus ",
                " as well", " साथ ही ")


def compound(text: str) -> bool:
    """A question with more than one part, which a single fixed answer cannot cover."""
    t = f" {' '.join((text or '').lower().split())} "
    return len(t.split()) >= 5 and (any(c in t for c in CONJUNCTIONS) or t.count("?") > 1)


def run(kb: KB, *, system: str, question: str, tools: list[Tool], shape: str, facts: str = "",
        private: Private = NO_PRIVATE) -> dict | None:
    """Ask, look up, answer. `shape` is "farmer" ({text, points}) or "officer" ({lines}).

    `facts` is the data the instructions carry (the farmer's field sheet, the
    officer's districts): with what the lookups return, it is all the answer
    may quote. Not the instructions' own wording — Darpan's says "compare
    blast in Bhandara and Gondia" as an example, which is no evidence that
    there is blast — and not the question."""
    if not llm.enabled() or not (question or "").strip():
        return None
    by_name = {t.name: t for t in tools}
    question = private.mask(" ".join(question.split())[:400])
    messages: list[dict] = [{"role": "system", "content": private.mask(system)},
                            {"role": "user", "content": question}]
    evidence: list[str] = [private.mask(facts)]
    go: list[dict] = []
    used: list[str] = []
    verbatim: list[str] = []
    final: str | None = None
    for round_no in range(MAX_ROUNDS + 1):
        last = round_no == MAX_ROUNDS
        msg = llm.chat_tools(messages, [] if last else [t.spec() for t in tools])
        if msg is None:
            return None
        calls = msg.get("tool_calls") or []
        if not calls or last:
            final = msg.get("content") or ""
            break
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for c in calls[:4]:
            fn = c.get("function") or {}
            tool = by_name.get(fn.get("name", ""))
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                args = {}
            if isinstance(args, dict):
                # A name the model passes on as its marker is looked up as the
                # name, when the question or a lookup gave it that marker.
                args = {k: private.given(v, question, *evidence).fill(v) if isinstance(v, str) else v
                        for k, v in args.items()}
            if tool is None or not isinstance(args, dict):
                result: dict = {"error": "no such lookup"}
            else:
                try:
                    result = tool.fn(**{k: v for k, v in args.items() if k in tool.params})
                except Exception as e:  # noqa: BLE001 — a lookup that fails is reported, not fatal
                    log.warning("assistant lookup %s failed: %s", tool.name, e)
                    result = {"error": "that lookup is not available right now"}
                used.append(tool.name)
            for g in result.pop("go", []) or []:
                if g not in go:
                    go.append(g)
            if tool is not None and tool.verbatim and result.get("text") and result["text"] not in verbatim:
                verbatim.append(result["text"])
            # Masked whole, then cut: cut first, the half of a name left at the
            # end was no name `mask` knows and went out as it was. A marker cut
            # in two goes with it.
            content = private.mask_result(result)[:MAX_TOOL_CHARS]
            content = re.sub(r"<<?[^<>]*>?$", "", content)
            evidence.append(content)
            messages.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": content})
    if not final:
        return None
    got = llm.json_reply(final)
    if got is None:
        return None
    if shape == "officer":
        lines = [str(x).strip() for x in (got.get("lines") or []) if str(x).strip()][:8]
        said = " ".join(lines)
        out = {"lines": lines}
    else:
        text = str(got.get("text") or "").strip()
        points = [str(x).strip() for x in (got.get("points") or []) if str(x).strip()][:6]
        said = " ".join([text, *points])
        out = {"text": text, "steps": points}
    if not said or not grounded(kb, said, "\n".join(evidence), question, private):
        return None
    if verbatim and shape == "farmer":
        out["steps"] = [*verbatim, *[p for p in out["steps"] if p not in verbatim]][:7]
    return {**out, "go": go[:3], "used": used}


# ==========================================================================
# Krishi: one farmer, their own fields
# ==========================================================================

KRISHI_SYSTEM = """You are Krishi, the assistant inside AnnRakshak, an Indian crop-protection app. \
You are talking to one farmer about their own fields and about using the app. Today is {today}. \
Details such as <<name>> or <<place of field 1>> stand for the farmer's own; write the marker \
itself where it belongs and the app fills it in.

Their fields (use the field number in lookups; the one open on screen is field {current}):
{fields}

How to work:
- Look things up with the tools before answering. Use as many as the question needs: \
"can I spray today and what for" needs the spray window and the pest risks; \
"what is wrong with my rice" needs their cases and the risks.
- Answer ONLY from what the tools returned. Never add a number, a date, a dose, a product, \
a pesticide or a disease that a tool did not return.
- The spray_window and irrigation answers are shown to the farmer word for word by the app. \
Do not restate or rephrase them; at most say "see the spray advice below".
- Give amounts for their field when the lookup has them ("For your 3 acre field: ...").
- A named pest or disease: use pest_advice. Give organic options first; a chemical only \
as the last resort, and say to check the bottle in Spray check.
- A description of what they see, with no name: use symptom_candidates. Never say which \
disease it is — say what it could be and ask them to photograph it.
- How to use the app, what a screen or a word means: use app_help.
- Anything outside farming and this app (prices, loans, politics, health): say briefly \
you cannot help with that and that the Kisan Call Centre on 1800-180-1551 is free.

When you have what you need, stop calling tools and reply with plain text (not a tool call) \
in {language}, as JSON and nothing else:
{{"text": "the answer in one or two short sentences", "points": ["one short line per detail, at most 6"]}}
Short, plain words for someone reading a phone in the sun. No markdown, no greeting."""


KCC_LINE = "Kisan Call Centre: 1800-180-1551, free."
"""What Krishi's instructions let it quote besides the lookups."""

SPRAY_WORDS = ("spray", "छिड़क", "छिडक", "फवार", "chhidak", "chidak", "favar")


def krishi(db, kb: KB, *, question: str, lang: str, user, farms: list, farm,
           private: Private | None = None) -> dict | None:
    """Krishi's answer to `question` from this farmer's own fields, or None.
    `private` is the answer's own markers (krishi.answer): the ones the
    question was masked with, which the answer is filled from."""
    from app import cropqa, krishi as k  # noqa: PLC0415  (krishi imports this module)
    from app.engine import labelcheck  # noqa: PLC0415
    from app import geo, services  # noqa: PLC0415

    own = list(farms) or ([farm] if farm is not None else [])
    current = next((i for i, f in enumerate(own, 1) if farm is not None and f.id == farm.id), 1 if own else 0)

    def field(n: int | None):
        if not own:
            return None
        try:
            i = int(n or current or 1)
        except (TypeError, ValueError):
            i = current or 1
        return own[i - 1] if 1 <= i <= len(own) else own[0]

    def live(fn):
        def call(field_no: int | None = None) -> dict:
            f = field(field_no)
            if f is None:
                return {"error": "no field is registered"}
            out = fn(db, kb, f, lang)
            return {"field": own.index(f) + 1, "text": out.get("text"), "lines": out.get("steps"), "go": out.get("go")}
        return call

    def pest_advice(pest: str, field_no: int | None = None, want: str = "control") -> dict:
        f = field(field_no)
        crop = cropqa.crop_named(pest) or (f.crop if f is not None else None)
        hits = cropqa.find(kb, pest, crop) or cropqa.find(kb, pest)
        if not hits:
            return {"error": f"no pest or disease called '{pest}' in the app's knowledge"}
        if f is not None and not cropqa.crop_named(pest) and kb.targets[hits[0][0]]["crop"] != f.crop:
            # Another crop's name for a problem this crop has too ("rust",
            # "डाउनी मिल्ड्यू" are in soybean's names): this crop's own advice,
            # as the fixed answer gives (cropqa.same_problem_here).
            hits = cropqa.same_problem_here(kb, hits, f.crop) or hits
        if f is not None and not cropqa.crop_named(pest) and kb.targets[hits[0][0]]["crop"] != f.crop:
            # Another crop's pest, asked on this field: whose it is and a
            # photo, never that crop's chemicals (cropqa.other_crop_answer).
            out = cropqa.other_crop_answer(kb, hits, f.crop, lang)
            return {"pest": tr(kb.targets[hits[0][0]]["names"], lang), "text": out["text"], "lines": out["steps"],
                    "go": out["go"]}
        how = want if want in ("control", "organic", "chemical", "identify") else "control"
        area = f.area_acres if f is not None and kb.targets[hits[0][0]]["crop"] == f.crop else None
        out = cropqa.pest_answer(kb, hits[0][0], how, lang, area, state=f.state if area else None)
        return {"pest": tr(kb.targets[hits[0][0]]["names"], lang), "text": out["text"], "lines": out["steps"],
                "go": out["go"]}

    def symptom_candidates(description: str, field_no: int | None = None) -> dict:
        f = field(field_no)
        crop = cropqa.crop_named(description) or (f.crop if f is not None else None)
        if crop is None:
            return {"error": "which crop is it on?"}
        cands = [t for t, _ in cropqa.symptoms(kb, description, crop)[:3]]
        if len(cands) < 2:
            # One name alone reads as a diagnosis from words: a photo decides.
            return {"error": "no sign in the app's knowledge matches that description; ask for a photo",
                    "go": [{"to": "/app/scan", "label": tr(cropqa.TEXT["go_scan"], lang)}]}
        return {"crop": crop, "could_be": [{"name": tr(kb.targets[c]["names"], lang),
                                             "signs": tr(kb.targets[c].get("signature"), lang)} for c in cands],
                "note": "Many look alike; a photo decides.",
                "go": [{"to": "/app/scan", "label": tr(cropqa.TEXT["go_scan"], lang)}]}

    def spray_check(product: str, pest: str | None = None, field_no: int | None = None) -> dict:
        f = field(field_no)
        # The name as Krishi reads it in a question, else the words as given:
        # either way the spray check resolves it, as the Spray screen does,
        # so kitchen neem oil is not checked as the registered neem EC.
        # A product with no record (a banned one, a brand) gets the spray
        # check's own "I do not have a record of this product", as on the
        # Spray screen and in Krishi's fixed answer.
        named = cropqa.product_named(kb, product) or product
        target = None
        if pest:
            hits = cropqa.find(kb, pest, f.crop if f is not None else None) or cropqa.find(kb, pest)
            target = hits[0][0] if hits else None
        crop = kb.targets[target]["crop"] if target else (f.crop if f is not None else "rice")
        v = labelcheck.check(kb, named, crop, target, lang)
        return {"product": v["product"] or product, "verdict": v["title"], "message": v["message"],
                "go": [{"to": "/app/spray", "label": tr(cropqa.TEXT["go_spray"], lang)}]}

    def recipe(name: str) -> dict:
        prep = cropqa.prep_named(kb, name)
        if prep is None:
            return {"error": f"no home preparation called '{name}'"}
        f = field(None)
        out = cropqa.recipe_answer(kb, prep, lang, f.area_acres if f is not None else None)
        return {"text": out["text"], "lines": out["steps"]}

    def app_help(question: str) -> dict:
        idx = k.index()
        ranked = idx.rank(question, None)
        if not ranked or ranked[0][1] < k.MATCH_MIN:
            return {"error": "nothing in the app's help matches"}
        t = idx.topics[ranked[0][0]]
        if t.get("live"):
            return {"hint": f"use the {ranked[0][0]} lookup instead"}
        return {"topic": ranked[0][0], "text": tr(t["answer"], lang),
                "lines": k.trl(t["steps"], lang) if "steps" in t else [], "go": k._go(t.get("go", []), lang)}

    def harvest(field_no: int | None = None) -> dict:
        f = field(field_no)
        if f is None:
            return {"error": "no field is registered"}
        h = services.expected_harvest(kb, f, clock.today())
        return {"field": own.index(f) + 1, "expected_harvest": h.on.isoformat(), "how_sure": h.confidence,
                "worked_out_from": h.basis}

    if user is not None:
        fields, sheet_private = k.facts(db, kb, user, own, lang)
    else:
        fields = "\n".join(f"Field {i}: {tr(kb.crops[f.crop]['names'], 'en')}, {f.area_acres} acres"
                           + (f", {f.district}" if geo.is_official(f.district) else "") for i, f in enumerate(own, 1))
        sheet_private = NO_PRIVATE
    private = sheet_private if private is None else sheet_private.joined(private)
    fields = fields or "No field registered yet."
    F = {"field_no": {"type": "integer", "description": "the field number; leave out for the field on screen"}}
    tools = [
        Tool("field_today", "What to do in this field today: checks due, alerts, follow-ups.", F, [], live(k._today)),
        Tool("weather", "Weather now and the next 3 days at the field.", F, [], live(k._weather)),
        Tool("spray_window", "Whether now is a good time to spray, and the next good time.", F, [], live(k._spray),
             verbatim=True),
        Tool("irrigation", "Whether the field needs water now, from this week's rain and crop use.", F, [],
             live(k._water), verbatim=True),
        Tool("pest_risks", "Pests and diseases the weather and crop stage favour at the field now.", F, [],
             live(k._risks)),
        Tool("my_cases", "The farmer's reported problems on the field, expert answers and their status.", F, [],
             live(k._cases)),
        Tool("harvest", "When the field's crop is expected to be ready to harvest.", F, [], harvest),
        Tool("pest_advice", "What to do about a named pest or disease: organic options first (with amounts "
             "for the field), the registered chemical last, what not to do. want = control | organic | "
             "chemical | identify.",
             {"pest": {"type": "string"}, "want": {"type": "string"}, **F}, ["pest"], pest_advice),
        Tool("symptom_candidates", "Problems whose signs match a description of what the farmer sees.",
             {"description": {"type": "string"}, **F}, ["description"], symptom_candidates),
        Tool("spray_check", "Whether a product is registered for a crop and pest (the official register), "
             "or a home preparation is on that pest's advice card.",
             {"product": {"type": "string"}, "pest": {"type": "string"}, **F}, ["product"], spray_check),
        Tool("recipe", "How to make a home or natural-farming preparation (neemastra, agniastra, NSKE...).",
             {"name": {"type": "string"}}, ["name"], recipe),
        Tool("app_help", "How to use AnnRakshak: screens, photo checks, alerts, account, language.",
             {"question": {"type": "string"}}, ["question"], app_help),
    ]
    system = KRISHI_SYSTEM.format(today=clock.today().isoformat(), current=current or 1, fields=fields,
                                  language=llm.LANG_NAME.get(lang, "English"))
    out = run(kb, system=system, question=plain(question), tools=tools, shape="farmer",
              facts=f"{fields}\n{KCC_LINE}", private=private)
    if out is None or private.unfilled(out["text"], *out["steps"]):
        return None
    # When to spray is the app's to say, not the model's. If the answer talks
    # about spraying at all, the spray window's own sentence for this field
    # leads, and any spraying claim the model wrote itself is taken out — it
    # once turned "not now, tomorrow 13:00" into "spray today 13:00–18:00".
    said = " ".join([out["text"], *out["steps"]]).lower()
    f = field(None)
    if f is not None and any(w in said for w in SPRAY_WORDS):
        window = k._spray(db, kb, f, lang).get("text")
        if window:
            keep = [p for p in out["steps"] if not any(w in p.lower() for w in SPRAY_WORDS)]
            text = out["text"] if not any(w in out["text"].lower() for w in SPRAY_WORDS) else window
            out["steps"] = ([window] if text != window else []) + [p for p in keep if p != window]
            out["text"] = text
    return {"topic": "assistant", "score": 1.0, "text": out["text"], "steps": out["steps"], "go": out["go"],
            "used": out["used"], "private": private}


# ==========================================================================
# Darpan: one officer, their districts
# ==========================================================================

DARPAN_SYSTEM = """You are Darpan, the assistant for agriculture officers and KVK experts in \
AnnRakshak, an Indian crop-protection app. Today is {today}. {who}

How to work:
- Look things up with the tools before answering, as many as the question needs: \
"brief me and tell me what to stock" needs the briefing and the stock lookup; \
"compare blast in Bhandara and Gondia" needs the pest lookup twice.
- Answer ONLY from what the tools returned. Never add a number, a name, a place or a \
product that a tool did not return. If the records do not have it, say so.
- Pass a district to a lookup only when the question names that district.
- Keep the numbers the lookups give — counts, this week against last, farms, places — \
in your lines; an answer without its numbers is no use to an officer.
- Be direct, like a deputy briefing their officer: the answer first, then the numbers \
behind it, then what to do next.
- Anything outside these records (prices, schemes, other states): say you only answer \
from this district's records.

When you have what you need, stop calling tools and reply with plain text (not a tool \
call), as JSON and nothing else: {{"lines": ["short line", "..."]}} — at most 8 lines, no markdown."""


def darpan(db, kb: KB, *, question: str, demo: bool, officer) -> dict | None:
    """Darpan's answer to `question` from the district's own records, or None."""
    from app import cropqa, darpan as d  # noqa: PLC0415

    def call(fn, **args):
        out = fn(db, kb, demo=demo, args={k: v for k, v in args.items() if v}, officer=officer, text=question)
        return {"lines": out.get("lines"), "go": out.get("go")}

    def district_arg(name: str | None) -> str | None:
        if not name:
            return None
        from sqlalchemy import select  # noqa: PLC0415
        from app.models import Farm  # noqa: PLC0415
        known = [x for (x,) in db.execute(select(Farm.district).distinct()).all() if x]
        return next((x for x in known if x.lower() == name.strip().lower()), None)

    def simple(fn):
        def tool(district: str | None = None) -> dict:
            return call(fn, district=district_arg(district))
        return tool

    def pest(pest: str, district: str | None = None) -> dict:
        hits = cropqa.find(kb, pest, cropqa.crop_named(pest)) or cropqa.find(kb, pest)
        if not hits:
            return {"error": f"no pest or disease called '{pest}'"}
        return call(d._pest, target=hits[0][0], district=district_arg(district))

    def farm(name: str) -> dict:
        out = d._farm(db, kb, demo=demo, args={}, officer=officer, text=name)
        return {"lines": out.get("lines"), "go": out.get("go")}

    D = {"district": {"type": "string", "description": "a district name; leave out for the officer's own"}}
    tools = [
        Tool("brief", "The whole district in one briefing: cases, overdue, what is building.", D, [], simple(d._brief)),
        Tool("queue", "Open and overdue expert cases.", D, [], simple(d._queue)),
        Tool("district", "How one district is doing: farms, cases, alerts and inspections.", D, [],
             simple(d._district)),
        Tool("building", "Pests and diseases building this week, by farms affected.", {}, [], simple(d._building)),
        Tool("pest", "One named pest or disease: reports this week vs last, expert confirmations, alerts, "
             "where it is, and what to advise.", {"pest": {"type": "string"}, **D}, ["pest"], pest),
        Tool("my_desk", "What is assigned to this officer.", {}, [], simple(d._mine)),
        Tool("officers", "Who is carrying what, who is free, who awaits verification.", {}, [], simple(d._officers)),
        Tool("performance", "How fast each officer answers and closes cases.", {}, [], simple(d._performance)),
        Tool("advisories", "Advisories this office issued and what came of them.", {}, [], simple(d._advisories)),
        Tool("trend", "This week against last: cases, alerts, verdicts.", {}, [], simple(d._trend)),
        Tool("rainfall", "Rain against the IMD normal.", D, [], simple(d._rainfall)),
        Tool("stock", "What bio-inputs to order, and by when.", {}, [], simple(d._inputs)),
        Tool("model", "How accurate the photo model has been in the field.", {}, [], simple(d._model)),
        Tool("gaps", "Problems the model cannot name yet.", {}, [], simple(d.gaps_counted)),
        Tool("find_farmer", "One farmer or village by name.", {"name": {"type": "string"}}, ["name"], farm),
    ]
    me = d._me(db, officer, demo)
    who = (f"The officer is {officer.name}, covering {', '.join(me['districts'])}." if officer is not None and
           me.get("districts") else "The officer covers every district.")
    # The question goes out with every name and village in it as a marker,
    # misspelt or a first name alone too; the markers it adds fill the
    # lookups' arguments with the records' own spelling, and the answer.
    asked, private = people(db).asked(" ".join(plain(question).split())[:400], d.ordinary(kb))
    out = run(kb, system=DARPAN_SYSTEM.format(today=clock.today().isoformat(), who=who), question=asked,
              tools=tools, shape="officer", facts=f"Today is {clock.today().isoformat()}. {who}", private=private)
    if out is None:
        return None
    return {"intent": "assistant", "lines": [private.fill(x) for x in out["lines"]], "go": out["go"],
            "used": out["used"], "asked": question}

