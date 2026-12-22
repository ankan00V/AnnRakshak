"""Orchestration: the engine's pure functions plus the database.

Routers stay thin and call these. Every farmer-facing response is built here
in the requested language, so the three screens (farmer, expert, officials)
see the same facts.
"""

from __future__ import annotations

import calendar
import io
import json
import logging
import uuid
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache

from PIL import Image
from sqlalchemy import delete as sql_delete, func, or_, select, update as sql_update
from sqlalchemy.orm import Session

from app.i18n import month_name as i18n_month
from app import config
from app.config import (
    CASE_ETA_MINUTES_PER_POSITION,
    CASE_RESPONSE_HOURS,
    FOLLOWUP_DUE_DAYS,
    MAX_CASE_HANDOVERS,
    KB_DIR,
    MAX_RISK_ALERTS_PER_FARM_PER_DAY,
    SATELLITE_MAX_AGE_DAYS,
    SPREAD_RADIUS_KM,
    UPLOAD_DIR,
)
from app.distance import haversine_km
from app.engine import advisory as advisory_engine
from app.engine import agroweather, assign, doubt, gate, prior, risk, vision
from app.engine import phenology
from app.engine.weather import WeatherUnavailable, fetch_month_rain, fetch_window, merge_rain, merge_sensor
from app.kb import KB, tr, trl
from app.models import (
    FIELD_NOTE_LEN,
    Advisory,
    Alert,
    Case,
    Confirmation,
    Diagnosis,
    EmailLog,
    ExpertProfile,
    Farm,
    FarmDevice,
    FollowUp,
    LabelPrior,
    LabReferral,
    LiveScan,
    Notice,
    Observation,
    OfficerAction,
    Problem,
    PushSubscription,
    Season,
    SensorReading,
    SprayLog,
    TrapReading,
    User,
)

log = logging.getLogger("annrakshak.services")

HEALTHY_NAME = {"en": "Healthy {crop}", "hi": "स्वस्थ {crop}", "mr": "निरोगी {crop}"}

MESSAGES = {
    "ABOVE_GATE": {"en": "", "hi": "", "mr": ""},
    "HEALTHY": {"en": "", "hi": "", "mr": ""},
    "AMBIGUOUS": {
        "en": "I see two possibilities. One quick check in your field will settle it.",
        "hi": "मुझे दो संभावनाएँ दिख रही हैं। खेत में एक छोटी जाँच से पता चल जाएगा।",
        "mr": "मला दोन शक्यता दिसत आहेत. शेतातील एका छोट्या तपासणीने खात्री होईल.",
    },
    "BELOW_FLOOR": {
        "en": "I am not sure what this is, so I will not guess. An expert will look at your photo.",
        "hi": "मुझे पक्का नहीं पता कि यह क्या है, इसलिए मैं अंदाज़ा नहीं लगाऊँगा। विशेषज्ञ आपकी फोटो देखेंगे।",
        "mr": "हे काय आहे याची मला खात्री नाही, म्हणून मी अंदाज लावणार नाही. तज्ज्ञ तुमचा फोटो पाहतील.",
    },
    "BELOW_GATE": {
        "en": "I have a likely answer but I am not confident enough to advise spraying. An expert will confirm.",
        "hi": "मेरे पास संभावित उत्तर है, पर छिड़काव की सलाह देने लायक भरोसा नहीं। विशेषज्ञ पुष्टि करेंगे।",
        "mr": "माझ्याकडे संभाव्य उत्तर आहे, पण फवारणीचा सल्ला देण्याइतकी खात्री नाही. तज्ज्ञ खात्री करतील.",
    },
    "LAB_CLASS_CONFIRM": {
        "en": "This looks like a disease I learnt from lab photos, so I want one quick check in your field before advising.",
        "hi": "यह ऐसा रोग लगता है जो मैंने प्रयोगशाला की फोटो से सीखा है, इसलिए सलाह से पहले खेत में एक छोटी जाँच चाहिए।",
        "mr": "हा रोग मी प्रयोगशाळेतील फोटोंवरून शिकलो आहे, म्हणून सल्ल्यापूर्वी शेतात एक छोटी तपासणी हवी.",
    },
    "LOOKALIKE_CONFIRM": {
        "en": "This disease is often mistaken for another that needs different treatment, so I want one quick check in your field before advising.",
        "hi": "यह रोग अक्सर ऐसे दूसरे रोग से मिलता-जुलता लगता है जिसका इलाज अलग है, इसलिए सलाह से पहले खेत में एक छोटी जाँच चाहिए।",
        "mr": "हा रोग अनेकदा वेगळा उपचार लागणाऱ्या दुसऱ्या रोगासारखा दिसतो, म्हणून सल्ल्यापूर्वी शेतात एक छोटी तपासणी हवी.",
    },
    "LAB_CLASS_BELOW_GATE": {
        "en": "This may be a disease I learnt from lab photos, and I am not sure enough on a field photo. An expert will confirm.",
        "hi": "यह ऐसा रोग हो सकता है जो मैंने प्रयोगशाला की फोटो से सीखा है; खेत की फोटो पर मुझे पूरा भरोसा नहीं। विशेषज्ञ पुष्टि करेंगे।",
        "mr": "हा रोग मी प्रयोगशाळेतील फोटोंवरून शिकलो असू शकतो; शेतातील फोटोवर पुरेशी खात्री नाही. तज्ज्ञ खात्री करतील.",
    },
    "AMBIGUOUS_NO_CUE": {
        "en": "I see two possibilities and no simple field check separates them. An expert will look.",
        "hi": "दो संभावनाएँ हैं और कोई आसान जाँच इन्हें अलग नहीं करती। विशेषज्ञ देखेंगे।",
        "mr": "दोन शक्यता आहेत आणि कोणतीही सोपी तपासणी त्या वेगळ्या करत नाही. तज्ज्ञ पाहतील.",
    },
    "ANSWER_DID_NOT_DISCRIMINATE": {
        "en": "That's all right — I won't guess. An expert will look at your photo and your answer.",
        "hi": "कोई बात नहीं — मैं अंदाज़ा नहीं लगाऊँगा। विशेषज्ञ आपकी फोटो और उत्तर देखेंगे।",
        "mr": "हरकत नाही — मी अंदाज लावणार नाही. तज्ज्ञ तुमचा फोटो व उत्तर पाहतील.",
    },
    "NOT_A_CROP_PHOTO": {
        "en": "This does not look like a crop photo. Photograph the affected leaf up close, in daylight.",
        "hi": "यह फसल की फोटो नहीं लगती। प्रभावित पत्ती की पास से, दिन की रोशनी में फोटो लें।",
        "mr": "हा पिकाचा फोटो वाटत नाही. बाधित पानाचा जवळून, दिवसाच्या उजेडात फोटो घ्या.",
    },
    "UNFAMILIAR_PHOTO": {
        "en": "This is a crop photo, but not like the ones I have been taught on, so I will not guess. An expert will look at it.",
        "hi": "यह फसल की फोटो है, पर जिन फोटो पर मैंने सीखा है उनसे अलग है, इसलिए मैं अंदाज़ा नहीं लगाऊँगा। विशेषज्ञ इसे देखेंगे।",
        "mr": "हा पिकाचा फोटो आहे, पण मी ज्या फोटोंवरून शिकलो त्यांच्यासारखा नाही, म्हणून मी अंदाज लावणार नाही. तज्ज्ञ तो पाहतील.",
    },
    "CROP_MISMATCH": {
        "en": "This photo does not match the crop registered for your field. An expert will check it.",
        "hi": "यह फोटो आपके खेत की दर्ज फसल से मेल नहीं खाती। विशेषज्ञ जाँच करेंगे।",
        "mr": "हा फोटो तुमच्या शेतातील नोंदवलेल्या पिकाशी जुळत नाही. तज्ज्ञ तपासतील.",
    },
    "NOT_PHOTO_DIAGNOSABLE": {
        "en": "This problem can't be confirmed from a photo alone. An expert will guide you on what to check.",
        "hi": "यह समस्या केवल फोटो से पक्की नहीं हो सकती। विशेषज्ञ बताएँगे क्या जाँचें।",
        "mr": "ही समस्या फक्त फोटोवरून निश्चित होऊ शकत नाही. काय तपासायचे ते तज्ज्ञ सांगतील.",
    },
    "NO_KB_ENTRY": {
        "en": "I have no verified advice for this yet. An expert will guide you.",
        "hi": "इसके लिए मेरे पास अभी प्रमाणित सलाह नहीं है। विशेषज्ञ मार्गदर्शन करेंगे।",
        "mr": "यासाठी माझ्याकडे अद्याप प्रमाणित सल्ला नाही. तज्ज्ञ मार्गदर्शन करतील.",
    },
    "CROP_NOT_SUPPORTED": {
        "en": "Photo diagnosis for this crop isn't available yet. Your photo goes to an expert; your alerts tell you what to check.",
        "hi": "इस फसल के लिए फोटो निदान अभी उपलब्ध नहीं है। आपकी फोटो विशेषज्ञ को जाएगी; अलर्ट बताएँगे क्या जाँचें।",
        "mr": "या पिकासाठी फोटो निदान अद्याप उपलब्ध नाही. तुमचा फोटो तज्ज्ञांकडे जाईल; सूचना काय तपासायचे ते सांगतील.",
    },
    "FARMER_REQUEST": {
        "en": "Your case has been sent to an expert.",
        "hi": "आपका मामला विशेषज्ञ को भेज दिया गया है।",
        "mr": "तुमचे प्रकरण तज्ज्ञांकडे पाठवले आहे.",
    },
    "FOLLOWUP_WORSE": {
        "en": "Sorry it got worse. An expert will look at your case today.",
        "hi": "खेद है कि हालत बिगड़ी। विशेषज्ञ आज आपका मामला देखेंगे।",
        "mr": "परिस्थिती बिघडल्याबद्दल क्षमस्व. तज्ज्ञ आज तुमचे प्रकरण पाहतील.",
    },
    "LIVE_FEW_VIEWS": {
        "en": "Seen in the live check, but not in enough views to be sure. An expert will look at the photos.",
        "hi": "लाइव जाँच में दिखा, पर पक्का होने लायक दृश्यों में नहीं। विशेषज्ञ फोटो देखेंगे।",
        "mr": "थेट तपासणीत दिसले, पण खात्रीसाठी पुरेशा दृश्यांत नाही. तज्ज्ञ फोटो पाहतील.",
    },
    "INSPECTION_FOUND": {
        "en": "Thanks for checking. An expert will confirm what you found.",
        "hi": "जाँच के लिए धन्यवाद। विशेषज्ञ आपकी जाँच की पुष्टि करेंगे।",
        "mr": "तपासणीबद्दल धन्यवाद. तुम्हाला आढळलेल्याची तज्ज्ञ खात्री करतील.",
    },
}


def msg(code: str, lang: str) -> str:
    return tr(MESSAGES.get(code), lang)


# --------------------------------------------------------------------------
# Views
# --------------------------------------------------------------------------


#: How long "the crop is still standing" holds a field open before it asks
#: again. Long enough not to nag, short enough that a field cannot be held
#: open for ever by one tap.
STILL_STANDING_DAYS = 30


def expected_harvest(kb: KB, farm: Farm, today: date | None = None,
                     *, allow_fetch: bool = False) -> phenology.Harvest:
    """When this field's crop is expected off — predicted, not assumed.

    A crop matures on accumulated warmth rather than on a number of days, so
    this is read from the heat that has actually fallen on this field. The flat
    per-crop duration is the fallback for a field with no weather yet, not the
    answer.
    """
    return phenology.predict(kb, farm, today=today, allow_fetch=allow_fetch)


def season_end_on(kb: KB, farm: Farm, today: date | None = None) -> date:
    """The day this field is taken to have gone quiet.

    The predicted harvest plus a grace, so a wet week or a late contractor does
    not make the app give up on a standing crop. A farmer who has said the crop
    is still there holds it open from the day they said so.

    What this replaced read the last stage's upper das bound, which is an open
    sentinel of 400 days: a field was flagged only after more than a year, and
    counted upward the whole time.
    """
    end = expected_harvest(kb, farm, today).on + timedelta(days=phenology.HARVEST_GRACE_DAYS)
    if farm.season_check_on:
        return max(end, farm.season_check_on + timedelta(days=STILL_STANDING_DAYS))
    return end


def note_canopy_collapse(db: Session, kb: KB, farm: Farm) -> date | None:
    """Record the day the satellite watched this field's canopy go.

    A ripening crop lets its NDVI down gently; a cut one falls off a cliff.
    That is the closest thing the app has to watching the harvest happen, and
    it is worth more than any degree-day sum — so it is stored, not guessed at
    again on every read. It still is not a harvest record: nobody has said the
    crop came off, only that the field stopped being green.
    """
    from app.engine import satellite  # noqa: PLC0415  optional, and it reaches the network

    if farm.harvest_seen_on or not farm.agro_polygon_id or not satellite.configured():
        return farm.harvest_seen_on
    try:
        series = satellite.ndvi_series(farm.agro_polygon_id)
    except satellite.SatelliteUnavailable:
        return None
    sown = kb.sown_on(farm.crop, farm.sowing_date, farm.date_basis, farm.state)
    seen = phenology._senesced([{"on": r["on"], "mean": r.get("mean")} for r in series], sown)
    if seen:
        farm.harvest_seen_on = seen
        db.commit()
    return seen


def settle_season(db: Session, kb: KB, farm: Farm, today: date | None = None) -> bool:
    """Let a field that is past its season go quiet, without anyone asking.

    This is the half a button could never fix. The ordinary case is a farmer
    who simply stops opening the app once the crop is off, and for that farmer
    every one of these states used to go on as if the crop were still there:
    the days climbing, the stage reading off a calendar that ran out, the risk
    engine scoring blast on bare ground, the field counted in a district's
    growing total.

    It is deliberately not a harvest. Nobody has said the crop came off, so
    nothing is written into the field's history and no date is invented; the
    field moves to 'dormant' and asks. Idempotent, and cheap enough to run on
    every read of a farmer's own list.
    """
    if farm.status != "growing" or (today or date.today()) <= season_end_on(kb, farm, today):
        return False
    farm.status = "dormant"
    return True


def settle_seasons(db: Session, kb: KB, farms: list[Farm], today: date | None = None) -> int:
    """settle_season over a list, committing once if anything moved."""
    moved = sum(settle_season(db, kb, f, today) for f in farms)
    if moved:
        db.commit()
    return moved


def still_standing(db: Session, kb: KB, farm: Farm, on: date | None = None) -> dict:
    """The farmer says the crop is still in the field.

    A season end read off a crop calendar is a generalisation. Some fields
    really do run past it, and for those this is the difference between a
    stopped clock and a disease warning that never arrives. The field goes back
    to growing and asks again in a month rather than staying open for ever.
    """
    farm.season_check_on = on or date.today()
    farm.status = "growing"
    db.commit()
    return {"status": farm.status, "season_check_on": farm.season_check_on.isoformat()}


def farm_view(kb: KB, farm: Farm, lang: str, today: date | None = None) -> dict:
    # The clock stops at whichever end this field has reached, and neither
    # needs anyone's permission: a harvested field stops at its harvest, a
    # dormant one at its season end. Without that, a rice plot sown in June
    # gains a day every morning for ever, and by spring the app calls it 260
    # days old and reads a maturing stage off bare ground.
    end = season_end_on(kb, farm, today)
    # Derived, not just read off the row. settle_season persists this the next
    # time a write-capable path runs, but a field is past its season the day it
    # is past its season — not the day something happens to notice. Reading it
    # only from the stored status is how a single farm's own screen went on
    # saying 380 days while the list said 160.
    harvest = expected_harvest(kb, farm, today)
    over = farm.status == "dormant" or (
        farm.status == "growing" and (today or date.today()) > end)
    status = "dormant" if over else farm.status
    # A dormant field's age is frozen at the harvest we predicted, not at the
    # grace deadline that followed it: the grace is how long we waited before
    # giving up on an answer, not three more weeks of growing.
    asof = (farm.harvested_on if status == "fallow" and farm.harvested_on
            else harvest.on if status == "dormant" else today)
    stage, das = kb.stage_of(farm, asof)
    return {
        "id": farm.id,
        "farmer_name": farm.farmer_name,
        "crop": farm.crop,
        "crop_name": tr(kb.crops[farm.crop]["names"], lang),
        "photo_diagnosis": kb.crops[farm.crop]["photo_diagnosis"],
        "variety": farm.variety,
        "state": farm.state,
        "district": farm.district,
        "village": farm.village,
        "lat": farm.lat,
        "lon": farm.lon,
        "location_source": farm.location_source or "district",
        "area_acres": farm.area_acres,
        "sowing_date": farm.sowing_date.isoformat(),
        "date_basis": farm.date_basis,
        "stage": stage,
        "stage_name": kb.stage_name(farm.crop, stage, lang),
        "das": das,
        "lang": farm.lang,
        "is_demo": farm.is_demo,
        # A showcase field with no owner: shown to every visitor, changed by
        # none of them. The app offers them a field of their own instead of
        # letting them edit what the next visitor walks into.
        "read_only": bool(farm.is_demo and farm.user_id is None),
        "status": status,
        "harvested_on": farm.harvested_on.isoformat() if farm.harvested_on else None,
        # Past its crop's season and waiting on the farmer. The field has
        # already stopped counting; what it wants now is the one thing only
        # they know — whether the crop came off, and when.
        "season_over": over,
        "season_end_on": end.isoformat(),
        # What the field is predicted to do, and how much that prediction is
        # worth: read from this field's own weather where there is any, and
        # from the crop's typical duration where there is not.
        "expected_harvest": harvest.to_json(),
        "season_check_on": farm.season_check_on.isoformat() if farm.season_check_on else None,
        "seasons": db_seasons_count(farm),
    }


def _pred_view(kb: KB, p: gate.Prediction, lang: str) -> dict:
    crop = gate.crop_of(p.target)
    if p.target in kb.targets:
        v = kb.target_view(p.target, lang)
    elif gate.is_healthy(p.target) and crop in kb.crops:
        name = tr(HEALTHY_NAME, lang).format(crop=tr(kb.crops[crop]["names"], lang))
        v = {"id": p.target, "name": name, "signature": "", "crop": crop}
    else:
        v = {"id": p.target, "name": p.target.replace("_", " "), "signature": "", "crop": gate.crop_of(p.target)}
    return v | {"confidence": round(p.confidence, 4)}


def db_seasons_count(farm: Farm) -> int:
    """How many seasons this field has finished. Lazily loaded, so a view that
    does not ask pays nothing."""
    return len(farm.seasons)


def close_season(db: Session, farm: Farm, *, on: date | None = None, note: str | None = None) -> dict:
    """The crop is off. The field stays; what grew on it becomes history.

    Nothing is deleted and nothing is cloned: the same row goes quiet until the
    farmer sows again, and the risk engine leaves a fallow field alone rather
    than warning about a crop that is not there."""
    on = on or date.today()
    ending = farm.season_no
    db.add(Season(farm_id=farm.id, season_no=ending, crop=farm.crop, variety=farm.variety,
                  sowing_date=farm.sowing_date, date_basis=farm.date_basis, harvested_on=on,
                  note=(note or "").strip()[:200] or None))
    farm.status, farm.harvested_on = "fallow", on
    farm.season_check_on = farm.harvest_seen_on = None

    # An open problem belongs to the season that has just ended, and a
    # follow-up is a question about a crop that is no longer in the ground.
    problems = db.scalars(select(Problem).where(
        Problem.farm_id == farm.id, Problem.season_no == ending, Problem.status == "open")).all()
    for p in problems:
        p.status = "closed"
    if problems:
        pids = [p.id for p in problems]
        db.execute(sql_delete(FollowUp).where(
            FollowUp.problem_id.in_(pids), FollowUp.response.is_(None)))
        # And the officer's side of the same question. A case left open on a
        # field whose crop is off sits in a district queue being counted,
        # routed and chased, for a plant nobody can go and look at — the
        # officer's time is the scarcest thing in this system.
        now = datetime.now(UTC)
        for case in db.scalars(select(Case).where(Case.problem_id.in_(pids),
                                                  Case.status.in_(("open", "pending_lab")))):
            case.status, case.resolved_at = "resolved", now
        withdraw_referrals(db, pids)

    # The field moves on to the next season here rather than when it is sown
    # again, so the moment the crop is off, this season's warnings, problems
    # and advisories stop being anybody's business. They are kept — they are
    # the field's history — they are simply no longer live.
    farm.season_no = ending + 1
    db.commit()
    return {"status": farm.status, "harvested_on": on.isoformat(), "season_no": farm.season_no}


def sow_again(db: Session, kb: KB, farm: Farm, *, crop: str, sowing_date: date,
              date_basis: str = "sown", variety: str | None = None) -> dict:
    """The next season on the same field.

    This is the whole point of the status: a farmer who grows rice again in
    June does not register the field a second time, so their list of farms
    stays the list of their fields."""
    if crop not in kb.crops:
        raise ValueError(f"unknown crop {crop}")
    if sowing_date > date.today():
        raise ValueError("sowing date is in the future")
    if farm.status != "fallow":
        # A field that went dormant is closed at the season end it stopped at,
        # not at today: that is the honest date for the crop that was on it.
        assumed = expected_harvest(kb, farm).on if farm.status == "dormant" else date.today()
        close_season(db, farm, on=min(assumed, sowing_date, date.today()))
    farm.crop, farm.variety = crop, (variety or None)
    farm.sowing_date, farm.date_basis = sowing_date, date_basis
    farm.status, farm.harvested_on = "growing", None
    farm.season_check_on = farm.harvest_seen_on = None
    db.commit()
    return {"status": farm.status, "crop": farm.crop, "sowing_date": farm.sowing_date.isoformat()}


PLACE_FIELDS = ("state", "district", "taluka", "village")


def propagate_place(db: Session, user: User, before: dict, after: dict) -> int:
    """Carry a corrected address down to the fields that were sitting on it.

    A farm row keeps its own village and district — they drive the weather, the
    rainfall normals and which officer the case reaches — so correcting the
    profile changed one row and left every screen showing the old spelling.
    That is the bug: the farmer pressed save, saw nothing change, and had no
    way to tell the app it was wrong.

    A field that was carrying the old answer, or carrying nothing, follows the
    correction. A field the farmer deliberately placed somewhere else keeps its
    own, because a farmer with land in two villages means both.
    """
    changed = {f: after[f] for f in PLACE_FIELDS if after.get(f) and after.get(f) != before.get(f)}
    if not changed:
        return 0
    district = after.get("district")
    moved = 0
    for farm in db.scalars(select(Farm).where(Farm.user_id == user.id)):
        touched = False
        for field, value in changed.items():
            current = getattr(farm, field, None)
            if current not in (None, "", before.get(field)):
                continue  # the farmer put this field somewhere of its own
            # A village or a taluka only means anything inside its district. A
            # farmer correcting the spelling of their own village must not
            # stamp it onto a plot they hold two districts away, which is what
            # a blanket "it was blank, fill it in" would do.
            if field in ("village", "taluka") and district and farm.district != district:
                continue
            setattr(farm, field, value)
            touched = True
        moved += touched
    if moved:
        db.commit()
    return moved


def delete_farm(db: Session, farm: Farm) -> None:
    """Remove a field and everything that hangs off it.

    This is the escape hatch for the mess the season switch exists to prevent:
    a farmer who registered the same plot again every June, and now has four
    copies of one field. Closing a season keeps the row; this takes it away.

    It is a real delete, in one transaction and in dependency order, because a
    farm that is merely hidden still turns up in a district sweep and still
    counts in an officer's totals. An expert case open on this field goes with
    it — the farmer has withdrawn the field, so there is nothing left to
    confirm.
    """
    pids = list(db.scalars(select(Problem.id).where(Problem.farm_id == farm.id)))
    cids = list(db.scalars(select(Case.id).where(Case.problem_id.in_(pids)))) if pids else []

    # A referral points at a case, a problem and a confirmation, so it goes
    # before all three.
    if pids:
        db.execute(sql_delete(LabReferral).where(LabReferral.problem_id.in_(pids)))
    # Confirmations point at both a case and a problem, so they go next.
    if cids:
        db.execute(sql_delete(Confirmation).where(Confirmation.case_id.in_(cids)))
    if pids:
        db.execute(sql_delete(Confirmation).where(Confirmation.problem_id.in_(pids)))
    # Alerts carry a case id, so they clear before the cases do. A neighbour's
    # warning stays, without the case it came from: the disease was confirmed,
    # and taking the field off the app does not make it any less so.
    db.execute(sql_delete(Alert).where(Alert.farm_id == farm.id))
    if cids:
        db.execute(sql_update(Alert).where(Alert.source_case_id.in_(cids)).values(source_case_id=None))
    if pids:
        for model in (Diagnosis, Observation, Advisory, FollowUp):
            db.execute(sql_delete(model).where(model.problem_id.in_(pids)))
        db.execute(sql_delete(Case).where(Case.problem_id.in_(pids)))
    db.execute(sql_delete(Problem).where(Problem.farm_id == farm.id))
    # The device keys too: a probe must not be left holding a live key to a
    # field that is gone. After the counts, which say which trap sent them.
    for model in (Season, TrapReading, FarmDevice, SensorReading, LiveScan, Notice,
                  PushSubscription, SprayLog, EmailLog):
        db.execute(sql_delete(model).where(model.farm_id == farm.id))
    db.delete(farm)
    db.commit()


def alert_view(kb: KB, a: Alert, lang: str) -> dict:
    t = kb.targets[a.target]
    return {
        "id": a.id,
        "farm_id": a.farm_id,
        "target": a.target,
        "name": tr(t["names"], lang),
        "crop": t["crop"],
        "tier": t["tier"],
        "trigger": a.trigger,
        "level": a.level,
        "reason": risk.reason_text(a.reason, lang),
        "tasks": trl(a.tasks, lang),
        "issued_on": a.issued_on.isoformat(),
        "outcome": a.outcome,
        "can_photo": t["tier"] == "diagnosable" and kb.crops[t["crop"]]["photo_diagnosis"],
    }


# How far back the field picker looks, and which of two alerts outranks the
# other. A week is the window a farmer would call "right now" in the field.
PICKER_DAYS = 7
_LEVEL_RANK = {"high": 3, "medium": 2, "low": 1}


def farm_flags(db: Session, kb: KB, farm_ids: list[int], lang: str,
               today: date | None = None) -> dict[int, dict]:
    """The worst thing standing against each field this week, in one query.

    The picker is the screen that asks which field we are protecting today. It
    could only list names, so a farmer with three fields had to open all three
    to find out which one the app was worried about -- and the answer was
    already on the server. One batched read, because this runs on every
    landing.
    """
    if not farm_ids:
        return {}
    since = (today or date.today()) - timedelta(days=PICKER_DAYS)
    rows = db.scalars(
        select(Alert).where(Alert.farm_id.in_(farm_ids), Alert.issued_on >= since)
    ).all()
    worst: dict[int, Alert] = {}
    for a in rows:
        held = worst.get(a.farm_id)
        rank = (_LEVEL_RANK.get(a.level, 0), a.issued_on, a.id)
        if held is None or rank > (_LEVEL_RANK.get(held.level, 0), held.issued_on, held.id):
            worst[a.farm_id] = a
    return {
        fid: {
            "level": a.level,
            "name": tr(kb.targets[a.target]["names"], lang) if a.target in kb.targets else a.target,
            "issued_on": a.issued_on.isoformat(),
            "answered": a.outcome is not None,
        }
        for fid, a in worst.items()
    }


def _image_url(path: str | None) -> str | None:
    return f"/media/{path}" if path else None


# --------------------------------------------------------------------------
# Diagnosis
# --------------------------------------------------------------------------


def save_upload(image_bytes: bytes) -> str:
    img = vision.open_image(image_bytes)
    img.thumbnail((1280, 1280))
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.jpg"
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    (UPLOAD_DIR / name).write_bytes(buf.getvalue())
    return name


def prior_counts(db: Session, district: str, crop: str) -> dict[str, tuple[int, int]]:
    rows = db.scalars(
        select(LabelPrior).where(LabelPrior.district == district, LabelPrior.crop == crop)
    ).all()
    return {r.target: (r.confirmed, r.corrected) for r in rows}


def _open_cases_like(farm: Farm):
    """The cases a farmer is actually waiting behind.

    Counted over every open case in the database, the position was not their
    position and the ETA was not their wait: it included other districts, whose
    officers will never see this case, and it counted across the demo line in
    both directions. assign_case routes on the district and that line
    (officers_for), so the queue a farmer stands in is the one those two
    define, and telling them otherwise is a number this app has no business
    being confident about."""
    return (select(Case.id)
            .join(Problem, Problem.id == Case.problem_id)
            .join(Farm, Farm.id == Problem.farm_id)
            .where(Case.status == "open",
                   Farm.district == farm.district,
                   Farm.is_demo.is_(bool(farm.is_demo))))


def _queue_position(db: Session, case: Case) -> int:
    problem = db.get(Problem, case.problem_id)
    farm = db.get(Farm, problem.farm_id) if problem else None
    if farm is None:
        return 1
    ahead = db.scalar(
        select(func.count()).select_from(_open_cases_like(farm).where(Case.id < case.id).subquery())
    )
    return (ahead or 0) + 1


def case_briefs(db: Session, cases: list[Case]) -> dict[int, dict]:
    """Briefs for a whole queue in three queries instead of three per case.

    The production database is remote, so an N+1 here is not a few microseconds
    — it is a round trip each, and the queue took seconds to open."""
    if not cases:
        return {}
    # One query for every open case with the two things that decide which queue
    # it sits in, then a position inside each queue rather than across the lot.
    rows = db.execute(
        select(Case.id, Farm.district, Farm.is_demo)
        .join(Problem, Problem.id == Case.problem_id)
        .join(Farm, Farm.id == Problem.farm_id)
        .where(Case.status == "open").order_by(Case.id)).all()
    seen: dict[tuple[str | None, bool], int] = {}
    position: dict[int, int] = {}
    for cid, district, is_demo in rows:
        queue = (district, bool(is_demo))
        seen[queue] = seen.get(queue, 0) + 1
        position[cid] = seen[queue]
    officer_ids = {c.assigned_to for c in cases if c.assigned_to}
    names = dict(db.execute(select(User.id, User.name).where(User.id.in_(officer_ids))).all()) if officer_ids else {}
    out = {}
    for c in cases:
        pos = position.get(c.id, 0) if c.status == "open" else 0
        out[c.id] = {
            "id": c.id, "status": c.status, "reason": c.reason,
            "queue_position": pos, "eta_minutes": pos * CASE_ETA_MINUTES_PER_POSITION,
            "assigned_to": c.assigned_to, "assigned_name": names.get(c.assigned_to),
            # The clock the case moves on by. An officer should be able to see
            # what they are being held to, not discover it when the case leaves.
            "respond_by": c.response_due_at.isoformat() if c.response_due_at else None,
            "handovers": c.handovers or 0,
        }
    return out


def case_brief(db: Session, case: Case) -> dict:
    pos = _queue_position(db, case) if case.status == "open" else 0
    officer = db.get(User, case.assigned_to) if case.assigned_to else None
    return {
        "id": case.id,
        "status": case.status,
        "reason": case.reason,
        "queue_position": pos,
        "eta_minutes": pos * CASE_ETA_MINUTES_PER_POSITION,
        "assigned_to": case.assigned_to,
        "assigned_name": officer.name if officer else None,
        "respond_by": case.response_due_at.isoformat() if case.response_due_at else None,
        "handovers": case.handovers or 0,
        "response_hours": CASE_RESPONSE_HOURS,
    }


def officers_for(db: Session, district: str | None, demo: bool = False,
                 crop: str | None = None, kind: str | None = None) -> list[assign.Candidate]:
    """Verified officers who cover this district, with the load each is carrying.

    Demo and real never mix: a showcase farm's case goes to a demo officer, and
    a farmer who signed up for their own field is never reviewed by whoever
    tapped "try the demo". Nobody covering the district? Fall back to every
    officer on the same side of that line, so a case is never stranded."""
    rows = db.execute(
        select(User.id, ExpertProfile.districts, ExpertProfile.crops, ExpertProfile.specialities)
        .join(ExpertProfile, ExpertProfile.user_id == User.id)
        .where(User.role == "expert", ExpertProfile.verified.is_(True),
               User.is_demo.is_(demo))
    ).all()
    user_ids = [r[0] for r in rows]
    if not user_ids:
        return []
    wanted = assign.SPECIALITY_FOR_KIND.get(kind or "")
    fit = {r[0]: (bool(district and district in (r[1] or [])),
                  bool(crop and crop in (r[2] or [])),
                  bool(wanted and wanted in (r[3] or []))) for r in rows}

    open_counts = dict(db.execute(
        select(Case.assigned_to, func.count(Case.id))
        .where(Case.assigned_to.in_(user_ids), Case.status == "open")
        .group_by(Case.assigned_to)
    ).all())
    # Last activity: the most recent case they were handed or finished.
    last_active = dict(db.execute(
        select(Case.assigned_to, func.max(func.coalesce(Case.resolved_at, Case.assigned_at)))
        .where(Case.assigned_to.in_(user_ids))
        .group_by(Case.assigned_to)
    ).all())
    return [assign.Candidate(uid, open_counts.get(uid, 0), last_active.get(uid), *fit[uid])
            for uid in user_ids]


def case_is_visible_to(db: Session, case: Case, user: User | None) -> bool:
    """Whose case this is to read.

    Two lines, both checked on every case route and not only in the list, so an
    id cannot be guessed across either:

      the demo line   a demo account sees demo farms, a real account real ones;
      the desk        an officer sees the cases routed to them, and not their
                      colleagues'. A case carries a farmer's name, their
                      village, photographs of their field and an officer's
                      verdict on it; there is no reason for the whole district's
                      staff to read each other's. A supervisor sees all of it,
                      because routing a backlog and answering for the office is
                      the job.
    """
    if user is None:
        return True  # sign-in is off (older flow tests); the routers guard that
    problem = db.get(Problem, case.problem_id)
    if not (problem and problem.farm.is_demo == user.is_demo):
        return False
    if is_supervisor(db, user):
        return True
    # Unassigned means no officer covers that district yet: it belongs to
    # whoever can take it rather than to nobody.
    return case.assigned_to in (None, user.id)


def is_supervisor(db: Session, user: User | None) -> bool:
    """With sign-in off there is nobody to be, so there is nothing to withhold —
    the same convention as auth.can_open_farm, and the older flow tests rely on
    it.

    Verified as well as ranked, the pair auth.require_supervisor reads: the rank
    comes from the district office, and an account the office has not let in has
    nothing from it."""
    if not config.AUTH_ENFORCE:
        return True
    profile = db.get(ExpertProfile, user.id) if user and user.role == "expert" else None
    return bool(profile and profile.supervisor and profile.verified)


def workload(db: Session, district: str | None = None, demo: bool = False) -> list[dict]:
    """Every verified officer, what they are holding, and how long the oldest
    case has waited. The district office reads this before it rebalances;
    `district` narrows it to the officers who actually cover one."""
    rows = db.execute(
        select(User.id, User.name, ExpertProfile.districts, ExpertProfile.designation)
        .join(ExpertProfile, ExpertProfile.user_id == User.id)
        .where(User.role == "expert", ExpertProfile.verified.is_(True), User.is_demo.is_(demo))
        .order_by(User.name)
    ).all()
    if district:
        covering = [r for r in rows if district in (r[2] or [])]
        rows = covering or rows  # nobody covers it: show everyone rather than nobody
    if not rows:
        return []
    # Three queries for the whole board, not two per officer: a district can have
    # eighty desks and the database is a network hop away.
    ids = [r[0] for r in rows]
    # Only cases from this side of the demo line count towards a desk's load.
    on_side = (select(Case.assigned_to, Case.status, Case.created_at, Case.id)
               .join(Problem, Problem.id == Case.problem_id)
               .join(Farm, Farm.id == Problem.farm_id)
               .where(Case.assigned_to.in_(ids), Farm.is_demo.is_(demo))).subquery()
    counts = {
        (uid, status): n
        for uid, status, n in db.execute(
            select(on_side.c.assigned_to, on_side.c.status, func.count(on_side.c.id))
            .group_by(on_side.c.assigned_to, on_side.c.status)
        ).all()
    }
    oldest = dict(db.execute(
        select(on_side.c.assigned_to, func.min(on_side.c.created_at))
        .where(on_side.c.status == "open")
        .group_by(on_side.c.assigned_to)
    ).all())
    now = datetime.now()
    out = []
    for uid, name, districts, designation in rows:
        first = oldest.get(uid)
        out.append({
            "user_id": uid, "name": name, "designation": designation,
            "districts": districts or [],
            "open_cases": counts.get((uid, "open"), 0),
            "resolved_cases": counts.get((uid, "resolved"), 0),
            "oldest_wait_hours": round((now - first).total_seconds() / 3600, 1) if first else None,
        })
    return out


def route_unassigned(db: Session, demo: bool = False) -> dict:
    """Hand every unplaced open case to an officer. What the district office
    presses after verifying new officers, or when a backlog built up while
    nobody covered a district."""
    cases = db.scalars(
        select(Case).join(Problem, Problem.id == Case.problem_id)
        .join(Farm, Farm.id == Problem.farm_id)
        .where(Case.status == "open", Case.assigned_to.is_(None), Farm.is_demo.is_(demo))
        .order_by(Case.id)
    ).all()
    placed = 0
    for case in cases:
        problem = db.get(Problem, case.problem_id)
        if problem and assign_case(db, case, problem.farm) is not None:
            placed += 1
    db.commit()
    return {"considered": len(cases), "assigned": placed}


def reassign_case(db: Session, case: Case, to_user_id: int | None) -> int | None:
    """Hand a case to a named officer, or let the router pick the freest one."""
    if to_user_id is not None:
        officer = db.get(User, to_user_id)
        if officer is None or officer.role != "expert":
            raise ValueError("not an officer")
        case.assigned_to = to_user_id
        case.assigned_at = datetime.now()
        db.flush()
        return to_user_id
    problem = db.get(Problem, case.problem_id)
    holder = case.assigned_to
    case.assigned_to = None  # so the router does not count this case against its current holder
    db.flush()
    # Handing a case on means handing it to somebody else; the holder is only
    # eligible again when they are the district's one officer.
    picked = assign_case(db, case, problem.farm, exclude={holder} if holder else set())
    return picked if picked is not None else assign_case(db, case, problem.farm)


def assign_case(db: Session, case: Case, farm: Farm, exclude: set[int] | None = None,
                kb: KB | None = None) -> int | None:
    """Route a case to the officer who should answer it (app.engine.assign).

    Also starts the clock: the officer it lands on has CASE_RESPONSE_HOURS to
    answer, and after that sweep_overdue_cases moves it on without anybody
    having to notice."""
    problem = db.get(Problem, case.problem_id)
    target = problem.target if problem else None
    kind = None
    if target and kb is not None:
        kind = (kb.targets.get(target) or {}).get("kind")
    candidates = officers_for(db, farm.district, demo=farm.is_demo, crop=farm.crop, kind=kind)
    skip = set(exclude or set()) | set(case.passed_over or [])
    picked = assign.pick(candidates, exclude=skip)
    if picked is not None:
        case.assigned_to = picked
        case.assigned_at = datetime.now()
        case.response_due_at = case.assigned_at + timedelta(hours=CASE_RESPONSE_HOURS)
        db.flush()
    return picked


def sweep_overdue_cases(db: Session, demo: bool = False, kb: KB | None = None,
                        now: datetime | None = None) -> dict:
    """Move every case whose holder let the clock run out.

    The district promises a farmer 24 hours. One desk gets eight of them; past
    that the case goes to the next eligible officer, and the desk that did not
    answer is recorded and passed over while anyone else is eligible. After
    MAX_CASE_HANDOVERS the passing stops: a case nobody answers is a staffing
    problem, and circulating it forever is how that stays invisible."""
    now = now or datetime.now()
    overdue = db.scalars(
        select(Case).join(Problem, Problem.id == Case.problem_id)
        .join(Farm, Farm.id == Problem.farm_id)
        .where(Case.status == "open", Case.assigned_to.is_not(None),
               Case.response_due_at.is_not(None), Case.response_due_at < now,
               Case.handovers < MAX_CASE_HANDOVERS, Farm.is_demo.is_(demo),
               or_(Case.snoozed_until.is_(None), Case.snoozed_until <= now))
    ).all()
    moved, stuck = 0, 0
    for case in overdue:
        problem = db.get(Problem, case.problem_id)
        if problem is None:
            continue
        held = case.assigned_to
        case.passed_over = [*(case.passed_over or []), held] if held else (case.passed_over or [])
        picked = assign_case(db, case, problem.farm, kb=kb)
        if picked is None or picked == held:
            # Nobody else is eligible. Leave it where it is, give the desk a
            # fresh clock so it is not swept every half hour, and let the
            # overdue count in front of a supervisor say what is happening.
            case.response_due_at = now + timedelta(hours=CASE_RESPONSE_HOURS)
            stuck += 1
            continue
        case.handovers = (case.handovers or 0) + 1
        moved += 1
        office_log = {"from_user_id": held, "to_user_id": picked, "handover": case.handovers}
        db.add(OfficerAction(actor_id=None, actor_name="AnnRakshak", action="auto_handover",
                             subject="case", subject_id=case.id, detail=office_log,
                             is_demo=demo))
    db.commit()
    return {"considered": len(overdue), "moved": moved, "stayed": stuck}


def escalate(db: Session, problem: Problem, reason: str) -> Case:
    # A case waiting on a plant clinic counts as already with the office: the
    # officer has seen this problem and sent a sample. Opening a second case
    # for it would put the same field in the queue twice and leave the
    # referral attached to the one nobody is looking at. But something has
    # happened that a laboratory cannot answer — the farmer says it is worse —
    # so the case comes back to the desk while the sample is still out.
    existing = db.scalar(select(Case).where(Case.problem_id == problem.id,
                                            Case.status.in_(("open", "pending_lab"))))
    if existing:
        if existing.status == "pending_lab":
            _back_to_the_desk(db, existing, problem.farm, reason)
        return existing
    case = Case(problem_id=problem.id, reason=reason)
    db.add(case)
    db.flush()
    assign_case(db, case, problem.farm)
    return case


def _back_to_the_desk(db: Session, case: Case, farm: Farm, reason: str) -> None:
    """Put a case that was waiting on a laboratory back in the officer's queue.

    With a fresh clock, because the old one ran out while the sample was
    travelling and the sweep would take the case off this desk at once. It goes
    back to the officer who sent the sample: they know what was in the bag."""
    case.status, case.reason, case.snoozed_until = "open", reason, None
    if case.assigned_to is None:
        assign_case(db, case, farm)
    else:
        case.assigned_at = datetime.now()
        case.response_due_at = case.assigned_at + timedelta(hours=CASE_RESPONSE_HOURS)
    db.flush()


def _schedule_followup(db: Session, problem: Problem, today: date | None = None) -> FollowUp:
    """The one open question on this problem, asked once.

    A problem can be advised more than once — a second opinion, a re-decide
    after the model is retrained, the same photograph sent twice — and each
    one used to add another follow-up. They all come due on the same day and
    ask the same question about the same disease, so the farmer's home screen
    stacked identical cards and answering one left the rest sitting there.
    Seen on the demonstration rice field: problem 121 with two.

    An *answered* follow-up is not in the way, which is what lets
    `respond_followup` schedule the next round: it sets the response before
    it asks for one, and the query below flushes that first.
    """
    open_already = db.scalar(
        select(FollowUp)
        .where(FollowUp.problem_id == problem.id, FollowUp.response.is_(None))
        .order_by(FollowUp.id)
    )
    if open_already:
        return open_already
    fu = FollowUp(problem_id=problem.id, due_on=(today or date.today()) + timedelta(days=FOLLOWUP_DUE_DAYS))
    db.add(fu)
    db.flush()
    return fu


def _advise(db: Session, kb: KB, problem: Problem, target: str, source: str, lang: str, farm: Farm) -> dict:
    problem.target = target
    db.add(Advisory(problem_id=problem.id, target=target, source=source))
    fu = _schedule_followup(db, problem)
    return {
        "advisory": advisory_engine.compose(kb, target, lang, farm.area_acres),
        "followup": {"id": fu.id, "due_on": fu.due_on.isoformat()},
    }


def diagnose(
    db: Session, kb: KB, farm: Farm, image_bytes: bytes, lang: str, scenario: str | None = None,
    client_ref: str | None = None,
) -> dict:
    image_path = save_upload(image_bytes)
    problem = Problem(farm_id=farm.id, client_ref=client_ref)
    db.add(problem)
    db.flush()

    base = {"problem_id": problem.id, "image_url": _image_url(image_path)}

    if not kb.crops[farm.crop]["photo_diagnosis"]:
        db.add(Diagnosis(
            problem_id=problem.id, image_path=image_path, topk=[], gate_outcome="escalate",
            gate_reason="CROP_NOT_SUPPORTED", confidence=0.0, model_version="none", is_stub=False,
        ))
        case = escalate(db, problem, "CROP_NOT_SUPPORTED")
        db.commit()
        return base | {
            "is_stub": False, "model_version": "none",
            "gate": {"outcome": "escalate", "reason": "CROP_NOT_SUPPORTED", "confidence": 0.0,
                     "threshold": 0.0, "alternatives": []},
            "message": msg("CROP_NOT_SUPPORTED", lang),
            "case": case_brief(db, case),
        }

    raw = vision.classify(image_bytes, farm.crop, scenario)
    topk = prior.apply_prior(raw, prior_counts(db, farm.district, farm.crop))
    decision = gate.decide(
        topk,
        farm_crop=farm.crop,
        tier_of=lambda t: kb.targets.get(t, {}).get("tier"),
        has_advisory=lambda t: t in kb.advisories,
        cue_for=kb.cue_for,
    )
    diag = Diagnosis(
        problem_id=problem.id,
        image_path=image_path,
        topk=[{"target": p.target, "confidence": p.confidence} for p in topk.predictions],
        gate_outcome=decision.outcome,
        gate_reason=decision.reason,
        confidence=decision.confidence,
        model_version=topk.model_version,
        is_stub=topk.is_stub,
        heatmap=topk.heatmap,
    )
    db.add(diag)
    db.flush()

    result = base | {
        "diagnosis_id": diag.id,
        "is_stub": topk.is_stub,
        "model_version": topk.model_version,
        "heatmap": topk.heatmap,
        "prior_bias": topk.prior_bias,
        "gate": {
            "outcome": decision.outcome,
            "reason": decision.reason,
            "confidence": round(decision.confidence, 4),
            "threshold": decision.threshold,
            "alternatives": [_pred_view(kb, p, lang) for p in decision.alternatives],
        },
        "message": msg(decision.reason, lang),
    }

    if decision.outcome == "advise":
        top = decision.alternatives[0].target
        if gate.is_healthy(top):
            problem.target, problem.status, problem.severity = top, "resolved", "low"
            problem.resolved_at = datetime.now(UTC)
            result["healthy_note"] = advisory_engine.healthy_note(lang)
        else:
            result |= _advise(db, kb, problem, top, "model", lang, farm)
    elif decision.outcome == "clarify":
        cue = next(c for c in kb.cues if c["id"] == decision.cue_id)
        result["clarify"] = _clarify_view(kb, cue, decision.alternatives[0].target, lang)
    elif decision.outcome == "escalate":
        case = escalate(db, problem, decision.reason)
        result["case"] = case_brief(db, case)
    else:  # retake
        problem.status = "resolved"
        problem.resolved_at = datetime.now(UTC)

    db.commit()
    return result


def _clarify_view(kb: KB, cue: dict, top: str, lang: str) -> dict:
    """The question and the two answers it can lead to: the model's own guess
    first, then the other half of the pair the question separates — which is
    the runner-up for two close guesses, and the usual look-alike for a
    confirmation."""
    other = next(t for t in cue["pair"] if t != top) if top in cue["pair"] else cue["pair"][1]
    first = top if top in cue["pair"] else cue["pair"][0]
    return {"cue_id": cue["id"], "question": tr(cue["question"], lang),
            "candidates": [kb.target_view(first, lang), kb.target_view(other, lang)]}


def result_view(db: Session, kb: KB, problem: Problem, lang: str) -> dict:
    """A photo check's result again, in `lang` and as things stand now (the
    question answered, or sent to an expert since). Same shape as diagnose()."""
    diag = db.scalars(select(Diagnosis).where(Diagnosis.problem_id == problem.id).order_by(Diagnosis.id)).first()
    if diag is None:
        raise ValueError("no photo check on this problem")
    preds = [gate.Prediction(p["target"], p["confidence"]) for p in diag.topk]
    top = preds[0].target if preds else None
    out = {
        "problem_id": problem.id, "image_url": _image_url(diag.image_path), "diagnosis_id": diag.id,
        "is_stub": diag.is_stub, "model_version": diag.model_version, "heatmap": diag.heatmap,
        "gate": {"outcome": diag.gate_outcome, "reason": diag.gate_reason, "confidence": round(diag.confidence, 4),
                 "threshold": gate.threshold_of(diag.gate_reason, top),
                 "alternatives": [_pred_view(kb, p, lang) for p in preds]},
        "message": msg(diag.gate_reason, lang),
    }
    case = db.scalars(select(Case).where(Case.problem_id == problem.id).order_by(Case.id.desc())).first()
    advisory = db.scalars(select(Advisory).where(Advisory.problem_id == problem.id)
                          .order_by(Advisory.id.desc())).first()
    if case is not None:  # asked for an expert, or the answer didn't settle it
        out["gate"] |= {"outcome": "escalate", "reason": case.reason}
        out |= {"message": msg(case.reason, lang), "case": case_brief(db, case)}
    elif advisory is not None:
        fu = db.scalars(select(FollowUp).where(FollowUp.problem_id == problem.id).order_by(FollowUp.id.desc())).first()
        out["gate"]["outcome"] = "advise"
        out |= {"advisory": advisory_engine.compose(kb, advisory.target, lang, problem.farm.area_acres),
                "followup": {"id": fu.id, "due_on": fu.due_on.isoformat()} if fu else None}
        if advisory.source == "doubt_doctor":
            out["resolved_target"] = advisory.target
    elif diag.gate_outcome == "advise" and top and gate.is_healthy(top):
        out["healthy_note"] = advisory_engine.healthy_note(lang)
    elif diag.gate_outcome == "clarify" and len(preds) > 1:
        cue = gate.clarify_cue(diag.gate_reason, preds[0].target, preds[1].target, kb.cue_for)
        if cue:
            out["clarify"] = _clarify_view(kb, cue, preds[0].target, lang)
    return out


def answer_clarify(db: Session, kb: KB, problem: Problem, cue_id: str, answer: str, lang: str) -> dict:
    cue = next((c for c in kb.cues if c["id"] == cue_id), None)
    if cue is None:
        raise ValueError(f"unknown cue {cue_id}")
    db.add(Observation(
        problem_id=problem.id, kind="doubt_doctor", cue_id=cue_id,
        question=tr(cue["question"], "en"), answer=answer,
    ))
    resolved = doubt.resolve(cue, answer)
    farm = problem.farm
    if resolved is None:
        case = escalate(db, problem, "ANSWER_DID_NOT_DISCRIMINATE")
        db.commit()
        return {
            "problem_id": problem.id, "outcome": "escalate",
            "message": msg("ANSWER_DID_NOT_DISCRIMINATE", lang), "case": case_brief(db, case),
        }
    out = _advise(db, kb, problem, resolved, "doubt_doctor", lang, farm)
    db.commit()
    return {"problem_id": problem.id, "outcome": "advise", "resolved_target": resolved, **out}


@lru_cache(maxsize=512)
def translate_note(text: str, lang: str) -> tuple[str, bool]:
    """Expert notes are typed in English; the farmer reads them in their own
    language via Sarvam-Translate. Falls back to the original text (flagged)
    rather than failing the whole view when the service is unavailable."""
    if lang == "en" or not text.strip():
        return text, False
    try:
        from app import voice  # noqa: PLC0415

        return voice.translate(text, "en", lang), True
    except Exception:
        return text, False


def _latest(db: Session, model, ids: list[int], *where) -> dict:
    """{problem_id: newest row} for many problems in one query."""
    rows = db.scalars(select(model).where(model.problem_id.in_(ids), *where).order_by(model.id)).all()
    return {r.problem_id: r for r in rows}  # ascending ids: the newest one wins


def problem_views(db: Session, kb: KB, problems: list[Problem], lang: str) -> list[dict]:
    """Views for a list of problems in five queries, not five per problem — the
    database may be a network hop away (Postgres in the cloud)."""
    ids = [p.id for p in problems]
    if not ids:
        return []
    diags = _latest(db, Diagnosis, ids)
    advs = _latest(db, Advisory, ids)
    cases = _latest(db, Case, ids)
    confs = _latest(db, Confirmation, ids)
    fus = _latest(db, FollowUp, ids, FollowUp.response.is_(None))
    labs = _latest(db, LabReferral, ids)
    return [_problem_view(db, kb, p, lang, diags.get(p.id), advs.get(p.id), cases.get(p.id),
                          confs.get(p.id), fus.get(p.id), labs.get(p.id)) for p in problems]


def problem_view(db: Session, kb: KB, problem: Problem, lang: str) -> dict:
    return problem_views(db, kb, [problem], lang)[0]


def verdict_by(kb: KB, conf: Confirmation, referral: LabReferral | None, lang: str) -> str:
    """Who the current label belongs to: the officer, or the laboratory whose
    result changed it."""
    if conf.officer_label is None:
        return conf.expert_name
    lab = kb.lab(referral.lab_id) if referral else None
    return kb.lab_name(lab, lang) if lab else tr(LABORATORY, lang)


def verdict_note(conf: Confirmation, referral: LabReferral | None) -> str | None:
    """The note that goes with the current label, for the office's own records:
    the laboratory's when its result changed the label, else the officer's."""
    if conf.officer_label is None:
        return conf.notes
    return referral.result_notes if referral else None


def latest_referrals(db: Session, problem_ids: list[int]) -> dict[int, LabReferral]:
    """{problem_id: its newest referral}."""
    return _latest(db, LabReferral, problem_ids) if problem_ids else {}


def _verdict_view(kb: KB, conf: Confirmation, referral: LabReferral | None, lang: str) -> dict:
    """The verdict on a problem, credited to whoever gave it.

    Once a laboratory has overruled the officer, the officer's note is about a
    disease that is not there — it may say what to spray for it — so it is kept
    on the record and off every screen that reads this."""
    by_lab = conf.officer_label is not None
    notes, translated = translate_note(conf.notes, lang) if conf.notes and not by_lab else (None, False)
    return {
        "verdict": conf.verdict, "final_label": conf.final_label,
        "expert_name": verdict_by(kb, conf, referral, lang),
        "by_laboratory": by_lab,
        "final_name": (tr(kb.targets[conf.final_label]["names"], lang)
                       if conf.final_label in kb.targets else verdict_name(conf.final_label, lang)),
        "notes": notes, "notes_translated": translated,
        "referred_to_lab": conf.referred_to_lab,
    }


def _problem_view(db: Session, kb: KB, problem: Problem, lang: str, last_diag, advisory_row, case, conf, fu,
                  referral=None) -> dict:
    target = problem.target
    return {
        "id": problem.id,
        "farm_id": problem.farm_id,
        "status": problem.status,
        "severity": problem.severity,
        "opened_at": problem.opened_at.isoformat() if problem.opened_at else None,
        "target": target,
        # An expert's "healthy" or "something else" clears problem.target,
        # because neither is a label the rest of the app can act on. The farmer
        # is still owed the answer.
        "name": (tr(kb.targets[target]["names"], lang) if target in kb.targets
                 else verdict_name(conf.final_label, lang) if conf else None),
        "image_url": _image_url(last_diag.image_path) if last_diag else None,
        "gate_outcome": last_diag.gate_outcome if last_diag else None,
        "gate_reason": last_diag.gate_reason if last_diag else None,
        # the part of an unfamiliar photo worth photographing up close
        "closer_region": (last_diag.heatmap or {}).get("closer_region") if last_diag else None,
        "confidence": last_diag.confidence if last_diag else None,
        "is_stub": last_diag.is_stub if last_diag else None,
        "advisory_source": advisory_row.source if advisory_row else None,
        "advisory": advisory_engine.compose(kb, advisory_row.target, lang, problem.farm.area_acres)
        # Advice to treat a disease must not outlive the finding that it is not
        # there: a later "healthy" or "something else" takes the ladder down.
        if advisory_row and not (conf and conf.final_label in SPECIAL_VERDICTS) else None,
        "case": case_brief(db, case) if case else None,
        "expert": _verdict_view(kb, conf, referral, lang) if conf else None,
        # Where the sample went, what to put in the bag, and what came back.
        # The pill that used to say "Sent to a laboratory" and nothing else is
        # the reason this is on the farmer's own screen rather than only the
        # officer's.
        "lab_referral": referral_view(
            kb, referral, lang, district=problem.farm.district,
            target_kind=kb.targets.get(target, {}).get("kind"),
        ) if referral else None,
        "followup": {"id": fu.id, "due_on": fu.due_on.isoformat(),
                     "due": fu.due_on <= date.today()} if fu else None,
    }


def respond_followup(db: Session, kb: KB, fu: FollowUp, response: str, lang: str,
                     *, image_bytes: bytes | None = None, note: str | None = None) -> dict:
    fu.response = response
    fu.responded_at = datetime.now(UTC)
    problem = db.get(Problem, fu.problem_id)
    out: dict = {"followup_id": fu.id, "response": response}
    if response == "improved":
        problem.status, problem.resolved_at = "resolved", datetime.now(UTC)
    elif response == "got_worse":
        problem.severity = "high"
        attach_report(db, problem, image_bytes=image_bytes, note=note, reason="FOLLOWUP_WORSE")
        case = escalate(db, problem, "FOLLOWUP_WORSE")
        out |= {"case": case_brief(db, case), "message": msg("FOLLOWUP_WORSE", lang)}
    else:
        nxt = _schedule_followup(db, problem)
        out["next_followup"] = {"id": nxt.id, "due_on": nxt.due_on.isoformat()}
    db.commit()
    return out


# --------------------------------------------------------------------------
# Expert
# --------------------------------------------------------------------------


def case_bundle(db: Session, kb: KB, case: Case, lang: str = "en") -> dict:
    problem = db.get(Problem, case.problem_id)
    farm = problem.farm
    diags = problem.diagnoses
    last = diags[-1] if diags else None
    obs = problem.observations
    traps = db.scalars(
        select(TrapReading).where(TrapReading.farm_id == farm.id, TrapReading.season_no == farm.season_no)
        .order_by(TrapReading.recorded_on.desc())
    ).all()[:10]
    alerts = db.scalars(
        select(Alert).where(Alert.farm_id == farm.id, Alert.season_no == farm.season_no)
        .order_by(Alert.issued_on.desc())
    ).all()[:10]
    fus = db.scalars(select(FollowUp).where(FollowUp.problem_id == problem.id)).all()
    history = db.scalars(
        select(Confirmation).join(Problem, Confirmation.problem_id == Problem.id)
        .where(Problem.farm_id == farm.id, Problem.season_no == farm.season_no, Problem.id != problem.id)
    ).all()
    return {
        "case": case_brief(db, case) | {"created_at": case.created_at.isoformat() if case.created_at else None},
        "farm": farm_view(kb, farm, lang),
        "problem": {"id": problem.id, "severity": problem.severity, "status": problem.status},
        "photos": [_image_url(d.image_path) for d in diags if d.image_path],
        "heatmaps": [d.heatmap for d in diags if d.image_path],  # aligned with photos; null = none
        "model": {
            "version": last.model_version if last else None,
            "is_stub": last.is_stub if last else None,
            "gate_reason": last.gate_reason if last else case.reason,
            "hypotheses": [
                _pred_view(kb, gate.Prediction(p["target"], p["confidence"]), lang) for p in (last.topk if last else [])
            ],
        },
        "doubt_doctor": [
            {"question": o.question, "answer": o.answer, "cue_id": o.cue_id} for o in obs if o.kind == "doubt_doctor"
        ],
        # What the farmer said in their own words. Stored before this but never
        # shown, which is half of why an escalated alert reached the office
        # with nothing an officer could read.
        "farmer_report": [
            {"question": o.question, "answer": o.answer} for o in obs if o.kind == "field_note"
        ],
        "followups": [{"due_on": f.due_on.isoformat(), "response": f.response} for f in fus],
        "trap_readings": [
            {"target": t.target, "recorded_on": t.recorded_on.isoformat(), "count": t.count,
             "traps": t.traps, "nights": t.nights, "per_trap_night": round(t.count / (t.traps * t.nights), 1)}
            for t in traps
        ],
        "recent_alerts": [alert_view(kb, a, lang) for a in alerts],
        "farm_history": [{"final_label": h.final_label, "verdict": h.verdict,
                          "on": h.created_at.date().isoformat() if h.created_at else None} for h in history],
        "candidate_labels": [
            kb.target_view(t, lang) for t, v in kb.targets.items() if v["crop"] == farm.crop
        ],
        "icar_referral": icar_referral(kb, [p["target"] for p in (last.topk if last else [])], farm.crop, lang),
        "satellite": case_satellite(db, kb, farm),
        # The plant clinics this field's sample can go to, the farmer's own
        # district first, so referring is a choice from a list rather than a
        # tick that means nothing.
        "labs": [kb.lab_view(x, lang, district=farm.district) for x in kb.labs_for(farm.district, farm.crop, (farm.lat, farm.lon))],
        "lab_referral": _case_referral_view(db, kb, case, farm, problem, lang),
    }


def _case_referral_view(db: Session, kb: KB, case: Case, farm: Farm, problem: Problem, lang: str) -> dict | None:
    """This case's referral, for the officer reading it."""
    referral = db.scalar(select(LabReferral).where(LabReferral.case_id == case.id)
                         .order_by(LabReferral.id.desc()))
    if referral is None:
        return None
    return referral_view(kb, referral, lang, district=farm.district,
                         target_kind=kb.targets.get(problem.target or "", {}).get("kind"))


def case_satellite(db: Session, kb: KB, farm: Farm) -> dict | None:
    """This field's greenness trend, for the expert reading the case.

    Evidence the photo cannot give: whether the whole field is losing vigour, or
    only the leaf in the picture. Best-effort — no key, no clear scene or a
    provider outage simply means the card is not shown."""
    from app.engine import satellite  # noqa: PLC0415  optional, and it reaches the network

    if not satellite.configured() or not farm.agro_polygon_id:
        return None
    try:
        stage, _ = kb.stage_of(farm, date.today())
        s = satellite.summarize(satellite.ndvi_series(farm.agro_polygon_id), farm.crop, stage)
    except satellite.SatelliteUnavailable:
        return None
    if not s.get("available"):
        return None
    return {
        "latest": s["latest"], "previous": s.get("previous"), "change": s.get("change"),
        "band": s.get("band"), "drop": s.get("drop"), "age_days": s.get("age_days"),
        "quiet_stage": s.get("quiet_stage"),
        "series": [{"on": p["on"], "mean": p["mean"], "source": p.get("source")} for p in s.get("series", [])],
    }


def icar_referral(kb: KB, targets: list[str], crop: str, lang: str) -> list[dict]:
    """ICAR technologies and institutes for the suspected problems first, then
    the crop-level tools and references — what an expert refers the farmer or
    the extension office to."""
    out, seen = [], set()
    for t in targets:
        if kb.targets.get(t, {}).get("crop") != crop:
            continue  # a maize guess on a rice farm is not a referral for this farm
        for x in kb.technologies_for(target=t):
            if x["id"] not in seen:
                seen.add(x["id"])
                out.append(kb.tech_view(x, lang) | {"for_target": t})
    for x in kb.technologies_for(crop=crop):
        if x["id"] not in seen and not x["targets"]:
            seen.add(x["id"])
            out.append(kb.tech_view(x, lang) | {"for_target": None})
    return out


HEALTHY_VERDICT = "healthy"
"""The expert looked and found nothing wrong. Not a disease, so it carries no
advisory, warns no neighbour and teaches the label prior nothing."""

OTHER_VERDICT = "other"
"""Something real that this app cannot name — a disease outside the knowledge
base, a nutrient or water problem, damage. The officer must say what it is in
their notes; the farmer is told a person looked and what they wrote. Nothing is
invented: with no authored advisory for it, the app offers none."""

SPECIAL_VERDICTS = (HEALTHY_VERDICT, OTHER_VERDICT)

#: What an expert's two non-disease verdicts are called, for the farmer.
#: Neither is a knowledge-base label, so problem.target is cleared when one is
#: recorded — which left the farmer's own history showing a dash where the
#: answer should be. "Your crop is fine" is the most reassuring thing this app
#: can say, and it was the one verdict rendered as nothing at all.
VERDICT_NAMES = {
    HEALTHY_VERDICT: {
        "en": "Crop is healthy", "hi": "फसल ठीक है", "mr": "पीक ठीक आहे",
        "bn": "ফসল ঠিক আছে", "ta": "பயிர் நன்றாக உள்ளது", "te": "పంట బాగుంది",
        "kn": "ಬೆಳೆ ಚೆನ್ನಾಗಿದೆ", "ml": "വിള കുഴപ്പമില്ല", "gu": "પાક સારો છે",
        "pa": "ਫ਼ਸਲ ਠੀਕ ਹੈ",
    },
    OTHER_VERDICT: {
        "en": "Something else", "hi": "कुछ और", "mr": "दुसरे काहीतरी",
        "bn": "অন্য কিছু", "ta": "வேறு ஏதோ", "te": "ఇంకేదో",
        "kn": "ಬೇರೆ ಏನೋ", "ml": "മറ്റെന്തോ", "gu": "બીજું કંઈક",
        "pa": "ਕੁਝ ਹੋਰ",
    },
}


LABORATORY = {"en": "the laboratory", "hi": "प्रयोगशाला", "mr": "प्रयोगशाळा"}
"""For a clinic that has since left the directory and has no name to give."""


def verdict_name(final_label: str | None, lang: str) -> str | None:
    """The farmer-facing name of a verdict that is not a disease."""
    table = VERDICT_NAMES.get(final_label or "")
    return tr(table, lang) if table else None



def _count_confirmation(db: Session, kb: KB, farm: Farm, model_label: str | None,
                        final_label: str, sign: int = 1) -> None:
    """Learning from field confirmations: counts only.

    `sign` is -1 to take a verdict back out again, which is what a lab result
    that disagrees with the officer has to do — otherwise the district's prior
    would carry both answers and the wrong one for ever."""
    def bump(target: str, field: str) -> None:
        row = db.get(LabelPrior, (farm.district, farm.crop, target))
        if row is None:
            row = LabelPrior(district=farm.district, crop=farm.crop, target=target, confirmed=0, corrected=0)
            db.add(row)
        setattr(row, field, max(0, getattr(row, field) + sign))

    # A sentinel is not one of the model's labels, so it teaches the prior
    # nothing about what to predict — but being wrong still counts against the
    # label the model did put forward.
    if final_label not in SPECIAL_VERDICTS:
        bump(final_label, "confirmed")
    if model_label and model_label != final_label and model_label in kb.targets:
        bump(model_label, "corrected")


def refer_to_lab(db: Session, kb: KB, case: Case, conf: Confirmation, farm: Farm,
                 *, lab_id: str | None, expert_name: str) -> LabReferral:
    """Send the sample to a plant clinic and hold the case open for the answer.

    The lab the officer picked, or the one this district is offered first —
    an officer who ticks the box without choosing still sends the farmer
    somewhere real rather than to the word "laboratory"."""
    lab = kb.lab(lab_id) if lab_id else kb.suggested_lab(farm.district, farm.crop, (farm.lat, farm.lon))
    if lab is None:
        raise ValueError("no such lab in the plant-clinic directory")
    referral = LabReferral(case_id=case.id, problem_id=conf.problem_id, confirmation_id=conf.id,
                           lab_id=lab["id"], status="pending", referred_by=expert_name)
    db.add(referral)
    return referral


def resolve_case(
    db: Session, kb: KB, case: Case, *, verdict: str, final_label: str, expert_name: str,
    notes: str | None, referred_to_lab: bool, lab_id: str | None = None, today: date | None = None,
) -> dict:
    if case.status == "pending_lab":
        # Not "already resolved": it is answered and waiting, and what the
        # officer in front of it needs is the result form, not a second verdict.
        raise ValueError("this case is already with a laboratory — record the result instead")
    if case.status != "open":
        raise ValueError("case already resolved")
    problem = db.get(Problem, case.problem_id)
    farm = problem.farm
    special = final_label in SPECIAL_VERDICTS
    if not special and (final_label not in kb.targets or kb.targets[final_label]["crop"] != farm.crop):
        raise ValueError(f"{final_label} is not a {farm.crop} target")
    if final_label == OTHER_VERDICT and not (notes or "").strip():
        raise ValueError("say what it is: a note naming the problem is required")
    if lab_id and not referred_to_lab:
        raise ValueError("a lab was named but the sample is not being referred")
    out_already = pending_referral(db, problem.id)
    if out_already and referred_to_lab:
        raise ValueError("a sample from this problem is with a laboratory — record or withdraw that one first")
    last = problem.diagnoses[-1] if problem.diagnoses else None
    model_label = last.topk[0]["target"] if last and last.topk else None
    if verdict == "confirmed" and model_label and model_label != final_label:
        verdict = "corrected"

    # A case that came back from the laboratory already has a verdict on it. One
    # case is one answer, so that row is amended: a second one would count this
    # field twice in the district's prior and in the model's accuracy.
    conf = db.scalar(select(Confirmation).where(Confirmation.case_id == case.id).order_by(Confirmation.id.desc()))
    before = conf.final_label if conf else None
    if conf is None:
        conf = Confirmation(case_id=case.id, problem_id=problem.id)
        db.add(conf)
    else:
        _count_confirmation(db, kb, farm, conf.model_label, before, sign=-1)
        if before != final_label:
            _withdraw_spread(db, kb, case.id, before)
    conf.officer_label = None  # whatever a laboratory said before, this is the officer's answer
    conf.verdict, conf.model_label, conf.final_label = verdict, model_label, final_label
    conf.expert_name, conf.notes = expert_name, notes
    conf.referred_to_lab = bool(conf.referred_to_lab or referred_to_lab)
    db.flush()  # the referral below points at this confirmation
    referral = (refer_to_lab(db, kb, case, conf, farm, lab_id=lab_id, expert_name=expert_name)
                if referred_to_lab else out_already)
    # A case waiting on a clinic is not a closed case. It leaves the officer's
    # queue — there is nothing to do but wait — and it is not counted as
    # answered either, because the answer is a fortnight away in a jiffy bag.
    if referral is not None:
        case.status = "pending_lab"
    else:
        case.status, case.resolved_at = "resolved", datetime.now(UTC)

    _count_confirmation(db, kb, farm, model_label, final_label)

    if special:
        problem.target = None  # neither sentinel is a label the rest of the app can act on
        # A sentinel with a sample on its way to a clinic is not a finished
        # problem: "something else" is precisely what the clinic is being asked.
        if referral is None:
            problem.status = "resolved"
            problem.resolved_at = datetime.now(UTC)
        advice, spread = {"followup": None}, 0
    else:
        advice = _advise(db, kb, problem, final_label, "expert", farm.lang, farm)
        # The neighbours were warned the first time; the same verdict given
        # again is not news to them.
        spread = propagate(db, kb, farm, final_label, case.id, today) if before != final_label else 0
    db.commit()
    # propagate() warns the farms *around* this one — it excludes the origin by
    # design. Which left the farmer who actually asked as the only party the
    # verdict never reached. notify imports this module, so it is taken here
    # rather than at the top; delivery must never be the reason a verdict that
    # is already committed fails to return.
    try:
        from app import notify
        notify.verdict_reached(db, kb, farm, problem.id, None if special else final_label)
    except Exception:  # noqa: BLE001  a dead push endpoint is not a failed verdict
        log.exception("verdict notification failed for farm %s", farm.id)
    return {
        "confirmation_id": conf.id, "verdict": verdict, "final_label": final_label,
        "model_label": model_label, "spread_alerts": spread, "followup": advice["followup"],
        "lab_referral": referral_view(kb, referral, farm.lang, district=farm.district,
                                      target_kind=kb.targets.get(final_label, {}).get("kind"))
        if referral else None,
    }


def referral_view(kb: KB, referral: LabReferral, lang: str, *, district: str | None = None,
                  target_kind: str | None = None) -> dict:
    """A referral as the farmer and the officer both read it: where the sample
    goes, what to do with it, and what came back."""
    lab = kb.lab(referral.lab_id)
    return {
        "id": referral.id,
        "status": referral.status,
        "lab": kb.lab_view(lab, lang, district=district) if lab else None,
        "referred_by": referral.referred_by,
        "referred_at": referral.referred_at.isoformat() if referral.referred_at else None,
        "sampling_steps": kb.sampling_steps(target_kind, lang) if referral.status == "pending" else [],
        "result_label": referral.result_label,
        "result_name": (tr(kb.targets[referral.result_label]["names"], lang)
                        if referral.result_label in kb.targets
                        else verdict_name(referral.result_label, lang)),
        "result_notes": translate_note(referral.result_notes, lang)[0] if referral.result_notes else None,
        "result_notes_translated": (translate_note(referral.result_notes, lang)[1]
                                    if referral.result_notes else False),
        "result_by": referral.result_by,
        "result_at": referral.result_at.isoformat() if referral.result_at else None,
    }


def pending_referral(db: Session, problem_id: int) -> LabReferral | None:
    """The referral this problem is waiting on, if any."""
    return db.scalar(select(LabReferral).where(LabReferral.problem_id == problem_id,
                                               LabReferral.status == "pending"))


def withdraw_referrals(db: Session, problem_ids: list[int]) -> int:
    """Stop waiting on any sample these problems still have out. Without it a
    field whose season is over told its farmer to carry a leaf to the lab."""
    if not problem_ids:
        return 0
    rows = db.scalars(select(LabReferral).where(LabReferral.problem_id.in_(problem_ids),
                                                LabReferral.status == "pending")).all()
    for row in rows:
        row.status = "cancelled"
    return len(rows)


def withdraw_referral(db: Session, referral: LabReferral, *, note: str | None = None) -> Case:
    """The laboratory is not going to answer: the sample rotted on the way, the
    farmer never took it, or nobody replied. The case comes back to the desk to
    be answered from what is known, because a case that can only be closed by a
    third party's letter is a case that can stay open for ever."""
    if referral.status != "pending":
        raise ValueError("this referral already has a result")
    referral.status, referral.result_notes = "cancelled", note
    case = db.get(Case, referral.case_id)
    if case.status == "pending_lab":
        _back_to_the_desk(db, case, db.get(Problem, referral.problem_id).farm, "LAB_NO_RESULT")
    db.commit()
    return case


def _still_confirmed_near(db: Session, target: str, farm: Farm, not_case: int) -> list[tuple[int, float]]:
    """The other cases this season with this target confirmed, close enough to
    warn this field: (case id, distance in km), nearest first."""
    rows = db.execute(
        select(Case.id, Farm.lat, Farm.lon)
        .join(Confirmation, Confirmation.case_id == Case.id)
        .join(Problem, Problem.id == Case.problem_id)
        .join(Farm, Farm.id == Problem.farm_id)
        .where(Confirmation.final_label == target, Case.id != not_case, Farm.id != farm.id,
               Farm.is_demo.is_(bool(farm.is_demo)), Problem.season_no == Farm.season_no)
    ).all()
    near = [(cid, haversine_km(lat, lon, farm.lat, farm.lon)) for cid, lat, lon in rows]
    return sorted((x for x in near if x[1] <= SPREAD_RADIUS_KM), key=lambda x: x[1])


def _withdraw_spread(db: Session, kb: KB, case_id: int, target: str) -> int:
    """Take back the warnings a corrected verdict sent to the neighbours.

    They were told to look for a disease the laboratory says was not there.
    Only the ones nobody has acted on: a farmer who walked the field and
    answered has made a record of their own, and it stays.

    A neighbour warned once is not warned again the same day by the next case
    (propagate), so this warning may be standing in for another field that
    really does have it. Then it is handed to that case, with that case's
    distance, and not taken away. Returns how many were taken back."""
    rows = db.scalars(select(Alert).where(
        Alert.source_case_id == case_id, Alert.target == target, Alert.trigger == "spread",
        or_(Alert.outcome.is_(None), Alert.outcome == "snoozed"))).all()
    withdrawn = 0
    for row in rows:
        farm = db.get(Farm, row.farm_id)
        others = _still_confirmed_near(db, target, farm, case_id)
        warned_already = others and db.scalar(select(Alert.id).where(
            Alert.farm_id == farm.id, Alert.target == target, Alert.trigger == "spread",
            Alert.source_case_id.in_([cid for cid, _ in others])).limit(1))
        if not others or warned_already:
            db.delete(row)
            withdrawn += 1
        else:
            row.source_case_id, km = others[0]
            row.reason = risk.spread_reason(kb.targets[target]["names"], kb.crops[farm.crop]["names"], km)
    db.flush()
    return withdrawn


def record_lab_result(db: Session, kb: KB, referral: LabReferral, *, result_label: str,
                      notes: str | None, officer_name: str, today: date | None = None) -> dict:
    """What the clinic found, written back onto the case the sample came from.

    This is the half of a referral that never existed. The result can disagree
    with the officer who sent the sample — that is the point of sending it —
    so when it does, the Confirmation is amended, the district's label prior is
    corrected rather than left holding both answers, the advice is rebuilt for
    the label that is actually there, and the neighbours are warned about it.
    The farmer is told either way: "the laboratory agrees" is also news when
    you have been waiting a fortnight.

    It closes a case that was waiting for it, and only that. A case back on the
    desk because the farmer said the crop got worse is waiting for the officer:
    a result, even one that agrees, does not say what to do about a treatment
    that is not working, and the farmer was told an expert would look.
    """
    if referral.status != "pending":
        raise ValueError("this referral already has a result")
    problem = db.get(Problem, referral.problem_id)
    farm = problem.farm
    special = result_label in SPECIAL_VERDICTS
    if not special and (result_label not in kb.targets or kb.targets[result_label]["crop"] != farm.crop):
        raise ValueError(f"{result_label} is not a {farm.crop} target")
    if result_label == OTHER_VERDICT and not (notes or "").strip():
        raise ValueError("say what the laboratory found: a note is required")

    conf = db.get(Confirmation, referral.confirmation_id) if referral.confirmation_id else None
    before = conf.final_label if conf else None
    changed = conf is not None and before != result_label
    if changed:
        # Take the officer's verdict back out of the prior before putting the
        # clinic's in, so the count stays one case = one answer.
        _count_confirmation(db, kb, farm, conf.model_label, before, sign=-1)
        _count_confirmation(db, kb, farm, conf.model_label, result_label, sign=1)
        conf.officer_label = before
        conf.final_label = result_label
        conf.verdict = "corrected" if conf.model_label and conf.model_label != result_label else "confirmed"
        _withdraw_spread(db, kb, referral.case_id, before)

    referral.status = "result_recorded"
    referral.result_label = result_label
    referral.result_notes = notes
    referral.result_by = officer_name
    referral.result_at = datetime.now(UTC)
    case = db.get(Case, referral.case_id)
    still_open = case is not None and case.status == "open"
    if case is not None and case.status == "pending_lab":
        case.status, case.resolved_at = "resolved", datetime.now(UTC)

    spread, advice = 0, {"followup": None}
    if special:
        problem.target = None
        if not still_open:
            problem.status = "resolved"
            problem.resolved_at = datetime.now(UTC)
        # Nothing is being treated any more, so there is nothing to ask after.
        db.execute(sql_delete(FollowUp).where(FollowUp.problem_id == problem.id, FollowUp.response.is_(None)))
    elif changed or problem.target != result_label:
        advice = _advise(db, kb, problem, result_label, "expert", farm.lang, farm)
        spread = propagate(db, kb, farm, result_label, referral.case_id, today)
    db.commit()
    try:
        from app import notify  # noqa: PLC0415  notify imports this module
        notify.lab_result_reached(db, kb, farm, problem.id, result_label)
    except Exception:  # noqa: BLE001  a dead push endpoint is not a lost result
        log.exception("lab result notification failed for farm %s", farm.id)
    return referral_view(kb, referral, farm.lang) | {
        "label_changed": changed, "spread_alerts": spread, "followup": advice["followup"],
        "case_open": still_open,
    }


def propagate(db: Session, kb: KB, origin: Farm, target: str, case_id: int, today: date | None = None) -> int:
    """Only expert-confirmed cases reach here. An unconfirmed model output must
    never trigger a village-wide alarm."""
    today = today or date.today()
    rule = kb.rules[target]
    t = kb.targets[target]
    issued = 0
    # The neighbours this warns are every farm of the crop within the radius —
    # so the query has to carry the two lines the rest of the app keeps. A
    # demonstration field and a real one are not neighbours whatever the
    # distance between them: without this a visitor resolving a demo case put
    # a high alert on real farmers' fields, and a real case warned the demo
    # fields the next visitor walks into. And a field whose crop is already off
    # has nothing to inspect, so warning it is noise its owner learns to ignore.
    for farm in db.scalars(select(Farm).where(
        Farm.crop == origin.crop,
        Farm.id != origin.id,
        Farm.is_demo.is_(bool(origin.is_demo)),
        Farm.status == "growing",
    )).all():
        km = haversine_km(origin.lat, origin.lon, farm.lat, farm.lon)
        if km > SPREAD_RADIUS_KM:
            continue
        exists = db.scalar(select(Alert.id).where(
            Alert.farm_id == farm.id, Alert.target == target, Alert.trigger == "spread", Alert.issued_on == today
        ))
        if exists:
            continue
        db.add(Alert(
            farm_id=farm.id, target=target, trigger="spread", level="high",
            reason=risk.spread_reason(t["names"], kb.crops[origin.crop]["names"], km),
            tasks=rule["tasks"], issued_on=today, source_case_id=case_id,
        ))
        issued += 1
    db.flush()
    return issued


# --------------------------------------------------------------------------
# Risk
# --------------------------------------------------------------------------

REISSUE_AFTER_DAYS = {"weather": 3, "weather+phenology": 3, "phenology": 7, "trap": 1}


def store_sensor_readings(db: Session, farm: Farm, readings: list[dict]) -> int:
    """Write daily sensor summaries for one field, newest value winning.

    One SELECT for the whole batch rather than one per day: a device catching
    up after a week without signal posts seven days at once, and the database
    is a network hop away. Only the fields a reading actually carried are
    written, so a probe that reports soil pH alone does not wipe the day's
    weather with nulls.

    A day that has not happened yet is refused outright. A sensor day replaces
    the forecast, so a probe with a wrong clock would otherwise overwrite next
    week's weather with last week's reading.
    """
    if not readings:
        return 0
    days = [r["on"] for r in readings]
    if max(days) > agroweather.today_ist():
        raise ValueError("a reading cannot be dated in the future — check the device's clock")
    have = {row.on: row for row in db.scalars(
        select(SensorReading).where(SensorReading.farm_id == farm.id, SensorReading.on.in_(days))).all()}
    for r in readings:
        row = have.get(r["on"])
        if row is None:
            row = SensorReading(farm_id=farm.id, on=r["on"], season_no=farm.season_no)
            db.add(row)
            have[r["on"]] = row
        for key, value in r.items():
            if key != "on":
                setattr(row, key, value)
    return len(readings)


def weather_for(db: Session, farm: Farm):
    try:
        window = fetch_window(farm.lat, farm.lon)
    except WeatherUnavailable:
        return None
    # Satellite-observed rain for past days (INSAT-3DS via MOSDAC), then the
    # farmer's own sensor or gauge on top: the closer to the field, the later.
    from app import mosdac
    observed = {d: mm for d, mm in mosdac.trusted(mosdac.observed_days(db, farm.lat, farm.lon)).items()
                if d < date.today()}
    window = merge_rain(window, observed)
    since = date.today() - timedelta(days=14)
    readings = db.scalars(
        select(SensorReading).where(SensorReading.farm_id == farm.id,
                                    SensorReading.season_no == farm.season_no, SensorReading.on >= since)
    ).all()
    if readings:
        window = merge_sensor(window, [
            {"on": r.on, "rh_max": r.rh_max, "t_min": r.t_min, "t_max": r.t_max, "rain_mm": r.rain_mm,
             "leaf_wetness_h": r.leaf_wetness_h}
            for r in readings
        ])
    return window


def satellite_drop(summary: dict | None) -> dict | None:
    """The greenness drop to quote in a reason, or None. Shaped for risk.REASONS."""
    if not summary or not summary.get("available") or not summary.get("drop"):
        return None
    if summary.get("age_days") is not None and summary["age_days"] > SATELLITE_MAX_AGE_DAYS:
        return None  # the last clear scene is too old to say anything about today
    last, prev = summary["latest"], summary["previous"]
    return {"before": prev["mean"], "after": last["mean"], "d1": prev["on"], "d2": last["on"]}


def risk_scores(db: Session, kb: KB, farm: Farm, today: date, window,
                satellite: dict | None = None) -> list[risk.Score]:
    """Every rule that fires for this farm today, highest level first. Read-only.

    `satellite` is this farm's greenness-drop summary when the caller already
    has one (the watcher does); it only ever raises a level that already fired."""
    # The farm's one age: kb.stage_of counts from the date the seed went in,
    # so a rice farmer who gave the transplanting date is not read three weeks
    # younger here than on the crop card above the warning.
    stage, das = kb.stage_of(farm, today)
    history = set(db.scalars(
        select(Problem.target).where(Problem.farm_id == farm.id,
                                     Problem.season_no == farm.season_no, Problem.target.is_not(None))
    ).all())

    scores: list[risk.Score] = []
    for target, rule in kb.rules.items():
        if kb.targets[target]["crop"] != farm.crop:
            continue
        s = risk.score_rule(
            target, rule,
            target_name=kb.targets[target]["names"],
            stage=stage,
            stage_name=next(x["names"] for x in kb.crops[farm.crop]["stages"] if x["key"] == stage),
            das=das, window=window, has_history=target in history, today=today,
            satellite=satellite,
        )
        if s.fired:
            scores.append(s)
        if rule.get("trap"):
            readings = db.scalars(select(TrapReading).where(
                TrapReading.farm_id == farm.id, TrapReading.target == target,
                TrapReading.recorded_on >= today - timedelta(days=14),
            ).order_by(TrapReading.id)).all()
            ts = risk.score_traps(target, rule, [
                {"recorded_on": r.recorded_on, "count": r.count, "traps": r.traps, "nights": r.nights,
                 "device_id": r.device_id, "trap_type": r.trap_type}
                for r in readings
            ], today)
            if ts.fired:
                scores.append(ts)

    order = {"high": 0, "medium": 1, "low": 2}
    scores.sort(key=lambda s: order[s.level])
    return scores


def run_risk(db: Session, kb: KB, farm: Farm, today: date | None = None, window=...,
             satellite: dict | None = None) -> dict:
    today = today or date.today()
    # A field that is past its season goes quiet here too, rather than being
    # scored for ever. Warning a farmer about blast on a plot cut two months
    # ago is the "without proper prediction" half of the same bug.
    settle_season(db, kb, farm, today)
    if farm.status != "growing":
        why = "field is fallow" if farm.status == "fallow" else "season is over"
        # The same keys as a scored field: a trap posts for as long as it has a
        # battery, and its answer reads `fired` whether or not a crop stands.
        return {"farm_id": farm.id, "issued": [], "evaluated": 0, "fired": [],
                "weather_source": "unavailable", "satellite_bump": False, "why": why}
    if window is ...:
        window = weather_for(db, farm)
        # The one place already allowed to go to the network for this field, so
        # the one place that warms the season's temperatures. Every read after
        # this serves the harvest prediction from that cache; a field nobody has
        # swept yet answers from the crop calendar rather than slowly.
        try:
            expected_harvest(kb, farm, today, allow_fetch=True)
            note_canopy_collapse(db, kb, farm)
        except Exception:  # noqa: BLE001 - a prediction is never worth a failed sweep
            pass
    scores = risk_scores(db, kb, farm, today, window, satellite=satellite)
    issued = []
    # The cap is per farm per DAY, so alerts from an earlier run today count.
    calendar_count = db.scalar(select(func.count(Alert.id)).where(
        Alert.farm_id == farm.id, Alert.issued_on == today, Alert.trigger.not_in(("trap", "spread")),
    )) or 0
    for s in scores:
        is_calendar = s.trigger != "trap"
        if is_calendar and calendar_count >= MAX_RISK_ALERTS_PER_FARM_PER_DAY:
            continue
        window_days = REISSUE_AFTER_DAYS.get(s.trigger, 3)
        recent = db.scalar(select(Alert.id).where(
            Alert.farm_id == farm.id, Alert.target == s.target, Alert.trigger == s.trigger,
            Alert.issued_on > today - timedelta(days=window_days),
        ))
        if recent:
            continue
        a = Alert(
            farm_id=farm.id, target=s.target, trigger=s.trigger, level=s.level, reason=s.reason,
            tasks=kb.rules[s.target]["tasks"], issued_on=today,
        )
        db.add(a)
        db.flush()
        issued.append(a.id)
        if is_calendar:
            calendar_count += 1
    db.commit()
    return {
        "farm_id": farm.id,
        "issued": issued,
        "evaluated": len([t for t in kb.rules if kb.targets[t]["crop"] == farm.crop]),
        "fired": [{"target": s.target, "level": s.level, "trigger": s.trigger, "detail": s.detail} for s in scores],
        "weather_source": window.source if window else "unavailable",
        "satellite_bump": bool(satellite),
        "why": None,
    }


RAIN_CONTEXT = {
    "en": "{month} so far: {obs} mm of rain vs {exp} mm normal to date for {sub} ({dep:+.0f}%).",
    "hi": "{month} में अब तक: {obs} मिमी बारिश, जबकि {sub} में इस तारीख तक सामान्य {exp} मिमी ({dep:+.0f}%)।",
    "mr": "{month} मध्ये आतापर्यंत: {obs} मिमी पाऊस, तर {sub} मध्ये या तारखेपर्यंत सामान्य {exp} मिमी ({dep:+.0f}%).",
}
MONTH_KEYS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


@lru_cache
def rainfall_normals() -> dict:
    return json.loads((KB_DIR / "imd_rainfall_normals.json").read_text(encoding="utf-8"))


@lru_cache
def kcc_signals() -> dict | None:
    """Kisan Call Centre call patterns (built by data/kcc_signals.py); None if absent."""
    path = KB_DIR / "kcc_signals.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def kcc_seasonal(kb: KB, farm: Farm, month: int, lang: str) -> list[dict]:
    """Pest groups on this farm's crop whose KCC calls peak this month, the
    farm's own district first."""
    data = kcc_signals()
    if not data:
        return []
    out = []
    for g in data["groups"]:
        if g["crop"] != farm.crop or month not in g["peak_months"]:
            continue
        local = (g.get("district_months", {}).get(farm.district) or {}).get(str(month), 0)
        name = tr(kb.targets[g["targets"][0]]["names"], lang) if g["targets"] and g["targets"][0] in kb.targets \
            else g["label"]
        out.append({"group": g["id"], "name": name, "targets": g["targets"], "district_calls_this_month": local,
                    "state_share_this_month": g["month_share"][str(month)], "calls": g["calls"]})
    return sorted(out, key=lambda x: (-x["district_calls_this_month"], -x["calls"]))[:4]


def rain_vs_normal(district: str, lat: float, lon: float, today: date | None = None) -> dict | None:
    """This month's rain so far against the IMD 1901-2015 normal for the
    district's subdivision, prorated to today's date."""
    today = today or date.today()
    normals = rainfall_normals()
    sub = normals["district_to_subdivision"].get(district)
    if sub is None:
        return None
    month = MONTH_KEYS[today.month - 1]
    normal_month = normals["subdivisions"][sub]["mean"].get(month)
    observed = fetch_month_rain(lat, lon)
    if observed is None or not normal_month:
        return {"subdivision": sub, "month": month, "normal_month_mm": normal_month, "observed_mm": None}
    days_in_month = calendar.monthrange(today.year, today.month)[1]
    expected = normal_month * observed["days"] / days_in_month
    dep = (observed["rain_mm"] - expected) / expected * 100 if expected else 0.0
    return {
        "subdivision": sub, "month": month, "normal_month_mm": normal_month,
        "expected_to_date_mm": round(expected, 1), "observed_mm": observed["rain_mm"],
        "departure_pct": round(dep), "days": observed["days"], "source": observed["source"],
        "normal_source": "IMD 1901-2015 subdivision mean",
    }


def rain_context(kb: KB, farm: Farm, lang: str) -> dict | None:
    rc = rain_vs_normal(farm.district, farm.lat, farm.lon)
    if rc is None or rc.get("observed_mm") is None:
        return rc
    month_name = i18n_month(date.today().month, lang)
    sub_name = rc["subdivision"].title().replace("&", "and")
    rc["text"] = tr(RAIN_CONTEXT, lang).format(
        month=month_name, obs=rc["observed_mm"], exp=rc["expected_to_date_mm"], sub=sub_name,
        dep=rc["departure_pct"],
    )
    return rc


def weather_summary(window) -> dict | None:
    if window is None:
        return {"source": "unavailable", "days": []}
    today = date.today()
    return {
        "source": window.source,
        # A window assembled from a sensor or a fixture may carry no fetch
        # time; the home screen is not worth a crash over a timestamp.
        "fetched_at": window.fetched_at.isoformat() if window.fetched_at else None,
        "days": [
            {"on": d.on.isoformat(), "rh_max": d.rh_max, "t_min": d.t_min, "t_max": d.t_max,
             "rain_mm": d.rain_mm, "forecast": d.on > today, "from_sensor": d.from_sensor}
            for d in window.days
        ],
    }


def attach_report(db: Session, problem: Problem, *, image_bytes: bytes | None,
                  note: str | None, reason: str) -> None:
    """What the farmer actually saw, attached to the problem they are escalating.

    An escalation used to arrive at the district office carrying nothing: no
    photograph, no sentence, a case the officer had to open blind and a frame
    where a picture should be. The farmer is the only person who has stood in
    that field, so what they can give is the whole of the evidence — a photo
    where they can take one, and their own words either way.

    When there is no photo the case says so in as many words, because "no
    photograph was taken" is information and a blank frame is not.
    """
    if image_bytes:
        db.add(Diagnosis(
            problem_id=problem.id, image_path=save_upload(image_bytes), topk=[],
            gate_outcome="escalate", gate_reason=reason, confidence=0.0,
            model_version="none", is_stub=False,
        ))
    db.add(Observation(
        problem_id=problem.id, kind="field_note", cue_id=None,
        question=FARMER_REPORT_Q,
        answer=(note or "").strip()[:FIELD_NOTE_LEN] or (
            "The farmer reported this without a photograph." if not image_bytes else "—"),
    ))


FARMER_REPORT_Q = "What the farmer reported"


def record_alert_outcome(db: Session, kb: KB, alert: Alert, outcome: str, lang: str,
                         *, image_bytes: bytes | None = None, note: str | None = None) -> dict:
    alert.outcome, alert.outcome_at = outcome, datetime.now(UTC)
    out: dict = {"alert_id": alert.id, "outcome": outcome}
    t = kb.targets[alert.target]
    if outcome == "found" and not (t["tier"] == "diagnosable" and kb.crops[t["crop"]]["photo_diagnosis"]):
        # Inspection-tier finding: a human confirms it; no photo gate to pass.
        problem = Problem(farm_id=alert.farm_id, target=None, severity="medium")
        db.add(problem)
        db.flush()
        db.add(Observation(problem_id=problem.id, kind="field_note", cue_id=None,
                           question=f"Alert {alert.target}: inspection tasks", answer="yes"))
        attach_report(db, problem, image_bytes=image_bytes, note=note, reason="INSPECTION_FOUND")
        case = escalate(db, problem, "INSPECTION_FOUND")
        out |= {"case": case_brief(db, case), "problem_id": problem.id, "message": msg("INSPECTION_FOUND", lang)}
    db.commit()
    return out
