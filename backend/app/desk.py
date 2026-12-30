# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Telling an officer that a case is theirs.

Farmers hear about everything the moment it happens; the officers who have to
act heard about nothing. A case was routed to a desk, an eight-hour clock
started, and the only sign of it was a queue that refreshed while it happened
to be open — so a case escalated in the evening moved on overnight and the
officer it left was recorded as having let it lapse without ever knowing it
existed. Now the holder is told when a case lands (by email, and as a phone
notification on any browser they turned that on in), when the last desk let
one run out and it moved to them, and an office hour before it moves on.

Delivery happens after the assignment is committed, off the request thread:
an escalation is answered to the farmer at once, and a rolled-back one never
tells anybody about a case that does not exist.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app import mailer
from app.config import CASE_RESPONSE_HOURS, PUBLIC_APP_URL, VAPID_SUBJECT
from app.i18n import local_date
from app.kb import tr

log = logging.getLogger("annrakshak.desk")

PENDING = "desk_news"
"""Where a session keeps the messages its transaction owes (Session.info)."""

KINDS = ("assigned", "handed", "warning")

T = {
    "today": {"en": "today {time}", "hi": "आज {time} तक", "mr": "आज {time} पर्यंत"},
    "tomorrow": {"en": "tomorrow {time}", "hi": "कल {time} तक", "mr": "उद्या {time} पर्यंत"},
    "on_day": {"en": "{day}, {time}", "hi": "{day}, {time} तक", "mr": "{day}, {time} पर्यंत"},
    "assigned_title": {"en": "New case for you: {crop}, {place}", "hi": "आपके लिए नया मामला: {crop}, {place}",
                       "mr": "तुमच्यासाठी नवीन प्रकरण: {crop}, {place}"},
    "handed_title": {"en": "A case moved to you: {crop}, {place}", "hi": "एक मामला आपके पास आया: {crop}, {place}",
                     "mr": "एक प्रकरण तुमच्याकडे आले: {crop}, {place}"},
    "warning_title": {"en": "Case #{id} moves on {when}", "hi": "मामला #{id} {when} आपके पास है, फिर आगे चला जाएगा",
                      "mr": "प्रकरण #{id}: {when} उत्तर न दिल्यास दुसऱ्याकडे जाईल"},
    "assigned_body": {"en": "{problem}. Answer by {when} ({hours} office hours).",
                      "hi": "{problem}। {when} जवाब दें ({hours} दफ़्तरी घंटे)।",
                      "mr": "{problem}. {when} उत्तर द्या ({hours} कार्यालयीन तास)."},
    "handed_body": {"en": "{problem}. The last desk ran out of time. Answer by {when}.",
                    "hi": "{problem}। पिछली डेस्क का समय खत्म हो गया। {when} जवाब दें।",
                    "mr": "{problem}. आधीच्या अधिकाऱ्याची वेळ संपली. {when} उत्तर द्या."},
    "warning_body": {"en": "{problem}. Answer it, or snooze it if you are waiting on a lab or a better photo.",
                     "hi": "{problem}। जवाब दें, या अगर प्रयोगशाला की रिपोर्ट या बेहतर फोटो का इंतज़ार हो तो "
                           "इसे रोककर रखें।",
                     "mr": "{problem}. उत्तर द्या, किंवा प्रयोगशाळेच्या निकालाची किंवा चांगल्या फोटोची वाट "
                           "पाहत असाल तर ते बाजूला ठेवा."},
    "needs_look": {"en": "Needs a look", "hi": "जाँच चाहिए", "mr": "तपासणी हवी"},
    "open_case": {"en": "Open the case", "hi": "मामला खोलें", "mr": "प्रकरण उघडा"},
    "why": {"en": "You get this because the case is on your desk at AnnRakshak.",
            "hi": "यह आपको इसलिए मिला क्योंकि यह मामला AnnRakshak पर आपकी डेस्क पर है।",
            "mr": "हे प्रकरण AnnRakshak वर तुमच्या टेबलवर आहे, म्हणून हा संदेश तुम्हाला आला आहे."},
}


def _t(key: str, lang: str, **kw) -> str:
    return tr(T[key], lang).format(**kw)


def when_words(due: datetime, now: datetime, lang: str) -> str:
    """'today 16:00' / 'tomorrow 11:00' / '15 Dec, 11:00' in the reader's
    language. Twenty-four-hour time: an office reads it without an am/pm to
    misplace, in any of the three languages."""
    time = f"{due:%H:%M}"
    days = (due.date() - now.date()).days
    if days <= 0:
        return _t("today", lang, time=time)
    if days == 1:
        return _t("tomorrow", lang, time=time)
    return _t("on_day", lang, day=local_date(due.date(), lang, year=False), time=time)


# --------------------------------------------------------------------------
# Owed by a transaction, sent once it commits
# --------------------------------------------------------------------------

def tell(db: Session, case, officer_id: int | None, why: str, now: datetime) -> None:
    """Note that `officer_id` must hear about `case`; sent after commit, and
    worded for `now` (the sweep's time, which is "today" in the message)."""
    if officer_id is None or why not in KINDS:
        return
    db.info.setdefault(PENDING, []).append((case.id, officer_id, why, now))


@event.listens_for(Session, "after_commit")
def _committed(session: Session) -> None:
    items = session.info.pop(PENDING, None)
    if items:
        _spawn(items)


@event.listens_for(Session, "after_rollback")
def _rolled_back(session: Session) -> None:
    session.info.pop(PENDING, None)


def _spawn(items: list[tuple]) -> None:
    """Off the request thread: SMTP can take twenty seconds to fail, and the
    farmer whose escalation caused this is waiting on the answer."""
    threading.Thread(target=deliver, args=(items,), name="desk-news", daemon=True).start()


# --------------------------------------------------------------------------
# Sending
# --------------------------------------------------------------------------

def deliver(items: list[tuple]) -> list[dict]:
    """Send each (case id, officer id, why, when) with a session of its own.
    Never raises."""
    from app.db import SessionLocal  # noqa: PLC0415

    out = []
    try:
        with SessionLocal() as db:
            for case_id, officer_id, why, now in items:
                try:
                    out.append(send(db, case_id, officer_id, why, now))
                    db.commit()
                except Exception:  # noqa: BLE001  one dead inbox must not stop the next
                    db.rollback()
                    log.exception("telling officer %s about case %s failed", officer_id, case_id)
    except Exception:  # noqa: BLE001  a thread nobody joins has nobody to raise to
        log.exception("desk delivery failed")
    return out


def message(db: Session, case, why: str, lang: str, now: datetime) -> dict:
    """Title, body and link for one message to an officer."""
    from app.kb import get_kb  # noqa: PLC0415
    from app.models import Problem  # noqa: PLC0415

    kb = get_kb()
    problem = db.get(Problem, case.problem_id)
    farm = problem.farm if problem else None
    crop = (tr(kb.crops[farm.crop]["names"], lang) if farm and farm.crop in kb.crops
            else (farm.crop if farm else ""))
    place = ", ".join(x for x in (getattr(farm, "village", None), getattr(farm, "district", None)) if x)
    target = kb.targets.get(problem.target) if problem and problem.target else None
    named = tr(target["names"], lang) if target and target.get("names") else _t("needs_look", lang)
    when = when_words(case.response_due_at or now, now, lang)
    title = _t(f"{why}_title", lang, crop=crop, place=place or "—", id=case.id, when=when)
    body = _t(f"{why}_body", lang, problem=named, when=when, hours=CASE_RESPONSE_HOURS)
    return {"title": title, "body": body, "url": f"/officer/queue?case={case.id}"}


def send(db: Session, case_id: int, officer_id: int, why: str, now: datetime) -> dict:
    """Email and push one message to one officer, if the case is still theirs."""
    from app import services  # noqa: PLC0415
    from app.models import Case, User  # noqa: PLC0415

    case = db.get(Case, case_id)
    officer = db.get(User, officer_id)
    sent = {"case": case_id, "officer": officer_id, "why": why, "email": None, "push": 0}
    # Moved on again, or answered, before this went: nothing to tell them.
    if case is None or officer is None or case.status != "open" or case.assigned_to != officer_id:
        return sent
    lang = officer.lang or "en"
    m = message(db, case, why, lang, now)
    # A demo officer's address belongs to nobody; their browser may still be
    # a presenter's, so push still goes.
    if officer.email and not officer.is_demo:
        link = f"{PUBLIC_APP_URL}{m['url']}"
        body = mailer._title(m["title"], m["body"]) + mailer._button(link, _t("open_case", lang))
        html = mailer._shell(m["title"], body, mailer._e(_t("why", lang)), m["body"], lang)
        text = mailer._plain([m["title"], m["body"], "", f"{_t('open_case', lang)}: {link}", "", _t("why", lang)])
        sent["email"] = mailer.send(officer.email, m["title"], text, html)[0]
    # A phone notification only while the office is open: the clock does not
    # run at night, so neither does the officer's phone. The email is there
    # in the morning, and so is the queue.
    if services.office_open(now):
        sent["push"] = push(db, officer_id, m | {"tag": f"case-{case_id}", "severity": "warning"},
                            urgent=why == "warning")["sent"]
    return sent


def push(db: Session, user_id: int, payload: dict, *, urgent: bool = False) -> dict:
    """Send to every browser this officer turned notifications on in.

    Gone endpoints (404/410) are removed; one that keeps failing is dropped
    after a few tries, like the farmers' (notify.push)."""
    from app import notify  # noqa: PLC0415  notify imports services, which reaches this module
    from app.models import OfficerPushSubscription  # noqa: PLC0415

    out = {"sent": 0, "removed": 0, "failed": 0}
    body = json.dumps(payload, ensure_ascii=False)
    headers = {"Urgency": "high" if urgent else "normal"}
    subs = db.scalars(select(OfficerPushSubscription).where(OfficerPushSubscription.user_id == user_id)).all()
    for s in subs:
        try:
            notify.webpush({"endpoint": s.endpoint, "keys": {"p256dh": s.p256dh, "auth": s.auth}},
                           body, vapid_private_key=notify.vapid(), vapid_claims={"sub": VAPID_SUBJECT},
                           ttl=int(timedelta(hours=CASE_RESPONSE_HOURS).total_seconds()), timeout=10,
                           headers=headers)
            s.failures = 0
            out["sent"] += 1
        except notify.WebPushException as e:
            status = e.response.status_code if e.response is not None else None
            if status in (404, 410):
                db.delete(s)
                out["removed"] += 1
            else:
                _failed(db, s, out, notify.PUSH_FAILURES_BEFORE_DROP)
        except Exception:  # noqa: BLE001  a broken push service must not stop the rest
            _failed(db, s, out, notify.PUSH_FAILURES_BEFORE_DROP)
    return out


def _failed(db: Session, s, out: dict, limit: int) -> None:
    s.failures = (s.failures or 0) + 1
    out["failed"] += 1
    if s.failures >= limit:
        db.delete(s)
        out["removed"] += 1
