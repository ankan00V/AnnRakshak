# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The language model (openai/gpt-oss-20b on Groq): what it may do, and the
keys it does it with.

Krishi's promise is that it never invents an answer. A language model is very
good at reading "mera dhan me patta pila ho raha hai kya karu" and very willing
to invent a pesticide dose, so every job it has here is fenced in code:

  route(question, topics)   the id of one authored topic, or None. The reply is
                            checked against the closed list of ids, so a wrong
                            answer can only open the wrong help page.
  chat_tools(...)           one turn of Krishi's and Darpan's assistants
                            (app.assistant): the model calls the app's own
                            lookups and phrases what they returned. The answer is
                            checked before anyone sees it (assistant.grounded):
                            every number, pesticide and pest or disease name must
                            have come from a lookup, and one that fails is
                            dropped for the fixed answer.
  say(question, facts)      phrases facts the server already computed about the
                            farmer's own fields; checked the same way
                            (krishi.grounded). The farmer's name, email, phone
                            and village are not sent: placeholders go out and
                            the server fills them in afterwards.
  restyle(question, lines)  the same answer in the farmer's romanised style;
                            refused if a number changes.
  suggest(product, ...)     what an unrecognised product is, explanation only;
                            labelcheck.safe_suggestion vets it.

While Krishi answers a farmer, every message goes out with their name, phone,
email and villages swapped for markers (`withholding`), the question included.

The keys are optional. Without them, and on any timeout, error or odd reply,
these return None and every caller falls back to its own fixed answer — which
is why nothing here raises.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import logging
import re
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

import httpx

from app.config import GROQ_API_KEYS, GROQ_MODEL, GROQ_URL, LLM_CONNECT_S, LLM_QUESTION_S, LLM_TIMEOUT_S
from app.db import let_go

log = logging.getLogger("annrakshak.llm")

ROUTE_SYSTEM = """You route a farmer's question to one help topic in an Indian \
crop-advisory app called AnnRakshak.

You are given a numbered list of topics. Reply with ONLY the id of the single \
best topic, exactly as written, and nothing else.

The farmer may write in English, Hindi, Marathi, Bengali, Tamil, Telugu, \
Kannada, Malayalam, Gujarati, Punjabi or Odia, in that language's own script or \
in Latin letters, with typos and mixed languages. Read the intent, not the \
spelling.

Reply with the single word none if the question is not about this app, this \
farmer's field, or growing these crops — for example market prices, politics, \
general chat, or anything you would have to invent an answer for."""

SAY_SYSTEM = """You are Krishi, the helper inside AnnRakshak, an Indian crop \
advisory app. You are talking to one farmer about their own field.

Answer using ONLY the facts given below. Never add a number, name, date or \
recommendation that is not in them. If the facts do not answer the question, \
set "text" to a short sentence saying you do not have that, and leave "points" \
empty.

Never name a pesticide, a dose or a chemical: the app has a separate checked \
advisory for that. Never mention any other farmer.

Some facts are markers such as <<name>>, <<phone>> or <<place of field 1>>: \
they stand for the farmer's own details, which the app fills in. Write the \
marker exactly as it is where that detail belongs.

Write for someone reading a small phone screen in bright sun, who may read \
slowly. Reply in {language} as JSON and nothing else:

{{"text": "one short sentence answering the question, at most 20 words",
  "points": ["a short line per detail, at most 12 words each, no more than 3"]}}

Use "points" only when the answer really has separate parts, such as one line \
per field. For a one-fact question leave it empty. Never repeat in "points" \
what "text" already says. No markdown, no greeting, no sign-off."""

LANG_NAME = {"en": "English", "hi": "Hindi", "mr": "Marathi", "bn": "Bengali", "ta": "Tamil",
             "te": "Telugu", "kn": "Kannada", "ml": "Malayalam", "gu": "Gujarati", "pa": "Punjabi",
             "od": "Odia"}


def configured() -> bool:
    """Whether this server has a model at all. What a question must hold back
    is decided by this and not by enabled(): an outage can end halfway through
    one."""
    return bool(GROQ_API_KEYS)


def enabled() -> bool:
    """Whether to ask the model now: there is one, and it is answering."""
    return configured() and not _down()


BENCH_S = 300
"""A key that timed out sits out this long: a farmer should not wait out a
struggling server's timeout on every question."""
BLIP_S = 60
"""A key that was refused quickly (the free tier's rate limit) sits out briefly."""
_turn = itertools.count()
_benched: dict[str, float] = {}


class RequestRefused(Exception):
    """Groq refused this request itself (400, 404, 413, 422): too long, a
    shape it will not take, a moderation stop. Every key would refuse it the
    same way, so no key is to blame and none is benched."""


def _key_at_fault(status: int) -> bool:
    """Whether a refusal is about the key rather than the request: its rate
    limit (429), its credentials (401, 403), or the server (408, 5xx). Only
    these bench a key. One malformed request used to bench all twelve keys in a
    single call and took Krishi and Darpan offline for everyone for a minute."""
    return status in (401, 403, 408, 429) or status >= 500


OUTAGE_S = 30
"""How long nobody is sent to Groq once it has stopped answering."""
SILENT_KEYS = 2
"""Keys in a row that heard nothing before it is Groq that is down and not a
key: a key that is out of allowance is told so, at once. The rest of the
twelve would each wait out the same silence."""
_down_until = 0.0


class Silence(Exception):
    """Nothing came back: no connection, or no reply in time."""


_until: ContextVar[float | None] = ContextVar("until", default=None)


@contextmanager
def one_question(seconds: float = LLM_QUESTION_S) -> Iterator[None]:
    """While open, every call shares one allowance of time. An answer can take
    a route, four turns of lookups and a rewrite, and the farmer waits for the
    sum. Opened again inside, the first one's time still runs."""
    end = time.monotonic() + seconds
    token = _until.set(min(end, _until.get() or end))
    try:
        yield
    finally:
        _until.reset(token)


def _down() -> bool:
    return time.monotonic() < _down_until


def _gone_silent(silent: int) -> bool:
    """After `silent` keys in a row heard nothing: whether to stop asking, and
    if so everybody stops for OUTAGE_S and gets the fixed answers at once."""
    global _down_until
    if silent < min(SILENT_KEYS, len(GROQ_API_KEYS)):
        return False
    _down_until = time.monotonic() + OUTAGE_S
    log.warning("Groq is not answering: nobody is sent there for %ss", OUTAGE_S)
    return True


def _keys(timeout: float | None) -> Iterator[tuple[str, str, float]]:
    """(key, its bench slot, seconds it may take) for each key worth asking
    now, starting one further on each time, until the question's time is up."""
    end = min(_until.get() or float("inf"), time.monotonic() + LLM_QUESTION_S)
    start = next(_turn) % len(GROQ_API_KEYS)
    for k in GROQ_API_KEYS[start:] + GROQ_API_KEYS[:start]:
        slot = hashlib.sha1(k.encode()).hexdigest()[:8]  # never hold a raw key
        if _benched.get(slot, 0) > time.monotonic():
            continue
        left = end - time.monotonic()
        if left < 0.5 or _down():
            return
        yield k, slot, min(timeout or LLM_TIMEOUT_S, left)


def _patience(seconds: float) -> httpx.Timeout:
    return httpx.Timeout(seconds, connect=min(seconds, LLM_CONNECT_S))


def _bench(slot: str, started: float, timeout: float | None) -> None:
    slow = time.monotonic() - started >= (timeout or LLM_TIMEOUT_S) - 0.5
    _benched[slot] = time.monotonic() + (BENCH_S if slow else BLIP_S)
    log.warning("a Groq key sits out %ss", BENCH_S if slow else BLIP_S)


_withheld: ContextVar[Callable[[str], str] | None] = ContextVar("withheld", default=None)


@contextmanager
def withholding(mask: Callable[[str], str]) -> Iterator[None]:
    """While open, every message sent to the model goes through `mask` first
    (assistant.Private.mask: the farmer's name, phone, email and villages to
    markers). Krishi's assistant and its field sheet were masked, but the
    farmer's own question went out as typed to route, restyle and the pest
    picker — a name or village typed in it included. This covers every call
    made while answering, the ones added later too."""
    token = _withheld.set(mask)
    try:
        yield
    finally:
        _withheld.reset(token)


def _withheld_from(messages: list[dict]) -> list[dict]:
    mask = _withheld.get()
    if mask is None:
        return messages
    return [{**m, "content": mask(m["content"])} if isinstance(m.get("content"), str) else m for m in messages]


def _chat(messages: list[dict], *, max_tokens: int, temperature: float, timeout: float | None = None) -> str | None:
    """Groq keys take turns, so each key's free-tier limit shares the load: each
    call starts one key further on and walks the rest if one is limited. All
    of them failing returns None, and every caller has its own fallback. A
    request Groq refuses as such is not tried on the other keys and benches
    none of them."""
    if not GROQ_API_KEYS:
        return None
    messages = _withheld_from(messages)
    silent = 0
    let_go()
    for k, slot, seconds in _keys(timeout):
        started = time.monotonic()
        try:
            out = _groq(messages, key=k, max_tokens=max_tokens, temperature=temperature, timeout=seconds)
            silent = 0
        except RequestRefused:
            return None
        except Silence:
            out, silent = None, silent + 1
        if out is not None:
            return out
        _bench(slot, started, timeout)
        if silent and _gone_silent(silent):
            return None
    return None


def chat_tools(messages: list[dict], tools: list[dict], *, max_tokens: int = 1400, temperature: float = 0.1,
               timeout: float | None = None) -> dict | None:
    """One turn of a tool-using conversation: the model's message, with any
    tool calls it wants made. Keys take turns as in `_chat`; None when every
    key failed, and the caller falls back to its fixed answers."""
    if not GROQ_API_KEYS:
        return None
    messages = _withheld_from(messages)
    malformed = silent = 0
    let_go()
    for k, slot, seconds in _keys(timeout):
        started = time.monotonic()
        try:
            r = httpx.post(GROQ_URL, headers={"Authorization": f"Bearer {k}"},
                           json={"model": GROQ_MODEL, "messages": messages, "tools": tools, "tool_choice": "auto",
                                 "max_tokens": max_tokens, "temperature": temperature, "top_p": 0.9,
                                 "reasoning_effort": "low"},
                           timeout=_patience(seconds))
            silent = 0
            if r.status_code == 200:
                msg = r.json()["choices"][0]["message"]
                if msg.get("content"):
                    msg["content"] = _strip_thinking(msg["content"])
                return msg
            if r.status_code == 400:
                # The model sometimes sends its final answer as a call to a
                # tool named "JSON". Groq refuses it, but hands back what was
                # generated: that is the answer, so it is taken from there.
                # Any other 400 is this request's fault, not the key's: the
                # key is not benched. A garbled generation is chance, so it is
                # tried once more on the next key; twice garbled is given up.
                got = _answer_from_refusal(r, {t["function"]["name"] for t in tools})
                malformed += 1
                if got is not None or malformed >= 2:
                    return got
                continue
            log.warning("Groq tool call refused: %s", r.status_code)
            if not _key_at_fault(r.status_code):
                return None  # this request's fault: the next key would refuse it too
        except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError) as e:
            log.warning("Groq tool call failed: %s", type(e).__name__)
            silent += isinstance(e, httpx.TransportError)
        _bench(slot, started, timeout)
        if silent and _gone_silent(silent):
            return None
    return None


def _answer_from_refusal(r: httpx.Response, tool_names: set[str]) -> dict | None:
    try:
        err = r.json().get("error") or {}
        gen = json.loads(err.get("failed_generation") or "")
    except ValueError:
        log.warning("Groq refused the request: %s", r.text[:200])
        return None
    if isinstance(gen, dict) and gen.get("name") not in tool_names and isinstance(gen.get("arguments"), dict):
        return {"content": json.dumps(gen["arguments"], ensure_ascii=False)}
    log.warning("Groq refused the request: %s", (err.get("message") or "")[:200])
    return None


def _groq(messages: list[dict], *, max_tokens: int, temperature: float, key: str,
          timeout: float | None) -> str | None:
    """The reply's text, or None when this key could not answer (timeout,
    network, rate limit, server error). Raises RequestRefused when Groq refused
    the request itself, and Silence when nothing came back."""
    try:
        r = httpx.post(GROQ_URL, headers={"Authorization": f"Bearer {key}"},
                       # reasoning kept low: a farmer is waiting, and for this
                       # model more thinking bought no better answers
                       json={"model": GROQ_MODEL, "messages": messages, "max_tokens": max_tokens,
                             "temperature": temperature, "top_p": 0.9, "reasoning_effort": "low"},
                       timeout=_patience(timeout or LLM_TIMEOUT_S))
        if r.status_code != 200:
            if not _key_at_fault(r.status_code):
                log.warning("Groq refused the request: %s", r.status_code)
                raise RequestRefused(r.status_code)
            return None
        out = r.json()["choices"][0]["message"]["content"]
    except httpx.TransportError as e:
        raise Silence(type(e).__name__) from e
    except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError):
        return None
    return _strip_thinking(out or "")


def _strip_thinking(text: str) -> str:
    """Reasoning models emit their working in <think> tags; keep the answer."""
    text = re.sub(r"<think>.*?</think>", " ", text, flags=re.S | re.I)
    return re.sub(r"</?think>", " ", text, flags=re.I).strip()


def route(question: str, topics: list[tuple[str, str]], before: str | None = None) -> str | None:
    """The id of the topic that best answers `question`, or None.

    `topics` is [(id, what the topic covers)]. The reply is only accepted when it
    is one of those ids, so this can never introduce a topic that does not exist.
    `before` is the chat so far (the farmer's last question and the topic that
    answered it), so a follow-up such as "no, it's not that" is read in context.
    """
    question = " ".join((question or "").split())[:300]
    if not question or not topics:
        return None
    listing = "\n".join(f"{tid}: {example}" for tid, example in topics)
    earlier = (f"Earlier in this chat: {before}. Read the new question as a follow-up to that if it is one — "
               "for example 'no, it's not that' after a list of likely diseases means the farmer wants to find "
               "out what their crop actually has.\n\n") if before else ""
    _said_none.value = False
    out = _chat(
        [{"role": "system", "content": ROUTE_SYSTEM},
         {"role": "user", "content": f"Topics:\n{listing}\n\n{earlier}Farmer's question: {question}\n\nTopic id:"}],
        max_tokens=800, temperature=0.0)
    if not out:
        return None
    word = re.findall(r"[a-z_]+", out.lower())
    known = {tid for tid, _ in topics}
    for w in reversed(word):  # the id is the last thing it says
        if w in known:
            return w
        if w == "none":
            _said_none.value = True
            return None
    return None


_said_none = threading.local()


def answered_none() -> bool:
    """True when the last route() on this thread was the model saying 'off
    topic' — as opposed to no model answering at all."""
    return getattr(_said_none, "value", False)


LEAD_WORDS = 26
POINT_WORDS = 16
MAX_POINTS = 3


def _trim(s: object, words: int) -> str:
    """One clean line, cut to length on a word boundary rather than mid-word."""
    text = " ".join(str(s or "").replace("*", "").replace("#", "").split())
    parts = text.split(" ")
    return text if len(parts) <= words else " ".join(parts[:words]).rstrip(",;:") + "…"


def say(question: str, facts: str, lang: str) -> tuple[str, list[str]] | None:
    """(a sentence, up to three short lines) answering `question` from `facts`
    and nothing else. The caller must still check it against the facts.

    Kept short and split on purpose: this is read on a phone in a field, so one
    plain answer first and the details as separate lines, never a paragraph."""
    question = " ".join((question or "").split())[:300]
    if not question or not facts.strip():
        return None
    system = SAY_SYSTEM.format(language=LANG_NAME.get(lang, "English"))
    out = _chat(
        [{"role": "system", "content": system},
         {"role": "user", "content": f"Facts about this farmer's field:\n{facts}\n\nQuestion: {question}"}],
        max_tokens=900, temperature=0.2)
    if not out:
        return None
    got = json_reply(out)
    if got is None:  # it answered in prose after all: keep the first sentence
        lead, points = _trim(out, LEAD_WORDS), []
    else:
        raw = got.get("points")
        points = [_trim(p, POINT_WORDS) for p in raw[:MAX_POINTS]] if isinstance(raw, list) else []
        lead = _trim(got.get("text"), LEAD_WORDS)
    points = [p for p in points if p]
    return (lead, points) if lead else None


SUGGEST_SYSTEM = """You help a farmer in India who typed something into a \
pesticide checker that the app has no record of. The app has already refused to \
endorse it. Your only job is to tell them what the thing they typed actually is, \
and whether it treats their crop problem.

Crop: {crop}. Problem being treated: {problem}.

Rules you must not break:
- NEVER name any pesticide, fungicide, insecticide or chemical as something to \
use. Not one. If asked what to use instead, say the app's own advice for this \
problem is the place to look.
- NEVER give a dose, quantity, concentration, or mixing ratio.
- If the thing is dangerous to spray on a crop or on a person, say so plainly \
and first.
- If you do not know what it is, say so. Do not invent a product.

Reply in {language} as JSON and nothing else:

{{"text": "one or two short sentences: what it is, and whether it works for \
this problem. At most 35 words."}}

Plain words a farmer can read on a phone. No markdown, no lists, no greeting."""


def suggest(product: str, crop: str, problem: str, lang: str, *, timeout: float | None = None) -> str | None:
    """What an unrecognised thing actually is — explanation only, never a
    recommendation. The caller must still run it past the guards in
    labelcheck.safe_suggestion() before showing it."""
    product = " ".join((product or "").split())[:80]
    if not product:
        return None
    system = SUGGEST_SYSTEM.format(crop=crop, problem=problem, language=LANG_NAME.get(lang, "English"))
    out = _chat([{"role": "system", "content": system},
                 {"role": "user", "content": f'The farmer typed: "{product}"'}],
                max_tokens=900, temperature=0.1, timeout=timeout)
    if not out:
        return None
    got = json_reply(out)
    text = _trim((got or {}).get("text") if got else out, 40)
    return text or None


def json_reply(text: str) -> dict | None:
    """Parse a JSON object out of a reply, tolerating fences and stray prose."""
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        got = json.loads(m.group(0))
    except ValueError:
        return None
    return got if isinstance(got, dict) else None


RESTYLE_SYSTEM = """A farmer asked a question in {language} written in English \
letters, mixing in English words (for example "aj ka weather kya h"). Below is \
the app's answer in {language} script, one line per item.

Rewrite every line the way that farmer texts: {language} in English letters, \
mixing in everyday English the way people really type — reuse any English word \
the farmer used (they wrote "weather", so say "weather"), and prefer the common \
English word for technical terms (humidity, rain chance, spray, crop, field, \
stage, degree). The sentence itself stays {language}: its grammar and its \
everyday words (for Hindi: abhi, agle, hai, nahi, karein) — only such nouns \
switch to English. Short and natural, like a message from a helpful neighbour. \
Example (Hindi): "अभी 31°C, नमी 69%, अगले 3 घंटों में बारिश की संभावना 68%" \
becomes "Abhi 31°C hai, humidity 69%, agle 3 ghante mein rain chance 68%". \
Every detail stays, including time spans like "next 3 hours". \
Keep every marker like <<0>> exactly as it is — each stands for a name. \
For crop problems use the standard English farming words: blight, rot, root \
rot, rust, wilt, leaf spot, pest, pest damage — never a looser word such as \
"burn" or "scorch". \
Use English letters only — no {language} script anywhere; write units the \
English way (mm, °C, km/h, acres, %). Keep every number, date, name and time \
exactly as written. Do not add, drop or soften anything — especially a \
warning. Keep the same number of lines, in the same order.

Reply as JSON and nothing else: {{"lines": ["...", "..."]}}"""


INDIC = re.compile("[\u0900-\u0D7F]")


def restyle(question: str, lines: list[str], lang: str) -> list[str] | None:
    """The answer lines rewritten in the farmer's romanised style, or None. A
    rewrite that changes, adds or drops any number is refused — the facts must
    survive the style."""
    lines = [x for x in lines if x and x.strip()]
    if not lines:
        return None
    for _ in range(3):  # retries: a rewrite that drops a detail is refused, not shown
        got = _restyle_once(question, lines, lang)
        if got:
            return got
    return None


def _restyle_once(question: str, lines: list[str], lang: str) -> list[str] | None:
    out = _chat([{"role": "system", "content": RESTYLE_SYSTEM.format(language=LANG_NAME.get(lang, "Hindi"))},
                 {"role": "user", "content": f"Farmer's question: {question[:200]}\n\nAnswer lines:\n"
                                             + "\n".join(lines)}],
                max_tokens=900, temperature=0.0)
    got = (json_reply(out or "") or {}).get("lines")
    if not isinstance(got, list) or not got or not all(isinstance(x, str) and x.strip() for x in got):
        return None
    if len(lines) == 1 and len(got) > 1:
        got = [" ".join(got)]  # one answer line split at its full stop: still one line
    if len(got) != len(lines) or INDIC.search(" ".join(got)):
        return None  # a line lost, or half left in the original script
    numbers = lambda t: sorted(re.findall(r"\d+(?:[.,:]\d+)?", t))  # noqa: E731
    if numbers(" ".join(lines)) != numbers(" ".join(got)):
        return None
    return [" ".join(x.split()) for x in got]
