# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Weather for the farmer, and every way a notice reaches them.

  GET  /api/farms/{id}/weather                 the weather screen (all parameters, advice, spray window, water)
  GET  /api/farms/{id}/notices                 notification inbox;  POST .../notices/read
  GET  /api/farms/{id}/events                  Server-Sent Events: new notices/alerts while the app is open
  GET  /api/push/key                           VAPID public key for the browser
  POST /api/farms/{id}/push/subscribe          register this phone;  POST /api/push/unsubscribe
  POST /api/farms/{id}/push/status             does this phone hear about this field (the server's answer)
  POST /api/farms/{id}/push/test               a test notification to this farm's phones
  POST /api/farms/{id}/sprays                  "I'm spraying now" -> is it a good time, and watch for rain after
  GET|PUT /api/farms/{id}/contact              email address and which emails
  POST /api/farms/{id}/email/test|summary      a test email / today's summary now
  GET|POST /api/email/unsubscribe?token=       one-click unsubscribe (link and List-Unsubscribe-Post)
  POST /api/officials/watch/run                one watcher sweep now (demo, ops)
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
from urllib.parse import quote, urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import auth, cache, config, live, notify, runtime, services, watch
from app.config import EMAIL_BACKEND, PUSH_HOSTS
from app.db import get_db
from app.engine import agromet, agroweather, satellite
from app.kb import KB, get_kb, tr
from app.limits import caller, limit as rate_limit
from app.mailer import valid_address
from app.models import Farm, Notice, PushSubscription, SprayLog, User
from app import clock

log = logging.getLogger("annrakshak.weather")

router = APIRouter(prefix="/api", tags=["weather"], dependencies=[Depends(auth.require())])

EMAIL_PREFS = ("warnings", "all", "digest", "off")
SSE_MAX_SECONDS = 300
PUSH_TEST_TITLE = {"en": "AnnRakshak notifications are on", "hi": "AnnRakshak की सूचनाएँ चालू हैं",
                   "mr": "AnnRakshak सूचना सुरू आहेत"}
PUSH_TEST_BODY = {"en": "Weather warnings for your {crop} will reach this phone.",
                  "hi": "आपकी {crop} फसल के लिए मौसम चेतावनी इस फ़ोन पर आएगी।",
                  "mr": "तुमच्या {crop} पिकासाठी हवामान इशारे या फोनवर येतील."}


def _farm(db: Session, farm_id: int) -> Farm:
    farm = db.get(Farm, farm_id)
    if farm is None:
        raise HTTPException(404, "farm not found")
    return farm

def _writable_farm(db: Session, farm_id: int, request: Request) -> Farm:
    """A farm this request may write to.

    The shared demo fields are everybody's, so nobody sets their email
    address, logs a spray on them or subscribes a phone to their warnings —
    the next visitor would inherit all of it.

    Being allowed to *read* a field is not being allowed to write to it. An
    officer may open any farm in their district; that must not let them change
    where a farmer's warnings are sent, and one farmer must never be able to
    point another's alerts at their own inbox. The rule is the same one
    farmer.py uses for sowing and harvesting."""
    farm = _farm(db, farm_id)
    if not auth.may_change_farm(auth.signed_in(request, db) if config.AUTH_ENFORCE else None, farm):
        # A shared demo field says so rather than pretending not to exist: the
        # visitor can see it perfectly well, and it is everybody's.
        if auth.is_shared_demo(farm):
            raise HTTPException(403, {"code": "demo_read_only"})
        raise HTTPException(404, "farm not found")
    return farm



def _sends_allowed(request: Request, kind: str, farm_id: int, per_field: int, per_account: int) -> None:
    """A test or a summary someone asked for, counted per field and per account.

    Per field alone, an account's allowance was the field's times the fields
    it holds: up to MAX_FARMS_PER_ACCOUNT times the mail and pushes. The
    account's own count keeps a farmer with several plots well inside it and a
    loop over twenty fields at what one person would ask for."""
    rate_limit(f"{kind}:{farm_id}", per_field, 3600)
    rate_limit(f"{kind}:{caller(request)}", per_account, 3600)


def _bundle(farm: Farm) -> dict:
    try:
        return agroweather.bundle(farm.lat, farm.lon)
    except agroweather.AgroWeatherUnavailable as e:
        raise HTTPException(503, "weather unavailable: no live source and no cached data") from e


@router.get("/farms/{farm_id}/weather")
def weather(farm_id: int, lang: str = "en", db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    farm = _farm(db, farm_id)
    b = _bundle(farm)
    now = clock.now()
    stage, das = kb.stage_of(farm, now.date())
    v = agromet.view(b, kb.agromet, farm.crop, stage, now, lang, sprays=notify.recent_sprays(db, farm, now),
                     needs_spray=notify.needs_spray(db, farm), irrigation=farm.irrigation,
                     irrigated_on=farm.irrigated_on)
    risks = services.risk_scores(db, kb, farm, now.date(), services.weather_for(db, farm))
    return v | {
        "crop": {"id": farm.crop, "name": tr(kb.crops[farm.crop]["names"], lang), "stage": stage,
                 "stage_name": kb.stage_name(farm.crop, stage, lang), "das": das,
                 "kc": kb.agromet["kc"].get(farm.crop, {}).get(stage)},
        "watch_for": [{"target": s.target, "name": tr(kb.targets[s.target]["names"], lang), "level": s.level}
                      for s in risks[:4]],
        "location": {"lat": b["lat"], "lon": b["lon"], "district": farm.district},
        # Rain the INSAT-3DS satellite measured at this spot in the last 24 h
        # (MOSDAC, ISRO); None until an account is set up and images are read.
        "sat_rain": b.get("sat_rain"),
        "seasonal": services.kcc_seasonal(kb, farm, now.month, lang),
        # The pH of the soil under this field: a sensor reading if there is one,
        # else the Soil Health Card value the farmer typed, else the ISRIC
        # SoilGrids estimate for the point. It was already read for the live walk
        # and never shown on a screen, so a farmer could not see the pH the app
        # was reasoning from. Merged into the soil block that already carries
        # temperature and moisture rather than replacing it.
        "soil": (v.get("soil") or {}) | {"ph": live.soil_ph_for(db, farm, b["lat"], b["lon"], lang)},
    }


@router.get("/farms/{farm_id}/satellite")
def satellite_view(farm_id: int, db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """Crop greenness (NDVI) from clear Sentinel-2 / Landsat 8 scenes and satellite
    soil data for this field. Numbers only — provider image URLs carry our key."""
    farm = _farm(db, farm_id)
    if not satellite.configured():
        return {"available": False, "reason": "not_configured"}
    now = clock.now()
    try:
        s = watch.satellite_summary(db, kb, farm, now)
        db.commit()  # a newly created field polygon
        soil = satellite.soil(farm.agro_polygon_id) if farm.agro_polygon_id else None
    except satellite.SatelliteUnavailable:
        raise HTTPException(503, "satellite data unavailable right now") from None
    # The satellite that took the scene on screen, not every one that might
    # have: a judge reading "Sentinel-2" over a field seen only by Landsat's
    # 30 m pixels would credit it with ten times the detail it has.
    seen_by = s.get("sensor") or "Sentinel-2 / Landsat 8"
    return s | {"soil": soil, "polygon_ha": round(max(farm.area_acres * 0.4047, satellite.MIN_HA), 2),
                "source": f"AgroMonitoring — {seen_by}"}


# --------------------------------------------------------------------------
# Notices
# --------------------------------------------------------------------------

@router.get("/farms/{farm_id}/notices")
def notices(farm_id: int, lang: str = "en", limit: int = Query(30, ge=1, le=100),
            db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    # Bounded where it is read: a negative LIMIT is "all rows" to SQLite and
    # an error to Postgres, and neither is what a phone asked for.
    farm = _farm(db, farm_id)
    now = clock.now()
    rows = db.scalars(select(Notice).where(Notice.farm_id == farm.id)
                      .order_by(Notice.created_at.desc(), Notice.id.desc()).limit(limit)).all()
    unread = db.scalar(select(func.count(Notice.id)).where(Notice.farm_id == farm.id, Notice.read_at.is_(None),
                                                           Notice.valid_until > now)) or 0
    return {"unread": unread, "items": [notify.notice_view(kb, farm, n, lang, now) for n in rows]}


class ReadIn(BaseModel):
    ids: list[int] | None = Field(default=None, max_length=100)


@router.post("/farms/{farm_id}/notices/read")
def mark_read(farm_id: int, body: ReadIn, request: Request, db: Session = Depends(get_db)):
    """The farmer has seen these. Only the farmer can say so: an officer who
    opens the field to read its notices, or a demo visitor looking round the
    shared fields, has not — and marking them read would take the warning's
    badge off the farmer's phone before the farmer saw it."""
    farm = _writable_farm(db, farm_id, request)
    q = select(Notice).where(Notice.farm_id == farm.id, Notice.read_at.is_(None))
    if body.ids:
        q = q.where(Notice.id.in_(body.ids))
    rows = db.scalars(q).all()
    # India time, the clock every notice's valid_until is written in.
    now = clock.now()
    for n in rows:
        n.read_at = now
    db.commit()
    return {"marked": len(rows)}


def streamed_fields(db: Session, farm: Farm, user: User | None) -> list[int]:
    """The fields one event stream carries.

    Every field of the farmer, but only for the farmer. The router lets in
    anyone who may open this one field — an officer holding a case on it, a
    demo visitor on another visitor's demo field — and widening the stream
    to the owner's other fields handed them live warnings for fields they
    may not open, in districts that are not theirs. With sign-in off every
    field is open anyway."""
    if not config.AUTH_ENFORCE or (user is not None and farm.user_id == user.id):
        return notify.owner_farm_ids(db, farm)
    return [farm.id]


@router.get("/farms/{farm_id}/events")
async def events(farm_id: int, request: Request, db: Session = Depends(get_db)):
    """Every field of this farmer, on one stream, from where the tab left off.

    One stream per farmer, not per field: opened for the field on screen
    only, a storm warning for the farmer's other field showed neither a toast
    (no stream) nor a phone notification (the service worker stays quiet
    while the app is open). Each event says which field it is about. And
    each carries an id, so a tab whose connection dropped is sent what it
    missed when EventSource reconnects with Last-Event-ID.

    The stream opens by naming the fields it covers, so the app can tell its
    service worker at once which phone notifications are already toasts."""

    def covered() -> list[int]:
        farm = _farm(db, farm_id)
        return streamed_fields(db, farm, auth.current_user(request, db) if config.AUTH_ENFORCE else None)

    farms = await run_in_threadpool(covered)  # database reads: off the event loop, as every async route
    try:
        after = int(request.headers.get("last-event-id") or 0)
    except ValueError:
        after = 0
    db.close()  # the stream can stay open for hours; don't hold a connection

    def frame(ev: dict) -> str:
        return f"id: {ev['seq']}\nevent: {ev['type']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"

    async def stream():
        q = notify.broker.subscribe(farms)
        ends = asyncio.get_running_loop().time() + SSE_MAX_SECONDS
        # Set the moment the process starts shutting down. Waiting on it
        # alongside the queue is what lets a restart finish now instead of
        # holding the connection — and the process — open until `ends`.
        stopping = asyncio.ensure_future(runtime.wait())
        pending_get: asyncio.Future | None = None
        try:
            yield "retry: 5000\n\n"
            # No id: this is not an event a reconnect should resume after.
            yield f"event: fields\ndata: {json.dumps({'farms': farms})}\n\n"
            seen = after
            if after:
                for ev in notify.broker.missed(farms, after):
                    seen = ev["seq"]
                    yield frame(ev)
            # Bounded lifetime: EventSource reconnects by itself, and a server
            # restart or deploy never waits on a stream that is open for hours.
            while not await request.is_disconnected() and asyncio.get_running_loop().time() < ends:
                # The read is kept across iterations rather than cancelled on
                # every keep-alive: a cancelled get() that had already taken an
                # event off the queue would drop it.
                if pending_get is None:
                    pending_get = asyncio.ensure_future(q.get())
                done, _ = await asyncio.wait({pending_get, stopping}, timeout=20,
                                             return_when=asyncio.FIRST_COMPLETED)
                if stopping in done:
                    break
                if pending_get in done:
                    ev = pending_get.result()
                    pending_get = None
                    if ev.get("seq", 0) > seen:  # not one the replay already sent
                        yield frame(ev)
                else:
                    yield ": keep-alive\n\n"  # proxies close silent connections
        finally:
            # Only now, with the subscription going away, is dropping an
            # un-yielded event the right thing to do.
            if pending_get is not None:
                pending_get.cancel()
            stopping.cancel()
            notify.broker.unsubscribe(farms, q)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# --------------------------------------------------------------------------
# Web Push
# --------------------------------------------------------------------------

@router.get("/push/key")
def push_key():
    return {"public_key": notify.vapid_public_key()}


class Keys(BaseModel):
    p256dh: str = Field(min_length=20, max_length=200)
    auth: str = Field(min_length=8, max_length=100)


class SubscriptionIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=2000, pattern=r"^https://")
    keys: Keys


def _push_host_allowed(endpoint: str) -> bool:
    """Whether this subscription points at a browser's own push service.

    The endpoint is a URL the page hands us and the watcher posts to later, in
    the background, from inside the network this server sits in. Unchecked,
    "subscribe me" is a request to make this service fetch an address of the
    caller's choosing — https://10.0.0.5/, the metadata service, anything the
    machine can reach. The browsers publish where their endpoints live, so the
    list is short and the check is cheap."""
    host = (urlparse(endpoint).hostname or "").lower()
    return any(host == h or (h.startswith(".") and host.endswith(h)) for h in PUSH_HOSTS)


@router.post("/farms/{farm_id}/push/subscribe", status_code=201)
def subscribe(farm_id: int, body: SubscriptionIn, request: Request, db: Session = Depends(get_db)):
    farm = _writable_farm(db, farm_id, request)
    if not _push_host_allowed(body.endpoint):
        raise HTTPException(422, "that is not a push service this app sends to")
    s = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == body.endpoint))
    if s is None:
        s = PushSubscription(endpoint=body.endpoint, farm_id=farm.id, p256dh=body.keys.p256dh, auth=body.keys.auth)
        db.add(s)
    else:
        # The same phone, maybe from another of the farmer's fields — or
        # someone else's phone, whose endpoint this caller somehow holds.
        # Changing a subscription changes the alerts that phone gets, so it is
        # only changed by someone who could already open the farm it is on.
        _mine(db, s, auth.signed_in(request, db) if config.AUTH_ENFORCE else None)
        s.farm_id, s.p256dh, s.auth, s.failures = farm.id, body.keys.p256dh, body.keys.auth, 0
    # The farmer's phone, for all of the farmer's fields (notify.subscriptions).
    s.user_id = farm.user_id
    db.commit()
    return {"subscribed": True}


class EndpointIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=2000)


@router.post("/farms/{farm_id}/push/status")
def push_status(farm_id: int, body: EndpointIn, request: Request, db: Session = Depends(get_db)):
    """Whether this browser's phone notifications reach this field.

    The browser can only say that it holds a subscription — not which field
    the server sends it for. Taken at its word, the screen said "on" for a
    field the phone did not hear about. The endpoint travels in the body, not
    the URL, so it is not written into access logs."""
    farm = _farm(db, farm_id)
    on = any(s.endpoint == body.endpoint for s in notify.subscriptions(db, farm.id))
    return {"on": on}


def _mine(db: Session, sub: PushSubscription, me) -> PushSubscription:
    """The subscription, if this person may act on the farm it belongs to."""
    farm = db.get(Farm, sub.farm_id)
    if config.AUTH_ENFORCE and not (farm is not None and auth.can_open_farm(me, farm, db)):
        raise HTTPException(404, "not found")
    return sub


@router.post("/push/unsubscribe")
def unsubscribe(body: EndpointIn, request: Request, db: Session = Depends(get_db)):
    """Turn this browser's notifications off.

    The endpoint is not in the URL, so the router's ownership check never sees
    it; this route used to delete whatever row matched, for anyone who asked,
    signed in or not. Silencing somebody's weather warnings is not a thing a
    stranger gets to do."""
    # Who is asking comes first. Looking the endpoint up before that would
    # answer "is this one of ours" to anybody who sent a guess.
    me = auth.signed_in(request, db) if config.AUTH_ENFORCE else None
    s = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == body.endpoint))
    if s:
        db.delete(_mine(db, s, me))
        db.commit()
    return {"subscribed": False}


@router.post("/farms/{farm_id}/push/test")
def push_test(farm_id: int, request: Request, lang: str | None = None, db: Session = Depends(get_db),
              kb: KB = Depends(get_kb)):
    farm = _writable_farm(db, farm_id, request)
    _sends_allowed(request, "push-test", farm_id, per_field=10, per_account=20)
    lang = lang or farm.lang
    crop = tr(kb.crops[farm.crop]["names"], lang)
    out = notify.push(db, farm.id, {"title": tr(PUSH_TEST_TITLE, lang), "body": tr(PUSH_TEST_BODY, lang).format(crop=crop),
                                    "url": "/app/weather", "tag": "test", "severity": "info"})
    db.commit()
    return out


# --------------------------------------------------------------------------
# Spray log
# --------------------------------------------------------------------------

class SprayIn(BaseModel):
    product: str | None = Field(default=None, max_length=120)


@router.post("/farms/{farm_id}/sprays", status_code=201)
def log_spray(farm_id: int, body: SprayIn, request: Request, lang: str = "en", db: Session = Depends(get_db),
              kb: KB = Depends(get_kb)):
    farm = _writable_farm(db, farm_id, request)
    rate_limit(f"spray:{farm_id}", 20, 3600)
    now = clock.now()
    row = SprayLog(farm_id=farm.id, product=(body.product or "").strip() or None, sprayed_at=now)
    db.add(row)
    db.commit()
    check = None
    try:
        b = agroweather.bundle(farm.lat, farm.lon)
        # Hours judged on a copy from this morning are not a check of this spray.
        hours = [] if agroweather.outdated(b, now) else agromet.spray_hours(b, now, kb.agromet["spray"], horizon=1)
        if hours:
            h = hours[0]
            check = h | {"reasons_text": agromet.reason_text(h["reasons"], kb.agromet["words"], lang)
                         if h["reasons"] else None}
    except agroweather.AgroWeatherUnavailable:
        pass
    return {"id": row.id, "sprayed_at": now.isoformat(), "check": check}


# --------------------------------------------------------------------------
# Watering log
# --------------------------------------------------------------------------

class WateredIn(BaseModel):
    undo: bool = False


@router.post("/farms/{farm_id}/watered")
def log_watering(farm_id: int, body: WateredIn, request: Request, db: Session = Depends(get_db)):
    """The farmer watered this field today (or tapped that by mistake). The
    water balance counts from here, so nobody is told to do what they just did."""
    farm = _writable_farm(db, farm_id, request)
    rate_limit(f"watered:{farm_id}", 20, 3600)
    farm.irrigated_on = None if body.undo else clock.today()
    db.commit()
    return {"watered_on": farm.irrigated_on.isoformat() if farm.irrigated_on else None}


# --------------------------------------------------------------------------
# Email
# --------------------------------------------------------------------------

class ContactIn(BaseModel):
    email: str | None = Field(default=None, max_length=200)
    email_pref: str = "warnings"


def _proved_email(db: Session, farm: Farm) -> str | None:
    """The one address this field's mail may go to: its owner's, once proved.

    A field's email is where its warnings and summaries go, with the crop, the
    village and the disease in them. Typed freely here it was the one address
    in the app nobody had to prove, so a typo, or someone else's address, had
    a farmer's field reported to a stranger and the app sending mail on
    anyone's say-so. The address is proved once, on the account (POST
    /api/auth/me/email), and a field can only use that one."""
    owner = db.get(User, farm.user_id) if farm.user_id else None
    return owner.email if owner is not None else None


def _contact(db: Session, farm: Farm) -> dict:
    phones = len(notify.subscriptions(db, farm.id))
    # The preference that will actually be applied, not the one this screen
    # last sent: they differed once a farmer had an account-wide choice (an
    # unsubscribe link, the profile), and the screen said "Saved" over a
    # setting that did nothing.
    return {"email": farm.email, "email_pref": notify.email_pref_for(db, farm), "phones": phones,
            "account_email": _proved_email(db, farm),
            "email_delivery": "live" if EMAIL_BACKEND == "smtp" else "outbox"}


@router.get("/farms/{farm_id}/contact")
def get_contact(farm_id: int, request: Request, db: Session = Depends(get_db)):
    """The farmer's own settings, so not an officer's to read: the router lets
    in anyone who may open the field, and this is the farmer's email address."""
    me = auth.current_user(request, db) if config.AUTH_ENFORCE else None
    if me is not None and me.role == "expert":
        raise HTTPException(404, "farm not found")
    return _contact(db, _farm(db, farm_id))


@router.put("/farms/{farm_id}/contact")
def put_contact(farm_id: int, body: ContactIn, request: Request, db: Session = Depends(get_db)):
    farm = _writable_farm(db, farm_id, request)
    email = (body.email or "").strip() or None
    if email and not valid_address(email):
        raise HTTPException(422, {"code": "email_invalid", "message": "that does not look like an email address"})
    if email:
        proved = _proved_email(db, farm)
        if proved is None or email.lower() != proved.lower():
            raise HTTPException(409, {"code": "email_unproved",
                                      "message": "confirm this address on your account first"})
        email = proved
    if body.email_pref not in EMAIL_PREFS:
        raise HTTPException(422, f"email_pref must be one of {EMAIL_PREFS}")
    if email != farm.email:
        farm.email_token = None  # a new address gets a new unsubscribe secret
    farm.email, farm.email_pref = email, body.email_pref
    # Which emails is a choice the person makes once, for all their fields
    # (notify.email_pref_for reads the account first). Written to the field
    # only, it was overruled by the account's older choice — an unsubscribe,
    # or the profile — while this screen said it was saved.
    if farm.user_id:
        user = db.get(User, farm.user_id)
        if user is not None:
            user.email_pref = body.email_pref
    notify.ensure_token(farm)
    db.commit()
    return _contact(db, farm)


@router.post("/farms/{farm_id}/email/test")
def email_test(farm_id: int, request: Request, db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    farm = _writable_farm(db, farm_id, request)
    if not farm.email:
        raise HTTPException(409, {"code": "email_missing", "message": "add an email address first"})
    _sends_allowed(request, "email-test", farm_id, per_field=5, per_account=10)
    try:
        b = agroweather.bundle(farm.lat, farm.lon)
    except agroweather.AgroWeatherUnavailable:
        b = None
    status, err = notify.email_test(db, kb, farm, b, clock.now())
    db.commit()
    if status == "failed":
        # Why the mail server refused is for whoever runs the server, not the
        # farmer: it can name hosts and accounts, and it is English either way.
        log.warning("test email to farm %s not sent: %s", farm_id, err)
        raise HTTPException(502, {"code": "email_not_sent", "message": "email not sent"})
    return {"status": status}


@router.post("/farms/{farm_id}/email/summary")
def email_summary(farm_id: int, request: Request, db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    farm = _writable_farm(db, farm_id, request)
    if not farm.email:
        raise HTTPException(409, {"code": "email_missing", "message": "add an email address first"})
    _sends_allowed(request, "email-summary", farm_id, per_field=5, per_account=10)
    status = notify.email_digest(db, kb, farm, _bundle(farm), clock.now(), manual=True)
    db.commit()
    if status == "failed":
        raise HTTPException(502, {"code": "email_not_sent", "message": "email not sent"})
    return {"status": status}


UNSUB_PAGE = """<!doctype html><html lang="{lang}"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>AnnRakshak</title><body style="font-family:system-ui,sans-serif;background:#f7f3ec;color:#2b1d12;padding:32px">
<div style="max-width:420px;margin:auto;background:#fff;border-radius:16px;padding:24px;border:1px solid #e6dfd3">
<p style="font-size:18px;font-weight:600;color:#1f3d2b">AnnRakshak</p><p style="font-size:17px">{msg}</p>{form}</div></body></html>"""
UNSUB_FORM = """<form method="post" action="/api/email/unsubscribe?token={token}"><button type="submit"
style="width:100%;min-height:52px;border:0;border-radius:14px;background:#b3261e;color:#fff;font-size:18px;font-weight:600">
{button}</button></form>"""

UNSUB_TEXT = {
    "ask": {"en": "Stop all AnnRakshak emails about your fields? Warnings in the app keep coming.",
            "hi": "अपने खेतों के बारे में AnnRakshak के सभी ईमेल बंद करें? ऐप में चेतावनियाँ आती रहेंगी।",
            "mr": "तुमच्या शेतांबद्दलचे AnnRakshak चे सर्व ईमेल बंद करायचे? ॲपमधील इशारे येत राहतील."},
    "button": {"en": "Stop emails", "hi": "ईमेल बंद करें", "mr": "ईमेल बंद करा"},
    "done": {"en": "You will not get AnnRakshak emails any more. You can turn them on again in the app, under Alerts.",
             "hi": "अब आपको AnnRakshak के ईमेल नहीं मिलेंगे। ऐप के 'अलर्ट' में इन्हें फिर से चालू कर सकते हैं।",
             "mr": "आता तुम्हाला AnnRakshak चे ईमेल येणार नाहीत. ॲपमधील 'सूचना' भागात ते पुन्हा सुरू करू शकता."},
    "expired": {"en": "This link has expired or was already used. You can change emails in the app, under Alerts.",
                "hi": "यह लिंक पुराना हो गया है या पहले ही इस्तेमाल हो चुका है। ईमेल की सेटिंग ऐप के 'अलर्ट' "
                      "में बदलें।",
                "mr": "ही लिंक जुनी झाली आहे किंवा आधीच वापरली गेली आहे. ईमेलची सेटिंग ॲपमधील 'सूचना' भागात बदला."},
}
"""The unsubscribe page, in the farm's own language (the eight machine-translated
ones through tr(), like every email it is reached from)."""


def _by_token(token: str, db: Session) -> Farm | None:
    return db.scalar(select(Farm).where(Farm.email_token == token)) if token and len(token) >= 16 else None


def _unsub_page(lang: str, key: str, form: str = "") -> str:
    lang = lang or "en"
    return UNSUB_PAGE.format(lang=html.escape(lang), msg=html.escape(tr(UNSUB_TEXT[key], lang)), form=form)


@router.get("/email/unsubscribe", response_class=HTMLResponse)
def unsubscribe_link(token: str = "", db: Session = Depends(get_db)):
    """The link in an email asks first, and changes nothing.

    It used to unsubscribe on the GET itself, and mail scanners -- Outlook's Safe
    Links and the like -- open every link in a message before the person does:
    a farmer's outbreak warnings were switched off by their own mailbox. Mail
    programs that offer "unsubscribe" themselves use the POST below (RFC 8058),
    which is why it still acts in one step."""
    farm = _by_token(token, db)
    if farm is None:
        return _unsub_page("en", "expired")
    lang = farm.lang or "en"
    form = UNSUB_FORM.format(token=quote(farm.email_token, safe=""),
                             button=html.escape(tr(UNSUB_TEXT["button"], lang)))
    return _unsub_page(lang, "ask", form)


@router.post("/email/unsubscribe", response_class=HTMLResponse)
def unsubscribe_one_click(token: str = "", db: Session = Depends(get_db)):
    farm = _by_token(token, db)
    if farm is None:
        return _unsub_page("en", "expired")
    # One link, every field. The person clicking it is saying they do not want
    # mail, not that they do not want mail about one plot.
    farm.email_pref = "off"
    if farm.user_id:
        user = db.get(User, farm.user_id)
        if user is not None:
            user.email_pref = "off"
    db.commit()
    return _unsub_page(farm.lang or "en", "done")


# --------------------------------------------------------------------------
# Ops
# --------------------------------------------------------------------------

@router.post("/officials/watch/run",
             dependencies=[Depends(auth.require("expert")), Depends(auth.require_verified),
                           Depends(auth.require_supervisor), Depends(auth.refuse_demo)])
async def watch_run():
    """One sweep now. Refused while another is running, here or on another
    container: two at once would each send the same alert. Refused too while
    Redis, which holds that lock, is not answering, and then it says so: that
    is no sweep at all, not one already on its way."""
    try:
        return await run_in_threadpool(watch.sweep)
    except watch.SweepBusy:
        raise HTTPException(409, "a sweep is already running; its alerts are on their way") from None
    except watch.SweepUnreachable:
        raise HTTPException(503, "the shared lock is unreachable; no sweep will run until Redis answers",
                            headers={"Retry-After": str(cache.RETRY_AFTER_S)}) from None
