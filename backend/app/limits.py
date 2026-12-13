"""Rate limits (fixed windows, shared across instances through Redis when it is
up). They protect what costs money or reaches people: paid Sarvam calls, emails
and phone notifications — not ordinary reads."""

from __future__ import annotations

import hashlib

from fastapi import HTTPException, Request

from app import cache, config


def limit(key: str, max_hits: int, window_s: int) -> None:
    if cache.hit(key, window_s) > max_hits:
        raise HTTPException(429, "too many requests — please wait a moment and try again",
                            headers={"Retry-After": str(window_s)})


def client_ip(request: Request) -> str:
    """Who to count a request against.

    X-Forwarded-For is a header the client can send. Believing it when nothing
    is in front of this server means a per-IP limit counts whatever the caller
    writes there — so the limit on sign-in codes, which exists to stop someone
    working through a phone book, stops nobody. It is read only when the
    operator says how many proxies set it (ANNRAKSHAK_TRUST_PROXY), and then
    from the right: each proxy appends the address it saw, so the entry that
    many hops in from the right is the last one a trusted proxy wrote. The
    leftmost entry is whatever the caller typed, and reading it handed anyone a
    fresh identity for every request."""
    return forwarded_for(request.headers.get("x-forwarded-for"), config.TRUST_PROXY) or (
        request.client.host if request.client else "unknown")


def forwarded_for(header: str | None, hops: int) -> str | None:
    """The caller's address from X-Forwarded-For behind `hops` trusted proxies,
    or None when the header cannot be believed."""
    if hops <= 0 or not header:
        return None
    seen = [p.strip() for p in header.split(",") if p.strip()]
    if not seen:
        return None
    # Fewer entries than proxies means a proxy did not write the header at
    # all: the nearest one we have is still a proxy's, never the caller's.
    return seen[-hops] if len(seen) >= hops else seen[0]


def caller(request: Request) -> str:
    """The signed-in account when there is one, else the address.

    Read after the route's sign-in check has run (auth.current_user leaves the
    account on request.state). Farmers on a mobile network share one public
    address with thousands of strangers (carrier-grade NAT), so a limit meant
    for one person is kept per account wherever an account is known; the
    address is what is left for somebody who has not signed in.

    Except a shared demo account. It is one row that every judge and visitor
    who presses the button signs in to, so a limit kept per account was one
    allowance for all of them: one visitor's loop on Krishi or read-aloud
    starved every other demo tab in the room. A demo is counted per session
    instead -- each press of the button is its own -- and the press itself is
    limited per address (config.DEMO_SIGNINS_PER_ADDRESS), so a script cannot
    mint a fresh allowance for every request."""
    user = getattr(request.state, "ar_user", None)
    if user is None:
        return f"ip:{client_ip(request)}"
    if getattr(user, "is_demo", False):
        return f"user:{user.id}:session:{_session_tag(request)}"
    return f"user:{user.id}"


def _session_tag(request: Request) -> str:
    """A short, one-way tag for the session cookie this request carries: enough
    to tell two demo sessions apart, useless as the session itself."""
    from app.auth import COOKIE  # noqa: PLC0415  (auth reads the database; limits stays light)

    token = request.cookies.get(COOKIE) or ""
    return hashlib.sha256(f"limit-session:{token}".encode()).hexdigest()[:16] if token else "none"
