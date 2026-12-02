"""Rate limits (fixed windows, shared across instances through Redis when it is
up). They protect what costs money or reaches people: paid Sarvam calls, emails
and phone notifications — not ordinary reads."""

from __future__ import annotations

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
    peer = request.client.host if request.client else "unknown"
    hops = config.TRUST_PROXY
    if hops <= 0:
        return peer
    seen = [h.strip() for h in (request.headers.get("x-forwarded-for") or "").split(",") if h.strip()]
    chain = [*seen, peer]
    # A chain shorter than the proxies said to be in front means a proxy did
    # not write its hop; the oldest address there is the best we have.
    return chain[max(0, len(chain) - 1 - hops)]


def caller(request: Request) -> str:
    """The signed-in account when there is one, else the address.

    Read after the route's sign-in check has run (auth.current_user leaves the
    account on request.state). Farmers on a mobile network share one public
    address with thousands of strangers (carrier-grade NAT), so a limit meant
    for one person is kept per account wherever an account is known; the
    address is what is left for somebody who has not signed in."""
    user = getattr(request.state, "ar_user", None)
    return f"user:{user.id}" if user is not None else f"ip:{client_ip(request)}"
