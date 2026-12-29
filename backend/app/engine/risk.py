# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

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
from app import clock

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
        "mr": "{first} ते {last} सलग {run} दिवस आर्द्रता {rh}% पेक्षा जास्त राहिली व {mm} मिमी पाऊस झाला. "
              "शेतात साचलेले पाणी {name} ला पोषक ठरते.",
    },
    # The same two sentences for a spell that runs through today into the
    # forecast, and for one that is wholly ahead. Told in the past tense, a
    # forecast read as weather that had already happened, and a farmer could
    # not tell a warning about next week from a note about last week.
    "weather_now": {
        "en": "Humidity has stayed above {rh}% with average temperature {tlo}–{thi}°C since {first}, and the forecast shows it continuing to {last} — {run} days in a row. These conditions favour {name}.",
        "hi": "{first} से नमी {rh}% से ऊपर और औसत तापमान {tlo}–{thi}°C बना हुआ है, और पूर्वानुमान के अनुसार यह {last} तक रहेगा — लगातार {run} दिन। यह मौसम {name} के लिए अनुकूल है।",
        "mr": "{first} पासून आर्द्रता {rh}% पेक्षा जास्त व सरासरी तापमान {tlo}–{thi}°C आहे, आणि अंदाजानुसार ते {last} पर्यंत राहील — सलग {run} दिवस. हे हवामान {name} साठी अनुकूल आहे.",
    },
    "weather_ahead": {
        "en": "Humidity is expected to stay above {rh}% with average temperature {tlo}–{thi}°C for {run} days in a row ({first} to {last}). These conditions favour {name}.",
        "hi": "{first} से {last} तक लगातार {run} दिन नमी {rh}% से ऊपर और औसत तापमान {tlo}–{thi}°C रहने का अनुमान है। यह मौसम {name} के लिए अनुकूल है।",
        "mr": "{first} ते {last} सलग {run} दिवस आर्द्रता {rh}% पेक्षा जास्त व सरासरी तापमान {tlo}–{thi}°C राहण्याचा अंदाज आहे. हे हवामान {name} साठी अनुकूल आहे.",
    },
    "wet_now": {
        "en": "Humidity has stayed above {rh}% since {first}, and the forecast shows it continuing to {last} — {run} days in a row, with {mm} mm of rain over the spell. Water standing in the field favours {name}.",
        "hi": "{first} से नमी {rh}% से ऊपर है और पूर्वानुमान के अनुसार {last} तक ऐसी ही रहेगी — लगातार {run} दिन, इस दौरान {mm} मिमी बारिश। खेत में पानी जमा रहने पर {name} को बढ़ावा मिलता है।",
        "mr": "{first} पासून आर्द्रता {rh}% पेक्षा जास्त आहे आणि अंदाजानुसार {last} पर्यंत अशीच राहील — सलग "
              "{run} दिवस, या काळात {mm} मिमी पाऊस. शेतात साचलेले पाणी {name} ला पोषक ठरते.",
    },
    "wet_ahead": {
        "en": "Humidity is expected to stay above {rh}% with {mm} mm of rain over {run} days in a row ({first} to {last}). Water standing in the field favours {name}.",
        "hi": "{first} से {last} तक लगातार {run} दिन नमी {rh}% से ऊपर रहने और {mm} मिमी बारिश होने का अनुमान है। खेत में पानी जमा रहने पर {name} को बढ़ावा मिलता है।",
        "mr": "{first} ते {last} सलग {run} दिवस आर्द्रता {rh}% पेक्षा जास्त राहण्याचा व {mm} मिमी पाऊस "
              "होण्याचा अंदाज आहे. शेतात साचलेले पाणी {name} ला पोषक ठरते.",
    },
    "phenology": {
        "en": "Your crop is {das} days old ({stage}) — the stage when {name} usually attacks. Check before damage shows.",
        "hi": "आपकी फसल {das} दिन की है ({stage}) — आम तौर पर इसी अवस्था में {name} का हमला होता है। नुकसान "
              "दिखने से पहले जाँचें।",
        "mr": "तुमचे पीक {das} दिवसांचे आहे ({stage}) — याच अवस्थेत सहसा {name} चा प्रादुर्भाव होतो. नुकसान "
              "दिसण्यापूर्वी तपासा.",
    },
    "satellite": {
        "en": " The satellite saw this field lose greenness too — {before} to {after} between {d1} and {d2}.",
        "hi": " उपग्रह चित्र में भी इस खेत की हरियाली घटी है — {d1} से {d2} तक {before} से {after}।",
        "mr": " उपग्रह चित्रातही या शेताची हिरवाई घटली आहे — {d1} ते {d2} या काळात {before} वरून {after}.",
    },
    "trap": {
        "en": "Your traps caught {rate} moths per trap per night for {n} nights in a row — above the action level of {etl}.",
        "hi": "आपके ट्रैप में लगातार {n} रात प्रति ट्रैप प्रति रात {rate} पतंगे आए — कार्रवाई सीमा {etl} से ज़्यादा।",
        "mr": "तुमच्या सापळ्यात सलग {n} रात्री प्रति सापळा प्रति रात्र {rate} पतंग आले — आर्थिक नुकसान पातळी "
              "{etl} पेक्षा जास्त.",
    },
    "trap_week": {
        "en": "Your traps caught {total} moths per trap over the last {n} nights — above the action level of {etl} a week.",
        "hi": "आपके ट्रैप में पिछली {n} रातों में प्रति ट्रैप {total} पतंगे आए — कार्रवाई सीमा {etl} प्रति सप्ताह से ज़्यादा।",
        "mr": "तुमच्या सापळ्यात मागील {n} रात्रींत प्रति सापळा {total} पतंग आले — आर्थिक नुकसान पातळी "
              "आठवड्याला {etl} पेक्षा जास्त.",
    },
    "trap_arrival": {
        "en": "Your traps caught {count} moths: {name} moths have arrived. Walk the field now and look for egg masses and young larvae.",
        "hi": "आपके ट्रैप में {count} पतंगे आए: {name} के पतंगे आ गए हैं। अभी खेत में घूमकर अंडों के गुच्छे और छोटी इल्लियाँ देखें।",
        "mr": "तुमच्या सापळ्यात {count} पतंग आले: {name} चे पतंग आले आहेत. आत्ताच शेतात फिरून अंडीपुंज व लहान अळ्या पाहा.",
    },
    "spread": {
        "en": "An expert confirmed {name} on a {crop} farm {km} km from you.",
        "hi": "आपसे {km} किमी दूर {crop} के एक खेत पर विशेषज्ञ ने {name} की पुष्टि की है।",
        "mr": "तुमच्यापासून {km} किमी अंतरावरील {crop} पिकाच्या शेतावर तज्ज्ञांनी {name} ची खात्री केली आहे.",
    },
    "spread_close": {
        "en": "An expert confirmed {name} on a {crop} farm less than a kilometre from you.",
        "hi": "आपसे एक किलोमीटर से भी कम दूरी पर {crop} के एक खेत पर विशेषज्ञ ने {name} की पुष्टि की है।",
        "mr": "तुमच्यापासून एक किलोमीटरपेक्षा कमी अंतरावरील {crop} पिकाच्या शेतावर तज्ज्ञांनी {name} ची खात्री "
              "केली आहे.",
    },
    "spread_near": {
        "en": "An expert confirmed {name} on a {crop} farm in your area.",
        "hi": "आपके इलाके में {crop} के एक खेत पर विशेषज्ञ ने {name} की पुष्टि की है।",
        "mr": "तुमच्या परिसरातील एका {crop} पिकाच्या शेतावर तज्ज्ञांनी {name} ची खात्री केली आहे.",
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
        "hi": " आपके खेत के सेंसर के अनुसार पत्तियाँ {hours} घंटे गीली रहीं — इस रोग के लगने के लिए ज़रूरी "
              "{need} घंटे से ज़्यादा।",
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
UNDERSTOOD_WEATHER_KEYS = frozenset({"rh_min", "rh_max_cap", "days", "t_min", "t_max", "rain_min", "rain_max",
                                     "rain_total_min", "leaf_wetness_min_h"})
"""Every condition favourable() and score_rule() read. A rule that names
anything else is asking for a check nobody makes — which is how rh_max_cap sat
in the knowledge base, cited and ignored. The KB lint test holds rules to it."""


def unknown_weather_keys(w: dict) -> list[str]:
    return sorted(k for k in w if k not in UNDERSTOOD_WEATHER_KEYS and not k.startswith(("_", "source", "note")))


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
    # A rule for a pest of dry weather (the whitefly behind leaf curl) caps
    # the humidity too. Documented in the knowledge base and never read, so
    # the "hot, drier weather" rule fired in saturated monsoon air.
    if "rh_max_cap" in w and day.rh_max > w["rh_max_cap"]:
        return False
    if not (w.get("t_min", -273) <= day.t_mean <= w.get("t_max", 100)):
        return False
    if "rain_min" in w and (day.rain_mm is None or day.rain_mm < w["rain_min"]):
        return False
    if "rain_max" in w and (day.rain_mm is None or day.rain_mm > w["rain_max"]):
        return False
    return True


def runs(days: list[Day], w: dict) -> list[tuple[int, Day, Day]]:
    """Every spell of favourable days, in order: (length, first, last).

    A spell is consecutive *calendar* days. The list is not: a sensor day from
    a fortnight ago sits next to this week's window, and a missing day leaves
    a hole. Counting list neighbours joined runs across both, and a blast alert
    could fire for five days of humidity that never followed one another."""
    out: list[tuple[int, Day, Day]] = []
    run, first, prev = 0, None, None
    for d in sorted(days, key=lambda x: x.on):
        joined = prev is not None and d.on == prev.on + timedelta(days=1)
        if favourable(d, w):
            if run and joined:
                run += 1
            else:
                if run:
                    out.append((run, first, prev))
                run, first = 1, d
        elif run:
            out.append((run, first, prev))
            run, first = 0, None
        prev = d
    if run:
        out.append((run, first, prev))
    return out


def longest_run(days: list[Day], w: dict, today: date | None = None) -> tuple[int, Day | None, Day | None]:
    """The spell a warning should be about.

    The longest one wins, and between equally long spells the one nearest
    today — so a three-day spell in the forecast is warned about rather than
    a three-day spell that ended last week. With `today`, a spell that ended
    before yesterday counts only when nothing current is long enough: it is
    weather that already happened, and the reason says so."""
    spells = runs(days, w)
    if not spells:
        return 0, None, None
    if today is not None:
        current = [s for s in spells if s[2].on >= today - timedelta(days=1)]
        need = w.get("days", 1)
        if any(s[0] >= need for s in current):
            spells = current
    best = max(spells, key=lambda s: (s[0], s[2].on))
    return best


def spell_tense(first: date, last: date, today: date) -> str:
    """'past' for a spell that is over, 'now' for one running through today
    into the forecast, 'ahead' for one that has not started."""
    if first > today:
        return "ahead"
    return "now" if last > today else "past"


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
    today = today or clock.today()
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
        run, first, last = longest_run(window.days, w, today)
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
        tense = spell_tense(first.on, last.on, today)
        kind = "weather" if "t_min" in w else "wet"
        key = kind if tense == "past" else f"{kind}_{tense}"
        parts = ([{"key": key, "args": common | {"tlo": w["t_min"], "thi": w["t_max"]}}]
                 if kind == "weather" else
                 [{"key": key, "args": common | {"mm": round(rain)}}])
        if "rain_total_min" in w:
            detail |= {"rain_mm": round(rain, 1)}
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


TRAP_KINDS = ("etl_per_trap_night", "etl_per_trap_week", "arrival")
"""A trap rule is one of these (kb/risk_rules.json): a nightly action level
held for some nights (cotton bollworms, ICAR-CICR), a weekly one (rice stem
borers, the national IPM package), or arrival, where any catch means the
moths are here and the field has to be scouted (fall armyworm, FAO; tobacco
caterpillar, the soybean IPM package). Rice, maize and soybean traps the
advice tells farmers to set could never fire before."""


def score_traps(target: str, rule: dict, readings: list[dict], today: date | None = None,
                target_name: dict | None = None) -> Score:
    """readings: [{recorded_on, count, traps, nights, trap_type?}] for this
    farm+target, this season.

    Each reading covers `nights` nights ending on recorded_on.

    Only the trap the threshold was set for counts: an ETL per pheromone trap
    says nothing about a light trap, which catches far more of everything. The
    action level is moths per trap per night, so several traps in one field
    are pooled: all their moths over all their trap-nights. Letting the later
    reading silently replace the earlier could hide a night over the threshold
    or invent one, and an empty trap in one corner cancelled the warning a full
    one had raised. A device (`device_id`) that sends a night again is
    correcting itself, so its later reading, in the order given, replaces its
    earlier one. A reading dated after today is not a night that has happened."""
    trap = rule.get("trap")
    if not trap or not readings:
        return Score(target, False, "low", "trap")
    today = today or clock.today()
    kind = trap.get("trap_type")
    readings = [r for r in readings if not kind or r.get("trap_type", kind) == kind]
    caught: dict[date, dict[tuple, tuple[float, int]]] = {}  # night -> {who counted: (moths, traps)}
    for n, r in enumerate(readings):
        device = r.get("device_id")
        # Counts typed in by hand name no trap, so each stands for its own.
        who = ("hand", n) if device is None else (device, r.get("trap_type"))
        for i in range(r["nights"]):
            night = r["recorded_on"] - timedelta(days=i)
            if night > today:
                continue
            caught.setdefault(night, {})[who] = (r["count"] / r["nights"], r["traps"])
    nightly = {night: sum(moths for moths, _ in by.values()) / sum(traps for _, traps in by.values())
               for night, by in caught.items()}
    if not nightly:
        return Score(target, False, "low", "trap")
    latest = max(nightly)
    if (today - latest).days > 3:
        return Score(target, False, "low", "trap", detail={"why": "no recent readings"})
    if trap.get("arrival"):
        return _trap_arrival(target, readings, latest, target_name or {"en": target})
    if "etl_per_trap_week" in trap:
        return _trap_week(target, trap, nightly, latest)
    need, etl = trap["nights"], trap["etl_per_trap_night"]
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


def _trap_week(target: str, trap: dict, nightly: dict[date, float], latest: date) -> Score:
    """Moths per trap over the seven nights ending on the latest reading,
    against a weekly action level. A week not yet fully read can still cross
    it: the count only grows."""
    etl = trap["etl_per_trap_week"]
    week = [nightly[d] for d in (latest - timedelta(days=i) for i in range(7)) if d in nightly]
    total = round(sum(week), 1)
    detail = {"week_total": total, "etl_week": etl, "nights_read": len(week), "latest": latest.isoformat()}
    if total < etl:
        return Score(target, False, "low", "trap", detail=detail)
    reason = reason_of([{"key": "trap_week", "args": {"total": f"{total:g}", "n": len(week), "etl": etl}}])
    return Score(target, True, "high", "trap", reason, detail)


def _trap_arrival(target: str, readings: list[dict], latest: date, target_name: dict) -> Score:
    """Any moth in the latest reading: they have arrived. Not an action level
    (the sources give none for these pests), so a watch, not a high alert."""
    counted = {}
    for n, r in enumerate(readings):
        if r["recorded_on"] == latest:
            # A device sending a night again corrects itself, as in score_traps.
            device = r.get("device_id")
            counted[("hand", n) if device is None else (device, r.get("trap_type"))] = r["count"]
    caught = sum(counted.values())
    detail = {"caught": caught, "latest": latest.isoformat(), "arrival": True}
    if caught <= 0:
        return Score(target, False, "low", "trap", detail=detail)
    reason = reason_of([{"key": "trap_arrival", "args": {"count": caught, "name": target_name}}])
    return Score(target, True, "medium", "trap", reason, detail)


def spread_reason(target_name: dict[str, str], crop_name: dict[str, str], km: float,
                  *, measured: bool = True) -> dict[str, str]:
    """Why a neighbour is warned: how far away the confirmed case is.

    Only when both fields were placed by GPS is that a distance worth saying.
    A field placed from its village or district stands on that place's
    centre, so two of them sit on one point and the sentence said "0.0 km
    from you" — precise-sounding, and not true. Those are told the case is in
    their area; a measured distance under a kilometre is said in words."""
    args = {"name": target_name, "crop": crop_name}
    if not measured:
        return reason_of([{"key": "spread_near", "args": args}])
    if km < 1:
        return reason_of([{"key": "spread_close", "args": args}])
    return reason_of([{"key": "spread", "args": args | {"km": f"{km:.1f}"}}])
