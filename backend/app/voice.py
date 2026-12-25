# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Voice layer: read advisories aloud, speak instead of type, and translate
expert notes into the farmer's language. Server-side only — no key ever
reaches the browser.

Two providers, tried in order:
  1. Bhashini (MeitY) — app/bhashini.py
  2. Sarvam AI (Bulbul TTS, Saaras STT, Sarvam-Translate) — when its keys are set

A provider that fails hands the request to the next, so a slow or missing
language on one platform does not silence the Listen button.

TTS audio is cached on disk by (text, language): advisories repeat, and every
repeat would otherwise cost a paid call and a network round trip in the field.

Pesticide-verdict strings are the one thing we never re-phrase or translate
at runtime; they are read out exactly as authored in labelcheck.VERDICTS.
"""

from __future__ import annotations

import base64
import contextlib
import contextvars
import hashlib
import itertools
import threading
import time

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app import bhashini, bodylimit, cache
from app.auth import require_user
from app.config import (
    DATA_DIR,
    SARVAM_API_KEYS,
    SARVAM_LANG,
    SARVAM_SPEAKER,
    SARVAM_STT_MODEL,
    SARVAM_TRANSLATE_MODEL,
    SARVAM_TTS_MODEL,
)
from app.db import let_go

TTS_CACHE = DATA_DIR / "tts"
MAX_TTS_CHARS = 2400  # REST limit is 2,500
PAID_TTS_PER_MINUTE = 120  # cached audio is free and not counted
PAID_TTS_GUESTS_PER_MINUTE = 40
"""The part of it the shared demo accounts may use, all together (only somebody
signed in is read aloud to), for the reason PAID_TRANSLATE_GUESTS_PER_MINUTE gives."""
PAID_TRANSLATE_PER_MINUTE = 120
"""Platform-wide cap on paid (Sarvam) translation, whoever asks for it: the
backstop on what the key pool can be made to spend in a minute."""
PAID_TRANSLATE_GUESTS_PER_MINUTE = 20
"""The part of that cap that visitors may use — anyone not signed in, and the
shared one-tap demo accounts, all together. They were one bucket with the
farmers, so a script on the landing page's Krishi, or a demo tab left in a
loop, used the minute up and a signed-in farmer's question went untranslated.
Now visitors stop at this many and the rest of the minute is the farmers'."""
TRANSLATE_PER_MINUTE = 30
"""One account's translations a minute: an officer reading a farmer's note,
not a script running the key pool dry."""

router = APIRouter(prefix="/api/voice", tags=["voice"])

_GUEST = contextvars.ContextVar("voice_guest", default=False)


@contextlib.contextmanager
def as_guest(guest: bool = True):
    """Count the paid speech and translation made inside this block as a
    visitor's (PAID_TTS_GUESTS_PER_MINUTE, PAID_TRANSLATE_GUESTS_PER_MINUTE). Used around a request's own work: the
    route runs in one worker thread, so the flag reaches the call the
    request ends up making, however deep, and no other request's."""
    token = _GUEST.set(guest)
    try:
        yield
    finally:
        _GUEST.reset(token)


def is_guest(user) -> bool:
    """Whether a caller's paid calls come out of the visitors' share: nobody
    signed in, or a shared demo account."""
    return user is None or bool(getattr(user, "is_demo", False))


class VoiceUnavailable(RuntimeError):
    pass


class KeyPool:
    """Round-robin over the team's Sarvam keys. A key that is out of credits or
    revoked (401/402/403) is benched for hours, a rate-limited one (429) for a
    minute, and the call moves on to the next key. Other failures (bad input,
    Sarvam down) are not the key's fault and are raised at once."""

    BENCH_S = {401: 6 * 3600, 402: 6 * 3600, 403: 6 * 3600, 429: 60}

    def __init__(self, keys: list[str]) -> None:
        self.keys = keys
        self._next = itertools.cycle(range(len(keys))) if keys else None
        self._bench: dict[int, float] = {}
        self._clients: dict[int, object] = {}
        self._lock = threading.Lock()

    def _client(self, i: int):
        if i not in self._clients:
            from sarvamai import SarvamAI  # noqa: PLC0415  optional dependency

            self._clients[i] = SarvamAI(api_subscription_key=self.keys[i], timeout=30)
        return self._clients[i]

    def _fp(self, i: int) -> str:
        return hashlib.sha256(self.keys[i].encode()).hexdigest()[:12]  # never the key itself

    def _benched(self, i: int, now: float) -> bool:
        return self._bench.get(i, 0) > now or bool(cache.get_json(f"sarvam:bench:{self._fp(i)}"))

    def call(self, fn):
        if not self.keys:
            raise VoiceUnavailable("no Sarvam API key is set")
        with self._lock:
            order = [next(self._next) for _ in self.keys]
        now = time.time()
        ready = [i for i in order if not self._benched(i, now)] or order  # all benched: try anyway
        last = None
        for i in ready:
            try:
                return fn(self._client(i))
            except Exception as e:  # noqa: BLE001
                code = getattr(e, "status_code", None)
                if code not in self.BENCH_S:
                    raise
                self._bench[i] = time.time() + self.BENCH_S[code]
                cache.set_json(f"sarvam:bench:{self._fp(i)}", code, self.BENCH_S[code])  # tell other workers
                last = e
        raise VoiceUnavailable(f"every Sarvam key is out of credits or rate-limited ({getattr(last, 'status_code', '?')})")

    def status(self) -> dict:
        now = time.time()
        return {"keys": len(self.keys), "benched": sum(1 for t in self._bench.values() if t > now)}


pool = KeyPool(SARVAM_API_KEYS)


def _cached(tag: str, lang: str, pace: float, text: str):
    return TTS_CACHE / (hashlib.sha256(f"{tag}|{lang}|{pace}|{text}".encode()).hexdigest() + ".wav")


def _providers():
    """The configured providers, in the order they are tried."""
    return [name for name, on in (("bhashini", bhashini.enabled()), ("sarvam", bool(pool.keys))) if on]


def _first(calls: list) -> object:
    """Run each (name, fn) until one works. No provider at all is a 503; every
    provider failing re-raises the last failure (a 502 upstream)."""
    if not calls:
        raise VoiceUnavailable("no voice provider is configured (Bhashini or Sarvam)")
    last = None
    for _name, fn in calls:
        try:
            return fn()
        except Exception as e:  # noqa: BLE001  try the next provider
            last = e
    raise last


def _sarvam_tts(text: str, lang: str, pace: float) -> bytes:
    from app.limits import limit  # noqa: PLC0415

    if _GUEST.get():
        limit("sarvam:tts:paid:guests", PAID_TTS_GUESTS_PER_MINUTE, 60)
    limit("sarvam:tts:paid", PAID_TTS_PER_MINUTE, 60)  # platform-wide cap on paid synthesis
    resp = pool.call(lambda c: c.text_to_speech.convert(
        text=text, language_code=SARVAM_LANG[lang], model=SARVAM_TTS_MODEL,
        speaker=SARVAM_SPEAKER, pace=pace,
    ))
    return base64.b64decode("".join(resp.audios))


def tts(text: str, lang: str, pace: float = 0.95) -> bytes:
    text = " ".join(text.split())[:MAX_TTS_CHARS]
    makers = {"bhashini": lambda: bhashini.tts(text, lang),
              "sarvam": lambda: _sarvam_tts(text, lang, pace)}
    tags = {"bhashini": "bhashini", "sarvam": f"{SARVAM_TTS_MODEL}|{SARVAM_SPEAKER}"}
    for name in _providers():  # audio already made by any provider is free to replay
        path = _cached(tags[name], lang, pace, text)
        if path.exists():
            return path.read_bytes()

    def make(name):
        def run():
            audio = makers[name]()
            TTS_CACHE.mkdir(parents=True, exist_ok=True)
            _cached(tags[name], lang, pace, text).write_bytes(audio)
            return audio
        return run

    return _first([(n, make(n)) for n in _providers()])


def _sarvam_stt(audio: bytes, filename: str, lang: str | None) -> dict:
    kwargs = {"model": SARVAM_STT_MODEL, "mode": "transcribe"}
    if lang:
        kwargs["language_code"] = SARVAM_LANG[lang]
    resp = pool.call(lambda c: c.speech_to_text.transcribe(file=(filename, audio), **kwargs))
    return {"transcript": resp.transcript, "language_code": getattr(resp, "language_code", None)}


def stt(audio: bytes, filename: str, lang: str | None) -> dict:
    calls = []
    if bhashini.enabled() and lang:  # Bhashini needs the language; it does not detect it
        calls.append(("bhashini", lambda: {"transcript": bhashini.asr(audio, lang), "language_code": lang}))
    if pool.keys:
        calls.append(("sarvam", lambda: _sarvam_stt(audio, filename, lang)))
    return _first(calls)


def _sarvam_translate(text: str, source: str, target: str) -> str:
    from app.limits import limit  # noqa: PLC0415

    if _GUEST.get():  # visitors first, so a visitor refused here leaves the farmers' minute untouched
        limit("sarvam:translate:paid:guests", PAID_TRANSLATE_GUESTS_PER_MINUTE, 60)
    limit("sarvam:translate:paid", PAID_TRANSLATE_PER_MINUTE, 60)  # the paid pool is everybody's
    resp = pool.call(lambda c: c.text.translate(
        input=text[:1900], source_language_code=SARVAM_LANG[source],
        target_language_code=SARVAM_LANG[target], model=SARVAM_TRANSLATE_MODEL, mode="formal",
    ))
    return resp.translated_text


def translate(text: str, source: str, target: str, accept=None) -> str:
    """`accept` is the caller's own check on an answer. One it turns down
    counts as that provider failing, so the next is asked: Bhashini writes
    the marker XX0XX out in Bengali letters, which is an answer and not an
    error, and Sarvam, which keeps it, was never reached."""
    if source == target or not text.strip():
        return text
    let_go()
    makers = {"bhashini": lambda: bhashini.translate(text[:1900], source, target),
              "sarvam": lambda: _sarvam_translate(text, source, target)}

    def checked(name):
        def run():
            out = makers[name]()
            if accept and not accept(out):
                raise ValueError(f"{name} returned a translation that failed its check")
            return out
        return run

    return _first([(n, checked(n)) for n in _providers()])


def status() -> dict:
    providers = _providers()
    return {"configured": bool(providers), "providers": providers,
            "sarvam": {"key_pool": pool.status(), "tts": SARVAM_TTS_MODEL, "stt": SARVAM_STT_MODEL,
                       "translate": SARVAM_TRANSLATE_MODEL},
            "bhashini": {"configured": bhashini.enabled()}}


class TTSIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    lang: str = Field(pattern="^(en|hi|mr|bn|ta|te|kn|ml|gu|pa)$")


@router.get("/status")
def voice_status():
    return status()


@router.post("/tts", dependencies=[Depends(require_user)])
def tts_endpoint(body: TTSIn, request: Request):
    from app.limits import caller, limit  # noqa: PLC0415

    limit(f"tts:{caller(request)}", 90, 60)
    try:
        with as_guest(is_guest(getattr(request.state, "ar_user", None))):
            return Response(tts(body.text, body.lang), media_type="audio/wav")
    except VoiceUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except Exception as exc:  # upstream failure: say so, don't pretend
        raise HTTPException(502, f"speech service failed: {type(exc).__name__}") from exc


@router.post("/stt", dependencies=[Depends(require_user)])
async def stt_endpoint(request: Request, audio: UploadFile = File(...), lang: str | None = Form(None)):
    from app.limits import caller, limit  # noqa: PLC0415

    limit(f"stt:{caller(request)}", 30, 60)
    # Read in capped chunks: a bare read() pulled the whole file into memory
    # before the size was even looked at.
    data = await bodylimit.read_capped(audio, bodylimit.AUDIO_BYTES, "audio too long — keep it under 30 seconds")
    if not data:
        raise HTTPException(422, "empty audio")
    try:
        # Off the event loop: the provider may take many seconds, and every
        # other request on this server would wait with it.
        return await run_in_threadpool(stt, data, audio.filename or "speech.webm",
                                       lang if lang in SARVAM_LANG else None)
    except VoiceUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"speech service failed: {type(exc).__name__}") from exc


class TranslateIn(BaseModel):
    text: str = Field(min_length=1, max_length=1900)
    source: str = Field(pattern="^(en|hi|mr)$")
    target: str = Field(pattern="^(en|hi|mr)$")


@router.post("/translate", dependencies=[Depends(require_user)])
def translate_endpoint(body: TranslateIn, request: Request):
    """A paid call like speech, so counted like speech: the one-tap demo
    account could otherwise loop it and leave farmers with no translation."""
    from app.limits import caller, limit  # noqa: PLC0415

    limit(f"translate:{caller(request)}", TRANSLATE_PER_MINUTE, 60)
    try:
        with as_guest(is_guest(getattr(request.state, "ar_user", None))):
            return {"text": translate(body.text, body.source, body.target)}
    except VoiceUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"translation service failed: {type(exc).__name__}") from exc
