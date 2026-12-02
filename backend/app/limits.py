"""Rate limits (fixed windows, shared across instances through Redis when it is
up). They protect what costs money or reaches people: paid Sarvam calls, emails
and phone notifications — not ordinary reads."""

from __future__ import annotations

from fastapi import HTTPException, Request

from app import cache
from app.config import PROXY_HOPS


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
    operator says a proxy sets it (ANNRAKSHAK_TRUST_PROXY).

    Even then only the proxies' own entries count. A proxy appends the address
    it was called from to whatever the caller sent, so the first entry is still
    the caller's to write; the one the outermost trusted proxy appended, the
    PROXY_HOPS-th from the right, is the address it actually saw."""
    return forwarded_for(request.headers.get("x-forwarded-for"), PROXY_HOPS) or (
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
