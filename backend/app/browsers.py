# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Recognising the browser someone signs in from.

An officer's account can open farmers' cases across a district, so a sign-in
from a browser the account has never used is worth telling them about. The
login and sign-up screens for officers run FingerprintJS (MIT, the open-source
library) and send its visitor id. The server keeps only an HMAC of it, keyed
with a secret of its own, so the stored value means nothing outside this
server and cannot be matched against any other site's.

The open-source library recognises a returning browser well but not
perfectly: a browser update or a private window can give a new id. So it is a
warning and a brake, never a lock — a new id sends the officer an email and
counts against per-device limits, and sign-in itself never depends on it.

Farmers can have one-tap sign-in too, on a phone they choose to trust after a
code, and that is the only time a farmer's browser is recorded: a farmer's
ordinary code sign-in records nothing and sends no new-device email.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from functools import lru_cache

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import config
from app.models import KnownDevice, User

VISITOR_ID = re.compile(r"^[A-Za-z0-9]{16,64}$")
"""FingerprintJS gives 32 hex characters; anything else is ignored."""


@lru_cache
def _secret() -> bytes:
    """DEVICE_ID_SECRET, or one generated once into the data folder."""
    env = os.environ.get("DEVICE_ID_SECRET", "").strip()
    if env:
        return env.encode()
    path = config.DATA_DIR / "device_id_secret"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_hex(32))
        path.chmod(0o600)
    return path.read_text().strip().encode()


def device_hash(visitor_id: str | None) -> str | None:
    """The stored form of a visitor id; None when there is no usable id."""
    if not visitor_id or not VISITOR_ID.match(visitor_id):
        return None
    return hmac.new(_secret(), visitor_id.encode(), hashlib.sha256).hexdigest()


def remember(db: Session, user: User, visitor_id: str | None, user_agent: str | None) -> bool:
    """Record this browser against the account. True when it is new to an
    account that has signed in from somewhere before — the case worth an
    email. The first device an account ever uses is not news."""
    h = device_hash(visitor_id)
    if h is None:
        return False
    from app.auth import now as _now  # noqa: PLC0415  (the clock the sessions use)

    now = _now()
    row = db.scalar(select(KnownDevice).where(KnownDevice.user_id == user.id, KnownDevice.device_hash == h))
    if row:
        row.last_seen_at = now
        return False
    had_any = db.scalar(select(KnownDevice.id).where(KnownDevice.user_id == user.id).limit(1)) is not None
    db.add(KnownDevice(user_id=user.id, device_hash=h, first_seen_at=now, last_seen_at=now,
                       user_agent=(user_agent or "")[:200] or None))
    return had_any


def describe(user_agent: str | None) -> str:
    """"Chrome on Windows" from a user-agent string, for the email."""
    ua = user_agent or ""
    browser = next((name for key, name in (("Edg/", "Edge"), ("OPR/", "Opera"), ("SamsungBrowser", "Samsung Internet"),
                                            ("Firefox/", "Firefox"), ("Chrome/", "Chrome"), ("Safari/", "Safari"))
                    if key in ua), "a browser")
    system = next((name for key, name in (("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"),
                                           ("Windows", "Windows"), ("Mac OS X", "macOS"), ("Linux", "Linux"))
                   if key in ua), "an unknown system")
    return f"{browser} on {system}"


# --------------------------------------------------------------------------
# "Trust this device": a second way in, besides a one-time code
# --------------------------------------------------------------------------

TRUST_COOKIE = "ar_dev"
TRUST_DAYS = 30
"""How long one-tap sign-in lasts before a code is needed again."""


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def trust(db: Session, user: User, visitor_id: str | None, user_agent: str | None, response) -> bool:
    """Let this browser sign this account in with one tap for TRUST_DAYS.

    The fingerprint alone is not a key: it is built from things any page can
    read, so it is not secret, and two identical laptops can share one. The
    key is a random token in an httponly cookie no script can read, and the
    fingerprint binds it to this browser — a copied cookie on another machine
    is refused, and so is a forged fingerprint without the cookie."""
    from datetime import timedelta  # noqa: PLC0415

    from app.auth import now as _now  # noqa: PLC0415

    h = device_hash(visitor_id)
    if h is None or user.role not in ("farmer", "expert"):
        return False
    remember(db, user, visitor_id, user_agent)
    db.flush()
    row = db.scalar(select(KnownDevice).where(KnownDevice.user_id == user.id, KnownDevice.device_hash == h))
    token = secrets.token_urlsafe(32)
    row.trust_token_hash = _token_hash(token)
    row.trusted_until = _now() + timedelta(days=TRUST_DAYS)
    response.set_cookie(TRUST_COOKIE, token, httponly=True, samesite="strict", secure=config.COOKIE_SECURE,
                        path="/api/auth", max_age=TRUST_DAYS * 86400)
    return True


def trusted(db: Session, token: str | None, visitor_id: str | None,
            role: str | None = None) -> tuple[User, KnownDevice] | None:
    """The account this browser may sign in as, or None. Both halves must
    match: the cookie's token and this browser's fingerprint. With a role,
    only an account of that role: the farmer tab never offers an officer's
    account, nor the officer tab a farmer's."""
    from app.auth import now as _now  # noqa: PLC0415

    h = device_hash(visitor_id)
    if not token or h is None:
        return None
    row = db.scalar(select(KnownDevice).where(KnownDevice.trust_token_hash == _token_hash(token)))
    if row is None or row.trusted_until is None or row.trusted_until < _now():
        return None
    if not hmac.compare_digest(row.device_hash, h):
        return None
    user = db.get(User, row.user_id)
    if user is None or user.role not in ("farmer", "expert") or (role and user.role != role):
        return None
    return user, row


def end_trust(db: Session, row: KnownDevice, user: User | None) -> None:
    """No more one tap on this browser. A farmer's is recorded only because
    they trusted it, so the record goes with the trust. An officer's stays: it
    is how a sign-in from a browser they have not used is told from this one."""
    if user is not None and user.role == "farmer":
        db.delete(row)
        return
    row.trust_token_hash = None
    row.trusted_until = None


def forget(db: Session, token: str | None, response) -> None:
    """This browser no longer signs anyone in with one tap."""
    if token:
        row = db.scalar(select(KnownDevice).where(KnownDevice.trust_token_hash == _token_hash(token)))
        if row:
            end_trust(db, row, db.get(User, row.user_id))
    response.delete_cookie(TRUST_COOKIE, path="/api/auth")


def masked(email: str | None) -> str | None:
    """"a•••@kvk.gov.in": enough to tell whose account, not enough to harvest."""
    if not email or "@" not in email:
        return None
    local, domain = email.split("@", 1)
    return f"{local[:1]}•••@{domain}"


def rotate(row: KnownDevice, response) -> None:
    """A fresh secret after every one-tap sign-in. A copied cookie works only
    until the officer next signs in with the real one. The expiry does not
    move: trust lasts TRUST_DAYS from the code that granted it, however often
    it is used."""
    from app.auth import now as _now  # noqa: PLC0415

    token = secrets.token_urlsafe(32)
    row.trust_token_hash = _token_hash(token)
    left = int((row.trusted_until - _now()).total_seconds()) if row.trusted_until else 0
    response.set_cookie(TRUST_COOKIE, token, httponly=True, samesite="strict", secure=config.COOKIE_SECURE,
                        path="/api/auth", max_age=max(left, 0))


def revoke_all(db: Session, user_id: int) -> int:
    """No browser signs this account in with one tap any more. For when the
    account changes hands in a way that matters: a new email address, or the
    district office withdrawing their verification."""
    rows = db.scalars(select(KnownDevice).where(KnownDevice.user_id == user_id,
                                                KnownDevice.trust_token_hash.is_not(None))).all()
    user = db.get(User, user_id)
    for row in rows:
        end_trust(db, row, user)
    return len(rows)
