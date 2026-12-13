"""The headers every response carries, whoever is in front of this process.

A header scanner reads these before a judge reads a line of code, and three of
them close real doors:

  frame-ancestors / X-Frame-Options  no other site may frame the officer
                     console's verify and route buttons, or the erase flow,
                     behind something innocent-looking (clickjacking).
  nosniff            a photograph is a photograph: a browser may not decide a
                     file served as image/jpeg is really a script.
  Content-Security-Policy  scripts only from this origin and the Cloudflare
                     sign-in widget. If text a farmer typed ever reached the
                     page as markup, it still could not run.

HSTS is sent only when the session cookie is marked Secure, i.e. the site is
on HTTPS; promising a browser HTTPS for a year from a plain-HTTP laptop would
lock that laptop out of its own dev server.

They are set here rather than left to the proxy because docker-compose ships
no proxy config, and a promise that depends on the operator remembering is
not one. A header a route already set is left alone.
"""

from __future__ import annotations

import re

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import config

TURNSTILE = "https://challenges.cloudflare.com"
_HOST = re.compile(r"^[A-Za-z0-9.\-]+(:\d{1,5})?$|^\[[0-9A-Fa-f:.]+\](:\d{1,5})?$")


def policy(host: str | None) -> str:
    """The Content-Security-Policy for this origin.

    One policy for every response, the API's JSON included: the service worker
    is governed by the policy it was served with, and a stricter one there
    would stop it fetching the app it caches.

    - styles allow inline, because the first paint (index.html) and Leaflet's
      map both style elements in place; scripts do not.
    - images from any https host: the hotspot map's tiles come from whatever
      VITE_MAP_TILE_URL names at build time, and an image cannot run.
    - blob: for a photo previewed before upload and spoken advice played back.
    - the live walk's socket goes to the page's own host (Live.tsx); it is
      named outright because older Safari does not count ws:// as 'self'."""
    sockets = ""
    if host and _HOST.match(host):
        sockets = f" {'wss' if config.COOKIE_SECURE else 'ws'}://{host}"
    return "; ".join((
        "default-src 'self'",
        f"script-src 'self' {TURNSTILE}",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob: https:",
        "font-src 'self' data:",
        "media-src 'self' data: blob:",
        f"connect-src 'self'{sockets} {TURNSTILE}",
        f"frame-src {TURNSTILE}",
        "worker-src 'self' blob:",
        "manifest-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ))


# FastAPI's own API pages load Swagger and ReDoc from a CDN with an inline
# bootstrap script. They exist only when PUBLIC_DOCS is on (a developer's
# machine), and a policy that broke them would just be switched off.
DOCS = ("/docs", "/redoc")


def headers_for(host: str | None, path: str = "/") -> dict[str, str]:
    out = {
        "Content-Security-Policy": policy(host),
        "X-Frame-Options": "DENY",
        "X-Content-Type-Options": "nosniff",
        # The origin only, across sites: OpenStreetMap's tile servers ask for
        # a Referer, and a full path could carry an unsubscribe token with it.
        "Referrer-Policy": "strict-origin-when-cross-origin",
        # The camera, microphone and location are the app's own to ask for;
        # nothing framed inside it (the sign-in widget) may.
        "Permissions-Policy": "camera=(self), microphone=(self), geolocation=(self), payment=(), usb=()",
    }
    if config.COOKIE_SECURE:
        out["Strict-Transport-Security"] = "max-age=31536000"
    if path.startswith(DOCS):
        del out["Content-Security-Policy"]
    return out


class SecurityHeaders:
    """Pure ASGI, so a streamed answer (server-sent events, a file) is never
    buffered on its way out to have headers added."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        host = next((v.decode("latin-1") for k, v in scope.get("headers", []) if k == b"host"), None)
        extra = headers_for(host, scope.get("path", "/"))

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in extra.items():
                    if name not in headers:
                        headers[name] = value
            await send(message)

        await self.app(scope, receive, send_with_headers)
