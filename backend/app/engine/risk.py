"""Risk scoring: weather favourability, crop stage, trap counts, history.

Pure functions only — no database, no HTTP. The service layer fetches the
weather window, trap readings and history and hands them in; this module says
whether a rule fires, how strongly, and WHY in the farmer's language.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from app.engine.weather import Day, Window
from app.i18n import LANGS
from app.kb import tr
from app.config import SATELLITE_MAX_AGE_DAYS

LEVELS = ("low", "medium", "high")

REASONS = {
    "weather": {
        "en": "Humidity stayed above {rh}% with average temperature {tlo}–{thi}°C for {run} days in a row ({first} to {last}). These conditions favour {name}.",
        "hi": "{first} से {last} तक लगातार {run} दिन नमी {rh}% से ऊपर और औसत तापमान {tlo}–{thi}°C रहा। यह मौसम {name} के लिए अनुकूल है।",
        "mr": "{first} ते {last} सलग {run} दिवस आर्द्रता {rh}% पेक्षा जास्त व सरासरी तापमान {tlo}–{thi}°C राहिले. हे हवामान {name} साठी अनुकूल आहे.",
    },
    "wet": {
        "en": "Humidity stayed above {rh}% and {mm} mm of rain fell over {run} days in a row ({first} to {last}). Water standing in the field favours {name}.",
        "hi": "{first} से {last} तक लगातार {run} दिन नमी {rh}% से ऊपर रही और {mm} मिमी बारिश हुई। खेत में पानी जमा रहने पर {name} को बढ़ावा मिलता है।",
        "mr": "{first} ते {last} सलग {run} दिवस आर्द्रता {rh}% पेक्षा जास्त राहिली व {mm} मिमी पाऊस झाला. शेतात पाणी साचल्यास {name} ला पोषक ठरते.",
    },
    "phenology": {
        "en": "Your crop is {das} days old ({stage}) — the stage when {name} usually attacks. Check before damage shows.",
        "hi": "आपकी फसल {das} दिन की है ({stage}) — इसी अवस्था में {name} का हमला होता है। नुकसान दिखने से पहले जाँचें।",
        "mr": "तुमचे पीक {das} दिवसांचे आहे ({stage}) — याच अवस्थेत {name} चा प्रादुर्भाव होतो. नुकसान दिसण्यापूर्वी तपासा.",
    },
    "satellite": {
        "en": " The satellite saw this field lose greenness too — {before} to {after} between {d1} and {d2}.",
        "hi": " उपग्रह चित्र में भी इस खेत की हरियाली घटी है — {d1} से {d2} तक {before} से {after}।",
        "mr": " उपग्रह चित्रातही या शेताची हिरवळ घटली आहे — {d1} ते {d2} या काळात {before} वरून {after}.",
    },
    "trap": {
        "en": "Your traps caught {rate} moths per trap per night for {n} nights in a row — above the action level of {etl}.",
        "hi": "आपके ट्रैप में लगातार {n} रात प्रति ट्रैप प्रति रात {rate} पतंगे आए — कार्रवाई सीमा {etl} से ज़्यादा।",
        "mr": "तुमच्या सापळ्यात सलग {n} रात्री प्रति सापळा प्रति रात्र {rate} पतंग आले — कृती मर्यादा {etl} पेक्षा जास्त.",
    },
    "spread": {
        "en": "An expert confirmed {name} on a {crop} farm {km} km from you.",
        "hi": "आपसे {km} किमी दूर एक {crop} खेत पर विशेषज्ञ ने {name} की पुष्टि की है।",
        "mr": "तुमच्यापासून {km} किमी अंतरावरील {crop} शेतावर तज्ज्ञांनी {name} ची खात्री केली आहे.",
    },
    "forecast": {
        "en": " The forecast shows these conditions continuing.",
        "hi": " पूर्वानुमान के अनुसार ऐसा मौसम आगे भी रहेगा।",
        "mr": " अंदाजानुसार असे हवामान पुढेही राहील.",
    },
    "history": {
        "en": " It was found on your farm before.",
        "hi": " यह पहले भी आपके खेत में मिला था।",
        "mr": " हे यापूर्वीही तुमच्या शेतात आढळले होते.",
    },
    "sensor": {
        "en": " (includes readings from the sensor in your field)",
        "hi": " (आपके खेत के सेंसर की रीडिंग सहित)",
        "mr": " (तुमच्या शेतातील सेन्सरच्या नोंदींसह)",
    },
    "wetness": {
        "en": " Your field's sensor measured {hours} hours of leaf wetness — above the {need} hours this disease needs to infect.",
        "hi": " आपके खेत के सेंसर ने {hours} घंटे तक पत्तियाँ गीली मापीं — इस रोग के संक्रमण के लिए आवश्यक {need} घंटे से ज़्यादा।",
        "mr": " तुमच्या शेतातील सेन्सरने {hours} तास पाने ओली असल्याचे मोजले — या रोगाच्या संसर्गासाठी लागणाऱ्या {need} तासांपेक्षा जास्त.",
    },
}


@dataclass
class Score:
    target: str
    fired: bool
    level: str
    trigger: str
    reason: dict[str, str] = field(default_factory=dict)
    detail: dict = field(default_factory=dict)


def _bump(level: str) -> str:
    return LEVELS[min(LEVELS.index(level) + 1, len(LEVELS) - 1)]


# What a weather window must carry to be scored at all.
#
# Every rule needs the humidity and the run. Beyond that a rule says what makes
# its own disease go, and there are two kinds here. Most are temperature rules:
# a band the pathogen multiplies in, named at both ends in the sentence the
# farmer reads. Downy mildew is the other kind — it does not wait for a
# temperature, it waits for water to stand after heavy rain — so a rule may
# instead carry the rain it needs. One or the other must be there: a window
# with neither is half a rule, and firing on humidity alone would put a warning
# on a phone that no source stands behind.
WEATHER_KEYS = ("rh_min", "days")


def missing_weather_keys(w: dict) -> list[str]:
    gaps = [k for k in WEATHER_KEYS if k not in w]
    if ("t_min" in w) != ("t_max" in w):
        gaps.append("t_min" if "t_min" not in w else "t_max")
    elif "t_min" not in w and not ("rain_total_min" in w or "rain_min" in w):
        gaps.append("a temperature band or the rain it needs")
    return gaps


def run_rain_mm(days: list[Day], first: Day | None, last: Day | None) -> float:
    """Rain over the favourable run, for a rule whose trigger is standing water
    rather than a temperature. A missing reading counts as no rain, which can
    only hold an alert back."""
    if first is None or last is None:
        return 0.0
    return sum(d.rain_mm or 0.0 for d in days if first.on <= d.on <= last.on)


def wetness_hours(days: list[Day], first: Day | None, last: Day | None) -> float | None:
    """The longest leaf-wetness reading inside the favourable run, or None when
    no device in this field reported one.

    The longest single night rather than the total: infection is a thing that
    happens in one unbroken wet period, so four nights of six hours is not the
    same as one night of twelve, and adding them up would say it was."""
    if first is None or last is None:
        return None
    hours = [d.leaf_wetness_h for d in days
             if first.on <= d.on <= last.on and d.leaf_wetness_h is not None]
    return max(hours) if hours else None


def favourable(day: Day, w: dict) -> bool:
    """A day with a missing reading is NOT favourable — a data gap must not
    manufacture a consecutive-day run."""
    if day.rh_max is None or day.t_mean is None:
        return False
    if day.rh_max < w["rh_min"]:
        return False
    if not (w.get("t_min", -273) <= day.t_mean <= w.get("t_max", 100)):
        return False
    if "rain_min" in w and (day.rain_mm is None or day.rain_mm < w["rain_min"]):
        return False
    if "rain_max" in w and (day.rain_mm is None or day.rain_mm > w["rain_max"]):
        return False
    return True


def longest_run(days: list[Day], w: dict) -> tuple[int, Day | None, Day | None]:
    best, run = 0, 0
    best_first = best_last = first = None
    for d in days:
        if favourable(d, w):
            run += 1
            first = first if run > 1 else d
            if run > best:
                best, best_first, best_last = run, first, d
        else:
            run, first = 0, None
    return best, best_first, best_last


def _joined(parts: dict[str, str], lang: str) -> str:
    """A sentence appended to a reason. Stored with its leading space, which a
    translation memory keyed by stripped text would lose."""
    en = parts["en"]
    text = tr({k: v.strip() for k, v in parts.items()}, lang)
    return (" " if en[:1].isspace() else "") + text


def _fmt_date(d: date, lang: str) -> str:
    return d.strftime("%d %b") if lang == "en" else d.strftime("%d/%m")


DATE_ARGS = ("first", "last")


def _render_parts(parts: list[dict], lang: str) -> str:
    out = ""
    for p in parts:
        args = {k: tr(v, lang) if isinstance(v, dict) else _fmt_date(date.fromisoformat(v), lang) if k in DATE_ARGS
                else v for k, v in p.get("args", {}).items()}
        tmpl = REASONS[p["key"]]
        out += (_joined(tmpl, lang) if tmpl["en"][:1].isspace() else tr(tmpl, lang)).format(**args)
    return out


def reason_of(parts: list[dict]) -> dict:
    """A reason in every language, plus the parts it was built from ('_parts':
    template keys and values), so it can be rendered again in any language —
    including one whose translation arrived after the alert was issued."""
    return {lang: _render_parts(parts, lang) for lang in LANGS} | {"_parts": parts}


def reason_text(reason: dict | None, lang: str) -> str:
    """An alert's reason in `lang`: from its parts when stored, else the frozen text."""
    if reason and reason.get("_parts"):
        try:
            return _render_parts(reason["_parts"], lang)
        except (KeyError, ValueError):
            pass
    return tr(reason, lang)


def score_rule(
    target: str,
    rule: dict,
    *,
    target_name: dict[str, str],
    stage: str,
    stage_name: dict[str, str],
    das: int,
    window: Window | None,
    has_history: bool,
    satellite: dict | None = None,
    today: date | None = None,
) -> Score:
    """Weather and/or phenology. Trap and spread are scored separately because
    they are driven by events, not by the calendar."""
    today = today or date.today()
    w, ph = rule.get("weather"), rule.get("phenology")
    if not w and not ph:
        return Score(target, False, "low", "none", detail={"why": "trap-only rule"})

    if stage not in rule.get("stages", []):
        return Score(target, False, "low", "none", detail={"why": f"stage {stage} not susceptible"})

    if ph and not (ph["das_min"] <= das <= ph["das_max"]):
        return Score(target, False, "low", "none", detail={"why": f"DAS {das} outside window"})

    detail: dict = {"stage": stage, "das": das}
    if w:
        # An incomplete window is a hole in the knowledge base, not a reason to
        # take down the sweep: scoring one used to raise KeyError halfway
        # through a run and kill the worker. It does not fire — alerting on the
        # half of a rule that happens to be filled in would put a warning on a
        # farmer's phone that no source stands behind — and it says so here, so
        # the gap is visible rather than silent.
        gaps = missing_weather_keys(w)
        if gaps:
            return Score(target, False, "low", "none",
                         detail={"why": f"rule window is missing {', '.join(gaps)}"})
        if window is None:
            return Score(target, False, "low", "none", detail={"why": "no weather window"})
        run, first, last = longest_run(window.days, w)
        detail |= {"run": run, "needed": w["days"], "weather_source": window.source}
        if run < w["days"]:
            detail["why"] = f"favourable run {run} < {w['days']}"
            return Score(target, False, "low", "none", detail=detail)
        # A rain rule has one more gate: the run must also have carried the
        # water. Humidity for three days in a dry week is not standing water.
        rain = run_rain_mm(window.days, first, last)
        if "rain_total_min" in w and rain < w["rain_total_min"]:
            detail |= {"rain_mm": round(rain, 1), "rain_needed": w["rain_total_min"]}
            detail["why"] = f"run carried {rain:.0f} mm, needs {w['rain_total_min']}"
            return Score(target, False, "low", "none", detail=detail)

        includes_forecast = last is not None and last.on > today
        used_sensor = any(d.from_sensor for d in window.days)
        level = "high" if run >= w["days"] + 3 else "medium"
        common = {"rh": w["rh_min"], "run": run, "first": first.on.isoformat(),
                  "last": last.on.isoformat(), "name": target_name}
        # The sentence names what actually fired: a temperature band where the
        # rule has one, the rain where that is what the disease waits for.
        parts = ([{"key": "weather", "args": common | {"tlo": w["t_min"], "thi": w["t_max"]}}]
                 if "t_min" in w else
                 [{"key": "wet", "args": common | {"mm": round(rain)}}])
        if "rain_total_min" in w:
            detail |= {"rain_mm": round(rain, 1)}
        if includes_forecast:
            parts.append({"key": "forecast"})
        if used_sensor:
            parts.append({"key": "sensor"})
        # Leaf wetness only ever raises a warning that has already fired, never
        # cancels one. A probe in the canopy measures the thing the fungus
        # actually waits for, so when it says the leaves were wet for longer
        # than the rule's sourced infection period, that is stronger evidence
        # than humidity and the level goes up. The other direction is not
        # allowed: a sensor sited in the wind, or reading low, would otherwise
        # silence a warning the regional weather earned — which is the one
        # thing this app must never do.
        wet = wetness_hours(window.days, first, last)
        need = w.get("leaf_wetness_min_h")
        if need is not None and wet is not None and wet >= need:
            level = _bump(level)
            parts.append({"key": "wetness", "args": {"hours": round(wet), "need": need}})
            detail["leaf_wetness_h"] = wet
        detail |= {"first": first.on.isoformat(), "last": last.on.isoformat(),
                   "includes_forecast": includes_forecast, "used_sensor": used_sensor}
        trigger = "weather+phenology" if ph else "weather"
    else:
        level = "low"
        parts = [{"key": "phenology", "args": {"das": das, "stage": stage_name, "name": target_name}}]
        trigger = "phenology"

    if has_history:
        level = _bump(level)
        parts.append({"key": "history"})
        detail["history_bump"] = True

    if satellite:
        level = _bump(level)
        parts.append({"key": "satellite", "args": dict(satellite)})
        detail["satellite_bump"] = satellite

    return Score(target, True, level, trigger, reason_of(parts), detail)


def score_traps(target: str, rule: dict, readings: list[dict], today: date | None = None) -> Score:
    """readings: [{recorded_on, count, traps, nights}] for this farm+target.

    Each reading covers `nights` nights ending on recorded_on. The rule fires
    when the most recent `rule.trap.nights` nights all met the ETL.

    The action level is moths per trap per night, so several traps in one field
    are added up: all their moths over all their trap-nights. Keeping one rate
    per night let whichever trap posted last speak for the field, and an empty
    trap in one corner cancelled the warning a full one had raised. A device
    (`device_id`) that sends a night again is correcting itself, so its later
    reading, in the order given, replaces its earlier one."""
    trap = rule.get("trap")
    if not trap or not readings:
        return Score(target, False, "low", "trap")
    today = today or date.today()
    caught: dict[date, dict[tuple, tuple[float, int]]] = {}  # night -> {who counted: (moths, traps)}
    for n, r in enumerate(readings):
        device = r.get("device_id")
        # Counts typed in by hand name no trap, so each stands for its own.
        who = ("hand", n) if device is None else (device, r.get("trap_type"))
        for i in range(r["nights"]):
            caught.setdefault(r["recorded_on"] - timedelta(days=i), {})[who] = (r["count"] / r["nights"], r["traps"])
    nightly = {night: sum(moths for moths, _ in by.values()) / sum(traps for _, traps in by.values())
               for night, by in caught.items()}
    need, etl = trap["nights"], trap["etl_per_trap_night"]
    latest = max(nightly)
    if (today - latest).days > 3:
        return Score(target, False, "low", "trap", detail={"why": "no recent readings"})
    streak, rates = 0, []
    d = latest
    while d in nightly and nightly[d] >= etl:
        streak += 1
        rates.append(nightly[d])
        d -= timedelta(days=1)
    detail = {"streak": streak, "needed": need, "etl": etl, "latest": latest.isoformat()}
    if streak < need:
        return Score(target, False, "low", "trap", detail=detail)
    rate = round(sum(rates[:need]) / need, 1)
    reason = reason_of([{"key": "trap", "args": {"rate": rate, "n": streak, "etl": etl}}])
    return Score(target, True, "high", "trap", reason, detail | {"rate": rate})


def spread_reason(target_name: dict[str, str], crop_name: dict[str, str], km: float) -> dict[str, str]:
    return reason_of([{"key": "spread", "args": {"name": target_name, "crop": crop_name, "km": f"{km:.1f}"}}])
