# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Surveillance for agriculture officials: where problems are, how the system is
performing in the field, what the weather is doing to risk — and the two levers
the office actually pulls: sweep the risk rules, and route the case backlog.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, load_only

from app import auth, cache, config, geo, notify, office, redecide, services, talk
from app.limits import limit, refund, reserve
from app.db import get_db
from app.engine import vision
from app.engine.gate import short_of_target
from app.kb import KB, get_kb, tr
from app.models import (Advisory, Alert, Case, Confirmation, Diagnosis, ExpertProfile, Farm, FollowUp, Problem,
                        User)
from app import clock

log = logging.getLogger("annrakshak.officials")
router = APIRouter(prefix="/api/officials", tags=["officials"],
                   dependencies=[Depends(auth.require("expert")), Depends(auth.require_verified)])


def _first_readings(diags) -> list:
    """One reading per problem: the first the model made, which is what the
    farmer was told.

    A photo a farmer attached to an escalation had no model reading at all
    (model_version "none"), and earlier passes of app.redecide added a reading
    per problem each time they ran. Counted as they were, both swelled "photo
    diagnoses", and a re-read that found the model now confident was counted
    as a farmer "advised directly" although nobody was advised."""
    first: dict[int, object] = {}
    for d in sorted(diags, key=lambda d: d.id):
        if d.model_version != "none":
            first.setdefault(d.problem_id, d)
    return list(first.values())


@router.get("/summary")
def summary(request: Request, lang: str = "en", db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    # Every other endpoint here splits the demo farms from the real ones; this
    # one read both and summed them, so the dashboard's headline counted demo
    # cases a district does not have while the queue beside it, correctly
    # filtered, showed fewer. One side of the line at a time.
    demo = _demo(request, db)
    farms = db.scalars(select(Farm).where(Farm.is_demo.is_(demo))).all()
    problems = db.scalars(select(Problem).join(Farm, Farm.id == Problem.farm_id)
                          .where(Farm.is_demo.is_(demo))).all()

    def on_this_side(model, *options):
        """Rows belonging to the farms this dashboard is about, filtered by the
        database rather than by reading every row of the table into Python."""
        q = (select(model).join(Problem, Problem.id == model.problem_id)
             .join(Farm, Farm.id == Problem.farm_id).where(Farm.is_demo.is_(demo)))
        return db.scalars(q.options(*options) if options else q).all()

    # Only the columns this summary counts. Diagnosis.topk and Alert.reason /
    # tasks are JSON blobs, and parsing seven hundred of them to count their
    # outcomes was most of the two seconds this endpoint used to take.
    diags = _first_readings(on_this_side(Diagnosis, load_only(Diagnosis.id, Diagnosis.problem_id,
                                                              Diagnosis.gate_outcome, Diagnosis.gate_reason,
                                                              Diagnosis.model_version)))
    cases = on_this_side(Case)
    confs = on_this_side(Confirmation)
    every_alert = db.scalars(select(Alert).join(Farm, Farm.id == Alert.farm_id)
                             .where(Farm.is_demo.is_(demo))
                             .options(load_only(Alert.farm_id, Alert.level, Alert.outcome,
                                                Alert.trigger, Alert.issued_on, Alert.target,
                                                Alert.season_no, Alert.still_on))).all()
    # The risk engine's warnings and the office's own broadcasts are two
    # different things to count: one is evidence, the other is the office
    # speaking. Mixed, every advisory sent raised "risk alerts issued".
    alerts = [a for a in every_alert if a.trigger not in office.OFFICE_TRIGGERS]
    broadcasts = [a for a in every_alert if a.trigger in office.OFFICE_TRIGGERS]
    advised = {a.problem_id for a in on_this_side(Advisory)}
    confirmed_problems = {c.problem_id for c in confs}

    gate_outcomes = Counter(d.gate_outcome for d in diags)
    reasons = Counter(d.gate_reason for d in diags if d.gate_outcome == "escalate")
    # A request for a new photo is an answer to the farmer, not a judgement
    # of the model: it stays out of the model's field accuracy.
    judged = [c for c in confs if c.final_label != services.NEW_PHOTO_VERDICT]
    verdicts = Counter(c.verdict for c in judged)
    n_conf = verdicts["confirmed"] + verdicts["corrected"]

    acc: dict[str, Counter] = defaultdict(Counter)
    for c in judged:
        if c.model_label:
            acc[c.model_label][c.verdict] += 1

    farm_by_id = {f.id: f for f in farms}
    by_district: dict[str, Counter] = defaultdict(Counter)
    for f in farms:
        by_district[f.district]["farms"] += 1
    targets: dict[str, Counter] = defaultdict(Counter)
    for p in problems:
        if not p.target or p.target.endswith("_healthy"):
            continue
        d = farm_by_id[p.farm_id].district
        if p.id in confirmed_problems:
            by_district[d]["confirmed"] += 1
            targets[p.target]["confirmed"] += 1
        elif p.id in advised:
            by_district[d]["suspected"] += 1
            targets[p.target]["suspected"] += 1
    for c in cases:
        if c.status == "open":
            p = db.get(Problem, c.problem_id)
            by_district[farm_by_id[p.farm_id].district]["open_cases"] += 1
    # Counted as the map counts them (services.unanswered): this week's, on this
    # season's crop, with no answer yet, whether still open or closed by itself.
    week_ago = clock.today() - timedelta(days=7)
    for a in alerts:
        farm = farm_by_id[a.farm_id]
        if (a.level == "high" and a.outcome in (None, "snoozed", services.ALERT_EXPIRED)
                and (a.still_on or a.issued_on) >= week_ago and farm.status == "growing" and a.season_no == farm.season_no):
            by_district[farm.district]["active_high_alerts"] += 1

    answered = [a for a in alerts if a.outcome in ("nothing_found", "found")]
    heard = [a for a in broadcasts if a.outcome in ("nothing_found", "found")]
    # How often an officer agrees with advice the model gave on its own — the
    # random sample (services.maybe_audit), so it measures the model as
    # farmers meet it, not only what it was unsure of.
    audit_cases = {c.id for c in cases if c.reason == services.AI_AUDIT}
    audited = Counter(c.verdict for c in confs if c.case_id in audit_cases)
    n_audit = audited["confirmed"] + audited["corrected"]
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "includes_demo_data": demo,
        "model": vision.model_status(),
        "totals": {
            # Fields with a crop in the ground. A harvested one is still the
            # farmer's field, but it is not something a district is watching
            # this week, and counting it made the number mean nothing.
            "farms": sum(f.status == "growing" for f in farms),
            "farms_registered": len(farms),
            "diagnoses": len(diags),
            "open_cases": sum(c.status == "open" for c in cases),
            # A case with a sample out at a plant clinic is in neither of the
            # other two counts: it has been looked at and is not answered. Left
            # out it would simply go missing from the district's arithmetic.
            "awaiting_lab": sum(c.status == "pending_lab" for c in cases),
            "resolved_cases": sum(c.status == "resolved" for c in cases),
            "confirmed": verdicts["confirmed"],
            "corrected": verdicts["corrected"],
            "field_accuracy": round(verdicts["confirmed"] / n_conf, 3) if n_conf else None,
            "alerts_issued": len(alerts),
            "alerts_answered": len(answered),
            "alerts_found": sum(a.outcome == "found" for a in answered),
            "referred_to_lab": sum(c.referred_to_lab for c in confs),
            "advisories_sent": len(broadcasts),
            "advisories_answered": len(heard),
            "advisories_found": sum(a.outcome == "found" for a in heard),
        },
        "audit": {
            "waiting": sum(1 for c in cases if c.id in audit_cases and c.status == "open"),
            "reviewed": n_audit, "agreed": audited["confirmed"], "corrected": audited["corrected"],
            "agreement": round(audited["confirmed"] / n_audit, 3) if n_audit else None,
            "rate": config.AI_AUDIT_RATE, "rate_unproven": config.AI_AUDIT_RATE_UNPROVEN,
        },
        "gate_outcomes": dict(gate_outcomes),
        "escalation_reasons": dict(reasons),
        "alerts_by_trigger": dict(Counter(a.trigger for a in alerts)),
        "by_district": sorted(
            [{"district": d, **{k: v.get(k, 0) for k in
              ("farms", "confirmed", "suspected", "open_cases", "active_high_alerts")}}
             for d, v in by_district.items()],
            key=lambda r: (-r["confirmed"], -r["suspected"], r["district"]),
        ),
        "top_targets": sorted(
            [{"target": t, "name": tr(kb.targets[t]["names"], lang), "crop": kb.targets[t]["crop"],
              "confirmed": v["confirmed"], "suspected": v["suspected"]}
             for t, v in targets.items() if t in kb.targets],
            key=lambda r: (-r["confirmed"], -r["suspected"]),
        ),
        "accuracy_by_label": sorted(
            [{"model_label": t, "name": tr(kb.targets[t]["names"], lang) if t in kb.targets else t,
              "confirmed": v["confirmed"], "corrected": v["corrected"]} for t, v in acc.items()],
            key=lambda r: -(r["confirmed"] + r["corrected"]),
        ),
    }


PIN_GRID_DEG = 0.01
"""How finely a pin is placed for a field its viewer may not open: about a
kilometre. Enough to see the shape of an outbreak and where to send a scout;
not the one field in a small village, which with the crop beside it is close
to naming the farmer the map deliberately leaves unnamed."""


def _pin(farm: Farm, identify: bool) -> tuple[float, float]:
    """A field's position on the map: exact for a field the viewer may open,
    snapped to PIN_GRID_DEG for any other."""
    if identify:
        return farm.lat, farm.lon
    return (round(round(farm.lat / PIN_GRID_DEG) * PIN_GRID_DEG, 2),
            round(round(farm.lon / PIN_GRID_DEG) * PIN_GRID_DEG, 2))


@router.get("/hotspots")
def hotspots(request: Request, days: int = Query(45, ge=1, le=365), lang: str = "en",
             crop: str | None = None, target: str | None = None,
             db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """Where the problems are, narrowed the way an officer asks: one crop, one
    pest or disease, the last week or fortnight or season.

    Three kinds of pin, never mixed up: confirmed by an expert (the only ones
    that draw a spread ring), waiting for an expert, and advised by the model
    with nobody having looked. A field an expert called healthy is not a pin at
    all — it was drawn as a confirmed outbreak, ring and all, on the exact spot
    a person had said was fine — nor is one an expert asked for a clearer photo
    of, because nobody could tell from that photo what it has. "Something else"
    is its own kind, with no ring: nobody knows what it is, so nobody knows how
    it spreads."""
    # A pin carries a farmer's name and the coordinates of their field. The
    # demo line decides whose: a demo viewer sees the seeded farms, never a
    # real farmer, and a district officer is never shown a demo pin as a case.
    me = _me(request, db)
    demo = bool(me and me.is_demo)
    # The fields this viewer may open, read once for the whole map (the same
    # rule as auth.can_open_farm; None only with sign-in off).
    openable = auth.farm_ids_for(db, me)
    openable_set = set(openable or [])

    def may_open(farm_id: int) -> bool:
        return openable is None or farm_id in openable_set

    since = clock.now() - timedelta(days=days)
    confs = {c.problem_id: c for c in db.scalars(select(Confirmation)).all()}
    advised = {a.problem_id for a in db.scalars(select(Advisory)).all()}
    # An audit of the model's advice is not a farmer waiting on an expert: the
    # pin stays what it is, advice nobody has checked yet.
    open_case = {c.problem_id for c in db.scalars(
        select(Case).where(Case.status == "open", Case.reason != services.AI_AUDIT)).all()}
    q = (select(Problem).options(joinedload(Problem.farm))
         .join(Farm, Farm.id == Problem.farm_id)
         .where(Problem.opened_at >= since, Farm.is_demo.is_(demo),
                # A hotspot is where the disease is now. A problem
                # from a season that has since been closed is history,
                # and sending scouts to it wastes the scarcest thing
                # the district has.
                Problem.season_no == Farm.season_no))
    if crop:
        q = q.where(Farm.crop == crop)
    points = []
    for p in db.scalars(q).all():
        f = p.farm
        if p.id in confs:
            label = confs[p.id].final_label
            if label == services.OTHER_VERDICT:
                status, pin = "other", None
            elif label in services.SPECIAL_VERDICTS:
                continue   # healthy, or a clearer photo asked for: never "confirmed"
            else:
                status, pin = "confirmed", label
        elif p.id in open_case:
            status, pin = "awaiting_expert", p.target
        elif p.id in advised:
            status, pin = "suspected", p.target
        else:
            continue
        if target and pin != target:
            continue
        # A pin nobody can open is a picture, so it carries the field it stands
        # for — but only for someone who may open that field. For an officer the
        # map is the shape of an outbreak, not a list of their neighbours.
        identify = may_open(f.id)
        lat, lon = _pin(f, identify)
        points.append({
            "problem_id": p.id, "lat": lat, "lon": lon, "district": f.district, "crop": f.crop,
            "target": pin, "name": (tr(kb.targets[pin]["names"], lang) if pin in kb.targets
                                    else services.verdict_name(services.OTHER_VERDICT, lang)
                                    if status == "other" else None),
            "status": status, "on": p.opened_at.date().isoformat() if p.opened_at else None,
            "farm_id": f.id if identify else None,
            "farmer_name": f.farmer_name if identify else None,
        })
    # The alert layer of the same map: these carry a field's coordinates too,
    # so they follow the same line as the pins above.
    farms = {f.id: f for f in db.scalars(select(Farm).where(Farm.is_demo.is_(demo))).all()}
    aq = (select(Alert).join(Farm, Farm.id == Alert.farm_id)
          .where(services.unanswered(), Farm.is_demo.is_(demo),
                 # The risk engine's warnings, this season, on a crop still in
                 # the ground: an officer must not be sent to a field that was
                 # cut last week, nor to one the office merely broadcast to.
                 *office.signal(),
                 Alert.live_since(clock.today() - timedelta(days=min(days, 7)))))
    if crop:
        aq = aq.where(Farm.crop == crop)
    if target:
        aq = aq.where(Alert.target == target)
    alerts = [
        dict(zip(("lat", "lon"), _pin(farms[a.farm_id], may_open(a.farm_id))))
        | {"district": farms[a.farm_id].district, "crop": farms[a.farm_id].crop,
           "target": a.target, "name": tr(kb.targets[a.target]["names"], lang), "level": a.level,
           "trigger": a.trigger}
        for a in db.scalars(aq).all() if a.target in kb.targets
    ]
    return {"points": points, "active_alerts": alerts, "radius_km": services.SPREAD_RADIUS_KM,
            "days": days, "crop": crop, "target": target}

def _read_kb(name: str) -> dict:
    path = services.KB_DIR / name
    return json.loads(path.read_text()) if path.exists() else {}


def _join(older: list, newer: list) -> list:
    """Two [year, value] series as one, the newer source winning a shared year."""
    out = dict(map(tuple, older))
    out.update(map(tuple, newer))
    return [[y, v] for y, v in sorted(out.items())]


@router.get("/pesticides")
def pesticide_baseline(request: Request, db: Session = Depends(get_db), state: str | None = None):
    """State pesticide use, the baseline that 'more targeted pesticide use' is
    measured against, with the state's estimated demand and what is sprayed
    nationally.

    Two sources, one series: MoSPI ENVSTATS for 2014-15 to 2020-21 and the
    DPPQS Statistical Database, which MoSPI republishes, for 2021-22 on — the
    years both carry agree to the tonne, and DPPQS wins where they meet.

    Whose baseline: the state this officer works in, read off the districts
    they cover. It was pinned to Maharashtra, so every officer in the country
    was shown Maharashtra's tonnage as the number their work has to move.
    """
    state = state or next(iter(geo.states_of(_mine(request, db))), "Maharashtra")
    mospi, ppqs = _read_kb("mospi_pesticides.json"), _read_kb("ppqs_pesticides.json")
    if not mospi and not ppqs:
        return {"available": False}
    m_states, p_states = mospi.get("states", {}), ppqs.get("states", {})
    names = set(m_states) | set(p_states)
    chem = {n: _join(m_states.get(n, {}).get("chemical", []), p_states.get(n, {}).get("chemical", []))
            for n in names}
    bio = {n: _join(m_states.get(n, {}).get("bio", []), p_states.get(n, {}).get("bio", [])) for n in names}

    # India's total for a year: DPPQS's own where it publishes one, else the
    # sum of the states MoSPI reports.
    summed: dict[str, float] = defaultdict(float)
    for n in m_states:
        for year, v in m_states[n].get("chemical", []):
            summed[year] += v
    india = _join(sorted(summed.items()), ppqs.get("national", {}).get("chemical", []))
    india_by_year = dict(map(tuple, india))

    mine = chem.get(state, [])
    latest = mine[-1] if mine else None
    # Ranked among the states that reported the same year: a state that did
    # not report is not a state that used nothing.
    ranking = sorted(((n, dict(map(tuple, s)).get(latest[0])) for n, s in chem.items() if latest),
                     key=lambda kv: -(kv[1] or 0))
    ranking = [(n, v) for n, v in ranking if v is not None]

    p_mine = p_states.get(state, {})
    partial = set(ppqs.get("partial_years", {}).get("by_pesticide", []))
    groups = ppqs.get("national", {}).get("by_group", {})

    def complete(series: list) -> list:
        return [[y, v] for y, v in series if y not in partial]

    sprayed = []
    for gid, series in groups.items():
        full = complete(series)
        if len(full) >= 2 and gid in ("i", "f", "h", "bp"):
            first, last = full[0], full[-1]
            sprayed.append({"id": gid, "name": ppqs["groups"].get(gid, gid), "series": full,
                            "change_pct": round(100 * (last[1] - first[1]) / first[1]) if first[1] else None})
    top = sorted(
        ({"name": x["name"], "group": ppqs["groups"].get(x["group"], x["group"]), "series": complete(x["series"])}
         for x in ppqs.get("pesticides", []) if x["group"] in ("i", "f", "h") and complete(x["series"])),
        key=lambda x: -x["series"][-1][1],
    )[:6]

    return {
        "available": True,
        "state": state,
        "source": ppqs.get("_source") or mospi.get("_source", ""),
        "earlier_source": mospi.get("_source") if ppqs else None,
        "unit_note": "Tonnes, technical grade or formulation, as the states report them.",
        "fetched": ppqs.get("_fetched"),
        "chemical": mine,
        "bio": bio.get(state, []),
        "india_chemical": india,
        "latest_share_pct": round(100 * latest[1] / india_by_year[latest[0]], 1)
        if latest and india_by_year.get(latest[0]) else None,
        "rank": next((i + 1 for i, (n, _) in enumerate(ranking) if n == state), None),
        "states_ranked": len(ranking),
        "demand": {
            "chemical": p_mine.get("demand_chemical", []),
            "bio": p_mine.get("demand_bio", []),
            "projected": p_mine.get("projected"),
            "unit": "tonnes of formulation (estimated)",
            "note": "Demand is counted in formulation and use partly in technical grade, so the two are not "
                    "compared.",
        } if p_mine else None,
        "sprayed": {
            "groups": sprayed,
            "top": top,
            "note": "Indigenous pesticides only, all India; 2025-26 is left out because only 16 States/UTs "
                    "had reported it.",
        } if sprayed else None,
    }


@router.get("/outlook")
def risk_outlook(request: Request, lang: str = "en",
                 db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """Where each pest/disease is building, for planning preventive action:
    open alerts from the last 7 days grouped by target, on the caller's side of
    the demo line."""
    demo = _demo(request, db)
    since = clock.today() - timedelta(days=7)
    farms = {f.id: f for f in db.scalars(select(Farm).where(Farm.is_demo.is_(demo))).all()}
    groups: dict[str, dict] = {}
    for a in db.scalars(select(Alert).join(Farm, Farm.id == Alert.farm_id)
                        .where(Alert.live_since(since), Farm.is_demo.is_(demo),
                               # What is standing in the district this week, not what
                               # was standing before the harvest — and the risk
                               # engine's reading, not the office's own broadcasts.
                               Alert.season_no == Farm.season_no,
                               Farm.status == "growing",
                               Alert.trigger.not_in(office.OFFICE_TRIGGERS))).all():
        g = groups.setdefault(a.target, {
            "target": a.target, "name": tr(kb.targets[a.target]["names"], lang),
            "crop": kb.targets[a.target]["crop"], "farms": set(), "districts": set(),
            "high": 0, "triggers": Counter(), "found": 0, "inspected": 0,
        })
        if a.outcome not in ("nothing_found", "withdrawn"):
            # A farm that went and looked and found it clean is not one where
            # it is building; it still counts as inspected, below.
            g["farms"].add(a.farm_id)
            g["districts"].add(farms[a.farm_id].district)
            g["high"] += a.level == "high"
        g["triggers"][a.trigger] += 1
        if a.outcome in ("found", "nothing_found"):
            g["inspected"] += 1
            g["found"] += a.outcome == "found"
    rows = []
    for g in groups.values():
        if not g["farms"]:
            continue
        # What to stock: ICAR biocontrols/varieties/lures for this target. Some
        # (NRRI Tricho-cards) need a 45-day indent, so the outlook is when to
        # order. The same list as the indent: a product the farmer's spray
        # check refuses on this crop is shown withheld, not "order ahead".
        inputs, withheld = office.stock_for(kb, g["target"], lang)
        rows.append({**g, "farms": len(g["farms"]), "districts": sorted(g["districts"]),
                     "triggers": dict(g["triggers"]), "icar_inputs": inputs, "icar_withheld": withheld})
    return sorted(rows, key=lambda r: (-r["high"], -r["farms"]))


@router.get("/kcc")
def kcc(month: int | None = None, kb: KB = Depends(get_kb)):
    """When and where farmers call the Kisan Call Centre about each pest group —
    an independent check on the risk calendar, and where to expect calls."""
    data = services.kcc_signals()
    if not data:
        return {"available": False}
    m = month or clock.today().month
    groups = []
    for g in data["groups"]:
        names = [tr(kb.targets[t]["names"], "en") for t in g["targets"] if t in kb.targets]
        groups.append({k: g[k] for k in ("id", "crop", "label", "calls", "month_share", "peak_months", "by_year")}
                      | {"targets": g["targets"], "target_names": names, "top_districts": g["top_districts"][:5],
                         "expected_this_month": round(g["calls"] * g["month_share"][str(m)]
                                                      / max(1, data["years"][1] - data["years"][0] + 1))})
    groups.sort(key=lambda g: -g["expected_this_month"])
    return {"available": True, "month": m, "note": data["_note"], "source": data["source"], "years": data["years"],
            "coverage": data["coverage"], "groups": groups}


@router.get("/model")
def model_card():
    """Test-set report of the deployed model, straight from ml/artifacts/meta.json.

    The card used to pass on only the 126 ICAR photos — rice and maize — and
    headline them as the model's score, while every cotton and soybean figure
    sat unread in the same file. "measured" is what ml/evaluate.py wrote: per
    crop, on test photos no bar was chosen on, with the count and a 95%
    interval behind each rate. The photo screens' state is passed on too: a
    model serving without them sends every photo to an expert, and an officer
    should see why the queue filled up."""
    status = vision.model_status()
    meta_path = vision.ARTIFACTS / "meta.json"
    if status["is_stub"] or not meta_path.exists():
        return {"is_stub": True, "model_version": status["model_version"]}
    meta = json.loads(meta_path.read_text())
    keep = ("model_version", "backbone", "head", "img_size", "classes", "temperature", "trained_at",
            "dataset", "split", "test", "gate_on_test", "benchmark", "benchmark_note", "quick")
    measured = meta.get("measured")
    if measured:  # per class is for the training machine; the card names the classes still
        # learning and those answered on their own that fell short on the test photos
        short = measured.get("below_target") or short_of_target(measured.get("per_class") or {})
        measured = {k: v for k, v in measured.items() if k != "per_class"} | {"below_target": short}
    return {"is_stub": False, **{k: meta.get(k) for k in keep}, "measured": measured,
            "deploy_checks": len(meta.get("deploy_checks") or []),
            "photo_checks": {k: status[k] for k in ("familiarity_enabled", "other_plant_check_enabled")}}


@router.get("/workload", dependencies=[Depends(auth.require_supervisor)])
def officer_workload(request: Request, db: Session = Depends(get_db)):
    """Who is carrying what, so a supervisor can see a queue building up.

    This one, /performance, /actions, /officers/pending and the weekly report
    are the district's staffing: names, loads, how fast each desk clears and
    how often it agreed with the model. Every verified officer could read all
    of it. An officer needs their own desk and the farmer in front of them;
    the rest is the office's business."""
    demo = bool((me := auth.current_user(request, db)) and me.is_demo)
    rows = services.workload(db, demo=demo)
    unplaced = db.scalar(
        select(func.count(Case.id)).join(Problem, Problem.id == Case.problem_id)
        .join(Farm, Farm.id == Problem.farm_id)
        .where(Case.status == "open", Case.assigned_to.is_(None), Farm.is_demo.is_(demo))) or 0
    return {"officers": rows, "unassigned": unplaced,
            "open_total": sum(r["open_cases"] for r in rows) + unplaced,
            "older_reads": _older_reads(db, demo)}


def _older_reads(db: Session, demo: bool) -> int | None:
    """Open cases the model opened whose photo the deployed model has not read.

    After a model ships, these are decisions the current model would not make,
    and nothing else tells an office they are there. None on the labelled stub:
    a stub re-reads nothing (app.redecide)."""
    status = vision.model_status()
    if status["is_stub"]:
        return None
    return len(redecide.stale(db, status["model_version"], demo=demo))


@router.post("/cases/route", dependencies=[Depends(auth.require_supervisor), Depends(auth.refuse_demo)])
def route_cases(request: Request, db: Session = Depends(get_db)):
    """Give every unplaced open case to whichever officer is freest."""
    me = auth.current_user(request, db)
    demo = bool(me and me.is_demo)
    out = services.route_unassigned(db, demo=demo)
    if out["assigned"]:
        office.record(db, actor=me, demo=demo, action="route_backlog", subject="cases",
                      detail={"assigned": out["assigned"]})
        db.commit()
    return out


#: Cases one press re-reads. Each is every photo of it through the model, in
#: the request: an unbounded pass after a deploy held one request for as long
#: as the whole backlog took. The rest wait for the next press.
REREAD_BATCH = 40
#: And how long one press keeps starting new cases. On a CPU a case is a
#: second or more per photo, and the browser gives up on a request after 15 s
#: (READ_TIMEOUT_MS in api/client.ts): past that the panel says "offline" for
#: a pass that went on working. Stopping well inside it means the answer, and
#: the count of what is left, reaches the supervisor.
REREAD_BUDGET_S = 8.0


@router.post("/cases/reread", dependencies=[Depends(auth.require_supervisor), Depends(auth.refuse_demo)])
def reread_cases(request: Request, db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """Re-read the real open cases the model opened, with the model now deployed.

    The same pass as `python -m app.redecide --apply`, for the person who
    answers for the queue rather than whoever holds a shell. It closes
    nothing and tells no farmer anything: it puts the current reading in
    front of an officer (app/redecide.py says exactly what it does). It is
    the whole deployment's queue, not one district's, because the model is
    the deployment's: the count on the workload panel is the same set.

    "reread" counts only cases the model actually read. A case it could not
    read (its photo is gone, or the crop has no photo model) is "skipped",
    and is not offered again until another model ships."""
    me = auth.current_user(request, db)
    if vision.model_status()["is_stub"]:
        raise HTTPException(409, "no trained model is loaded, so there is nothing to re-read with")
    rows = redecide.redecide(db, kb, apply=True, demo=False, limit=REREAD_BATCH,
                             budget_s=REREAD_BUDGET_S, by=me)
    read = [r for r in rows if r.action != redecide.SKIPPED]
    return {"reread": len(read), "skipped": len(rows) - len(read),
            "actions": dict(Counter(r.action for r in read)), "left": _older_reads(db, False) or 0}


SWEEP_TTL_S = 6 * 3600
"""How long a sweep's progress is kept to be read back."""
SWEEP_DEAD_S = 300
"""A sweep that has written nothing for this long is not running: its server
was restarted. Kept as "running" in Redis, it blocked every new sweep for hours."""


def _alive(job: dict | None) -> bool:
    if not job or job.get("status") != "running":
        return False
    seen = datetime.fromisoformat(job.get("updated_at") or job["started_at"])
    return (datetime.now(UTC) - seen).total_seconds() < SWEEP_DEAD_S


def _sweep_key(job_id: str) -> str:
    return f"sweep:{job_id}"


def _sweep(job: dict, farm_ids: list[int], kb: KB) -> None:
    """Score every farm, one at a time, writing progress where any instance
    can read it. One farm failing — a weather source down for its point — is
    counted and passed over, not the end of the sweep."""
    from app.db import SessionLocal  # noqa: PLC0415

    sources: Counter[str] = Counter()
    try:
        with SessionLocal() as db:
            for fid in farm_ids:
                farm = db.get(Farm, fid)
                try:
                    if farm is not None:
                        r = services.run_risk(db, kb, farm)
                        job["alerts_issued"] += len(r["issued"])
                        sources[r.get("weather_source") or "none"] += 1
                except Exception:  # noqa: BLE001
                    log.exception("risk sweep failed on farm %s", fid)
                    db.rollback()
                    job["failed"] += 1
                job["done"] += 1
                job["weather_sources"] = dict(sources)
                job["updated_at"] = datetime.now(UTC).isoformat()
                cache.set_json(_sweep_key(job["id"]), job, SWEEP_TTL_S)
        job["status"] = "done"
    except Exception as exc:  # noqa: BLE001  the job must end in a state the screen can read
        log.exception("risk sweep %s stopped", job["id"])
        job["status"], job["error"] = "failed", type(exc).__name__
    job["finished_at"] = datetime.now(UTC).isoformat()
    cache.set_json(_sweep_key(job["id"]), job, SWEEP_TTL_S)


@router.post("/risk/run-all", status_code=202,
             dependencies=[Depends(auth.require_supervisor), Depends(auth.refuse_demo)])
def run_all(request: Request, db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """Start scoring every farm against today's weather, and answer at once
    with a job to watch.

    It ran inside the request, every farm in turn and each one a weather call
    to a rate-limited service, so a few hundred farms timed the request out
    and the button simply stopped spinning with nothing said. One sweep at a
    time per side of the demo line: pressing again while one runs returns it."""
    # This one writes: a sweep run from a demo session was issuing real alerts
    # to real farms, which a demo must never do.
    demo = _demo(request, db)
    running = cache.get_json(f"sweep:running:{int(demo)}")
    if running:
        job = cache.get_json(_sweep_key(running))
        if _alive(job):
            return job
    farm_ids = [fid for (fid,) in db.execute(
        select(Farm.id).where(Farm.is_demo.is_(demo), Farm.status == "growing").order_by(Farm.id)).all()]
    job = {"id": uuid.uuid4().hex[:12], "status": "running", "farms": len(farm_ids), "done": 0,
           "failed": 0, "alerts_issued": 0, "weather_sources": {}, "error": None,
           "started_at": datetime.now(UTC).isoformat(), "finished_at": None}
    cache.set_json(_sweep_key(job["id"]), job, SWEEP_TTL_S)
    cache.set_json(f"sweep:running:{int(demo)}", job["id"], SWEEP_TTL_S)
    office.record(db, actor=_me(request, db), demo=demo, action="risk_sweep", subject="farms",
                  detail={"job": job["id"], "farms": len(farm_ids)})
    db.commit()
    threading.Thread(target=_sweep, args=(job, farm_ids, kb), name=f"sweep-{job['id']}",
                     daemon=True).start()
    return job


@router.get("/risk/run-all/{job_id}", dependencies=[Depends(auth.require_supervisor)])
def sweep_progress(job_id: str):
    """How far a sweep has got, and what it has found so far."""
    job = cache.get_json(_sweep_key(job_id))
    if not job:
        raise HTTPException(404, "no such sweep")
    if job.get("status") == "running" and not _alive(job):
        return job | {"status": "failed", "error": "stopped"}
    return job


# --------------------------------------------------------------------------
# What the office does, not just what it sees (app/office.py)
# --------------------------------------------------------------------------

def _me(request: Request, db: Session) -> User | None:
    return auth.current_user(request, db)

def _mine(request: Request, db: Session) -> list[str]:
    """The districts the signed-in officer covers, empty when we have none."""
    me = _me(request, db)
    prof = db.get(ExpertProfile, me.id) if me else None
    return list(prof.districts or []) if prof else []


def _within_reach(request: Request, db: Session, asked: list[str]) -> list[str]:
    """The districts this officer may actually address.

    An advisory is a message to every farm of a crop in a district. Nothing
    compared the list in the request against the patch the officer was verified
    for, so one could send into a neighbouring district — or, by leaving the
    list empty, to every farm of that crop everywhere. An officer with no
    districts recorded has no patch to address, which is not the same as all of
    them, so they are told rather than quietly given the lot.
    """
    if not config.AUTH_ENFORCE and _me(request, db) is None:
        return asked   # auth off: the same allowance may_change_farm makes
    mine = _mine(request, db)
    if not mine:
        raise HTTPException(403, "no districts are recorded against your post, so there is nobody to send to")
    if not asked:
        return mine
    outside = sorted(set(asked) - set(mine))
    if outside:
        raise HTTPException(403, f"outside the districts you cover: {', '.join(outside)}")
    return sorted(set(asked))


def _demo(request: Request, db: Session) -> bool:
    me = _me(request, db)
    return bool(me and me.is_demo)


@router.get("/worklist")
def worklist(request: Request, lang: str = "en", db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """Today, as a list of things to do rather than numbers to admire."""
    return office.worklist(db, kb, demo=_demo(request, db), lang=lang, viewer=_me(request, db))


@router.get("/advisories/targets")
def advisory_targets(request: Request, crop: str, lang: str = "en",
                     db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """What this crop may be advised for, with the count the risk engine has
    flagged for each — not only the problems it has flagged.

    An officer acts on a scout's report or a neighbouring district's telephone
    call as often as on the engine's own reading, and the screen used to offer
    them nothing but the reading."""
    if crop not in kb.crops:
        raise HTTPException(422, "unknown crop")
    return office.advisory_targets(db, kb, crop=crop, demo=_demo(request, db), lang=lang)


class AdvisoryIn(BaseModel):
    target: str
    crop: str
    districts: list[str] = Field(default_factory=list)
    kind: Literal["advisory", "inspection"] = "advisory"
    level: Literal["low", "medium", "high"] = "medium"
    """Medium unless the officer chooses: high texts and emails every farm it
    reaches (office.LEVEL_EFFECT), which is not what a default should do."""
    note: str | None = Field(default=None, max_length=400)
    audience: Literal["all", "alerted", "nearby", "stage"] = "all"
    """Who it reaches: everyone of this crop, only farms already alerted for the
    problem, only farms near a confirmed case, or only farms at a susceptible stage."""
    note_lang: Literal["en", "hi", "mr", "bn", "ta", "te", "kn", "ml", "gu", "pa", "od"] | None = None
    """The language the note is written in, when the officer says; only needed
    to tell Hindi from Marathi (services.note_lang reads every other script)."""


def _note_hint(db: Session, me: User | None, asked: str | None) -> str | None:
    """Which Devanagari language an officer writes in: what they said, else the
    first of Hindi and Marathi among the languages on their post."""
    if asked or me is None:
        return asked
    profile = db.get(ExpertProfile, me.id)
    return next((x for x in (profile.languages or []) if x in ("hi", "mr")), None) if profile else None


@router.post("/advisories/preview")
def advisory_preview(body: AdvisoryIn, request: Request,
                     db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """Exactly what would be sent, to how many farms, in every language."""
    me = _me(request, db)
    if body.target not in kb.targets:
        raise HTTPException(422, "unknown target")
    return office.preview(db, kb, target=body.target, crop=body.crop,
                          districts=_within_reach(request, db, body.districts),
                          kind=body.kind, note=body.note,
                          officer=me.name if me else "The district office",
                          demo=bool(me and me.is_demo), audience=body.audience,
                          note_lang=_note_hint(db, me, body.note_lang))


@router.post("/advisories", dependencies=[Depends(auth.refuse_demo)])
def issue_advisory(body: AdvisoryIn, request: Request, background: BackgroundTasks,
                   db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """Send it. Every farm of that crop in those districts gets the alert —
    in the open app and on the phone as soon as this answers (in the
    background: it can be thousands of farms), unless it is night, when it
    waits for 6 am like everything else an office sends.

    Not from the shared demo officer. Every visitor who presses "demo officer"
    is that one officer, and what it sent landed on the seeded demo fields that
    every visitor who presses "demo farmer" then reads -- a stranger's advisory
    on the next judge's screen. The seeded fields are read by every visitor and
    written by none; the demo officer sees exactly what would go out (the
    preview writes nothing) and registers to send it."""
    me = _me(request, db)
    if me is None:
        raise HTTPException(401, "sign in")
    # An advisory is a message to thousands of people; a slip of the hand, or a
    # script, should not be able to send twenty of them in a minute. Only what
    # actually went out is counted: the turn is taken before the send, so that
    # sends made together cannot all pass, and given back when one is refused
    # for a bad field or reaches nobody.
    turn = reserve(f"advisory:{me.id}", config.MAX_ADVISORIES_PER_OFFICER_PER_HOUR, 3600)
    sent = 0
    try:
        # The preview is gated the same way, so the count an officer is shown
        # before sending is the count that is actually sent.
        out = office.issue(db, kb, target=body.target, crop=body.crop,
                           districts=_within_reach(request, db, body.districts),
                           kind=body.kind, level=body.level, note=body.note, officer=me,
                           demo=me.is_demo, audience=body.audience,
                           note_lang=_note_hint(db, me, body.note_lang))
        sent = out["sent"]
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        if not sent:
            refund(turn)
    ids = out.pop("alert_ids")
    if ids:
        background.add_task(notify.deliver_in_background, ids)
    # What the officer is told is what happens: now, or at 6 am.
    return out | {"held_until_morning": notify.quiet(clock.now())}


@router.get("/advisories")
def advisory_history(request: Request, lang: str = "en", db: Session = Depends(get_db),
                     kb: KB = Depends(get_kb)):
    return office.history(db, demo=_demo(request, db), kb=kb, lang=lang)


@router.get("/officers/pending", dependencies=[Depends(auth.require_supervisor)])
def pending_officers(request: Request, db: Session = Depends(get_db)):
    """Sign-ups waiting for this supervisor to let them in — the ones in their
    own districts, which are the only ones they may decide on."""
    return office.pending_officers(db, demo=_demo(request, db), viewer=_me(request, db))


@router.get("/officers/roster", dependencies=[Depends(auth.require_supervisor)])
def officer_roster(request: Request, district: str | None = None, db: Session = Depends(get_db)):
    """The officers already let in, with their rank, for taking a badge back
    or granting a supervisor's rank."""
    return office.roster(db, demo=_demo(request, db), viewer=_me(request, db), district=district)


class DeclineIn(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


@router.post("/officers/{user_id}/decline",
             dependencies=[Depends(auth.require_supervisor), Depends(auth.refuse_demo)])
def decline_officer(user_id: int, body: DeclineIn, request: Request, db: Session = Depends(get_db)):
    """Turn a sign-up down, so it stops waiting. Recorded with the reason."""
    try:
        return office.decline(db, user_id, by=_me(request, db), reason=body.reason)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409 if ("own" in str(exc) or "already" in str(exc)) else 404,
                            str(exc)) from exc


class VerifyIn(BaseModel):
    verified: bool = True
    supervisor: bool | None = None
    """The rank, which the district office grants and the sign-up form no longer
    claims. Absent leaves a standing appointment where it is, so letting an
    officer in is not the same act as promoting them."""


@router.post("/officers/{user_id}/verify",
             dependencies=[Depends(auth.require_supervisor), Depends(auth.refuse_demo)])
def verify_officer(user_id: int, body: VerifyIn, request: Request, db: Session = Depends(get_db)):
    """A supervisor lets an officer in, and says whether that desk carries a
    supervisor's authority — never themselves, never across the line between
    showcase data and real farmers, and never into a district they do not work
    themselves."""
    try:
        return office.set_verified(db, user_id, body.verified, supervisor=body.supervisor,
                                   by=_me(request, db))
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409 if "own" in str(exc) else 404, str(exc)) from exc


class GrantIn(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    districts: list[str] = Field(min_length=1, max_length=40)


@router.post("/officers/districts", dependencies=[Depends(auth.require_supervisor), Depends(auth.refuse_demo)])
def grant_districts(body: GrantIn, request: Request, db: Session = Depends(get_db)):
    """A supervisor puts a verified officer onto a district the supervisor
    covers. The only way a district is added to anybody's record from the
    console, and never to one's own (office.grant_districts)."""
    me = _me(request, db)
    if me is None:
        raise HTTPException(401, "sign in")
    limit(f"grant-district:{me.id}", 30, 3600)   # it answers whether an email is an officer's
    try:
        return office.grant_districts(db, body.email, body.districts, by=me)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


class RemoveDistrictIn(BaseModel):
    district: str = Field(min_length=2, max_length=60)


@router.post("/officers/{user_id}/districts/remove",
             dependencies=[Depends(auth.require_supervisor), Depends(auth.refuse_demo)])
def remove_district(user_id: int, body: RemoveDistrictIn, request: Request, db: Session = Depends(get_db)):
    """A supervisor ends an officer's work in one district the supervisor
    covers, whatever other districts the officer holds."""
    me = _me(request, db)
    if me is None:
        raise HTTPException(401, "sign in")
    try:
        return office.remove_district(db, user_id, body.district, by=me)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/farms/{farm_id}")
def farm_dossier(farm_id: int, request: Request, lang: str = "en",
                 db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """One farm, everything the office knows about it.

    Everything is the word: the farmer's name, where the field is, every
    photograph they have sent and every verdict on it, and their number for
    the officer whose field it is to work (office.farmer_contact). This route wrote
    its own check — the demo line only — and so stayed open to any verified
    officer after the farm itself stopped being. One rule, in auth, for every
    door into a farm."""
    farm = db.get(Farm, farm_id)
    me = _me(request, db)
    if farm is None or not auth.can_open_farm(me, farm, db):
        raise HTTPException(404, "farm not found")
    return office.farm_dossier(db, kb, farm, lang, viewer=me)


class OutcomeIn(BaseModel):
    outcome: Literal["found", "nothing_found"]
    note: str | None = Field(default=None, max_length=200)


ANSWERED = ("found", "nothing_found")
"""An alert's outcomes that are somebody's answer. "snoozed" is a farmer's
"later", which an answer may replace."""


@router.post("/alerts/{alert_id}/outcome", dependencies=[Depends(auth.refuse_demo)])
def record_inspection(alert_id: int, body: OutcomeIn, request: Request,
                      db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """A farmer rings the office, or a scout walks the block: the answer belongs
    on the alert whether or not the farmer opened the app.

    It goes the farmer's own way (services.record_alert_outcome), so "found" on
    a pest only an inspection can confirm opens the case an expert reviews,
    exactly as the farmer's own tap would; written straight onto the alert, the
    phone call ended in a number and no advice. Only an officer who may open
    the field records on it -- the same rule as the farm's own page, not just
    the demo line -- and an answer already given, the farmer's or a colleague's,
    is not written over: a second answer that disagrees is a conversation, not
    an overwrite."""
    alert = db.get(Alert, alert_id)
    me = _me(request, db)
    farm = db.get(Farm, alert.farm_id) if alert else None
    if alert is None or farm is None or not auth.can_open_farm(me, farm, db):
        raise HTTPException(404, "alert not found")
    if auth.is_shared_demo(farm):  # the seeded fields are read by every visitor, written by none
        raise HTTPException(403, {"code": "demo_read_only"})
    if alert.outcome in ANSWERED:
        raise HTTPException(409, f"this alert was already answered: {alert.outcome.replace('_', ' ')}")
    office.record(db, actor=me, demo=farm.is_demo, action="record_inspection", subject="alert",
                  subject_id=alert.id,
                  detail={"outcome": body.outcome, "note": body.note, "farm_id": farm.id})
    out = services.record_alert_outcome(db, kb, alert, body.outcome, farm.lang or "en", note=body.note)
    return {"id": alert.id, **out}


@router.get("/today")
def today(request: Request, lang: str = "en", db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """The farmers who need this officer today, and what came of their verdicts."""
    return office.today_list(db, kb, demo=_demo(request, db), officer=_me(request, db), lang=lang)


def _field_to_write(request: Request, db: Session, farm: Farm | None) -> tuple[Farm, User | None]:
    """A field this officer may write on: one they may open, and not one of the
    shared demo fields, which every visitor reads and nobody writes."""
    me = _me(request, db)
    if farm is None or not auth.can_open_farm(me, farm, db):
        raise HTTPException(404, "farm not found")
    if auth.is_shared_demo(farm):
        raise HTTPException(403, {"code": "demo_read_only"})
    return farm, me


def _field_to_work(request: Request, db: Session, farm: Farm | None) -> tuple[Farm, User | None]:
    """A field this officer may write for the farmer on: the rule for being
    shown the number (auth.works_farm). Reading a case nobody has taken opens
    the field too, and that is not a reason to have rung its farmer."""
    farm, me = _field_to_write(request, db, farm)
    if me is not None and not auth.works_farm(me, farm, db):
        raise HTTPException(403, "this field is a colleague's to work")
    return farm, me


class ContactIn(BaseModel):
    kind: Literal["call", "visit"]
    outcome: Literal["reached", "no_answer"] = "reached"
    note: str | None = Field(default=None, max_length=400)
    case_id: int | None = None


@router.post("/farms/{farm_id}/contacts", status_code=201, dependencies=[Depends(auth.refuse_demo)])
def add_contact(farm_id: int, body: ContactIn, request: Request, db: Session = Depends(get_db)):
    """Write down a call to this farmer or a visit to the field. Only for whoever
    the field is work for: the rule for being shown the number."""
    farm, me = _field_to_work(request, db, db.get(Farm, farm_id))
    if body.case_id is not None:
        case = db.get(Case, body.case_id)
        if case is None or db.get(Problem, case.problem_id).farm_id != farm.id:
            raise HTTPException(422, "that case is not on this field")
    talk.contacted(db, farm, me, kind=body.kind, outcome=body.outcome, note=body.note, case_id=body.case_id)
    db.commit()
    return talk.contacts(db, farm, me)


class FollowUpAnswerIn(BaseModel):
    response: Literal["improved", "no_change", "got_worse"]
    treated: Literal["yes", "partly", "no"] | None = None
    note: str | None = Field(default=None, max_length=400)


@router.post("/followups/{followup_id}/answer", dependencies=[Depends(auth.refuse_demo)])
def record_followup(followup_id: int, body: FollowUpAnswerIn, request: Request, db: Session = Depends(get_db),
                    kb: KB = Depends(get_kb)):
    """The farmer answered on the telephone. It goes the way their own tap would
    (services.respond_followup), so "worse" opens a case, and the call is
    written down with it."""
    fu = db.get(FollowUp, followup_id)
    problem = db.get(Problem, fu.problem_id) if fu else None
    farm, me = _field_to_work(request, db, db.get(Farm, problem.farm_id) if problem else None)
    if fu.response is not None:
        raise HTTPException(409, "the farmer has already answered this")
    talk.contacted(db, farm, me, kind="call", outcome="reached", note=body.note)
    office.record(db, actor=me, demo=farm.is_demo, action="record_followup", subject="farm", subject_id=farm.id,
                  detail={"response": body.response, "treated": body.treated})
    out = services.respond_followup(db, kb, fu, body.response, farm.lang or "en", note=body.note,
                                    treated=body.treated, by=me)
    return {"id": fu.id, "response": body.response, "case_id": out["case"]["id"] if "case" in out else None}


@router.get("/followups")
def followups(request: Request, lang: str = "en", db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """Better, the same, worse or silent at day four, by problem, and the fields
    to ring: those this officer may open."""
    return office.followup_outcomes(db, kb, demo=_demo(request, db), officer=_me(request, db), lang=lang)


@router.get("/sms")
def sms_recent(request: Request, db: Session = Depends(get_db)):
    """The latest texts to and from the farmers this officer may open (masked
    numbers, never a farmer's own words), and how SMS is set up."""
    return {"backend": config.SMS_BACKEND,
            "items": office.sms_recent(db, demo=_demo(request, db), officer=_me(request, db))}


@router.get("/trends")
def trends(request: Request, db: Session = Depends(get_db)):
    """A fortnight of daily counts, and this week against the last."""
    return office.trends(db, demo=_demo(request, db))


@router.get("/performance", dependencies=[Depends(auth.require_supervisor)])
def performance(request: Request, db: Session = Depends(get_db)):
    """What each officer cleared, how long it waited, how often they agreed."""
    return office.performance(db, demo=_demo(request, db))


@router.get("/report", dependencies=[Depends(auth.require_supervisor)])
def weekly_report(request: Request, db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """The week as a file, for what the office files upward."""
    csv_text = office.weekly_report(db, kb, demo=_demo(request, db))
    return Response(csv_text, media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="annrakshak-week-{clock.today().isoformat()}.csv"'})


@router.get("/actions", dependencies=[Depends(auth.require_supervisor)])
def office_actions(request: Request, db: Session = Depends(get_db)):
    """Who did what: verifications, routings and advisories, newest first."""
    return office.actions(db, demo=_demo(request, db))


@router.get("/gaps")
def gaps(request: Request, db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """Problems officers named that the model cannot: the training backlog, in
    their words for the fields this officer may open and as counts elsewhere."""
    demo = _demo(request, db)
    return {**office.gaps(db, kb, demo=demo, viewer=auth.current_user(request, db)),
            # Nothing decided in the demo office is ever trained on, so it has no count to show.
            "for_training": None if demo else office.photos_for_training(db, vision.photo_labels())}


@router.get("/indent")
def indent(request: Request, lang: str = "en", fmt: Literal["json", "csv"] = "json",
           db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """What to stock for what is building, with the 45-day Tricho-card lead."""
    rows = office.indent(db, kb, demo=_demo(request, db), lang=lang)
    if fmt == "csv":
        return Response(office.indent_csv(rows), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="indent.csv"'})
    return rows
