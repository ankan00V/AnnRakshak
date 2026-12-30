# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Sign-in: one-time codes, sessions, roles and who may see which farm.

Two roles. A FARMER sees only their own farms (a demo farmer sees the seeded
demo farms). An EXPERT — KVK scientist, agriculture officer, agronomist — gets
the expert console and the officials' dashboard, and may open any farm a case
comes from. Both sign in with their mobile number or email.

One-time codes: 6 digits, kept only as a salted SHA-256, 5 minutes, 5 tries,
a 30-second wait between sends, rate limited per destination and per IP, and
a growing wait for a device that keeps typing wrong codes for one destination
(config.OTP_WRONG_PER_DEVICE) — counted against the guesser, never the owner.
Where a code goes is decided in routers/auth.py: a farmer's mobile number gets
it by SMS when a provider is configured (app/sms.py), and everything else — an
email address, an officer, or SMS that is off or failed — gets it by email.
The challenge records the channel and destination it really went to.

Sessions: an opaque random token in an HttpOnly, SameSite=Lax cookie; only
its hash is stored, so a database leak does not leak sessions. A session lasts
24 hours from sign-in, and a new sign-in ends the account's other sessions
(demo accounts excepted).
"""

from __future__ import annotations

import hashlib
import hmac
import html
import re
import secrets
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from fastapi import Depends, HTTPException, Request, Response, WebSocket
from starlette.requests import HTTPConnection
from sqlalchemy import and_, false, or_, select, true, update
from sqlalchemy.orm import Session, aliased

from app import config, mailer
from app.kb import tr
from app.limits import counted_as
from app.db import get_db, one_at_a_time
from app.models import Alert, Farm, FollowUp, KnownDevice, OtpChallenge, OwnBrowser, Problem, User, UserSession
from app import clock

COOKIE = "ar_session"
PHONE_RE = re.compile(r"^[6-9]\d{9}$")  # Indian mobile numbers
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")


class AuthError(HTTPException):
    pass


# What a person sees when sign-in goes wrong, in their language. Other
# languages come from the translation memory (translate_i18n.py reads this).
MESSAGES = {
    "sign_in": {"en": "Please sign in.", "hi": "कृपया साइन इन करें।", "mr": "कृपया साइन इन करा."},
    "wrong_area": {"en": "This part of AnnRakshak is for {role}s.", "hi": "AnnRakshak का यह हिस्सा {role} के लिए है।",
                   "mr": "AnnRakshak चा हा भाग {role} यांच्यासाठी आहे."},
    "not_your_farm": {"en": "This farm belongs to someone else.", "hi": "यह खेत किसी और का है।",
                      "mr": "हे शेत दुसऱ्या कोणाचे आहे."},
    "await_verification": {
        "en": "The district office has not verified your account yet, so no case can be opened.",
        "hi": "ज़िला कार्यालय ने अभी आपका खाता सत्यापित नहीं किया है, इसलिए कोई मामला नहीं खोला जा सकता।",
        "mr": "जिल्हा कार्यालयाने अद्याप तुमचे खाते पडताळलेले नाही, त्यामुळे कोणतेही प्रकरण उघडता येणार नाही."},
    "supervisor_only": {
        "en": "Only a supervisor can do that.",
        "hi": "यह केवल पर्यवेक्षक कर सकते हैं।",
        "mr": "हे फक्त पर्यवेक्षक करू शकतात."},
    "otp_wait": {"en": "Please wait {s} seconds before asking for a new code.",
                 "hi": "नया कोड माँगने से पहले {s} सेकंड रुकें।", "mr": "नवीन कोड मागण्यापूर्वी {s} सेकंद थांबा."},
    "otp_invalid": {"en": "This code is not valid. Ask for a new code.", "hi": "यह कोड मान्य नहीं है। नया कोड माँगें।",
                    "mr": "हा कोड वैध नाही. नवीन कोड मागा."},
    "otp_used": {"en": "This code was already used. Ask for a new code.",
                 "hi": "यह कोड पहले ही इस्तेमाल हो चुका है। नया कोड माँगें।",
                 "mr": "हा कोड आधीच वापरला गेला आहे. नवीन कोड मागा."},
    "otp_expired": {"en": "The code has expired. Ask for a new code.", "hi": "कोड की समय-सीमा खत्म हो गई। नया कोड माँगें।",
                    "mr": "कोडची मुदत संपली. नवीन कोड मागा."},
    "otp_locked": {"en": "Too many wrong tries. Ask for a new code.", "hi": "बहुत बार गलत कोड डाला गया। नया कोड माँगें।",
                   "mr": "खूप वेळा चुकीचा कोड टाकला. नवीन कोड मागा."},
    "otp_wrong": {"en": "Wrong code. {left} tries left.", "hi": "गलत कोड। {left} कोशिश बाकी।",
                  "mr": "चुकीचा कोड. {left} प्रयत्न बाकी."},
    "otp_paused_m": {"en": "Too many wrong codes were typed from here for this number or email. Please try "
                           "again in about {n} minutes.",
                     "hi": "यहाँ से इस नंबर या ईमेल के लिए बहुत बार गलत कोड डाला गया। लगभग {n} मिनट बाद फिर "
                           "कोशिश करें।",
                     "mr": "इथून या नंबरसाठी किंवा ईमेलसाठी खूप वेळा चुकीचा कोड टाकला गेला. सुमारे {n} "
                           "मिनिटांनी पुन्हा प्रयत्न करा."},
    "otp_paused_h": {"en": "Too many wrong codes were typed from here for this number or email. Please try "
                           "again in about {n} hours.",
                     "hi": "यहाँ से इस नंबर या ईमेल के लिए बहुत बार गलत कोड डाला गया। लगभग {n} घंटे बाद फिर "
                           "कोशिश करें।",
                     "mr": "इथून या नंबरसाठी किंवा ईमेलसाठी खूप वेळा चुकीचा कोड टाकला गेला. सुमारे {n} तासांनी "
                           "पुन्हा प्रयत्न करा."},
    "otp_slowed_m": {"en": "Too many wrong codes have been typed for this number or email today, so new codes "
                           "for it are slowed down. Please try again in about {n} minutes.",
                     "hi": "आज इस नंबर या ईमेल के लिए बहुत बार गलत कोड डाला गया, इसलिए इसके नए कोड धीरे भेजे जा "
                           "रहे हैं। लगभग {n} मिनट बाद फिर कोशिश करें।",
                     "mr": "आज या नंबरसाठी किंवा ईमेलसाठी खूप वेळा चुकीचा कोड टाकला गेला, म्हणून त्यासाठी नवीन "
                           "कोड उशिराने पाठवले जात आहेत. सुमारे {n} मिनिटांनी पुन्हा प्रयत्न करा."},
    "otp_slowed_h": {"en": "Too many wrong codes have been typed for this number or email today, so new codes "
                           "for it are slowed down. Please try again in about {n} hours.",
                     "hi": "आज इस नंबर या ईमेल के लिए बहुत बार गलत कोड डाला गया, इसलिए इसके नए कोड धीरे भेजे जा "
                           "रहे हैं। लगभग {n} घंटे बाद फिर कोशिश करें।",
                     "mr": "आज या नंबरसाठी किंवा ईमेलसाठी खूप वेळा चुकीचा कोड टाकला गेला, म्हणून त्यासाठी नवीन "
                           "कोड उशिराने पाठवले जात आहेत. सुमारे {n} तासांनी पुन्हा प्रयत्न करा."},
    "otp_alarm_subject": {"en": "Someone is trying to sign in to your AnnRakshak account",
                          "hi": "कोई आपके AnnRakshak खाते में साइन इन करने की कोशिश कर रहा है",
                          "mr": "कोणीतरी तुमच्या AnnRakshak खात्यात साइन इन करण्याचा प्रयत्न करत आहे"},
    "otp_alarm_text": {"en": "{n} wrong sign-in codes were typed for your account in the last day. Nobody got "
                             "in. If it goes on, new codes for your account will be sent more slowly, but a "
                             "phone or computer where you signed in before and did not log out still gets "
                             "its code as usual. If this was not you and it keeps happening, tell your district "
                             "agriculture office.",
                       "hi": "पिछले एक दिन में आपके खाते के लिए {n} बार गलत साइन-इन कोड डाला गया। कोई भी खाते "
                             "में घुस नहीं पाया। अगर यह जारी रहा, तो आपके खाते के नए कोड धीरे भेजे जाएँगे, "
                             "लेकिन जिस फ़ोन या कंप्यूटर पर आप पहले साइन इन कर चुके हैं और लॉग आउट नहीं किया, "
                             "उस पर कोड हमेशा की तरह मिलेगा। अगर यह आपने नहीं किया और बार-बार हो रहा है, तो "
                             "अपने ज़िला कृषि कार्यालय को बताएँ।",
                       "mr": "गेल्या एका दिवसात तुमच्या खात्यासाठी {n} वेळा चुकीचा साइन-इन कोड टाकला गेला. "
                             "कोणीही आत आले नाही. हे असेच चालू राहिले तर तुमच्या खात्याचे नवीन कोड उशिराने "
                             "पाठवले जातील, पण ज्या फोनवर किंवा संगणकावर तुम्ही आधी साइन इन केले आहे आणि लॉग "
                             "आउट केलेले नाही, तिथे कोड नेहमीप्रमाणे मिळेल. हे तुम्ही नसाल आणि पुन्हा पुन्हा "
                             "होत असेल, तर तुमच्या जिल्हा कृषी कार्यालयाला कळवा."},
}


def say(key: str, lang: str = "en", **kw) -> str:
    return tr(MESSAGES[key], lang).format(**kw)


def now() -> datetime:
    return clock.now().replace(microsecond=0)


# --------------------------------------------------------------------------
# Destinations
# --------------------------------------------------------------------------

def normalise_phone(raw: str) -> str | None:
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]
    if digits.startswith("0") and len(digits) == 11:
        digits = digits[1:]
    return f"+91{digits}" if PHONE_RE.match(digits) else None


def normalise_email(raw: str) -> str | None:
    e = (raw or "").strip().lower()
    return e if EMAIL_RE.match(e) and len(e) <= 200 else None


def mask(channel: str, dest: str) -> str:
    """Where a code went, as the screen shows it: enough to recognise, not
    enough to read off somebody else's screen."""
    if channel in ("phone", "sms"):
        return f"+91 ••••••{dest[-4:]}"
    name, _, domain = dest.partition("@")
    return f"{name[:2]}{'•' * max(1, len(name) - 2)}@{domain}"


# --------------------------------------------------------------------------
# One-time codes
# --------------------------------------------------------------------------

def _hash(salt: str, code: str) -> str:
    return hashlib.sha256(f"{salt}:{code}".encode()).hexdigest()


def resend_in(ch: OtpChallenge) -> int:
    """Seconds until another code may be sent to where this one went."""
    return max(0, config.OTP_RESEND_SECONDS - int((now() - ch.created_at).total_seconds()))


def expires_in(ch: OtpChallenge) -> int:
    """Seconds this code has left."""
    return max(0, int((ch.expires_at - now()).total_seconds()))


OTP_HOLDER_COOKIE = "ar_otp_hold"
"""Marks the device that asked for a code, so a second request from that
device can be handed the same challenge and nobody else's can."""


def pending_otp(db: Session, *, dest: str, purpose: str, role: str, holder: str | None) -> OtpChallenge | None:
    """The code just sent to `dest`, while it is still too soon to send another,
    handed back to the device that asked for it.

    Asking again inside that window used to be refused with "please wait",
    which is right for a second email but wrong for the person asking: the
    first code had arrived, and the screen that should take it had been lost
    (a reload, a second tab, a reply that never got back to the phone). They
    were left holding a good code with nowhere to type it. Now the same
    request from the same device gets the same challenge back, and nothing new
    is sent.

    Only to that device. Anyone who knows the number or address could
    otherwise ask too, receive the challenge, and spend its tries on wrong
    guesses, locking the real person out of the code in their hand. The device
    is known by the httponly cookie set when the code was sent (`holder`),
    whose hash the challenge keeps; anyone else waits, as before. And only a
    code still good for the same sign-in or sign-up by the same role."""
    if not holder:
        return None
    last = db.scalar(select(OtpChallenge).where(OtpChallenge.destination == dest)
                     .order_by(OtpChallenge.id.desc()).limit(1))
    if (last is None or resend_in(last) <= 0 or last.purpose != purpose or last.role != role
            or last.consumed_at is not None or last.expires_at <= now()
            or last.attempts >= config.OTP_MAX_ATTEMPTS
            or not last.holder_hash or not hmac.compare_digest(last.holder_hash, _token_hash(holder))):
        return None
    return last


def hold_otp(response: Response, holder: str) -> None:
    """Mark the device that asked for a code with its holder token.

    It lives for the day wrong codes are counted over, not just the code's
    five minutes: the same browser asking again is the same device, and its
    wrong tries from an hour ago are still its own (see _tally)."""
    response.set_cookie(OTP_HOLDER_COOKIE, holder, httponly=True, samesite="strict",
                        secure=config.COOKIE_SECURE, path="/api/auth",
                        max_age=config.OTP_LOCK_HOURS * 3600)


def new_holder(holder: str | None) -> str:
    """The device's holder token: the one its cookie carries, else a new one."""
    return holder or secrets.token_urlsafe(24)


def _place_hash(ip: str | None) -> str | None:
    """Where a request came from, as the challenge keeps it: a hash, so the
    table of codes is not also a day's list of who asked from which address. Of
    the connection, not the one address in it (limits.counted_as): the wait for
    wrong codes is no wait to a caller with 2^64 addresses to ask from."""
    return hashlib.sha256(f"otp-place:{counted_as(ip)}".encode()).hexdigest() if ip else None


KNOWN_DEVICE_COOKIE = "ar_known"
"""Marks a browser that has signed in to an account before (models.OwnBrowser)."""


def known_device(db: Session, dest: str, token: str | None) -> bool:
    """Whether the browser carrying `token` has signed in before to the account
    that `dest` (a number or an email) belongs to."""
    if not token:
        return False
    row = db.scalar(select(OwnBrowser).where(OwnBrowser.token_hash == _token_hash(token)))
    if row is None or row.last_used_at < now() - timedelta(days=config.KNOWN_DEVICE_DAYS):
        return False
    owner = db.scalar(select(User.id).where(or_(User.email == dest, User.phone == dest)))
    return owner is not None and owner == row.user_id


def remember_device(db: Session, user: User, token: str | None, response: Response) -> None:
    """After a sign-in, mark this browser as one the account has signed in on.

    A browser already known to this account keeps its token, so a farmer's one
    phone is one row however often they sign in. The shared demo accounts are
    left out: every visitor's browser is somebody else's."""
    if user.is_demo:
        return
    row = (db.scalar(select(OwnBrowser).where(OwnBrowser.token_hash == _token_hash(token)))
           if token else None)
    if row is None or row.user_id != user.id:
        token = secrets.token_urlsafe(24)
        row = OwnBrowser(user_id=user.id, token_hash=_token_hash(token), created_at=now(), last_used_at=now())
        db.add(row)
    row.last_used_at = now()
    response.set_cookie(KNOWN_DEVICE_COOKIE, token, httponly=True, samesite="strict",
                        secure=config.COOKIE_SECURE, path="/api/auth",
                        max_age=config.KNOWN_DEVICE_DAYS * 86400)


@dataclass(frozen=True)
class _Device:
    """What the device asking now is recognised by on the codes it asked for
    earlier, each as the challenge row keeps it: its holder cookie, the address
    it asks from, and, on a browser its owner has signed in on, that browser's
    mark (KNOWN_DEVICE_COOKIE). Any one of them in common is the same device."""
    holder: str | None = None
    place: str | None = None
    known: str | None = None

    def asked(self, ch) -> bool:
        return any(mark is not None and mark == kept for mark, kept in (
            (self.holder, ch.holder_hash), (self.place, ch.asked_from), (self.known, ch.known_hash)))


def _device(db: Session, dest: str, holder: str | None, ip: str | None, known: str | None) -> _Device:
    """The device a request comes from, as far as codes for `dest` go.

    A stranger's browser is its cookie or its address, so that clearing cookies
    does not make a guesser new. A browser the account has signed in on before
    is its cookie or its mark, and never its address: a village on one mobile
    network shares one, and a guesser on the same network must not hold the
    owner's own phone to the guesser's wait. The mark is what keeps that from
    being a way round: a browser counted by its holder cookie alone started
    from nought each time it dropped the cookie, so whoever had the owner's old
    phone could guess without end. With no address to go by (`ip` None: every
    request arrives through a tunnel on this machine, limits.place) a stranger
    is the cookie alone, or one guesser would make every fresh browser wait."""
    held = _token_hash(holder) if holder else None
    if known_device(db, dest, known):
        return _Device(holder=held, known=_token_hash(known))
    return _Device(holder=held, place=_place_hash(ip))


@dataclass
class _Tally:
    """The day's wrong codes for one number or email: from everywhere, and
    from the device asking now; and when each last went wrong."""
    total: int = 0
    total_last: datetime | None = None
    mine: int = 0
    mine_last: datetime | None = None


def _tally(db: Session, dest: str, device: _Device = _Device()) -> _Tally:
    """Count the wrong codes typed for `dest` in the last OTP_LOCK_HOURS.

    Counted from the challenge rows themselves, which already hold the tries:
    a try that let the person in is the one right answer, every other is
    wrong. "Mine" is the tries made on codes this device asked for. The time of
    a wrong try is taken as the moment its code ran out, which is never earlier
    than the try: a wait counted from it is never shorter than it says."""
    since = now() - timedelta(hours=config.OTP_LOCK_HOURS)
    rows = db.execute(select(OtpChallenge.attempts, OtpChallenge.consumed_at, OtpChallenge.expires_at,
                             OtpChallenge.holder_hash, OtpChallenge.asked_from, OtpChallenge.known_hash)
                      .where(OtpChallenge.destination == dest, OtpChallenge.created_at >= since)).all()
    t = _Tally()
    for row in rows:
        wrong = row.attempts - (1 if row.consumed_at else 0)
        if wrong <= 0:
            continue
        t.total += wrong
        t.total_last = max(t.total_last or row.expires_at, row.expires_at)
        if device.asked(row):
            t.mine += wrong
            t.mine_last = max(t.mine_last or row.expires_at, row.expires_at)
    return t


def _wait(wrong: int, free: int, last: datetime | None) -> int:
    """Seconds still to wait after `wrong` wrong codes when `free` are allowed:
    OTP_BACKOFF_MINUTES at the limit, doubled for every OTP_BACKOFF_STEP past it,
    never more than OTP_BACKOFF_MAX_HOURS. A wait that grows, not a ban: the
    owner who mistyped is back in minutes, the guesser slows to a crawl."""
    if wrong < free or last is None:
        return 0
    doublings = min((wrong - free) // config.OTP_BACKOFF_STEP, 16)
    span = min(timedelta(minutes=config.OTP_BACKOFF_MINUTES) * 2 ** doublings,
               timedelta(hours=config.OTP_BACKOFF_MAX_HOURS))
    return max(0, int((last + span - now()).total_seconds()))


def _refuse_wait(kind: str, seconds: int, lang: str) -> AuthError:
    """The refusal for a wait of `seconds`, said in minutes or hours."""
    minutes = max(1, -(-seconds // 60))
    text = (say(f"{kind}_m", lang, n=minutes) if minutes < 90
            else say(f"{kind}_h", lang, n=-(-minutes // 60)))
    return AuthError(429, text, headers={"Retry-After": str(max(1, seconds))})


def _warn_owner(db: Session, dest: str, wrong: int) -> None:
    """Tell the person whose account is being guessed at, once, by email.

    Only an address already on an account is written to: a stranger's
    sign-up attempt reaches nobody. A farmer who signs in by phone alone is
    not told: an SMS in India goes out only on a DLT-registered template
    (app/sms.py), and none is registered for this message. What protects them
    is the same either way -- the guesser's own wait, and their own browser
    exempt from the slowdown on the number (known_device)."""
    user = db.scalar(select(User).where(or_(User.email == dest, User.phone == dest)))
    if user is None or not user.email:
        return
    lang = user.lang or "en"
    text = say("otp_alarm_text", lang, n=wrong)
    mailer.send(user.email, say("otp_alarm_subject", lang), text, f"<p>{html.escape(text)}</p>")


def take_turn(db: Session, dest: str) -> None:
    """One request at a time decides anything about codes for `dest`.

    What is allowed is worked out from the codes already sent and the tries
    already typed, and only then is the new one written. Requests sent together
    all read the same past, so they passed the wait between two codes, the
    codes one device may hold and the day's wrong codes together. Held until
    the transaction ends, so whoever takes it commits before sending the
    message: a mail server that hangs must not hold up the owner's next try."""
    one_at_a_time(db, f"otp:{dest}")


def _device_wait(db: Session, dest: str, device: _Device) -> int:
    """Seconds this device still waits out its own wrong codes for `dest`."""
    t = _tally(db, dest, device)
    return _wait(t.mine, config.OTP_WRONG_PER_DEVICE, t.mine_last)


def _hoarding_wait(db: Session, dest: str, device: _Device) -> int:
    """Seconds until this device may hold one more code for `dest`; 0 for now.

    The right code is taken from the browser it was issued to whatever the
    address is waiting out (check_otp), so codes gathered beforehand must not
    add up to more guesses than one device is allowed. A guesser dropping its
    cookie before each request looks like a new browser each time from one
    address: the tries still open on those browsers' live codes count as if
    they had been used, and past the allowance the next code waits for one of
    them to run out, which is minutes. A second browser in the same house is
    inside the allowance, and one browser asking again is not held by its own
    earlier code, which ends when the new one is sent (end_earlier)."""
    live = [ch for ch in db.scalars(select(OtpChallenge).where(
                OtpChallenge.destination == dest, OtpChallenge.consumed_at.is_(None),
                OtpChallenge.expires_at > now(), OtpChallenge.attempts < config.OTP_MAX_ATTEMPTS))
            if device.asked(ch) and ch.holder_hash != device.holder]
    if not live:
        return 0
    could_go_wrong = (_tally(db, dest, device).mine + config.OTP_MAX_ATTEMPTS
                      + sum(config.OTP_MAX_ATTEMPTS - ch.attempts for ch in live))
    if could_go_wrong <= config.OTP_WRONG_PER_DEVICE:
        return 0
    return max(1, min(expires_in(ch) for ch in live))


def issue_otp(db: Session, *, channel: str, dest: str, purpose: str, role: str, holder: str,
              ip: str | None = None, lang: str = "en", known: str | None = None) -> tuple[OtpChallenge, str]:
    """A new code for `dest`, held by the device whose token is `holder`.

    Refused while this device is waiting out its own wrong codes, or while the
    number is being guessed at from many places and the next code is not due
    yet (config.OTP_WRONG_PER_DEVICE, OTP_WRONG_PER_DAY) -- except, for the
    second, on a browser that has signed in to this account before (`known`,
    its KNOWN_DEVICE_COOKIE). Without that exception three addresses typing
    ten wrong codes each kept the owner from getting any code at all, for hours
    at a time, which is the lock-out the per-device wait exists to prevent. The
    known browser still waits out its own wrong codes, whichever cookies it
    keeps (_device)."""
    take_turn(db, dest)
    device = _device(db, dest, holder, ip, known)
    mine = _device_wait(db, dest, device)
    if mine:
        raise _refuse_wait("otp_paused", mine, lang)
    t = _tally(db, dest)
    everyone = 0 if device.known else _wait(t.total, config.OTP_WRONG_PER_DAY, t.total_last)
    if everyone:
        raise _refuse_wait("otp_slowed", everyone, lang)
    held_already = _hoarding_wait(db, dest, device)
    if held_already:
        raise AuthError(429, say("otp_wait", lang, s=held_already), headers={"Retry-After": str(held_already)})
    last = db.scalar(select(OtpChallenge).where(OtpChallenge.destination == dest)
                     .order_by(OtpChallenge.id.desc()).limit(1))
    if last and (now() - last.created_at).total_seconds() < config.OTP_RESEND_SECONDS:
        wait = config.OTP_RESEND_SECONDS - int((now() - last.created_at).total_seconds())
        raise AuthError(429, say("otp_wait", lang, s=wait), headers={"Retry-After": str(wait)})
    code = f"{secrets.randbelow(10 ** config.OTP_DIGITS):0{config.OTP_DIGITS}d}"
    salt = secrets.token_hex(16)
    ch = OtpChallenge(public_id=secrets.token_urlsafe(18), channel=channel, destination=dest, purpose=purpose,
                      role=role, code_hash=_hash(salt, code), salt=salt, created_at=now(),
                      expires_at=now() + timedelta(minutes=config.OTP_TTL_MINUTES),
                      holder_hash=_token_hash(holder), asked_from=_place_hash(ip),
                      known_hash=device.known)
    db.add(ch)
    db.flush()
    return ch, code


def end_earlier(db: Session, ch: OtpChallenge) -> None:
    """`ch` has been sent: the codes the same device asked for before it, for
    the same number or email, are over.

    One browser that kept asking kept every code it was sent, five tries on
    each, and typed them all somewhere else. Called once the new code has gone
    out and not before: when the message fails, the one in the farmer's hand
    still works. They end now rather than being marked used, so the tries on
    them are still counted, from now (_tally)."""
    db.execute(update(OtpChallenge).where(
        OtpChallenge.destination == ch.destination, OtpChallenge.holder_hash == ch.holder_hash,
        OtpChallenge.id < ch.id, OtpChallenge.consumed_at.is_(None), OtpChallenge.expires_at > now())
        .values(expires_at=now()))


def _held_here(ch: OtpChallenge, holder: str | None) -> bool:
    return bool(ch.holder_hash and holder and hmac.compare_digest(ch.holder_hash, _token_hash(holder)))


def check_otp(db: Session, public_id: str, code: str, *, purpose: str, holder: str | None = None,
              ip: str | None = None, lang: str = "en", known: str | None = None) -> OtpChallenge:
    """Check a typed code against its challenge.

    The right code from the browser the challenge was issued to is taken
    however many wrong codes others have typed at the same number, from
    anywhere, the same address included: the guesser's tries are counted
    against the guesser, and a pause on the number, or on a mobile network's
    shared address, would have handed anyone who knew the number a way to keep
    its owner out. That browser waits only for wrong codes of its own.

    From any other browser a code is refused while its address waits, while the
    device that asked for the code waits, or while the number is under attack
    from many places. Codes collected beforehand, with fresh cookies and a
    clean count, are no way round the wait: one address cannot hold more of
    them than its allowance (_hoarding_wait), and typed from another address
    they are still counted against the device that collected them."""
    dest = db.scalar(select(OtpChallenge.destination).where(
        OtpChallenge.public_id == public_id, OtpChallenge.purpose == purpose))
    if dest is None:
        raise AuthError(400, say("otp_invalid", lang))
    take_turn(db, dest)
    # Read after the turn is taken: the request before this one may have used it.
    ch = db.scalar(select(OtpChallenge).where(OtpChallenge.public_id == public_id)
                   .execution_options(populate_existing=True))
    if ch is None:
        raise AuthError(400, say("otp_invalid", lang))
    if ch.expires_at <= now() and ch.consumed_at is None:
        raise AuthError(400, say("otp_expired", lang))
    _refuse_spent(ch, lang)
    held = _held_here(ch, holder)
    device = _device(db, dest, holder, ip, known)
    answerable = ([replace(device, place=None)] if held else
                  [device, _Device(holder=ch.holder_hash, place=ch.asked_from, known=ch.known_hash)])
    waiting = max(_device_wait(db, dest, d) for d in answerable)
    if waiting:
        raise _refuse_wait("otp_paused", waiting, lang)
    if not held and _tally(db, dest).total >= config.OTP_WRONG_PER_DAY:
        raise AuthError(400, say("otp_invalid", lang))
    _take_a_try(db, ch, lang)
    ok = hmac.compare_digest(ch.code_hash, _hash(ch.salt, (code or "").strip()))
    if not ok:
        total = _tally(db, dest).total
        waiting = max(_device_wait(db, dest, d) for d in answerable)
        db.commit()  # the failed attempt counts even though we raise
        if total == config.OTP_WRONG_PER_DEVICE:
            _warn_owner(db, dest, total)  # once, as the day's wrong codes reach the first limit
        if waiting:
            raise _refuse_wait("otp_paused", waiting, lang)
        left = config.OTP_MAX_ATTEMPTS - ch.attempts
        raise AuthError(400, say("otp_wrong", lang, left=left) if left else say("otp_locked", lang))
    ch.consumed_at = now()
    return ch


def give_back(db: Session, ch: OtpChallenge) -> None:
    """The right code was typed, but what it was typed for could not be done:
    the same code may be typed once more. Whoever sent it has shown they hold
    it, so the try it took was not a guess."""
    ch.consumed_at, ch.attempts = None, max(0, ch.attempts - 1)
    db.commit()


def _refuse_spent(ch: OtpChallenge, lang: str) -> None:
    """A code already used, or with no tries left on it, is not looked at."""
    if ch.consumed_at is not None:
        raise AuthError(400, say("otp_used", lang))
    if ch.attempts >= config.OTP_MAX_ATTEMPTS:
        raise AuthError(429, say("otp_locked", lang))


def _take_a_try(db: Session, ch: OtpChallenge, lang: str) -> None:
    """Spend one of the code's tries before looking at what was typed.

    In the database, as one conditional update: reading the count, adding one
    and writing it back let a burst of requests sent together all read the same
    count, so five tries were as many as fitted in the burst, and two right
    answers arriving together both signed in on a code good for one."""
    took = db.execute(update(OtpChallenge).where(
        OtpChallenge.id == ch.id, OtpChallenge.consumed_at.is_(None),
        OtpChallenge.attempts < config.OTP_MAX_ATTEMPTS).values(attempts=OtpChallenge.attempts + 1)
        .execution_options(synchronize_session=False)).rowcount
    db.refresh(ch)
    if not took:
        _refuse_spent(ch, lang)
        raise AuthError(400, say("otp_invalid", lang))


# --------------------------------------------------------------------------
# Sessions
# --------------------------------------------------------------------------

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(db: Session, user: User, response: Response, user_agent: str | None,
                  via: str = "code") -> None:
    """A fresh session. With SINGLE_SESSION the account's other live sessions
    are revoked first: the browser signed in earlier gets a 401 on its next
    call and lands on the sign-in page.

    A real account's session lasts SESSION_HOURS and is written as a cookie
    with a lifetime, so a farmer who closes the app and comes back tomorrow
    morning is still signed in — which is the whole point on a phone that gets
    opened for two minutes at a time.

    A demo is the opposite: somebody looking around, who should be gone when
    they close the tab. That session's cookie is written with no lifetime at
    all, which is what makes a browser drop it on close, and the row behind it
    expires in minutes rather than a day so that a browser which restores tabs
    and hands the cookie back still finds nothing behind it.
    """
    if config.SINGLE_SESSION and not user.is_demo:
        for s in db.scalars(select(UserSession).where(UserSession.user_id == user.id,
                                                      UserSession.revoked_at.is_(None))).all():
            s.revoked_at = now()
    token = secrets.token_urlsafe(32)
    lifetime = (timedelta(minutes=config.DEMO_SESSION_MINUTES) if user.is_demo
                else timedelta(hours=config.SESSION_HOURS))
    db.add(UserSession(user_id=user.id, token_hash=_token_hash(token), created_at=now(),
                       expires_at=now() + lifetime, user_agent=(user_agent or "")[:200],
                       via=via if via == "device" or not user.is_demo else "demo"))
    user.last_login_at = now()
    # No max_age for a demo: a cookie without one lives only as long as the
    # browser session, which is exactly the rule being asked for here.
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax",
                        secure=config.COOKIE_SECURE, path="/",
                        **({} if user.is_demo else {"max_age": config.SESSION_HOURS * 3600}))


def forget_device(db: Session, user: User | None, token: str | None, response: Response) -> None:
    """Take this browser's mark off the account whose session is ending.

    Logging out is what a person does on a phone or a computer that is not only
    theirs; left behind, the mark went on telling the server for months that
    whoever held it next was the owner's browser. A session that simply runs
    out keeps the mark: that is the farmer's own phone, tomorrow morning. Only
    the account's own mark goes: leaving the demo, on a phone a farmer also
    signs in on, leaves theirs alone."""
    if user is None or not token:
        return
    row = db.scalar(select(OwnBrowser).where(OwnBrowser.token_hash == _token_hash(token)))
    if row is not None and row.user_id == user.id:
        db.delete(row)
        response.delete_cookie(KNOWN_DEVICE_COOKIE, path="/api/auth")


def session_of(request: Request, db: Session) -> UserSession | None:
    """The live session behind this request's cookie, if any."""
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    return db.scalar(select(UserSession).where(UserSession.token_hash == _token_hash(token),
                                               UserSession.revoked_at.is_(None)))


def owner_of(db: Session, token: str | None) -> User | None:
    """Whose session a cookie was, live or run out. Only for tidying up after
    it: it signs nobody in (user_from_token does)."""
    if not token:
        return None
    return db.scalar(select(User).join(UserSession, UserSession.user_id == User.id)
                     .where(UserSession.token_hash == _token_hash(token)))


def end_session(db: Session, token: str | None, response: Response) -> None:
    if token:
        s = db.scalar(select(UserSession).where(UserSession.token_hash == _token_hash(token)))
        if s and s.revoked_at is None:
            s.revoked_at = now()
    response.delete_cookie(COOKIE, path="/")


def forget_spent_codes_and_dead_sessions(db: Session, when: datetime | None = None) -> dict:
    """Drop the rows that have stopped meaning anything.

    Both of these tables only ever grew. A row is written for every code ever
    asked for — holding the address it was sent to, for people who never
    finished signing up — and for every sign-in that ever happened. Nothing
    reads either one once it is spent: a code is good for five minutes and a
    session for a day. Keeping them is a bill, and in the case of the codes it
    is a list of the phone number of everybody who ever tried.

    Erasure already takes a person's own rows (app/erasure.py). This is the
    other half: the rows of people who never asked, and never will."""
    when = when or now()
    codes = db.query(OtpChallenge).filter(
        OtpChallenge.expires_at < when - timedelta(days=config.SPENT_CODE_DAYS)).delete(synchronize_session=False)
    sessions = db.query(UserSession).filter(
        or_(UserSession.expires_at < when - timedelta(days=config.DEAD_SESSION_DAYS),
            UserSession.revoked_at < when - timedelta(days=config.DEAD_SESSION_DAYS))).delete(synchronize_session=False)
    devices = db.query(OwnBrowser).filter(
        OwnBrowser.last_used_at < when - timedelta(days=config.KNOWN_DEVICE_DAYS)).delete(synchronize_session=False)
    # Browsers known by fingerprint (app.browsers) too: long past any trust. An
    # officer's last one stays: with none left, a stranger's browser opening an
    # account nobody has used for months would be the first one it ever had,
    # and that is the sign-in the warning email matters most for.
    newer = aliased(KnownDevice)
    devices += db.query(KnownDevice).filter(
        KnownDevice.last_seen_at < when - timedelta(days=config.KNOWN_DEVICE_DAYS),
        or_(KnownDevice.user_id.in_(select(User.id).where(User.role != "expert")),
            select(newer.id).where(newer.user_id == KnownDevice.user_id,
                                   or_(newer.last_seen_at > KnownDevice.last_seen_at,
                                       and_(newer.last_seen_at == KnownDevice.last_seen_at,
                                            newer.id > KnownDevice.id))).exists()),
    ).delete(synchronize_session=False)
    db.commit()
    return {"codes_forgotten": codes, "sessions_forgotten": sessions, "devices_forgotten": devices}


def user_from_token(db: Session, token: str | None) -> User | None:
    if not token:
        return None
    row = db.execute(select(UserSession, User).join(User, User.id == UserSession.user_id)
                     .where(UserSession.token_hash == _token_hash(token))).first()  # one round trip
    if row is None:
        return None
    s, user = row
    # created_at too: sessions issued under an older, longer lifetime still end at 24 h
    if (s.revoked_at is not None or s.expires_at < now()
            or s.created_at < now() - timedelta(hours=config.SESSION_HOURS)):
        return None
    if s.last_seen_at is None or (now() - s.last_seen_at) > timedelta(hours=1):
        s.last_seen_at = now()
        db.commit()
    return user


_UNSET = object()


def current_user(request: HTTPConnection, db: Session) -> User | None:
    """The signed-in user, looked up once per request (the router guard and the
    handler both ask)."""
    cached = getattr(request.state, "ar_user", _UNSET)
    if cached is _UNSET:
        cached = user_from_token(db, request.cookies.get(COOKIE))
        request.state.ar_user = cached
    return cached


def session_key(request: HTTPConnection) -> str | None:
    """Which sign-in a request belongs to, as the hash the sessions table keeps
    (never the token itself, which may end up in a shared cache's key).

    Every "Try the demo" visitor is the same user, so a limit counted per user
    is one allowance shared by everybody at the stall. Counted per session,
    each visitor has their own."""
    token = request.cookies.get(COOKIE)
    return _token_hash(token) if token else None


def ws_user(ws: WebSocket, db: Session) -> User | None:
    return user_from_token(db, ws.cookies.get(COOKIE))


# --------------------------------------------------------------------------
# Who may see what
# --------------------------------------------------------------------------

def can_open_farm(user: User | None, farm: Farm, db: Session) -> bool:
    """Who may see this farm: the farmer whose it is, or a verified officer.

    `db` is what makes the officer half true, so it is not optional. It used
    to be, and a caller without a session took an expert at their word: the
    spray check reads its farm id from the request body, where the router's
    gate never looks, and so any officer account — one signed up two minutes
    ago, or the shared demo officer — could ask which disease any farmer's
    field had. The officer rule lives in _officer_farms, which the farm list
    reads too, so the door and the list cannot drift apart again."""
    if not config.AUTH_ENFORCE:
        return True
    if user is None:
        return False
    if user.role == "expert":
        scope = _officer_farms(db, user)
        return scope is not None and db.scalar(scope.where(Farm.id == farm.id).limit(1)) is not None
    # A demo visitor reads the shared demo fields, not every field on the demo
    # line: the line also holds the shared fields' neighbours.
    return farm.user_id == user.id or (user.is_demo and is_shared_demo(farm))


def _officer_farms(db: Session, user: User):
    """The farms an officer may open, as a query of their ids; None for none.

    An officer the district office has not verified opens nothing. The demo
    line runs through officers too: a showcase officer never sees a real field
    and a real one never a made-up field. A supervisor opens their side of the
    line. Any other officer opens the farm behind a case on their own desk:
    scoping the case list and leaving the farm open would have been no scoping
    at all, since the farmer's name, village, photographs and history are on
    this side of it too. An unplaced case counts — nobody covers that district
    yet, so it belongs to whoever can take it.

    A supervisor opens the fields in the districts on their record, and the
    field behind any case, because routing the whole queue is their job and a
    case they may route is a case they may read (services.may_see_case). Not
    every field in the state: most officers who sign up are taluka agriculture
    officers or KVK scientists, the ranks that may be made supervisors, and the
    farm list used to hand each of them every farmer's name, village and field
    position in Maharashtra, case or no case."""
    from app.models import Case  # noqa: PLC0415  (models imports auth's siblings)

    profile = expert_profile(db, user)
    if profile is None or not profile.verified:
        return None
    q = select(Farm.id).where(Farm.is_demo.is_(bool(user.is_demo)))
    if profile.supervisor:
        with_a_case = select(Problem.farm_id).join(Case, Case.problem_id == Problem.id).correlate(None)
        return q.where(or_(Farm.district.in_(list(profile.districts or [])), Farm.id.in_(with_a_case)))
    on_desk = (select(Problem.farm_id).join(Case, Case.problem_id == Problem.id)
               .where(or_(Case.assigned_to == user.id, Case.assigned_to.is_(None))).correlate(None))
    return q.where(Farm.id.in_(on_desk))


def openable_farms(db: Session, user: User | None):
    """can_open_farm as a clause on Farm, for a list rather than one farm.

    The office's lists of farmers (who never answered the day-four question,
    the texts in and out) were cut at the demo line only, so every verified
    officer read every farmer's name, village and messages, though the same
    officer is refused each of those farms one at a time. A list is one more
    door into the farm, so it reads the door's own rule (_officer_farms)
    rather than a copy of it: the copy kept giving a supervisor every farmer
    in the state after the door had been narrowed to their districts."""
    if not config.AUTH_ENFORCE:
        return true()
    if user is None:
        return false()
    if user.role == "expert":
        scope = _officer_farms(db, user)
        return false() if scope is None else Farm.id.in_(scope.correlate(None))
    own = Farm.user_id == user.id
    return or_(own, and_(Farm.is_demo.is_(True), Farm.user_id.is_(None))) if user.is_demo else own


def works_farm(user: User | None, farm: Farm, db: Session, *, live: bool = False) -> bool:
    """Whether this field is this officer's to act on, and not only to read.

    A case nobody has taken yet may be read by every verified officer in the
    state, so that somebody takes it (_officer_farms). That is enough to judge
    the photograph, and not enough to ring the farmer or to be handed a key
    that writes into their field: those wait until the case is on this
    officer's own desk, or until they are the supervisor who answers for the
    district it is in.

    `live` asks for a case that is still being worked, open or waiting on a
    laboratory. An officer who has answered may ring the farmer back; the key
    they gave a trap ends with the case it was given for."""
    from app.models import Case  # noqa: PLC0415  (models imports auth's siblings)

    if not config.AUTH_ENFORCE:
        return True
    profile = expert_profile(db, user)
    if profile is None or not profile.verified or bool(user.is_demo) != bool(farm.is_demo):
        return False
    if profile.supervisor and farm.district in (profile.districts or []):
        return True
    held = (select(Case.id).join(Problem, Problem.id == Case.problem_id)
            .where(Problem.farm_id == farm.id, Case.assigned_to == user.id))
    if live:
        held = held.where(Case.status.in_(("open", "pending_lab")))
    return db.scalar(held.limit(1)) is not None


def farm_ids_for(db: Session, user: User | None) -> list[int] | None:
    """Farms this user may list; None means all, and only with sign-in off.

    The same rule as can_open_farm, read as a list. An officer used to be
    handed None here — "all" — which listed every real farmer's name, village
    and field position to any account that had filled in the officer form, and
    to the public demo officer, while the farm's own page rightly refused them."""
    if not config.AUTH_ENFORCE:
        return None
    if user is None:
        return []
    if user.role == "expert":
        scope = _officer_farms(db, user)
        return [] if scope is None else list(db.scalars(scope.order_by(Farm.id)).all())
    q = select(Farm.id).where(Farm.user_id == user.id)
    if user.is_demo:
        # The shared fields, which belong to nobody. Not every is_demo field:
        # the seeded neighbours that a confirmed demo case warns are somebody
        # else's.
        q = select(Farm.id).where((Farm.user_id == user.id)
                                  | (Farm.is_demo.is_(True) & Farm.user_id.is_(None)))
    return list(db.scalars(q).all())


def is_shared_demo(farm: Farm) -> bool:
    """A showcase field that belongs to nobody.

    The seeded demo fields carry no owner, which is exactly what makes them
    shared: every visitor is shown the same four. A demo account adds none of
    its own (routers/farmer.create_farm): it is one account for every visitor,
    so a field on it would be everybody's.
    """
    return bool(farm.is_demo and farm.user_id is None)


def may_change_farm(user: User | None, farm: Farm, *, destructive: bool = False) -> bool:
    """Whether this user may sow, harvest or remove this field.

    It lives beside farm_ids_for because the two are one rule read from two
    directions, and they had drifted: a demo farmer was shown every demo farm
    and then told "farm not found" on each one, because listing allowed the
    shared demo fields and writing did not. An officer may read a field; nobody
    but the holder sows or harvests on somebody's land.

    The shared demo fields belong to nobody and change for nobody. Every
    visitor who presses "try the demo" is handed the same four, so one of them
    harvesting a field, answering its warning or correcting its address edits
    what the next visitor — and a judge — walks into. They are there to be read.
    A visitor who wants to work a field registers, and works their own.

    `destructive` marks the changes that cannot be undone, for the fields that
    do have an owner.
    """
    if is_shared_demo(farm):
        return False
    if not config.AUTH_ENFORCE:
        return True
    if user is None or user.role != "farmer":
        return False
    return farm.user_id == user.id


def _farm_of(db: Session, name: str, value: str) -> Farm | None:
    try:
        key = int(value)
    except ValueError:
        return None
    if name == "farm_id":
        return db.get(Farm, key)
    if name == "problem_id":
        p = db.get(Problem, key)
        return db.get(Farm, p.farm_id) if p else None
    if name == "alert_id":
        a = db.get(Alert, key)
        return db.get(Farm, a.farm_id) if a else None
    if name == "followup_id":
        f = db.get(FollowUp, key)
        p = db.get(Problem, f.problem_id) if f else None
        return db.get(Farm, p.farm_id) if p else None
    return None


def guard(request: HTTPConnection, db: Session, role: str | None = None) -> User | None:
    """Router-level check: the right role, and ownership of whatever farm the
    URL points at (directly or through a problem, alert or follow-up)."""
    if not config.AUTH_ENFORCE:
        return None
    user = current_user(request, db)
    if role is not None:
        if user is None:
            raise AuthError(401, say("sign_in"))
        if user.role != role:
            raise AuthError(403, say("wrong_area", role=role))
    for name in ("farm_id", "problem_id", "alert_id", "followup_id"):
        if name in request.path_params:
            if user is None:
                raise AuthError(401, say("sign_in"))
            farm = _farm_of(db, name, request.path_params[name])
            if farm is not None and not can_open_farm(user, farm, db):
                raise AuthError(403, say("not_your_farm"))
    return user


def expert_profile(db: Session, user: User | None):
    """The officer record behind a signed-in expert, or None."""
    from app.models import ExpertProfile  # noqa: PLC0415  (models imports auth's siblings)

    return db.get(ExpertProfile, user.id) if user and user.role == "expert" else None


def require_verified(conn: HTTPConnection, db: Session = Depends(get_db)) -> None:
    """An expert the district office has not verified reviews nothing.

    Verification used to gate only routing, which made it a label rather than a
    permission: an unverified sign-up could still open a farmer's case and file
    a verdict on it."""
    if not config.AUTH_ENFORCE:
        return
    user = current_user(conn, db)
    profile = expert_profile(db, user)
    if profile is not None and not profile.verified:
        raise AuthError(403, say("await_verification"))


def require_supervisor(conn: HTTPConnection, db: Session = Depends(get_db)) -> None:
    """Verifying a colleague, routing a backlog and moving another officer's
    cases are supervisor decisions. Without this an officer can verify
    themselves, which is the same as having no verification at all.

    Verification is read here as well as the rank, because the two are one
    permission: the rank is the district office's to grant, and an account the
    office has not let in holds nothing it can grant from. Every route that
    depends on this one also depends on require_verified, so this refuses
    nobody today — it is what stops the next route that forgets the pair."""
    if not config.AUTH_ENFORCE:
        return
    user = current_user(conn, db)
    profile = expert_profile(db, user)
    if profile is None or not profile.supervisor or not profile.verified:
        raise AuthError(403, say("supervisor_only"))


def refuse_demo(conn: HTTPConnection, db: Session = Depends(get_db)) -> None:
    """The shared demo officer reads the console and changes nothing in it.

    Every visitor who presses "demo officer" is that one account, and the demo
    cases it opens are the ones the next visitor opens. A verdict it gave, with
    a note in its own words, was in front of the next judge as the expert's
    answer. So every console route that writes to a field or a case depends on
    this, and answers with the code the app turns into "register as an
    officer". A presenter's account is an ordinary one and is not stopped."""
    user = current_user(conn, db)
    if user is not None and user.is_demo:
        raise HTTPException(403, {"code": "demo_read_only"})


def require(role: str | None = None):
    """A router dependency: `APIRouter(dependencies=[Depends(auth.require("expert"))])`.
    WebSockets check for themselves (live.py), since an HTTP error cannot be
    sent on a socket that is not yet accepted."""

    def dep(conn: HTTPConnection, db: Session = Depends(get_db)) -> None:
        if conn.scope["type"] != "websocket":
            guard(conn, db, role)

    return dep


def require_user(conn: HTTPConnection, db: Session = Depends(get_db)) -> None:
    """A route dependency: anyone signed in (paid services such as voice)."""
    if config.AUTH_ENFORCE and current_user(conn, db) is None:
        raise AuthError(401, say("sign_in"))


def signed_in(request: Request, db: Session) -> User | None:
    """The caller, or 401 when sign-in is enforced and nobody is signed in."""
    user = current_user(request, db)
    if user is None and config.AUTH_ENFORCE:
        raise AuthError(401, say("sign_in"))
    return user


def check_farm(user: User | None, farm: Farm, db: Session) -> None:
    """For a farm named in a request body, where the router's gate cannot see it."""
    if not can_open_farm(user, farm, db):
        raise AuthError(403, say("not_your_farm"))
