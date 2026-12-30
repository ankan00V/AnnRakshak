# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

from __future__ import annotations

import asyncio
import hmac
import logging
import os
import re
from collections.abc import Callable
from pathlib import Path
from contextlib import asynccontextmanager
from typing import TypeVar

from anyio import to_thread
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers
from starlette.middleware.gzip import GZipMiddleware, GZipResponder
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app import config
from app.config import (ALLOWED_ORIGINS, BACKEND_DIR, PROD, PUBLIC_DOCS, UPLOAD_DIR,
                        WATCH_ENABLED, WEB_DIR)
# `auth` as a bare name is the router imported below; these are the
# authorisation module's own.
from app.auth import can_open_farm, current_user
from app.db import engine, get_db, init_db
from app.models import Diagnosis, Farm, Problem
from app.engine import vision
from app.headers import SecurityHeaders
from app.kb import get_kb
from app import voice
from app.bodylimit import BodyLimit
from app import cache, logs, metrics, mosdac, notify, runtime, talk, watch
from app import krishi as krishi_kb
from app.routers import auth, client_errors, darpan, device, expert, farmer, geo, krishi, live, officials, weather
from app.routers import sms as sms_replies


logs.configure(config.LOG_FORMAT, os.environ.get("ANNRAKSHAK_LOG_LEVEL", "INFO"))
log = logging.getLogger("annrakshak")


DB_WAIT_S = float(os.getenv("ANNRAKSHAK_DB_WAIT_S", "120"))
"""How long startup waits for the database to answer before giving up."""


async def _init_db_when_reachable() -> None:
    """Prepare the database, waiting for it to be reachable.

    A laptop that starts the server at login has no network for the first
    seconds: the database host would not resolve, startup failed, and the
    reloader kept the port while serving nothing — every screen of the app
    hung with no error. A connection failure is now retried for DB_WAIT_S
    with growing pauses; any other error still stops startup at once."""
    from sqlalchemy.exc import OperationalError  # noqa: PLC0415

    loop = asyncio.get_running_loop()
    deadline, pause = loop.time() + DB_WAIT_S, 2.0
    while True:
        try:
            init_db()
            return
        except OperationalError as e:
            if loop.time() + pause > deadline:
                raise
            log.warning("database not reachable yet (%s); retrying in %.0f s",
                        str(e.orig).splitlines()[0] if e.orig else e, pause)
            await asyncio.sleep(pause)
            pause = min(pause * 2, 20.0)


@asynccontextmanager
async def lifespan(_: FastAPI):
    # A laptop is told; a server that says it is production is stopped. Every
    # item is something a farmer or an officer would pay for.
    # The photo model is checked here too: a fresh clone or a wrong mount used
    # to start on the labelled stub with nothing but /health to say so.
    problems = config.start_checks() + vision.model_problems()
    if problems and PROD:
        raise RuntimeError("refusing to start in production:\n  - " + "\n  - ".join(problems))
    for p in problems:
        log.warning("not production-ready: %s", p)
    for note in config.start_notes():
        log.warning("%s", note)

    get_kb()  # refuse to start on a broken knowledge base
    krishi_kb.index()  # ... or a broken Krishi help base
    await _init_db_when_reachable()
    runtime.arm()
    tasks = [asyncio.create_task(cache.listen(notify.broker.deliver_local))]
    if WATCH_ENABLED:
        tasks.append(asyncio.create_task(watch.run_forever()))
        tasks.append(asyncio.create_task(mosdac.run_forever()))  # returns at once without an account
    yield
    # Streaming handlers are connections, and uvicorn's graceful shutdown
    # waits for every connection to close. Tell them first, or the process
    # sits here until each one reaches its own deadline.
    runtime.begin()
    # A live call whose connection just closed is on its way into Redis, where
    # the farmer's reconnection to another container will look for it. Let
    # those moves land before the loop goes; the release listener goes with
    # the other background tasks. Without REDIS_URL both are no-ops.
    await live.drain(5)
    if live._listener is not None and not live._listener.done():
        tasks.append(live._listener)
    for task in tasks:
        task.cancel()
    # Background loops talk to the network; one stuck on a dead socket must not
    # hold the process open. Give them a moment, then stop waiting.
    await asyncio.wait(tasks, timeout=3)


app = FastAPI(title="AnnRakshak API", version="0.2.0", lifespan=lifespan,
              # The schema of an authenticated API is not public business.
              docs_url="/docs" if PUBLIC_DOCS else None,
              redoc_url="/redoc" if PUBLIC_DOCS else None,
              openapi_url="/openapi.json" if PUBLIC_DOCS else None)

# Added first, so it sits innermost of the middleware: the CORS headers still
# go on its 413, and no route has parsed a byte of the body yet (app.bodylimit).
app.add_middleware(BodyLimit)

# One host serving both the app and this API is the normal deployment (see the
# Dockerfile) and makes no cross-origin request at all. ANNRAKSHAK_ORIGINS is
# for the other case: the app on its own domain, which then needs the session
# cookie to travel, which needs named origins — "*" and credentials cannot mix.
if ALLOWED_ORIGINS:
    app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_credentials=True,
                       allow_methods=["*"], allow_headers=["*"])
elif not PROD:
    app.add_middleware(CORSMiddleware, allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?",
                       allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


# Never gzipped: already compressed, or must reach the phone the moment it is
# written. Starlette 0.41's GZip writes a stream through a GzipFile that holds
# bytes back until it has a block's worth, so a server-sent event would sit in
# the server instead of arriving; images, audio and woff2 only cost CPU to
# squeeze again.
_NO_GZIP = ("text/event-stream", "image/", "audio/", "video/", "font/woff2", "application/zip")


class _Responder(GZipResponder):
    passthrough = False

    async def send_with_gzip(self, message) -> None:
        if message["type"] == "http.response.start":
            ctype = Headers(raw=message["headers"]).get("content-type", "")
            self.passthrough = ctype.startswith(_NO_GZIP)
        if self.passthrough:
            await self.send(message)
            return
        await super().send_with_gzip(message)


class SelectiveGZip(GZipMiddleware):
    """GZip for text — the app's JS and CSS, the API's JSON — and nothing else.

    The phone this is for is on 2G or 3G: the farmer app's first load is about
    a quarter of its size compressed. No proxy in front of this process is
    guaranteed to do it, and the Caddy that docker-compose.yml puts in front
    deliberately does not (deploy/Caddyfile): this process knows which
    responses must not be held back to be squeezed."""

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http" and "gzip" in Headers(scope=scope).get("accept-encoding", ""):
            await _Responder(self.app, self.minimum_size, compresslevel=self.compresslevel)(scope, receive, send)
            return
        await self.app(scope, receive, send)


# compresslevel 6: nearly all of level 9's saving for a fraction of the CPU,
# which matters on the one small container this runs on.
app.add_middleware(SelectiveGZip, minimum_size=1024, compresslevel=6)
# Outside the compression and every route, so every response gets them, an
# error page and a compressed one included (headers.py says which and why).
app.add_middleware(SecurityHeaders)
# Outermost, so the time it logs is the whole of what the caller waited for
# and every line written while serving carries the request's id.
app.add_middleware(logs.RequestLog)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    """The last word, so a bug is a logged 500 with a sentence a screen can
    show — not a traceback on its way to a farmer's phone."""
    log.exception("unhandled error on %s %s", request.method, logs.capped(request.url.path))
    return JSONResponse(status_code=500, content={"detail": "Something went wrong at our end. Please try again."})

UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
MEDIA_NAME = re.compile(r"^[0-9a-f]{32}\.jpg$")   # what services.save_upload writes


@app.get("/media/{name}")
def media(name: str, request: Request, db: Session = Depends(get_db)):
    """A photograph a farmer took of their own field.

    These were served straight off disk by a static mount: unguessable names,
    but a URL that leaks — in a screenshot, a shared link, a server log — was
    then a photograph of someone's farm to anyone who had it, for good. It now
    goes only to someone who may open that farm: the farmer it belongs to, or
    an officer. A name that matches nothing and a photo that is not yours get
    the same 404, because the difference between them is itself an answer."""
    if not MEDIA_NAME.match(name):
        raise HTTPException(404, "not found")
    farm = db.scalars(
        select(Farm).join(Problem, Problem.farm_id == Farm.id)
        .join(Diagnosis, Diagnosis.problem_id == Problem.id)
        .where(Diagnosis.image_path == name).limit(1)
    ).first()
    path = UPLOAD_DIR / name
    me = current_user(request, db)
    if farm is None or not path.exists() or not (can_open_farm(me, farm, db) or talk.advises_photo(db, name, me)):
        raise HTTPException(404, "not found")
    # Private: a shared cache must not hand this to the next person through it.
    return FileResponse(path, media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"})
_SAMPLES = BACKEND_DIR.parent / "data" / "processed" / "icar_640"
if _SAMPLES.exists():  # held-out demo images; absent on machines without the dataset
    app.mount("/samples", StaticFiles(directory=_SAMPLES), name="samples")
_EXTRA = BACKEND_DIR.parent / "data" / "processed" / "extra_640"
if _EXTRA.exists():  # held-out photos from the extra sources (blast, rust, field FAW)
    app.mount("/samples-extra", StaticFiles(directory=_EXTRA), name="samples-extra")
_MORE = BACKEND_DIR.parent / "data" / "processed" / "more_640"
if _MORE.exists():  # held-out cotton, soybean and more maize/rice photos
    app.mount("/samples-more", StaticFiles(directory=_MORE), name="samples-more")

app.include_router(auth.router)
app.include_router(krishi.router)
app.include_router(darpan.router)
app.include_router(geo.router)
app.include_router(farmer.router)
app.include_router(device.router)
app.include_router(expert.router)
app.include_router(officials.router)
app.include_router(live.router)
app.include_router(weather.router)
app.include_router(voice.router)
app.include_router(client_errors.router)
# Replies by SMS from farmers without the app (the provider's callback).
app.include_router(sms_replies.router)


@app.get("/health")
def health():
    """Is this process up, and is it answering with a real model.

    Terse in production on purpose. This is the one route with no session in
    front of it, so whatever it prints is printed to the internet: which
    providers are wired up, which satellite product is being read, when the
    last fetch was and what it said when it failed. None of that is a secret,
    and all of it is a map. The container's health check needs "ok"; an
    officer who needs the rest has /api/officials/model behind their sign-in,
    and a laptop still prints everything."""
    out = {"status": "ok", "service": "annrakshak-api",
           "model": {"is_stub": vision.model_status()["is_stub"]},
           "voice": {"configured": voice.status()["configured"]}}
    if PROD:
        return out
    kb = get_kb()
    return out | {
        "kb": {"targets": len(kb.targets), "cues": len(kb.cues), "rules": len(kb.rules)},
        "model": vision.model_status(),
        "voice": voice.status(),
        "satellite_rain": mosdac.status(),
    }


READY_TIMEOUT_S = 3.0
"""Longer than this to answer SELECT 1 and the database counts as down: a load
balancer waiting on a hung pool is a farmer waiting on a spinner."""


def _database_answers() -> None:
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))


def _redis_answers() -> bool:
    r = cache.client()
    return r is not None and bool(r.ping())


_T = TypeVar("_T")


async def _within(seconds: float, fn: Callable[[], _T]) -> _T:
    """What `fn` returns, or a TimeoutError once `seconds` have passed.

    The thread is left behind, not waited for: run_in_threadpool holds on to it
    until it is done whatever the clock says, so a probe with a three-second
    limit took as long as the hung database it was asking about."""
    return await asyncio.wait_for(to_thread.run_sync(fn, abandon_on_cancel=True), seconds)


@app.get("/ready")
async def ready():
    """Can this process serve a farmer right now: /health says it is running,
    this says the database behind it answers.

    /health never touched the database, so with Postgres down or the pool
    exhausted the container still said "ok" and the load balancer kept sending
    farmers to a node where every request failed. A database that does not
    answer within READY_TIMEOUT_S is a 503 and this node is taken out of
    rotation until it does.

    Redis is reported, not required: when it drops, every container falls back
    to its own memory (see app/cache.py) and still serves farmers, so taking
    them all out of rotation at once would turn a degraded service into none."""
    checks: dict[str, str] = {}
    try:
        await _within(READY_TIMEOUT_S, _database_answers)
        checks["database"] = "ok"
    except Exception as e:  # noqa: BLE001 - any failure, the timeout included, is "not ready"
        log.warning("not ready: database %s", type(e).__name__)
        checks["database"] = "unreachable"
    if config.REDIS_URL:
        try:
            up = await _within(READY_TIMEOUT_S, _redis_answers)
        except Exception:  # noqa: BLE001
            up = False
        checks["redis"] = "ok" if up else "unreachable (each container on its own memory)"
    ok = checks["database"] == "ok"
    return JSONResponse(status_code=200 if ok else 503,
                        content={"status": "ready" if ok else "not ready", **checks})


@app.get("/metrics", include_in_schema=False)
def metrics_page(request: Request):
    """This container's numbers, for a Prometheus-style scraper (app/metrics.py).

    Open on a laptop. In production only with ANNRAKSHAK_METRICS_TOKEN as a
    bearer token, and a 404 to everyone while none is set, so an unconfigured
    server says nothing about itself. Compared in constant time: the token is
    a password."""
    if PROD:
        given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not config.METRICS_TOKEN or not hmac.compare_digest(given.encode(), config.METRICS_TOKEN.encode()):
            raise HTTPException(404, "not found")
    metrics.MODEL_STUB.set(1 if vision.model_status()["is_stub"] else 0)
    return PlainTextResponse(metrics.render(), media_type="text/plain; version=0.0.4; charset=utf-8")


# --------------------------------------------------------------------------
# The browser app, when this process is the one serving it
# --------------------------------------------------------------------------

class _Hashed(StaticFiles):
    """/assets: every name carries a hash of its content, so a file can be kept
    for a year. Without this a phone asked again for the same 200 KB of
    JavaScript on every open."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


# Fonts, photographs and the films keep their names across deploys, so a week,
# not a year: long enough that a farmer's phone stops fetching them, short
# enough that a replaced photograph reaches it. The brand film alone is 21 MB
# and the tour, footage and help clips another ten; without a header a phone on
# 3G asked for them again, or at best revalidated, on every visit.
_WEEK = ("fonts/", "photos/", "field/", "brand/", "tour/", "footage/", "help/", "demo/", "shots/")


def _cache_for(path: str) -> dict[str, str]:
    if path.startswith(_WEEK):
        return {"Cache-Control": "public, max-age=604800"}
    if path == "sw.js":
        # The browser must look for a new worker on every visit, or a fix to
        # the offline cache waits on a stale copy of the thing that holds it.
        return {"Cache-Control": "no-cache"}
    if path == "index.html":
        # The address the worker installs the shell from. Without a header a
        # browser may reuse a stale copy by heuristic, and an old shell pointing
        # at deleted /assets names becomes the app that opens offline.
        return {"Cache-Control": "no-cache"}
    return {}


_NOT_THE_APP = frozenset({"api", "media"})
"""First path segments that belong to the server: an unknown one is a 404."""


def mount_web(target, web_dir) -> None:
    """Serve a built single-page app from `web_dir` on `target`.

    A function rather than a block at import time so it can be mounted on a
    throwaway app in a test — the behaviour here (a deep link survives a cold
    load, a path cannot walk out of the root) is production behaviour and wants
    covering like any other."""
    target.mount("/assets", _Hashed(directory=web_dir / "assets"), name="assets")
    root = web_dir.resolve()

    @target.get("/{path:path}", include_in_schema=False)
    def web(path: str):
        """Everything the API did not answer is the app itself.

        Every route inside a built app (/app/scan, /officer/queue) exists only
        in the browser, so a cold load of one must be answered with index.html
        rather than a 404. Registered last, so every API route wins first."""
        # The API's own namespaces are never the app. A phone still running an
        # old build that calls an endpoint since removed must hear "not found"
        # in the API's JSON, not get a 200 page of HTML it cannot parse.
        if path.split("/", 1)[0] in _NOT_THE_APP:
            raise HTTPException(404, "not found")
        wanted = (web_dir / path).resolve()
        if path and root in wanted.parents and wanted.is_file():
            # favicon, manifest, the service worker, fonts and photographs
            return FileResponse(wanted, headers=_cache_for(path))
        # A path that asks for a file must not be answered with the shell. A
        # relative asset base once made /signup/expert ask for
        # /signup/assets/index.js; this returned index.html with it, the browser
        # refused the MIME type, and the page went blank with the real cause
        # three steps away. A 404 says what happened.
        if "." in Path(path).name:
            raise HTTPException(404, "not found")
        index = web_dir / "index.html"
        if not index.is_file():
            raise HTTPException(404, "not found")
        # The shell is never cached: a deploy must reach a phone that still has
        # the old one, and the hashed files under /assets carry the caching.
        return FileResponse(index, headers={"Cache-Control": "no-store"})


if WEB_DIR and WEB_DIR.is_dir():
    mount_web(app, WEB_DIR)
