# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Getting a notice to the farmer: in the open app (Server-Sent Events), on the
phone when the app is closed (Web Push), by email, and by SMS.

Delivery policy, in one place:
- In-app: everything, the moment it is issued.
- Phone: warnings always; other notices wait out the quiet hours (21:00–06:00)
  and stop at MAX_PUSH_PER_FARM_PER_DAY. A notice past its validity is never sent late.
- Email: per the farmer's choice — warnings and new high-risk alerts for their
  crop right away ('warnings', the default), every advisory ('all'), or only the
  6 am summary ('digest'). At most MAX_ALERT_EMAILS_PER_PERSON_PER_DAY alert emails to one inbox.
- SMS: for a farmer who has said yes (sms_pref 'warnings' — the default for a
  farmer with no email), three moments: a warning-severity weather notice and
  the day-four follow-up question, both waiting out the quiet hours, and the
  expert's verdict, which does not. Once per field and moment (sms_log), at
  most MAX_ALERT_SMS_PER_PERSON_PER_DAY a day to one farmer, never to a demo field.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import secrets
import threading
import time
from collections import deque
from datetime import date, datetime, timedelta
from functools import lru_cache

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid02
from pywebpush import WebPushException, webpush
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app import cache, config, live, mailer, metrics, services, sms
from app.config import (
    DATA_DIR,
    DIGEST_HOUR,
    EMAIL_FAILURES_BEFORE_PAUSE,
    EMAIL_PAUSE_MINUTES,
    MAX_ALERT_EMAILS_PER_PERSON_PER_DAY,
    MAX_PUSH_PER_FARM_PER_DAY,
    PUBLIC_APP_URL,
    QUIET_HOURS,
    VAPID_PRIVATE_KEY,
    VAPID_SUBJECT,
)
from app.db import SessionLocal
from app.engine import agromet, risk
from app.kb import KB, get_kb, tr, trl
from app.models import (Alert, EmailLog, Farm, FollowUp, Notice, Problem, PushSubscription, SmsLog, SprayLog,
                        User)
from app import clock

log = logging.getLogger("annrakshak.notify")

LEVEL_LABEL = {
    "high": {"en": "High risk", "hi": "अधिक जोखिम", "mr": "जास्त धोका"},
    "medium": {"en": "Medium risk", "hi": "मध्यम जोखिम", "mr": "मध्यम धोका"},
    "low": {"en": "Low risk", "hi": "कम जोखिम", "mr": "कमी धोका"},
}
ALERT_TITLE = {"en": "Field check: {name} — {level}", "hi": "खेत जाँच: {name} — {level}",
               "mr": "शेत तपासणी: {name} — {level}"}


# --------------------------------------------------------------------------
# In-app: Server-Sent Events broker
# --------------------------------------------------------------------------

class Broker:
    """Per-farm fan-out to open app tabs. publish() is safe from worker threads
    (the watcher and sync endpoints run in the threadpool).

    Every event carries the field it is about and an id. The id is what lets
    a tab that lost its connection — a 2G drop, a lift, the phone asleep for
    a minute — ask for what it missed: EventSource sends the last id it saw
    when it reconnects, and the events after it are replayed from a short
    memory per field. The id is stamped by whoever publishes, before Redis, so
    every instance agrees on it."""

    REPLAY = 30
    """Events kept per field for a reconnecting tab. Enough for a bad half hour."""
    REPLAY_SECONDS = 3600
    """And no older than this: an hour-old toast is history, and the inbox has it."""

    def __init__(self) -> None:
        self._subs: dict[int, set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]]] = {}
        self._recent: dict[int, deque[dict]] = {}
        self._lock = threading.Lock()
        self._last = 0

    def subscribe(self, farm_ids: int | list[int]) -> asyncio.Queue:
        """One queue that hears about every one of these fields."""
        q: asyncio.Queue = asyncio.Queue(maxsize=50)
        loop = asyncio.get_running_loop()
        for fid in ([farm_ids] if isinstance(farm_ids, int) else farm_ids):
            self._subs.setdefault(fid, set()).add((loop, q))
        return q

    def unsubscribe(self, farm_ids: int | list[int], q: asyncio.Queue) -> None:
        for fid in ([farm_ids] if isinstance(farm_ids, int) else farm_ids):
            self._subs[fid] = {(lp, x) for lp, x in self._subs.get(fid, set()) if x is not q}

    def listeners(self, farm_id: int) -> int:
        return len(self._subs.get(farm_id, ()))

    def _seq(self) -> int:
        """A time-based id that only goes up, so ids from several instances sort."""
        with self._lock:
            self._last = max(self._last + 1, time.time_ns() // 1000)
            return self._last

    def publish(self, farm_id: int, event: dict) -> int:
        """To every instance's tabs via Redis when it is up; else to this instance's."""
        event = event | {"farm": farm_id, "seq": self._seq()}
        if cache.publish(farm_id, event):
            return -1  # relayed; each instance's listener delivers locally
        return self.deliver_local(farm_id, event)

    def missed(self, farm_ids: list[int], after: int) -> list[dict]:
        """What these fields published after the event a tab last saw, oldest first."""
        floor = (time.time() - self.REPLAY_SECONDS) * 1_000_000
        with self._lock:
            out = [e for fid in farm_ids for e in self._recent.get(fid, ())
                   if e.get("seq", 0) > after and e.get("seq", 0) >= floor]
        return sorted(out, key=lambda e: e["seq"])

    def deliver_local(self, farm_id: int, event: dict) -> int:
        with self._lock:
            self._recent.setdefault(farm_id, deque(maxlen=self.REPLAY)).append(event)
        n = 0
        for loop, q in list(self._subs.get(farm_id, ())):
            def put(q=q):
                if not q.full():  # a stalled tab loses events rather than growing memory
                    q.put_nowait(event)
            try:
                loop.call_soon_threadsafe(put)
                n += 1
            except RuntimeError:  # that tab's loop is gone
                self.unsubscribe(farm_id, q)
        return n


broker = Broker()


# --------------------------------------------------------------------------
# Phone: Web Push (VAPID)
# --------------------------------------------------------------------------

@lru_cache
def vapid() -> Vapid02:
    """Our VAPID key pair. From .env when set; otherwise generated once into the
    data directory (private to this server; never sent anywhere)."""
    if VAPID_PRIVATE_KEY:
        return Vapid02.from_pem(VAPID_PRIVATE_KEY.replace("\\n", "\n").encode())
    path = DATA_DIR / "vapid_private.pem"
    if path.exists():
        return Vapid02.from_file(str(path))
    v = Vapid02()
    v.generate_keys()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path.write_bytes(v.private_pem())
    os.chmod(path, 0o600)
    return v


def vapid_public_key() -> str:
    raw = vapid().public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


PUSH_FAILURES_BEFORE_DROP = 5


def subscriptions(db: Session, farm_id: int) -> list[PushSubscription]:
    """Every phone that should hear about this field.

    A phone belongs to the farmer, not to one plot. Stored against a single
    field, a farmer who turned notifications on for their rice and then for
    their cotton moved the phone to the cotton, and the rice went silent while
    both screens said "on". So a subscription made by a signed-in farmer
    carries their account, and hears about every field they own; one made on
    a field with no account behind it hears about that field alone."""
    farm = db.get(Farm, farm_id)
    where = PushSubscription.farm_id == farm_id
    if farm is not None and farm.user_id:
        where = or_(where, PushSubscription.user_id == farm.user_id)
    return list(db.scalars(select(PushSubscription).where(where).order_by(PushSubscription.id)).all())


def _push_failed(db: Session, s: PushSubscription, out: dict) -> None:
    """One more failure for this phone; dropped once it has failed too often.

    Both kinds of failure count — the push service refusing, and the push
    service not answering at all. Only the first used to: a phone behind an
    endpoint that timed out for ever stayed on the list for ever."""
    s.failures = (s.failures or 0) + 1
    out["failed"] += 1
    if s.failures >= PUSH_FAILURES_BEFORE_DROP:
        db.delete(s)
        out["removed"] += 1


def push(db: Session, farm_id: int, payload: dict, *, urgent: bool = False) -> dict:
    """Send to every phone that hears about this farm. Gone endpoints (404/410)
    are removed; one that keeps failing is dropped after a few tries.

    `urgent` asks the push service to wake the phone now (the Urgency header).
    Without it a warning travels as an ordinary message, which Android's
    battery saver may hold until the phone is next picked up — after the
    storm the warning was about."""
    out = {"sent": 0, "removed": 0, "failed": 0}
    body = json.dumps(payload | {"farm": farm_id}, ensure_ascii=False)
    headers = {"Urgency": "high" if urgent else "normal"}
    for s in subscriptions(db, farm_id):
        try:
            webpush({"endpoint": s.endpoint, "keys": {"p256dh": s.p256dh, "auth": s.auth}},
                    body, vapid_private_key=vapid(), vapid_claims={"sub": VAPID_SUBJECT},
                    ttl=6 * 3600, timeout=10, headers=headers)
            s.last_ok_at, s.failures = clock.now(), 0
            out["sent"] += 1
        except WebPushException as e:
            status = e.response.status_code if e.response is not None else None
            if status in (404, 410):
                db.delete(s)
                out["removed"] += 1
            else:
                _push_failed(db, s, out)
        except Exception:  # noqa: BLE001  a broken push service must not stop the watcher
            _push_failed(db, s, out)
    for outcome, n in out.items():
        if n:
            metrics.OUTBOUND.inc(n, channel="push", outcome=outcome)
    return out


def delivered(out: dict) -> bool:
    """Whether a push got through, or there was nobody to send it to.

    Either way the message is done with on this channel. A push to phones
    that all failed is not: it is tried again on the next sweep."""
    return out["sent"] > 0 or (out["failed"] == 0)


# --------------------------------------------------------------------------
# Rendering notices and alerts
# --------------------------------------------------------------------------

def _adv(n: Notice) -> dict:
    return {"rule": n.rule, "severity": n.severity, "category": n.category, "notify": True,
            "key": n.dedupe_key, "values": n.values, "valid_until": n.valid_until.strftime("%Y-%m-%dT%H:%M")}


def notice_view(kb: KB, farm: Farm, n: Notice, lang: str, now: datetime) -> dict:
    r = agromet.render(_adv(n), kb.agromet, lang, farm.crop, now)
    return r | {"notice_id": n.id, "created_at": n.created_at.isoformat(), "read": n.read_at is not None,
                "active": n.valid_until > now}


def alert_card(kb: KB, a: Alert, lang: str) -> dict:
    name = tr(kb.targets[a.target]["names"], lang)
    level = tr(LEVEL_LABEL.get(a.level, LEVEL_LABEL["medium"]), lang)
    prev = live.prevention_for(kb, a.target, lang)
    return {"title": tr(ALERT_TITLE, lang).format(name=name, level=level), "text": risk.reason_text(a.reason, lang),
            "do": trl(a.tasks, lang)[:2] + prev["do"][:1], "severity": "warning" if a.level == "high" else "advice"}


def _payload(title: str, body: str, url: str, tag: str, severity: str) -> dict:
    return {"title": title, "body": body[:240], "url": url, "tag": tag, "severity": severity}


def quiet(now: datetime) -> bool:
    start, end = QUIET_HOURS
    return now.hour >= start or now.hour < end


# --------------------------------------------------------------------------
# Delivery
# --------------------------------------------------------------------------

def publish_new(kb: KB, farm: Farm, notices: list[Notice], alerts: list[Alert], now: datetime) -> None:
    for n in notices:
        v = notice_view(kb, farm, n, farm.lang, now)
        broker.publish(farm.id, {"type": "notice", "id": n.id, "severity": n.severity, "title": v["title"],
                                 "body": v["text"], "url": "/app/weather"})
    for a in alerts:
        c = alert_card(kb, a, farm.lang)
        broker.publish(farm.id, {"type": "alert", "id": a.id, "severity": c["severity"], "title": c["title"],
                                 "body": c["text"], "url": "/app/alerts"})


VERDICT_TEXT = {
    "title": {
        "en": "An expert has answered", "hi": "विशेषज्ञ ने जवाब दिया है",
        "mr": "तज्ज्ञांनी उत्तर दिले आहे", "bn": "একজন বিশেষজ্ঞ উত্তর দিয়েছেন",
        "ta": "ஒரு நிபுணர் பதிலளித்துள்ளார்", "te": "ఒక నిపుణుడు సమాధానం ఇచ్చారు",
        "kn": "ತಜ್ಞರು ಉತ್ತರಿಸಿದ್ದಾರೆ", "ml": "ഒരു വിദഗ്ധൻ മറുപടി നൽകി",
        "gu": "નિષ્ણાતે જવાબ આપ્યો છે", "pa": "ਮਾਹਰ ਨੇ ਜਵਾਬ ਦਿੱਤਾ ਹੈ",
    },
    "found": {
        "en": "{name}. Open it to see what to do.", "hi": "{name}। क्या करना है, देखिए।",
        "mr": "{name}. काय करायचे ते पाहा.", "bn": "{name}। কী করতে হবে, খুলে দেখুন।",
        "ta": "{name}. என்ன செய்வது என்று பார்க்க இதைத் திறக்கவும்.", "te": "{name}. ఏమి చేయాలో చూడటానికి "
                                                                            "దీన్ని తెరవండి.",
        "kn": "{name}. ಏನು ಮಾಡಬೇಕು ಎಂದು ನೋಡಿ.", "ml": "{name}. എന്തു ചെയ്യണമെന്ന് അറിയാൻ തുറക്കുക.",
        "gu": "{name}. શું કરવું તે જોવા માટે ખોલો.", "pa": "{name}। ਕੀ ਕਰਨਾ ਹੈ, ਇਹ ਵੇਖਣ ਲਈ ਖੋਲ੍ਹੋ।",
    },
    "none": {
        "en": "Nothing was found on your crop.", "hi": "आपकी फसल पर कुछ नहीं मिला।",
        "mr": "तुमच्या पिकावर काही आढळले नाही.", "bn": "আপনার ফসলে কিছু পাওয়া যায়নি।",
        "ta": "உங்கள் பயிரில் எதுவும் காணப்படவில்லை.", "te": "మీ పంటపై ఏమీ కనిపించలేదు.",
        "kn": "ನಿಮ್ಮ ಬೆಳೆಯ ಮೇಲೆ ಏನೂ ಕಂಡುಬಂದಿಲ್ಲ.", "ml": "നിങ്ങളുടെ വിളയിൽ ഒന്നും കണ്ടെത്തിയില്ല.",
        "gu": "તમારા પાક પર કંઈ મળ્યું નથી.", "pa": "ਤੁਹਾਡੀ ਫਸਲ ਉੱਤੇ ਕੁਝ ਵੀ ਨਹੀਂ ਮਿਲਿਆ।",
    },
}


NEW_PHOTO_TEXT = {
    "en": "An expert looked but could not see the problem clearly in your photo. "
          "Please send a close photo of the affected leaf, in daylight.",
    "hi": "विशेषज्ञ ने देखा, पर आपकी फोटो में समस्या साफ़ नहीं दिखी। कृपया दिन की रोशनी में प्रभावित पत्ती की "
          "पास से फोटो भेजें।",
    "mr": "तज्ज्ञांनी पाहिले, पण तुमच्या फोटोत समस्या स्पष्ट दिसली नाही. "
          "कृपया दिवसाच्या उजेडात बाधित पानाचा जवळून फोटो पाठवा.",
}
"""Said when the expert asks for a new photo. Hand-written in three languages;
the others come from the translation memory, like the backend's messages."""


def verdict_reached(db: Session, kb: KB, farm: Farm, problem_id: int, target: str | None,
                    *, new_photo: bool = False, other: bool = False) -> dict:
    """Tell the farmer what the expert said, on the channels they already have.

    The rest of the chain worked: the farms around them were warned, and the
    district office saw it the same minute. The one person the verdict was for
    was the only one it never reached — they had to reopen the app and find
    their own way into History to learn that somebody had answered. For a
    farmer who sent a photograph and went back to work, that is the difference
    between an expert service and a filing cabinet.

    Sent whatever the hour: unlike the weather notices this is not a forecast
    that can wait for morning, it is the answer to a question they asked.

    `other` is an expert who found something the app has no name for. It used
    to go out as "nothing was found on your crop": a false all-clear.
    """
    lang = farm.lang or "en"
    name = tr(kb.targets[target]["names"], lang) if target and target in kb.targets else ""
    body = (tr(NEW_PHOTO_TEXT, lang) if new_photo
            else tr(LAB_TEXT["other"], lang) if other
            else tr(VERDICT_TEXT["found"], lang).replace("{name}", name) if name
            else tr(VERDICT_TEXT["none"], lang))
    # The SMS key carries the label, so a corrected verdict is news and the same
    # one sent twice is not.
    return _tell_verdict(db, farm, problem_id, tr(VERDICT_TEXT["title"], lang), body,
                         f"verdict:{problem_id}:{'new_photo' if new_photo else 'other' if other else target or 'none'}",
                         verdict_sms(kb, farm, target, new_photo=new_photo, other=other))


def _tell_verdict(db: Session, farm: Farm, problem_id: int, title: str, body: str, ref: str,
                  text_message: tuple[str, str, object]) -> dict:
    """An answer about one problem, on every channel this farmer has.
    `text_message` is its SMS: (free text, DLT template, slots)."""
    url = f"/app/history/{problem_id}"
    broker.publish(farm.id, {"type": "verdict", "id": problem_id, "severity": "info",
                             "title": title, "body": body, "url": url})
    out = push(db, farm.id, _payload(title, body, url, f"verdict-{problem_id}", "info"))
    # And by SMS, for the farmer who sent a photo from a borrowed smartphone or
    # whose own has no data left: push reaches neither.
    text, template, slots = text_message
    out["sms"] = text_farm(db, farm, kind="verdict", ref=ref, text=text, link=app_url(url), now=clock.now(),
                           template=template, slots=slots)
    db.commit()  # the verdict itself is already committed; this keeps the push and SMS records
    return out


def question_asked(db: Session, farm: Farm, problem_id: int, question_id: int, title: str, body: str) -> dict:
    """The officer has asked something and the case waits on the answer.

    In the app and by push, whatever the hour, as a verdict is: it is about the
    question this farmer asked. Not by SMS. A reply by text can say 1, 2 or 3,
    and none of those is a photograph of the underside of a leaf; the officer
    sees that it has not been opened, and rings."""
    url = f"/app/history/{problem_id}"
    broker.publish(farm.id, {"type": "question", "id": question_id, "severity": "warning",
                             "title": title, "body": body, "url": url})
    out = push(db, farm.id, _payload(title, body, url, f"question-{question_id}", "warning"))
    db.commit()
    return out


LAB_TEXT = {
    "title": {"en": "The laboratory has answered", "hi": "प्रयोगशाला का जवाब आ गया है",
              "mr": "प्रयोगशाळेचे उत्तर आले आहे"},
    "other": {"en": "It is something else. Open it to read what they found.",
              "hi": "यह कुछ और है। उन्हें क्या मिला, देखिए।",
              "mr": "हे काहीतरी वेगळे आहे. त्यांना काय आढळले ते पाहा."},
}
"""The other languages come from the translation memory (tr), like the rest of
the app's text."""


def lab_result_reached(db: Session, kb: KB, farm: Farm, problem_id: int, result_label: str) -> dict:
    """Tell the farmer what the laboratory found — also when it agrees.

    Its own message, with its own once-only key. Sent through verdict_reached,
    a result that agreed with the officer carried the key of the text the
    farmer already had, so no SMS went, and what did arrive said "an expert has
    answered" to somebody waiting on a laboratory."""
    lang = farm.lang or "en"
    if result_label in kb.targets:
        body = tr(VERDICT_TEXT["found"], lang).replace("{name}", tr(kb.targets[result_label]["names"], lang))
    else:
        body = tr(LAB_TEXT["other"] if result_label == "other" else VERDICT_TEXT["none"], lang)
    return _tell_verdict(db, farm, problem_id, tr(LAB_TEXT["title"], lang), body,
                         f"lab:{problem_id}:{result_label}", lab_sms(kb, farm, result_label))


FOLLOWUP_TEXT = {
    "title": {
        "en": "How is your crop now?", "hi": "अब आपकी फसल कैसी है?",
        "mr": "आता तुमचे पीक कसे आहे?", "bn": "আপনার ফসল এখন কেমন আছে?",
        "ta": "இப்போது உங்கள் பயிர் எப்படி இருக்கிறது?", "te": "ఇప్పుడు మీ పంట ఎలా ఉంది?",
        "kn": "ಈಗ ನಿಮ್ಮ ಬೆಳೆ ಹೇಗಿದೆ?", "ml": "ഇപ്പോൾ നിങ്ങളുടെ വിള എങ്ങനെയുണ്ട്?",
        "gu": "હવે તમારો પાક કેવો છે?", "pa": "ਹੁਣ ਤੁਹਾਡੀ ਫਸਲ ਕਿਵੇਂ ਹੈ?",
    },
    "named": {
        "en": "{name}: tell us whether it is better, the same or worse.",
        "hi": "{name}: बताइए कि फसल बेहतर है, वैसी ही है या बिगड़ गई है।",
        "mr": "{name}: सांगा ते बरे आहे, तसेच आहे की बिघडले आहे.",
        "bn": "{name}: জানান এটি ভালো, একই রকম না খারাপ হয়েছে।",
        "ta": "{name}: முன்பை விட நன்றாக உள்ளதா, அப்படியே உள்ளதா, மோசமாகிவிட்டதா என்று எங்களிடம் சொல்லுங்கள்.",
        "te": "{name}: మెరుగైందా, అలాగే ఉందా, మరింత పాడైందా మాకు చెప్పండి.",
        "kn": "{name}: ಇದು ಸುಧಾರಿಸಿದೆಯೇ, ಹಾಗೆಯೇ ಇದೆಯೇ, ಅಥವಾ ಹದಗೆಟ್ಟಿದೆಯೇ ಹೇಳಿ.",
        "ml": "{name}: മെച്ചപ്പെട്ടോ, അതേപോലെയാണോ, മോശമായോ എന്ന് ഞങ്ങളോട് പറയുക.",
        "gu": "{name}: અમને જણાવો કે પહેલાં કરતાં સારું છે, એમનું એમ છે કે વધુ ખરાબ છે.",
        "pa": "{name}: ਸਾਨੂੰ ਦੱਸੋ ਕਿ ਹਾਲਤ ਪਹਿਲਾਂ ਨਾਲੋਂ ਠੀਕ ਹੈ, ਉਹੋ ਜਿਹੀ ਹੈ ਜਾਂ ਪਹਿਲਾਂ ਨਾਲੋਂ ਮਾੜੀ।",
    },
}


def followup_reminders(db: Session, kb: KB, farm: Farm, now: datetime) -> int:
    """Ask the farmer how the crop is, on the day the follow-up falls due.

    A follow-up was scheduled, shown on the home screen, and otherwise left to
    the farmer to remember. Which means "it got worse" — the answer that
    re-escalates to an expert — only ever came from someone who happened to
    open the app on the right day. The check that is supposed to catch a
    treatment that did not work was the one nobody was asked to make.

    Reminded once, marked, and not again; a push that failed is not a reminder,
    and the next sweep tries it again. Quiet hours are respected: this is a
    question about a crop, not a warning about weather coming tonight.
    """
    if quiet(now):
        return 0
    due = db.scalars(
        select(FollowUp).join(Problem, Problem.id == FollowUp.problem_id).where(
            Problem.farm_id == farm.id,
            FollowUp.response.is_(None),
            FollowUp.due_on <= now.date(),
        )).all()
    sent = 0
    lately = now - timedelta(days=config.FOLLOWUP_DUE_DAYS)
    for fu, same in services.ask_once(db, list(due)):
        # Several photos of one disease are one question. Where another of them
        # was asked about in the last few days, this one waits its turn.
        if fu.reminded_at or any(f.reminded_at and f.reminded_at > lately for f in same):
            continue
        problem = db.get(Problem, fu.problem_id)
        target = problem.target if problem else None
        name = tr(kb.targets[target]["names"], farm.lang) if target and target in kb.targets else ""
        body = (tr(FOLLOWUP_TEXT["named"], farm.lang).replace("{name}", name) if name
                else tr(FOLLOWUP_TEXT["title"], farm.lang))
        title, url = tr(FOLLOWUP_TEXT["title"], farm.lang), f"/app/history/{fu.problem_id}"
        if not delivered(push(db, farm.id, _payload(title, body, url, f"followup-{fu.id}", "info"))):
            continue
        broker.publish(farm.id, {"type": "followup", "id": fu.id, "severity": "info",
                                 "title": title, "body": body, "url": url})
        fu.reminded_at = now
        sent += 1
    return sent


# --------------------------------------------------------------------------
# SMS
# --------------------------------------------------------------------------

SMS_PREFS = ("warnings", "off")


def default_sms_pref(email: str | None) -> str:
    """What a farmer who was never asked gets. With no email, SMS is the only
    way to reach them when the app is closed, so it is on; with an email they
    already have one, and an SMS they did not ask for is an interruption that
    costs money."""
    return "off" if email else "warnings"


def sms_pref_for(db: Session, farm: Farm) -> str:
    """Whether alerts may go to this field's phone by SMS, asked of the person
    first, as email_pref_for does, and of the field only when no account is
    behind it."""
    user = db.get(User, farm.user_id) if farm.user_id else None
    if user is not None:
        return user.sms_pref or default_sms_pref(user.email)
    return farm.sms_pref or default_sms_pref(farm.email)


def _may_text(db: Session, farm: Farm, kind: str) -> bool:
    """A real field, with a phone, whose farmer said yes, and a provider that
    can carry this kind of message. A demo field never: its numbers are made
    up, and a made-up Indian mobile number is somebody's real one."""
    return bool(farm.phone and not farm.is_demo and sms.enabled(kind)
                and sms_pref_for(db, farm) == "warnings")


def owner_farm_ids(db: Session, farm: Farm) -> list[int]:
    """Every field of the person behind this one (just this one without an account)."""
    if not farm.user_id:
        return [farm.id]
    return list(db.scalars(select(Farm.id).where(Farm.user_id == farm.user_id)).all()) or [farm.id]


def crop_news(db: Session, kb: KB, farm: Farm, now: datetime) -> bool:
    """Whether field alerts may go to this field at all.

    Every alert is about the crop: blast building, an outbreak next door, the
    office asking for a look. A field whose crop is off has nothing to look
    at, and an alert made before the harvest was marked, or one that reached
    it some other way, must not text the farmer about a crop they no longer
    have. Storm and heat notices are not alerts and still go."""
    return services.crop_standing(db, kb, farm, now.date())


def told_already(db: Session, farm: Farm, n: Notice, channel: str) -> bool:
    """Whether this same warning has already reached this person, on this
    phone or in this inbox, for another of their fields.

    The storm over a farmer's three adjacent plots is one storm: the same rule
    running out at the same hour. Sent once per field, it was three texts and
    three emails about it, and three of the day's three allowed texts, so a
    confirmed outbreak next door that afternoon found nothing left to go on."""
    if channel == "sms":
        same = Farm.phone == farm.phone if farm.phone else None
    else:
        same = func.lower(Farm.email) == farm.email.lower() if farm.email else None
    if same is None:
        return False
    twins = select(Notice.id).join(Farm, Farm.id == Notice.farm_id).where(
        Notice.farm_id.in_([i for i in owner_farm_ids(db, farm) if i != farm.id]), same,
        Notice.rule == n.rule, Notice.valid_until == n.valid_until)
    if channel == "email":
        return db.scalar(twins.where(Notice.emailed_at.is_not(None)).limit(1)) is not None
    refs = [f"notice:{i}" for i in db.scalars(twins).all()]
    return bool(refs) and db.scalar(select(SmsLog.id).where(SmsLog.dedupe_key.in_(refs)).limit(1)) is not None


def sms_today(db: Session, farm: Farm, now: datetime) -> int:
    """Alert texts that reached this farmer today, across all their fields.

    Counted per person: one phone in one pocket, however many plots it is
    written on. Per field, a farmer with three plots could be texted nine
    times on a bad day."""
    return db.scalar(select(func.count(SmsLog.id)).where(
        SmsLog.farm_id.in_(owner_farm_ids(db, farm)), SmsLog.direction == "out",
        SmsLog.kind.in_(sms.ALERT_KINDS), SmsLog.status.in_(("sent", "outbox")),
        SmsLog.at >= _midnight(now))) or 0


def text_farm(db: Session, farm: Farm, *, kind: str, ref: str, text: str, link: str | None,
              now: datetime, template: str | None = None, slots=None) -> str | None:
    """One alert SMS to a field's phone, at most once per `ref`.

    Returns the send status, or None when nothing was attempted: the farmer
    said no, it already went, it has failed SMS_RETRIES times, or the
    farmer's allowance for today is spent. A failure is recorded without the
    dedupe key, so the next sweep tries again.

    `text` is the message where no operator holds it to a template. On MSG91
    it is `template` (a name in sms.DLT) instead, its short slots filled by
    `slots(lang)` in the language the template goes out in.

    The expert's verdict counts against the day's allowance but is never
    stopped by it, the same exception push makes: it is the answer to a
    question the farmer asked, not one more forecast."""
    if not _may_text(db, farm, kind):
        return None
    ref = ref[:80]
    if db.scalar(select(SmsLog.id).where(SmsLog.farm_id == farm.id, SmsLog.dedupe_key == ref)):
        return None
    tries = db.scalar(select(func.count(SmsLog.id)).where(
        SmsLog.farm_id == farm.id, SmsLog.ref == ref, SmsLog.status == "failed")) or 0
    if tries >= config.SMS_RETRIES:
        return None
    if sms_today(db, farm, now) >= config.MAX_ALERT_SMS_PER_PERSON_PER_DAY and kind != "verdict":
        return None
    lang = sms.template_lang(template, farm.lang) if template else farm.lang
    # The expert's answer may take one segment more than a forecast: it comes
    # once per question, and it carries a step to take, not just a name.
    words, whole = sms.fit(text, link, config.SMS_MAX_PARTS + (kind == "verdict"))
    variables = {"text": words, "link": link or ""}
    if template and config.SMS_BACKEND == "msg91":
        whole, variables = sms.message(text, template, lang, (slots(lang) if slots else {}) | {"link": link or ""})
    receipt: dict = {}
    status, err = sms.send(farm.phone, whole, kind=kind, variables=variables, template=template, lang=lang,
                           receipt=receipt)
    sms.record(db, farm_id=farm.id, number=farm.phone, direction="out", kind=kind, status=status, ref=ref,
               delivered=status in ("sent", "outbox"), body=whole, error=err,
               provider_ref=receipt.get("provider_ref"))
    return status


FOLLOWUP_SMS_DAYS = 2
"""How long after it fell due a follow-up question still goes by SMS. Without
a window, switching SMS on would text every farmer every question they never
answered in the app, months late."""

VERDICT_SMS_DAYS = 2
"""How long a verdict that failed to go by SMS is tried again. The answer to
a question is still news two days later; a week later it is not."""

KCC_TEXT = {"en": "Free help: Kisan Call Centre 1800-180-1551.",
            "hi": "मुफ़्त मदद: किसान कॉल सेंटर 1800-180-1551।",
            "mr": "मोफत मदत: किसान कॉल सेंटर 1800-180-1551."}
FIRST_STEP = {"en": "First step: {step}", "hi": "पहला कदम: {step}", "mr": "पहिले पाऊल: {step}"}


def verdict_sms(kb: KB, farm: Farm, target: str | None, *, new_photo: bool = False,
                other: bool = False) -> tuple[str, str, object]:
    """(the free text, the DLT template, its slots) of the expert's answer by SMS.

    On a basic phone a link opens nothing, so "Open it to see what to do"
    told the farmer the name of the disease and nothing they could do about
    it. Now the first non-chemical step goes with the name, and the Kisan Call
    Centre number, which any phone can ring. The number comes before the step,
    so trimming to two segments cuts the step's end and never the number.

    On MSG91 the registered template carries the step too, as the knowledge
    base's own short form of it ('sms_step'): a DLT slot holds thirty
    characters, and the step cut at thirty would say half of something.

    An expert who could not see the problem asks for a new photo: that is its
    own message and its own template, not "nothing was found", which would
    tell the farmer their crop is fine. "Something else" is its own too."""
    lang = farm.lang or "en"
    if new_photo:
        return f"AnnRakshak: {tr(VERDICT_TEXT['title'], lang)}. {tr(NEW_PHOTO_TEXT, lang)}", "verdict_photo", None
    if other:
        return f"AnnRakshak: {tr(VERDICT_TEXT['title'], lang)}. {tr(LAB_TEXT['other'], lang)}", "verdict_other", None
    if not target or target not in kb.targets:
        return f"AnnRakshak: {tr(VERDICT_TEXT['title'], lang)}. {tr(VERDICT_TEXT['none'], lang)}", "verdict_none", None
    return _named_sms(kb, farm, target, VERDICT_TEXT["title"], "verdict")


def _named_sms(kb: KB, farm: Farm, target: str, title: dict, template: str) -> tuple[str, str, object]:
    """The SMS that names a problem and its first step, under `title`."""
    lang = farm.lang or "en"
    name = tr(kb.targets[target]["names"], lang)
    steps = live.prevention_for(kb, target, lang)["do"] if target in kb.advisories else []
    step = tr(FIRST_STEP, lang).format(step=steps[0]) if steps else ""
    text = f"AnnRakshak: {tr(title, lang)}: {name}. {tr(KCC_TEXT, lang)} {step}".strip()
    short = (kb.advisories.get(target) or {}).get("sms_step")
    return text, template, lambda lg: {"what": tr(kb.targets[target]["names"], lg),
                                       "step": tr(short, lg) if short else ""}


def lab_sms(kb: KB, farm: Farm, result_label: str) -> tuple[str, str, object]:
    """The laboratory's answer by SMS: the same shape as the expert's, under the
    laboratory's own name and templates, so nobody is told an expert found what
    a laboratory did. "Something else" is not "nothing": it says to read it."""
    lang = farm.lang or "en"
    if result_label in kb.targets:
        return _named_sms(kb, farm, result_label, LAB_TEXT["title"], "lab")
    other = result_label == "other"
    body = tr(LAB_TEXT["other"] if other else VERDICT_TEXT["none"], lang)
    return f"AnnRakshak: {tr(LAB_TEXT['title'], lang)}. {body}", "lab_other" if other else "lab_none", None


def _alert_sms(kb: KB, farm: Farm, a: Alert) -> tuple[str, object]:
    """(the free text, its slots) of a high field alert by SMS."""
    c = alert_card(kb, a, farm.lang)
    do = f" {c['do'][0]}" if c["do"] else ""
    return (f"AnnRakshak: {c['title']}. {c['text']}{do}",
            lambda lg: {"what": tr(kb.targets[a.target]["names"], lg)})


ALERT_SMS_ORDER = {"spread": 0, "officer": 1, "inspection": 1}
"""Which high alerts go first when the day's allowance is short: a disease an
expert confirmed next door, then the office, then the weather's forecast."""


def sms_alerts(db: Session, kb: KB, farm: Farm, now: datetime) -> int:
    """Warnings, high field alerts, follow-up questions and unsent verdicts by
    SMS, for the farmer without the app.

    A sweep rather than a step inside the push or reminder code, so a message
    that failed is tried again on the next pass and one that went is never
    sent twice (the sms_log key). All but the verdict wait out the quiet
    hours: a question about a crop can wait for morning, and so, by the
    farmer's own rule, can a forecast — a warning that expires overnight is
    never sent late. The verdict is the answer to their own question."""
    if not any(_may_text(db, farm, k) for k in ("warning", "followup", "verdict")):
        return 0
    sent = retry_verdicts(db, kb, farm, now)
    if quiet(now):
        return sent
    for n in db.scalars(select(Notice).where(
            Notice.farm_id == farm.id, Notice.severity == "warning", Notice.valid_until > now,
            Notice.created_at >= now - timedelta(days=1)).order_by(Notice.id)).all():
        if told_already(db, farm, n, "sms"):
            continue
        v = notice_view(kb, farm, n, farm.lang, now)
        sent += text_farm(db, farm, kind="warning", ref=f"notice:{n.id}",
                          text=f"AnnRakshak: {v['title']}. {v['text']}", link=app_url("/app/weather"),
                          now=now, template="warning",
                          slots=lambda lg, n=n: {"what": notice_view(kb, farm, n, lg, now)["title"]}) in WENT
    # A high alert — an outbreak an expert confirmed nearby, the office's own
    # advisory, a disease the weather favours — reached a basic phone by no
    # channel at all: SMS carried only the weather.
    high = sorted(db.scalars(select(Alert).where(
        Alert.farm_id == farm.id, Alert.level == "high", Alert.outcome.is_(None),
        Alert.issued_on >= now.date() - timedelta(days=1))).all(),
        key=lambda a: (ALERT_SMS_ORDER.get(a.trigger, 2), a.id)) if crop_news(db, kb, farm, now) else []
    for a in high:
        text, slots = _alert_sms(kb, farm, a)
        sent += text_farm(db, farm, kind="warning", ref=f"alert:{a.id}", text=text,
                          link=app_url("/app/alerts"), now=now, template="alert", slots=slots) in WENT
    waiting = db.scalars(select(FollowUp).join(Problem, Problem.id == FollowUp.problem_id).where(
        Problem.farm_id == farm.id, FollowUp.response.is_(None), FollowUp.due_on <= now.date())).all()
    texted = set(db.scalars(select(SmsLog.ref).where(
        SmsLog.farm_id == farm.id, SmsLog.kind == "followup", SmsLog.status.in_(WENT),
        SmsLog.at >= now - timedelta(days=config.FOLLOWUP_DUE_DAYS))).all()) if waiting else set()
    for fu, same in services.ask_once(db, list(waiting)):
        # One text for a disease, however many photos of it were taken.
        if fu.due_on < now.date() - timedelta(days=FOLLOWUP_SMS_DAYS) or any(
                f"followup:{f.id}" in texted for f in same):
            continue
        problem = db.get(Problem, fu.problem_id)
        target = problem.target if problem else None

        def named(lg: str, target=target) -> str:
            return tr((kb.targets[target] if target in kb.targets else kb.crops[farm.crop])["names"], lg)

        ask = tr(FOLLOWUP_TEXT["title"], farm.lang) + (f" ({named(farm.lang)})" if target else "")
        # Invite a reply only where one will be read; otherwise the app link
        # is the answer, and the message says so.
        reply = sms.inbound_ready()
        how = sms.say("options", farm.lang) if reply else sms.say("in_app", farm.lang)
        sent += text_farm(db, farm, kind="followup", ref=f"followup:{fu.id}", text=f"AnnRakshak: {ask} {how}",
                          link=app_url(f"/app/history/{fu.problem_id}"), now=now,
                          template="followup" if reply else "followup_app",
                          slots=lambda lg, named=named: {"what": named(lg)}) in WENT
    return sent


def retry_verdicts(db: Session, kb: KB, farm: Farm, now: datetime) -> int:
    """Verdict texts that failed, tried again.

    text_farm records a failure without its key so that "the next sweep
    tries again" — but the sweep only ever looked at notices and follow-ups,
    so one provider error lost the message that answered the farmer's
    question. The ref carries the problem and the label it was sent for."""
    refs = set(db.scalars(select(SmsLog.ref).where(
        SmsLog.farm_id == farm.id, SmsLog.kind == "verdict", SmsLog.status == "failed",
        SmsLog.at >= now - timedelta(days=VERDICT_SMS_DAYS))).all())
    sent = 0
    for ref in sorted(r for r in refs if r):
        try:
            source, problem_id, label = ref.split(":", 2)
            problem = db.get(Problem, int(problem_id))
        except ValueError:
            continue
        if problem is None or problem.farm_id != farm.id:
            continue
        if source == "lab":
            text, template, slots = lab_sms(kb, farm, label)
        else:
            target = None if label in ("none", "new_photo", "other") else label
            text, template, slots = verdict_sms(kb, farm, target, new_photo=label == "new_photo",
                                                other=label == "other")
        sent += text_farm(db, farm, kind="verdict", ref=ref, text=text,
                          link=app_url(f"/app/history/{problem.id}"), now=now, template=template,
                          slots=slots) in WENT
    return sent


WENT = ("sent", "outbox")


def deliver_push(db: Session, kb: KB, farm: Farm, now: datetime) -> int:
    """Phone notifications for notices and alerts not yet handled on this channel.

    A message is marked as pushed only once it went, or once there is no
    phone to send it to. It used to be marked whatever happened, so a push
    service that failed during the storm sweep lost that warning for good;
    now the next sweep tries again, while the warning is still valid."""
    today = now.date()
    pending = db.scalars(select(Notice).where(
        Notice.farm_id == farm.id, Notice.pushed_at.is_(None), Notice.valid_until > now,
        Notice.created_at >= datetime.combine(today - timedelta(days=1), datetime.min.time()),
    ).order_by(Notice.id)).all()
    alerts = db.scalars(select(Alert).where(
        Alert.farm_id == farm.id, Alert.notified_at.is_(None), Alert.issued_on >= today - timedelta(days=1),
        Alert.outcome.is_(None),
    )).all() if crop_news(db, kb, farm, now) else []
    phones = bool(subscriptions(db, farm.id))
    sent_today = db.scalar(select(func.count(Notice.id)).where(
        Notice.farm_id == farm.id, Notice.pushed_at >= datetime.combine(today, datetime.min.time()),
        Notice.severity != "warning")) or 0
    sent = 0
    for n in pending:
        urgent = n.severity == "warning"
        if not urgent and (quiet(now) or sent_today >= MAX_PUSH_PER_FARM_PER_DAY):
            continue  # waits for morning, or for tomorrow's allowance
        if phones:
            v = notice_view(kb, farm, n, farm.lang, now)
            out = push(db, farm.id, _payload(v["title"], v["text"], "/app/weather", n.dedupe_key, n.severity),
                       urgent=urgent)
            if not delivered(out):
                continue
            sent += 1
        n.pushed_at = now
        sent_today += not urgent
    for a in alerts:
        if alert_held(a, now):
            continue
        if phones:
            c = alert_card(kb, a, farm.lang)
            out = push(db, farm.id, _payload(c["title"], c["text"], "/app/alerts", f"alert:{a.id}", c["severity"]),
                       urgent=a.level == "high")
            if not delivered(out):
                continue
            sent += 1
        a.notified_at = now
    return sent


def deliver_now(db: Session, kb: KB, alert_ids: list[int], now: datetime | None = None) -> dict:
    """Alerts made outside the half-hourly sweep, delivered as they are made.

    An outbreak warning to the farms around a confirmed case, and an
    officer's advisory, were rows in a table until the watcher next came by —
    up to half an hour, never as an in-app event (the sweep publishes only
    what its own risk run made), never by SMS, and never at all with the
    watcher off. Now the open app hears at once, the phone is pushed, a high
    alert is texted, and email goes — each channel by its own rules: quiet
    hours hold what may wait, the daily caps still count, and whatever is held
    is picked up by the sweep in the morning."""
    now = now or clock.now()
    out = {"farms": 0, "in_app": 0, "pushed": 0, "sms": 0, "emails": 0, "held": 0}
    alerts = db.scalars(select(Alert).where(Alert.id.in_(alert_ids)).order_by(Alert.id)).all() if alert_ids else []
    by_farm: dict[int, list[Alert]] = {}
    for a in alerts:
        by_farm.setdefault(a.farm_id, []).append(a)
    for farm_id, mine in by_farm.items():
        farm = db.get(Farm, farm_id)
        if farm is None:
            continue
        out["farms"] += 1
        try:
            publish_new(kb, farm, [], mine, now)
            out["in_app"] += len(mine)
            out["pushed"] += deliver_push(db, kb, farm, now)
            out["sms"] += sms_alerts(db, kb, farm, now)
            if farm.email and email_alerts(db, kb, farm, None, now) in WENT:
                out["emails"] += 1
            out["held"] += sum(a.notified_at is None for a in mine)
            db.commit()
        except Exception:  # noqa: BLE001  one farm's dead endpoint must not stop the rest
            db.rollback()
            log.exception("delivering alerts to farm %s", farm_id)
    return out


def deliver_in_background(alert_ids: list[int]) -> dict:
    """deliver_now with its own session, for a request that has already
    answered (an officer's advisory reaches thousands of farms). Never
    raises: whatever runs it — a background task, a thread — has nobody to
    raise to, and the morning sweep picks up whatever did not go."""
    try:
        with SessionLocal() as db:
            return deliver_now(db, get_kb(), alert_ids)
    except Exception:  # noqa: BLE001
        log.exception("delivering %d alerts", len(alert_ids))
        return {}


def deliver_after_commit(alert_ids: list[int]) -> None:
    """Deliver these alerts on a thread of their own, for a request that must
    not wait on them.

    An expert confirming a case warns every growing farm within the spread
    radius, and each one is a push with a ten-second timeout per phone, an
    SMS provider call and an SMTP send that can take twenty seconds to fail.
    Done on the verdict's own request, a dense village or a dead relay held
    the expert's "confirm" for minutes, or timed it out after the verdict was
    already saved. The alerts are committed before this is called, so the
    thread's own session sees them."""
    if alert_ids:
        _spawn(list(alert_ids))


def _spawn(alert_ids: list[int]) -> None:
    threading.Thread(target=deliver_in_background, args=(alert_ids,), name="alert-delivery", daemon=True).start()


def alert_held(a: Alert, now: datetime) -> bool:
    """Whether a field alert waits for morning. A high one goes at night: it is
    the same kind of thing as a storm warning. An officer's advisory always
    waits — it is a message from an office, and an office does not wake a
    village at 22:00 whatever level it was sent at."""
    if not quiet(now):
        return False
    return a.advisory_id is not None or a.level != "high"


def app_url(path: str = "/app/weather") -> str:
    return f"{PUBLIC_APP_URL}{path}"


def unsubscribe_url(farm: Farm) -> str:
    return f"{PUBLIC_APP_URL}/api/email/unsubscribe?token={farm.email_token}"


def ensure_token(farm: Farm) -> None:
    if not farm.email_token:
        farm.email_token = secrets.token_urlsafe(24)


def digest_data(db: Session, kb: KB, farm: Farm, bundle: dict, now: datetime) -> dict:
    """Everything the email says, from the farm profile and live data."""
    lang = farm.lang
    stage, das = kb.stage_of(farm, now.date())
    sprays = recent_sprays(db, farm, now)
    needs = needs_spray(db, farm)
    view = agromet.view(bundle, kb.agromet, farm.crop, stage, now, lang, sprays=sprays, needs_spray=needs,
                        irrigation=farm.irrigation,
                        irrigated_on=farm.irrigated_on)
    words = kb.agromet["words"]
    days3 = [d | {"label": agromet.day_word(date.fromisoformat(d["on"]), now.date(), words, lang)} for d in view["daily"][:3]]
    spray_label = None
    for w in view["spray"]["windows"]:
        st = datetime.fromisoformat(w["start"])
        spray_label = f"{agromet.day_word(st.date(), now.date(), words, lang)} {st:%H:%M}–{w['end'][11:16]}"
        break
    ph = live.soil_ph_for(db, farm, farm.lat, farm.lon, lang)
    sensor_m = live.soil_moisture_for(db, farm, None)
    moist = sensor_m["value_pct"] if sensor_m else next(
        (m["pct"] for m in (view["soil"] or {}).get("moisture", []) if m["depth"].startswith("9") and m["pct"] is not None), None)
    # A sensor's reading is measured; the weather model's is an estimate, and
    # the email says so (mailer._estimate).
    moist_how = sensor_m["how"] if sensor_m else "estimated"
    risks = []
    window = services.weather_for(db, farm)
    for s in services.risk_scores(db, kb, farm, now.date(), window)[:3]:
        risks.append({"name": tr(kb.targets[s.target]["names"], lang), "level": s.level,
                      "level_label": tr(LEVEL_LABEL[s.level], lang), "reason": risk.reason_text(s.reason, lang),
                      "prevention": live.prevention_for(kb, s.target, lang)})
    ensure_token(farm)
    return {
        "farm": {"name": farm.farmer_name, "crop_name": tr(kb.crops[farm.crop]["names"], lang),
                 "district": farm.district, "sowing": farm.sowing_date.strftime("%d-%m-%Y"),
                 "stage_name": kb.stage_name(farm.crop, stage, lang), "das": das},
        "weather": view, "days3": days3, "spray_label": spray_label, "ph": ph, "moisture_pct": moist,
        "moisture_how": moist_how,
        "risks": risks, "source": bundle["source"]["forecast"], "date_label": now.strftime("%d-%m-%Y"),
        "app_url": app_url(), "unsubscribe_url": unsubscribe_url(farm),
    }


def _log(db: Session, farm: Farm, kind: str, key: str, subject: str, status: str, error: str | None,
         now: datetime) -> EmailLog:
    """One row in email_log, stamped with the sweep's own clock (IST), the
    same one the day's allowance and the relay pause are counted on."""
    row = EmailLog(farm_id=farm.id, kind=kind, dedupe_key=key, to_addr=farm.email, subject=subject[:300],
                   status=status, error=error, sent_at=now)
    db.add(row)
    db.flush()
    return row


def email_pref_for(db: Session, farm: Farm) -> str:
    """Whether email may go to this field's farmer, asked once.

    The preference belongs to the person, not the plot. It used to sit on each
    farm, so a farmer with four fields had four switches and turning one off
    left the other three still writing to them — which is how somebody who had
    said no went on receiving mail. The field's own setting is only a fallback
    for rows with no account behind them.
    """
    if farm.user_id:
        user = db.get(User, farm.user_id)
        if user is not None and user.email_pref:
            return user.email_pref
    return farm.email_pref or "warnings"


def _midnight(now: datetime) -> datetime:
    return datetime.combine(now.date(), datetime.min.time())


def _to_address(farm: Farm):
    """The SQL condition for 'sent to this field's inbox', whichever field."""
    return func.lower(EmailLog.to_addr) == (farm.email or "").strip().lower()


def emails_today(db: Session, farm: Farm, kind: str, now: datetime) -> int:
    """Emails of this kind that reached this inbox today, across every field
    that writes to it.

    Counted per inbox, not per field: a farmer with three plots is one
    person with one inbox. And only messages that went count against the
    allowance: a failed send used it up as well, so a relay down for the
    morning left the afternoon's storm warning nothing to go out on."""
    return db.scalar(select(func.count(EmailLog.id)).where(
        _to_address(farm), EmailLog.kind == kind, EmailLog.status.in_(("sent", "outbox")),
        EmailLog.sent_at >= _midnight(now))) or 0


def _inbox_resting(db: Session, farm: Farm, now: datetime) -> bool:
    """Whether this inbox's relay is being left alone for a while.

    After a few failures in a row, one try an hour rather than one every
    sweep: a relay that refuses every message is not hammered all day, and
    one that comes back is used again within the hour, never the next day."""
    last = db.scalars(select(EmailLog).where(_to_address(farm), EmailLog.kind.in_(("alert", "digest")))
                      .order_by(EmailLog.id.desc()).limit(EMAIL_FAILURES_BEFORE_PAUSE)).all()
    if len(last) < EMAIL_FAILURES_BEFORE_PAUSE or any(x.status != "failed" for x in last):
        return False
    return now - last[0].sent_at < timedelta(minutes=EMAIL_PAUSE_MINUTES)


def email_alerts(db: Session, kb: KB, farm: Farm, bundle: dict | None, now: datetime) -> str | None:
    """One email with every warning (and new high-risk alert) not yet emailed.

    `bundle` is the field's weather, for the 'now' line; an alert or an
    officer's advisory goes without it when the weather service is down."""
    pref = email_pref_for(db, farm)
    if not farm.email or pref not in ("warnings", "all"):
        return None
    levels = ("warning", "advice") if pref == "all" else ("warning",)
    notices = db.scalars(select(Notice).where(
        Notice.farm_id == farm.id, Notice.emailed_at.is_(None), Notice.valid_until > now,
        Notice.severity.in_(levels), Notice.created_at >= _midnight(now),
    ).order_by(Notice.id)).all()
    if quiet(now):
        notices = [n for n in notices if n.severity == "warning"]
    notices = [n for n in notices if not told_already(db, farm, n, "email")]
    # An office advisory sent after nine at night is held until six (alert_held)
    # and by then it was issued yesterday: looking at today's alerts only, the
    # morning sweep never emailed it, though the officer was told it would be.
    # So yesterday's office advisories are read too, being the only alerts held
    # overnight; anything else from yesterday had its chance then.
    yesterday = now.date() - timedelta(days=1)
    alerts = [a for a in db.scalars(select(Alert).where(
        Alert.farm_id == farm.id, Alert.level == "high", Alert.issued_on >= yesterday, Alert.outcome.is_(None),
        Alert.emailed_at.is_(None),
    ).order_by(Alert.id)).all()
        if (a.issued_on == now.date() or a.advisory_id is not None) and not alert_held(a, now)]
    if alerts and not crop_news(db, kb, farm, now):
        alerts = []
    if not notices and not alerts:
        return None
    if (emails_today(db, farm, "alert", now) >= MAX_ALERT_EMAILS_PER_PERSON_PER_DAY
            or _inbox_resting(db, farm, now)):
        return None
    d = digest_data(db, kb, farm, bundle, now) if bundle else bare_data(kb, farm)
    advs = [notice_view(kb, farm, n, farm.lang, now) for n in notices] + [alert_card(kb, a, farm.lang) for a in alerts]
    subject, text, html = mailer.alert(d, advs, farm.lang)
    status, err = mailer.send(farm.email, subject, text, html, unsubscribe_url=d["unsubscribe_url"])
    ids = ",".join([f"n{n.id}" for n in notices] + [f"a{a.id}" for a in alerts])
    _log(db, farm, "alert", f"alert:{now:%Y%m%d%H%M%S}:{ids}"[:80], subject, status, err, now)
    if status != "failed":
        for x in [*notices, *alerts]:
            x.emailed_at = now
    return status


def bare_data(kb: KB, farm: Farm) -> dict:
    """What an alert email needs when there is no weather to put in it."""
    ensure_token(farm)
    return {"farm": {"name": farm.farmer_name, "crop_name": tr(kb.crops[farm.crop]["names"], farm.lang),
                     "district": farm.district},
            "weather": None, "source": "IMD / ICAR", "app_url": app_url(), "unsubscribe_url": unsubscribe_url(farm)}


def digest_due(now: datetime) -> bool:
    """The morning summary goes from DIGEST_HOUR until the quiet hours begin.
    A first sweep at 22:00 used to send "your crop today" into the night."""
    return DIGEST_HOUR <= now.hour < QUIET_HOURS[0]


def digest_lead(db: Session, kb: KB, farm: Farm, today: date) -> list[Farm] | None:
    """The fields one morning summary covers, if this field is the one that sends it.

    One summary per inbox, not per field: a farmer with three plots got three
    emails at six. The lowest-numbered standing field with this address sends
    it, and the farmer's other standing fields ride in it. None when another
    field is the lead, or when this one has no crop in the ground."""
    if not farm.email or not services.crop_standing(db, kb, farm, today):
        return None
    addr = farm.email.strip().lower()
    owner = Farm.user_id == farm.user_id if farm.user_id else Farm.id == farm.id
    same = [f for f in db.scalars(select(Farm).where(owner, func.lower(Farm.email) == addr).order_by(Farm.id)).all()
            if services.crop_standing(db, kb, f, today)]
    if not same or same[0].id != farm.id:
        return None
    return same[1:]


def email_digest(db: Session, kb: KB, farm: Farm, bundle: dict, now: datetime, *, manual: bool = False,
                 others: list[tuple[Farm, dict]] | None = None) -> str | None:
    """The morning summary. `others` are the farmer's other standing fields
    with their weather: they ride in the same email, one line each.

    The day's key is written only on a summary that went. Written on a
    failure too, one relay hiccup at six cost the farmer the whole day's
    summary; now a later sweep tries again (_inbox_resting says how soon)."""
    if not farm.email or (email_pref_for(db, farm) == "off" and not manual):
        return None
    key = f"digest:{now.date()}" if not manual else f"digest-manual:{now:%Y%m%d%H%M%S}:{secrets.token_hex(4)}"
    if not manual and (db.scalar(select(EmailLog.id).where(_to_address(farm), EmailLog.dedupe_key == key))
                       or _inbox_resting(db, farm, now)):
        return None
    d = digest_data(db, kb, farm, bundle, now)
    d["others"] = [other_field(db, kb, f, b, now) for f, b in (others or [])]
    subject, text, html = mailer.digest(d, farm.lang)
    status, err = mailer.send(farm.email, subject, text, html, unsubscribe_url=d["unsubscribe_url"])
    _log(db, farm, "digest", key if status != "failed" else f"digest-failed:{now:%Y%m%d%H%M%S%f}"[:80],
         subject, status, err, now)
    return status


def other_field(db: Session, kb: KB, farm: Farm, bundle: dict, now: datetime) -> dict:
    """One line about another of the farmer's fields, for the shared summary:
    which field, and the most urgent of its rows."""
    d = digest_data(db, kb, farm, bundle, now)
    lang = farm.lang
    rows = mailer.lights(d, lang)
    urgent = next((r for r in rows if r[0] in (mailer.RED, mailer.AMBER)), None)
    place = farm.village or farm.district
    return {"label": f'{d["farm"]["crop_name"]} · {place}', "color": urgent[0] if urgent else mailer.GREEN,
            "verdict": f"{urgent[1]}: {urgent[2]}" if urgent else mailer.t("all_ok", lang)}


def email_test(db: Session, kb: KB, farm: Farm, bundle: dict | None, now: datetime) -> tuple[str, str | None]:
    ensure_token(farm)
    d = {"farm": {"name": farm.farmer_name, "crop_name": tr(kb.crops[farm.crop]["names"], farm.lang),
                  "district": farm.district}, "app_url": app_url(), "unsubscribe_url": unsubscribe_url(farm),
         "source": (bundle or {}).get("source", {}).get("forecast", "Open-Meteo")}
    subject, text, html = mailer.test_message(d, farm.lang)
    status, err = mailer.send(farm.email, subject, text, html, unsubscribe_url=d["unsubscribe_url"])
    # A test is never a duplicate of another. Keyed by the time alone, two
    # "send a test" presses within the same second sent their emails and then
    # the second failed on the log's unique key.
    _log(db, farm, "test", f"test:{now:%Y%m%d%H%M%S}:{secrets.token_hex(6)}", subject, status, err, now)
    return status, err


# --------------------------------------------------------------------------
# Farm context the rules need
# --------------------------------------------------------------------------

def recent_sprays(db: Session, farm: Farm, now: datetime) -> list[dict]:
    rows = db.scalars(select(SprayLog).where(SprayLog.farm_id == farm.id,
                                             SprayLog.sprayed_at >= now - timedelta(hours=24))).all()
    return [{"id": r.id, "at": r.sprayed_at, "product": r.product} for r in rows]


def needs_spray(db: Session, farm: Farm) -> bool:
    """Only a farm with an open problem is told 'no good time to spray'."""
    return bool(db.scalar(select(Problem.id).where(Problem.farm_id == farm.id, Problem.status == "open").limit(1)))
