"""Sign-in: one-time codes, sessions, roles and who may see which farm.

Two roles. A FARMER sees only their own farms (a demo farmer sees the seeded
demo farms). An EXPERT — KVK scientist, agriculture officer, agronomist — gets
the expert console and the officials' dashboard, and may open any farm a case
comes from. Both sign in with their mobile number or email.

One-time codes: 6 digits, kept only as a salted SHA-256, 5 minutes, 5 tries,
a 30-second wait between sends, rate limited per destination and per IP.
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
import re
import secrets
from datetime import datetime, timedelta

from fastapi import Depends, HTTPException, Request, Response, WebSocket
from starlette.requests import HTTPConnection
from sqlalchemy import and_, false, or_, select, true
from sqlalchemy.orm import Session

from app import config
from app.kb import tr
from app.db import get_db
from app.models import Alert, Farm, FollowUp, OtpChallenge, Problem, User, UserSession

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
                   "mr": "AnnRakshak चा हा भाग {role} साठी आहे."},
    "not_your_farm": {"en": "This farm belongs to someone else.", "hi": "यह खेत किसी और का है।",
                      "mr": "हे शेत दुसऱ्या कोणाचे आहे."},
    "await_verification": {
        "en": "The district office has not verified your account yet, so no case can be opened.",
        "hi": "जिला कार्यालय ने अभी आपका खाता सत्यापित नहीं किया है, इसलिए कोई केस नहीं खोला जा सकता।",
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
}


def say(key: str, lang: str = "en", **kw) -> str:
    return tr(MESSAGES[key], lang).format(**kw)


def now() -> datetime:
    return datetime.now().replace(microsecond=0)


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


def hold_otp(ch: OtpChallenge, response: Response, holder: str | None) -> None:
    """Bind a new challenge to the device that asked for it: reuse its cookie
    token if it has one, else give it one."""
    token = holder or secrets.token_urlsafe(24)
    ch.holder_hash = _token_hash(token)
    response.set_cookie(OTP_HOLDER_COOKIE, token, httponly=True, samesite="strict",
                        secure=config.COOKIE_SECURE, path="/api/auth",
                        max_age=config.OTP_TTL_MINUTES * 60)


def issue_otp(db: Session, *, channel: str, dest: str, purpose: str, role: str,
              lang: str = "en") -> tuple[OtpChallenge, str]:
    last = db.scalar(select(OtpChallenge).where(OtpChallenge.destination == dest)
                     .order_by(OtpChallenge.id.desc()).limit(1))
    if last and (now() - last.created_at).total_seconds() < config.OTP_RESEND_SECONDS:
        wait = config.OTP_RESEND_SECONDS - int((now() - last.created_at).total_seconds())
        raise AuthError(429, say("otp_wait", lang, s=wait), headers={"Retry-After": str(wait)})
    code = f"{secrets.randbelow(10 ** config.OTP_DIGITS):0{config.OTP_DIGITS}d}"
    salt = secrets.token_hex(16)
    ch = OtpChallenge(public_id=secrets.token_urlsafe(18), channel=channel, destination=dest, purpose=purpose,
                      role=role, code_hash=_hash(salt, code), salt=salt, created_at=now(),
                      expires_at=now() + timedelta(minutes=config.OTP_TTL_MINUTES))
    db.add(ch)
    db.flush()
    return ch, code


def check_otp(db: Session, public_id: str, code: str, *, purpose: str, lang: str = "en") -> OtpChallenge:
    ch = db.scalar(select(OtpChallenge).where(OtpChallenge.public_id == public_id))
    if ch is None or ch.purpose != purpose:
        raise AuthError(400, say("otp_invalid", lang))
    if ch.consumed_at is not None:
        raise AuthError(400, say("otp_used", lang))
    if ch.expires_at < now():
        raise AuthError(400, say("otp_expired", lang))
    if ch.attempts >= config.OTP_MAX_ATTEMPTS:
        raise AuthError(429, say("otp_locked", lang))
    ch.attempts += 1
    ok = hmac.compare_digest(ch.code_hash, _hash(ch.salt, (code or "").strip()))
    if not ok:
        db.commit()  # the failed attempt counts even though we raise
        left = config.OTP_MAX_ATTEMPTS - ch.attempts
        raise AuthError(400, say("otp_wrong", lang, left=left) if left else say("otp_locked", lang))
    ch.consumed_at = now()
    return ch


# --------------------------------------------------------------------------
# Sessions
# --------------------------------------------------------------------------

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(db: Session, user: User, response: Response, user_agent: str | None) -> None:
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
                       expires_at=now() + lifetime, user_agent=(user_agent or "")[:200]))
    user.last_login_at = now()
    # No max_age for a demo: a cookie without one lives only as long as the
    # browser session, which is exactly the rule being asked for here.
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax",
                        secure=config.COOKIE_SECURE, path="/",
                        **({} if user.is_demo else {"max_age": config.SESSION_HOURS * 3600}))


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
    db.commit()
    return {"codes_forgotten": codes, "sessions_forgotten": sessions}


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


def ws_user(ws: WebSocket, db: Session) -> User | None:
    return user_from_token(db, ws.cookies.get(COOKIE))


# --------------------------------------------------------------------------
# Who may see what
# --------------------------------------------------------------------------

def can_open_farm(user: User | None, farm: Farm, db: Session | None = None) -> bool:
    """Who may see this farm: the farmer whose it is, or a verified officer.

    `db` is what makes the officer half true. Without it an expert is taken at
    their word — which is how an account that signed up as an officer two
    minutes ago, and that no district office has verified, could open any
    farmer's live walk or fetch the photograph of any farmer's field. The
    routers already refused them a case through require_verified; the farm
    itself did not. Pass the session wherever one is at hand."""
    if not config.AUTH_ENFORCE:
        return True
    if user is None:
        return False
    if user.role == "expert":
        if db is None:
            return True            # no session here: the router's own gate stands
        profile = expert_profile(db, user)
        if profile is None or not profile.verified:
            return False
        if farm.is_demo != user.is_demo:
            return False           # the demo line runs through officers too
        if profile.supervisor:
            return True
        # An officer opens the farm behind a case on their own desk. Scoping the
        # case list and leaving the farm open would have been no scoping at all:
        # the farmer's name, village, photographs and history are on this side
        # of it too. An unplaced case counts — nobody covers that district yet,
        # so it belongs to whoever can take it.
        from app.models import Case, Problem  # noqa: PLC0415  (models imports auth's siblings)

        return db.scalar(
            select(Case.id).join(Problem, Problem.id == Case.problem_id)
            .where(Problem.farm_id == farm.id,
                   or_(Case.assigned_to == user.id, Case.assigned_to.is_(None)))
            .limit(1)
        ) is not None
    return farm.user_id == user.id or (user.is_demo and farm.is_demo)


def openable_farms(db: Session, user: User | None):
    """can_open_farm as a clause on Farm, for a list rather than one farm.

    The office's lists of farmers (who never answered the day-four question,
    the texts in and out) were cut at the demo line only, so every verified
    officer read every farmer's name, village and messages, though the same
    officer is refused each of those farms one at a time. A list is one more
    door into the farm, and it gets the same rule: a supervisor sees every
    farm on their side of the demo line, an officer the farms behind a case
    on their desk (or not yet placed), a farmer their own."""
    if not config.AUTH_ENFORCE:
        return true()
    if user is None:
        return false()
    if user.role == "expert":
        profile = expert_profile(db, user)
        if profile is None or not profile.verified:
            return false()
        same_side = Farm.is_demo.is_(bool(user.is_demo))
        if profile.supervisor:
            return same_side
        from app.models import Case  # noqa: PLC0415  (models imports auth's siblings)

        on_desk = (select(Problem.farm_id).join(Case, Case.problem_id == Problem.id)
                   .where(or_(Case.assigned_to == user.id, Case.assigned_to.is_(None))))
        return and_(same_side, Farm.id.in_(on_desk))
    own = Farm.user_id == user.id
    return or_(own, Farm.is_demo.is_(True)) if user.is_demo else own


def farm_ids_for(db: Session, user: User | None) -> list[int] | None:
    """Farms this user may list; None means all (auth off, or an expert)."""
    if not config.AUTH_ENFORCE or (user and user.role == "expert"):
        return None
    if user is None:
        return []
    q = select(Farm.id).where(Farm.user_id == user.id)
    if user.is_demo:
        q = select(Farm.id).where((Farm.user_id == user.id) | Farm.is_demo.is_(True))
    return list(db.scalars(q).all())


def is_shared_demo(farm: Farm) -> bool:
    """A showcase field that belongs to nobody.

    The seeded demo fields carry no owner, which is exactly what makes them
    shared: every visitor is shown the same four. A field a demo visitor
    registers themselves has their id on it and is theirs to work.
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
    A demo visitor who registers a field of their own owns that one and may do
    anything with it; that is where the app is tried for real.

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


def check_farm(user: User | None, farm: Farm) -> None:
    if not can_open_farm(user, farm):
        raise AuthError(403, say("not_your_farm"))
