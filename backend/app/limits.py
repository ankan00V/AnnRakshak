# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Rate limits (fixed windows, shared across instances through Redis when it is
up). They protect what costs money or reaches people: paid Sarvam calls, emails
and phone notifications — not ordinary reads."""

from __future__ import annotations

import hashlib
import ipaddress

from fastapi import HTTPException, Request

from app import cache, config


def limit(key: str, max_hits: int, window_s: int) -> None:
    if cache.hit(key, window_s) > max_hits:
        raise HTTPException(429, "too many requests — please wait a moment and try again",
                            headers={"Retry-After": str(window_s)})


def reserve(key: str, max_hits: int, window_s: int) -> str:
    """Take one turn before doing the thing, and refuse when none is left.
    Returns what `refund` needs to give the turn back.

    For a limit that should count only what succeeded: an advisory that
    failed validation, or reached nobody, must not use one of the officer's
    allowance. It used to be a look first and a count afterwards, and requests
    sent together all looked before any of them had counted, so a script could
    send as many at once as it liked. Counting first leaves nothing between
    the look and the count; whoever sent nothing refunds the turn. A refused
    caller gives its own back too, or the refusals would fill the window."""
    bucket = cache._bucket(key, window_s)
    if cache.hit_bucket(bucket, window_s) > max_hits:
        cache.unhit(bucket)
        raise HTTPException(429, "too many requests — please wait a moment and try again",
                            headers={"Retry-After": str(window_s)})
    return bucket


def refund(turn: str) -> None:
    """Give back a turn taken with `reserve`: nothing came of it."""
    cache.unhit(turn)


def counted_as(ip: str) -> str:
    """The connection an address belongs to, which is what a count is kept by.

    An IPv6 line, at home or on a phone, is given a whole /64: 2^64 addresses,
    any of which it may use from one request to the next. Counted whole, each
    was a stranger with a fresh allowance of sign-in codes and place lookups.
    An IPv4 address that arrives written as IPv6 ("::ffff:1.2.3.4", what a
    dual-stack socket reports) is the same caller as "1.2.3.4". Anything that
    is not an address (a test client's name) is itself."""
    addr = _address(ip)
    if isinstance(addr, ipaddress.IPv6Address):
        return str(ipaddress.ip_network((int(addr), 64), strict=False))
    return ip if addr is None else str(addr)


def _address(ip: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """`ip` parsed, an IPv4 address inside an IPv6 one taken out of it."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    return getattr(addr, "ipv4_mapped", None) or addr


def client_ip(request: Request) -> str:
    """Who to count a request against: the caller's connection (counted_as)."""
    return counted_as(remote_address(request))


def remote_address(request: Request) -> str:
    """The caller's address itself, for a service that asks for one.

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


def place(request: Request) -> str | None:
    """The caller's address when it tells one caller from another; None when
    it is only the address of something standing in front of this server.

    A loopback address is this machine. Nobody's phone has it: it is what every
    request carries when a dev server or a tunnel on the same machine passes it
    on -- the demo runs as tunnel, then Vite, then this process. A private
    address, with no proxy declared (ANNRAKSHAK_TRUST_PROXY), is the same story
    one hop further out: a container network's gateway, or a proxy on the
    LAN. Either way every visitor arrives with it, and a limit or a wait kept
    per address was one allowance, or one wait, for the whole audience. What
    is counted per address uses this, and does without the address when there
    is none to go by."""
    ip = remote_address(request)
    addr = _address(ip)
    # None is not an address at all (a test client's name): nothing to see through.
    if addr is not None and (addr.is_loopback or (addr.is_private and config.TRUST_PROXY <= 0)):
        return None
    return counted_as(ip)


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
