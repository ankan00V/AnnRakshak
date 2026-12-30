# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""What speaks for and against each likely cause of a case.

The officer was shown three names with a percentage beside each, and the first
was already chosen for them. The rest of what the app knows about the field —
the farmer's own field check, two weeks of its weather, how old the crop is,
the traps, what was confirmed down the road — was on other cards, or on no
card, and none of it said which name it spoke for.

Every sign here comes from something already sourced: a field check in
kb/cues.json, a rule in kb/risk_rules.json, or a verdict an officer gave. No
sign is weighed and no total is given; that would be a number nobody could
defend. Where the knowledge base has nothing to say, nothing is said.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import clock
from app.distance import haversine_km
from app.engine import doubt, risk
from app.kb import KB, tr
from app.models import Case, Confirmation, Diagnosis, Farm, Observation, Problem, TrapReading

NEARBY_DAYS = 30
"""How long a confirmed case down the road still says something about this one."""

MAX_CANDIDATES = 3
MAX_ASK = 2


def for_case(db: Session, kb: KB, case: Case, last: Diagnosis | None, lang: str) -> dict:
    """The likely causes with their signs, what the farmer could check next,
    and which label (if any) the officer may start from."""
    from app import services  # noqa: PLC0415  (services reads this module)

    problem = db.get(Problem, case.problem_id)
    farm = problem.farm
    guesses = [p["target"] for p in (last.topk if last else [])]
    note = case.model_note or {}
    live = note.get("target") if note.get("outcome") else None
    ids: list[str] = []
    for t in [live, *guesses[:MAX_CANDIDATES], problem.target]:
        if t in kb.targets and kb.targets[t]["crop"] == farm.crop and t not in ids:
            ids.append(t)
    checks = _field_checks(problem, kb, farm)
    signs = _signs(db, kb, farm, problem, ids, checks, lang)
    photos = kb.reference_photos or {}
    return {
        "candidates": [
            {"target": t, "name": tr(kb.targets[t]["names"], lang), "signature": tr(kb.targets[t]["signature"], lang),
             "photo": f"/api/kb/photo/{t}" if t in photos else None,
             "confidence": next((p["confidence"] for p in (last.topk if last else []) if p["target"] == t), None),
             "signs": signs[t]} for t in ids],
        "ask": _to_ask(kb, farm, ids, {c["id"] for c, _ in checks}, lang),
        # Which labels the farmer's own field checks speak against, for every
        # label and not only the likely ones: the officer may pick any.
        "ruled_out": {t: tr(cue["question"], lang) for cue, answer in checks
                      for t in cue["pair"] if doubt.resolve(cue, answer) not in (None, t)},
        "suggested": _suggested(kb, farm, last, note, services),
    }


def _suggested(kb: KB, farm: Farm, last: Diagnosis | None, note: dict, services) -> str | None:
    """The label the form may start from: only one the model was sure enough of
    to have told the farmer itself. Most cases are here because it was not, and
    a 34 per cent guess already filled in is a decision made for the officer."""
    if note.get("outcome"):
        target = note.get("target") if note["outcome"] == "advise" else None
    else:
        target = last.topk[0]["target"] if last and last.topk and last.gate_outcome == "advise" else None
    if target is None:
        return None
    if services.gate.is_healthy(target):
        return services.HEALTHY_VERDICT
    return target if target in kb.targets and kb.targets[target]["crop"] == farm.crop else None


def _field_checks(problem: Problem, kb: KB, farm: Farm) -> list[tuple[dict, str]]:
    """The field checks this farmer has answered, the last answer to each."""
    cues = {c["id"]: c for c in kb.cues}
    answers: dict[str, str] = {}
    for o in sorted(problem.observations, key=lambda o: o.id):
        if isinstance(o, Observation) and o.kind == "doubt_doctor" and o.cue_id in cues:
            answers[o.cue_id] = o.answer
    return [(cues[i], a) for i, a in answers.items()
            if any(kb.targets.get(t, {}).get("crop") == farm.crop for t in cues[i]["pair"])]


def _signs(db: Session, kb: KB, farm: Farm, problem: Problem, ids: list[str],
           checks: list[tuple[dict, str]], lang: str) -> dict[str, list[dict]]:
    from app import services  # noqa: PLC0415

    out: dict[str, list[dict]] = {t: [] for t in ids}
    if not ids:
        return out
    today = clock.today()
    stage, das = kb.stage_of(farm, today)
    stage_name = next((s["names"] for s in kb.crops[farm.crop]["stages"] if s["key"] == stage), {"en": stage})
    # Only the weather there has been. What is forecast can warn a farmer, but
    # it did not put the spots on a leaf that is already photographed.
    window = services.weather_for(db, farm, saved=True)
    window = window and replace(window, days=[d for d in window.days if d.on <= today])
    near = _nearby(db, farm, ids, today)
    earlier = set(db.scalars(
        select(Confirmation.final_label).join(Problem, Problem.id == Confirmation.problem_id)
        .where(Problem.farm_id == farm.id, Problem.id != problem.id, Confirmation.final_label.in_(ids))).all())
    traps = db.scalars(select(TrapReading).where(
        TrapReading.farm_id == farm.id, TrapReading.season_no == farm.season_no, TrapReading.target.in_(ids),
        TrapReading.recorded_on >= today - timedelta(days=14), TrapReading.recorded_on <= today)
        .order_by(TrapReading.id)).all()
    for t in ids:
        signs = out[t]
        for cue, answer in checks:
            if t in cue["pair"] and (means := doubt.resolve(cue, answer)) is not None:
                signs.append({"source": "field", "supports": means == t, "text": tr(cue["question"], lang),
                              "answer": answer})
        rule = kb.rules.get(t)
        if rule is not None:
            signs += _rule_signs(kb, t, rule, stage, stage_name, das, window, today, lang)
            if rule.get("trap"):
                s = risk.score_traps(t, rule, [
                    {"recorded_on": r.recorded_on, "count": r.count, "traps": r.traps, "nights": r.nights,
                     "device_id": r.device_id, "trap_type": r.trap_type} for r in traps if r.target == t
                ], today, target_name=kb.targets[t]["names"])
                if s.fired:
                    signs.append({"source": "trap", "supports": True, "text": risk.reason_text(s.reason, lang)})
        if near.get(t):
            signs.append({"source": "nearby", "supports": True, "count": len(near[t]),
                          "km": max(1, round(min(near[t])))})
        if t in earlier:
            signs.append({"source": "history", "supports": True})
    return out


def _rule_signs(kb: KB, target: str, rule: dict, stage: str, stage_name: dict, das: int, window, today,
                lang: str) -> list[dict]:
    """What the crop's age and the last fortnight's weather say, from the same
    rule that warns farmers."""
    if rule.get("stages") and stage not in rule["stages"]:
        return [{"source": "stage", "supports": False, "stage": tr(stage_name, lang)}]
    if not rule.get("weather"):
        return []
    s = risk.score_rule(target, rule, target_name=kb.targets[target]["names"], stage=stage, stage_name=stage_name,
                        das=das, window=window, has_history=False, today=today)
    if s.fired:
        return [{"source": "weather", "supports": True, "text": risk.reason_text(s.reason, lang)}]
    if "run" in s.detail and s.detail["run"] < s.detail["needed"]:
        return [{"source": "weather", "supports": False, "days": s.detail["run"], "needed": s.detail["needed"]}]
    return []


def _nearby(db: Session, farm: Farm, ids: list[str], today) -> dict[str, list[float]]:
    """{target: distances} of cases an officer confirmed close to this field
    lately. The same radius a confirmed case warns its neighbours in."""
    from app import services  # noqa: PLC0415

    since = clock.now() - timedelta(days=NEARBY_DAYS)
    out: dict[str, list[float]] = {}
    for label, _farm, lat, lon in db.execute(
            select(Confirmation.final_label, Farm.id, Farm.lat, Farm.lon)
            .join(Problem, Problem.id == Confirmation.problem_id).join(Farm, Farm.id == Problem.farm_id)
            .where(Confirmation.final_label.in_(ids), Farm.id != farm.id, Farm.is_demo.is_(bool(farm.is_demo)),
                   Confirmation.created_at >= since).distinct()).all():
        km = haversine_km(lat, lon, farm.lat, farm.lon)
        if km <= services.SPREAD_RADIUS_KM:
            out.setdefault(label, []).append(km)
    return out


def _to_ask(kb: KB, farm: Farm, ids: list[str], answered: set[str], lang: str) -> list[dict]:
    """The field checks that would tell the likely causes apart, best first: a
    check between two of them, then one between the first and its usual
    look-alike."""
    first = [c for i, a in enumerate(ids) for b in ids[i + 1:] if (c := kb.cue_for(a, b))]
    rest = [c for c in kb.cues if ids and ids[0] in c["pair"]
            and all(kb.targets.get(t, {}).get("crop") == farm.crop for t in c["pair"])]
    # By its words, not its id: two checks can ask the farmer the same thing
    # about different pairs, and asked twice it reads as nobody listening.
    said = {c["id"]: tr(c["question"], "en") for c in kb.cues}
    out, seen = [], {said[i] for i in answered}
    for c in first + rest:
        if said[c["id"]] in seen:
            continue
        seen.add(said[c["id"]])
        yes = c["yes_means"]
        no = next(t for t in c["pair"] if t != yes)
        out.append({"key": f"cue:{c['id']}", "question": tr(c["question"], lang),
                    "yes": tr(kb.targets[yes]["names"], lang), "no": tr(kb.targets[no]["names"], lang)})
    return out[:MAX_ASK]
