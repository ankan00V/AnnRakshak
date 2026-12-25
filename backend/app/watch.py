# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The background watcher: every WATCH_MINUTES, for every farm —

  1. hour-by-hour agro-weather (one batched fetch per grid cell, cached);
  2. the weather rules for this crop at this stage (app.engine.agromet) ->
     new notices, one per farm, rule and day (unique constraint, not a SELECT race);
  3. the crop's pest and disease risk rules (services.run_risk) -> alerts;
  4. delivery: in-app at once, phone, email and SMS per app.notify's policy;
  5. the 6 am summary email, one per inbox, for fields with a crop in them.

One failing farm never stops the sweep. Any number of API containers may run
the watcher: a lease in Redis lets one of them sweep, and a lock keeps a sweep
started by hand from running beside the scheduled one. Notices are deduplicated
by constraint, but two sweeps at once could each push the same notice, so both
fail closed: with Redis configured and not answering, nobody sweeps.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import auth, cache, metrics, notify, polygons, services
from app.config import WATCH_MINUTES
from app.db import SessionLocal
from app.engine import agromet, agroweather, satellite
from app.kb import KB, get_kb
from app.models import Alert, Farm, Notice
from app import clock

log = logging.getLogger("annrakshak.watch")

WENT = ("sent", "outbox")
"""Send statuses that count as delivered; a 'failed' is tried again later."""


def issue_notices(db: Session, kb: KB, farm: Farm, bundle: dict | None, now: datetime,
                  extra: list[dict] | None = None, *, standing: bool = True) -> list[Notice]:
    """New notices for this field, once each.

    A field with no crop in it (harvested, fallow, past its season) hears only
    what is about the people and the produce on it — lightning, a cloudburst,
    a heat that fells a man at noon — never about a crop that is not there."""
    stage, _ = kb.stage_of(farm, now.date())
    # No warning from a forecast saved hours ago: after an outage the bundle
    # is the last one that answered, and "thunderstorm tomorrow 15:00" from a
    # three-day-old run is a warning about a day that has already happened.
    if bundle and agroweather.outdated(bundle, now):
        bundle = None
    advs = agromet.evaluate(bundle, kb.agromet, farm.crop, stage, now,
                            sprays=notify.recent_sprays(db, farm, now),
                            needs_spray=notify.needs_spray(db, farm),
                            irrigation=farm.irrigation,
                            irrigated_on=farm.irrigated_on) if bundle else []
    advs += extra or []
    if not standing:
        advs = [a for a in advs if a["rule"] in agromet.NO_CROP_RULES]
    have = set(db.scalars(select(Notice.dedupe_key).where(Notice.farm_id == farm.id)).all())
    new = []
    for a in advs:
        if not a["notify"] or a["key"] in have or _said_this_week(db, farm, a["rule"], bundle, kb, now):
            continue
        n = Notice(farm_id=farm.id, rule=a["rule"], severity=a["severity"], category=a["category"],
                   dedupe_key=a["key"], values=a["values"], valid_until=datetime.fromisoformat(a["valid_until"]),
                   created_at=now)
        try:
            with db.begin_nested():
                db.add(n)
            new.append(n)
        except IntegrityError:  # another watcher got there first
            pass
    return new


def _said_this_week(db: Session, farm: Farm, rule: str, bundle: dict | None, kb: KB, now: datetime) -> bool:
    """Whether this dry spell was already spoken of in the last seven days.

    The spell is named by its last wet day, and once that day is over a week
    old by this week's Monday, so its name changes though no rain has come and
    the same advice went out two mornings running."""
    if rule not in ("irrigate", "dry_spell"):
        return False
    said = db.scalar(select(func.max(Notice.created_at)).where(
        Notice.farm_id == farm.id, Notice.rule == rule, Notice.created_at > now - timedelta(days=7)))
    if said is None:
        return False
    watered = agromet.last_watered(bundle, now.date(), kb.agromet["thresholds"], farm.irrigated_on) if bundle else None
    return watered is None or watered <= said.date()


def satellite_summary(db: Session, kb: KB, farm: Farm, now: datetime) -> dict:
    stage, _ = kb.stage_of(farm, now.date())
    polyid = polygons.ensure(db, farm)
    if not polyid:
        return {"available": False, "reason": "not configured"}
    return satellite.summarize(satellite.ndvi_series(polyid, now.date()), farm.crop, stage, now.date())

def farm_cycle(db: Session, kb: KB, farm: Farm, now: datetime, fetch=agroweather.bundle) -> dict:
    out = Counter()
    try:
        bundle = fetch(farm.lat, farm.lon)
    except agroweather.AgroWeatherUnavailable:
        out["no_weather"] += 1
        bundle = None
    fresh = bundle is not None and not agroweather.outdated(bundle, now)
    standing = services.crop_standing(db, kb, farm, now.date())
    sat_summary = None
    if standing and satellite.configured():
        try:
            sat_summary = satellite_summary(db, kb, farm, now)
        except satellite.SatelliteUnavailable as e:
            log.info("watch: satellite for farm %s: %s", farm.id, e)
    sat = satellite.evaluate(sat_summary, now) if sat_summary else None
    out["satellite"] += sat is not None
    new = issue_notices(db, kb, farm, bundle, now, [sat] if sat else [], standing=standing)
    out["notices"] += len(new)
    before = set(db.scalars(select(Alert.id).where(Alert.farm_id == farm.id)).all())
    services.run_risk(db, kb, farm, now.date(),
                      satellite=services.satellite_drop(sat_summary))
    new_alerts = db.scalars(select(Alert).where(Alert.farm_id == farm.id, Alert.id.not_in(list(before) or [0]))).all()
    out["alerts"] += len(new_alerts)
    notify.publish_new(kb, farm, new, list(new_alerts), now)
    out["pushed"] += notify.deliver_push(db, kb, farm, now)
    # The day-4 check on a treatment that was advised. Without this it was only
    # ever made by a farmer who happened to open the app on the right day.
    out["followups"] += notify.followup_reminders(db, kb, farm, now)
    # The same warnings and the same question, by SMS, for the farmer whose
    # phone runs no app. After the reminder, so both channels ask on one pass.
    out["sms"] += notify.sms_alerts(db, kb, farm, now)
    if farm.email:
        # Not only when the weather came: an officer's advisory or a high-risk
        # alert is not about this morning's forecast, and an Open-Meteo rate
        # limit must not keep it out of the farmer's inbox.
        if notify.email_alerts(db, kb, farm, bundle, now) in WENT:
            out["alert_emails"] += 1
        # Nor a summary of "now" and today's spray window from an old copy.
        if fresh and notify.digest_due(now) and notify.email_pref_for(db, farm) != "off":
            # One summary per inbox: the first standing field sends it, and
            # the farmer's other standing fields ride in it.
            others = notify.digest_lead(db, kb, farm, now.date())
            if others is not None and notify.email_digest(
                    db, kb, farm, bundle, now, others=[(f, b) for f in others if (b := _weather(fetch, f))
                                                        and not agroweather.outdated(b, now)]) in WENT:
                out["digests"] += 1
    db.commit()
    return out


def _weather(fetch, farm: Farm) -> dict | None:
    """Another field's weather for the shared summary, or None if it has none."""
    try:
        return fetch(farm.lat, farm.lon)
    except agroweather.AgroWeatherUnavailable:
        return None


def cycle(db: Session | None = None, kb: KB | None = None, now: datetime | None = None,
          fetch=agroweather.bundle) -> dict:
    own = db is None
    db = db or SessionLocal()
    kb = kb or get_kb()
    now = now or clock.now()
    stats = Counter()
    try:
        # Alerts nobody answered in time close first, so nothing below reminds
        # a farmer about a warning from last week.
        stats["alerts_expired"] = services.expire_stale_alerts(db, today=now.date())
        farms = db.scalars(select(Farm)).all()
        if fetch is agroweather.bundle:
            agroweather.prefetch([(f.lat, f.lon) for f in farms])
        for farm in farms:
            try:
                stats.update(farm_cycle(db, kb, farm, now, fetch))
            except Exception:  # noqa: BLE001  one bad farm must not stop the sweep
                db.rollback()
                stats["errors"] += 1
                log.exception("watch: farm %s failed", farm.id)
        stats["farms"] = len(farms)

        # A case whose officer let the clock run out moves to the next eligible
        # desk. Both sides of the demo line, each on its own: a demo case is
        # never handed to an officer who reviews real farmers.
        for demo in (False, True):
            try:
                swept = services.sweep_overdue_cases(db, demo=demo, kb=kb, now=now)
                stats["cases_handed_on"] += swept["moved"]
                stats["cases_nobody_else_can_take"] += swept["stayed"]
            except Exception:  # noqa: BLE001  the weather sweep must still finish
                db.rollback()
                stats["errors"] += 1
                log.exception("watch: case sweep (demo=%s) failed", demo)

        # Spent one-time codes and finished sessions. Neither table was ever
        # pruned, and the codes hold the address each one was sent to.
        try:
            stats.update(auth.forget_spent_codes_and_dead_sessions(db, now))
        except Exception:  # noqa: BLE001  housekeeping must not stop the weather
            db.rollback()
            stats["errors"] += 1
            log.exception("watch: retention sweep failed")

        # The squares at the satellite provider that no field uses any more and
        # that it did not delete when it was first asked.
        try:
            stats["polygons_deleted"] += polygons.delete_due(db)
        except Exception:  # noqa: BLE001
            db.rollback()
            stats["errors"] += 1
            log.exception("watch: field polygons not deleted")
    finally:
        if own:
            db.close()
    return dict(stats) | {"at": now.isoformat()}


SWEEP_LOCK = "watch-sweep"
LEASE_S = WATCH_MINUTES * 60 + 120
"""Outlives a sweep interval, so the leader keeps the lease; if the leader dies
another container takes over once it lapses."""


class SweepBusy(RuntimeError):
    """A sweep is already running somewhere in this deployment."""


class SweepUnreachable(RuntimeError):
    """Redis holds the sweep lock and is not answering, so nobody can say
    whether a sweep is running, and none may start until it answers."""


def sweep() -> dict:
    """One cycle, never two at once: the scheduled sweep and the supervisor's
    "run now" take the same lock. The lock lapses with the lease if the process
    holding it dies mid-sweep."""
    token = cache.acquire(SWEEP_LOCK, LEASE_S)
    if token is None:
        # No lock either way, for different reasons. A supervisor told "one is
        # already running, its alerts are on their way" while Redis was down
        # waited for alerts that nothing was going to send.
        if cache.coordinated() and cache.client() is None:
            raise SweepUnreachable("the shared lock is unreachable")
        raise SweepBusy("a sweep is already running")
    started = time.monotonic()
    try:
        stats = cycle()
    except Exception:
        metrics.WATCH_FAILURES.inc()
        raise
    finally:
        cache.release(SWEEP_LOCK, token)
    # A watcher that stopped sweeping is silent by nature: no alert is also
    # what a quiet week looks like. The last success, as a time a monitor can
    # compare with now, is what tells the two apart.
    metrics.WATCH_LAST_SUCCESS.set(time.time())
    metrics.WATCH_DURATION.set(time.monotonic() - started)
    if stats.get("errors"):
        metrics.WATCH_ERRORS.inc(stats["errors"])
    return stats


async def run_forever() -> None:
    """Started by the app's lifespan. First sweep shortly after start-up."""
    from starlette.concurrency import run_in_threadpool  # noqa: PLC0415

    await asyncio.sleep(10)
    while True:
        try:
            # Many API instances, one watcher.
            if cache.leader("watch", LEASE_S):
                stats = await run_in_threadpool(sweep)
                log.info("watch: %s", stats)
        except SweepBusy:
            log.info("watch: a sweep started by hand is still running; next interval")
        except SweepUnreachable:
            log.warning("watch: redis stopped answering before the sweep could start; next interval")
        except Exception:  # noqa: BLE001
            log.exception("watch: sweep failed")
        await asyncio.sleep(timedelta(minutes=WATCH_MINUTES).total_seconds())
