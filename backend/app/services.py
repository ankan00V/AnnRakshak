# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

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
import math
import random
import uuid
from collections import Counter
from datetime import date, datetime, timedelta
from functools import lru_cache

from sqlalchemy import and_, case as case_when, delete as sql_delete, func, null, or_, select, update as sql_update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.i18n import month_name as i18n_month
from app import config, erasure
from app.config import (
    AI_AUDIT_PROVEN,
    AI_AUDIT_RATE,
    AI_AUDIT_RATE_UNPROVEN,
    AI_AUDIT_RESPONSE_HOURS,
    ALERT_OPEN_DAYS,
    CASE_RESPONSE_HOURS,
    FOLLOWUP_DUE_DAYS,
    HANDOVER_WARNING_MINUTES,
    MAX_CASE_HANDOVERS,
    OFFICE_DAYS_OFF,
    OFFICE_HOURS,
    KB_DIR,
    MAX_RISK_ALERTS_PER_FARM_PER_DAY,
    SATELLITE_MAX_AGE_DAYS,
    SPREAD_RADIUS_KM,
    UPLOAD_DIR,
)
from app.db import one_at_a_time
from app.distance import haversine_km
from app.engine import advisory as advisory_engine
from app.engine import assign, doubt, gate, labelcheck, prior, risk, vision
from app.engine import phenology
from app.engine.weather import (WeatherUnavailable, fetch_month_rain, fetch_window, merge_rain, merge_sensor, saved_window,
                                too_old)
from app.kb import KB, tr, trl
from app.models import (
    FIELD_NOTE_LEN,
    Advisory,
    Alert,
    Case,
    CaseMessage,
    CaseOpinion,
    Confirmation,
    Diagnosis,
    EmailLog,
    ExpertProfile,
    Farm,
    FarmDevice,
    FarmerContact,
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
from app import clock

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
        "mr": "हे मी प्रयोगशाळेतील फोटोंवरून शिकलेल्या एका रोगासारखे दिसते, म्हणून सल्ल्यापूर्वी शेतात एक छोटी "
              "तपासणी हवी.",
    },
    "LOOKALIKE_CONFIRM": {
        "en": "This disease is often mistaken for another that needs different treatment, so I want one quick check in your field before advising.",
        "hi": "यह रोग अक्सर ऐसे दूसरे रोग से मिलता-जुलता लगता है जिसका इलाज अलग है, इसलिए सलाह से पहले खेत में एक छोटी जाँच चाहिए।",
        "mr": "हा रोग अनेकदा वेगळा उपचार लागणाऱ्या दुसऱ्या रोगासारखा दिसतो, म्हणून सल्ल्यापूर्वी शेतात एक छोटी तपासणी हवी.",
    },
    "LAB_CLASS_BELOW_GATE": {
        "en": "This may be a disease I learnt from lab photos, and I am not sure enough on a field photo. An expert will confirm.",
        "hi": "यह ऐसा रोग हो सकता है जो मैंने प्रयोगशाला की फोटो से सीखा है; खेत की फोटो पर मुझे पूरा भरोसा नहीं। विशेषज्ञ पुष्टि करेंगे।",
        "mr": "हा कदाचित मी प्रयोगशाळेतील फोटोंवरून शिकलेला रोग असू शकतो, पण शेतातील फोटोवरून मला पुरेशी "
              "खात्री नाही. तज्ज्ञ खात्री करतील.",
    },
    "HEALTHY_BELOW_GATE": {
        "en": "The plant looks healthy, but I am not sure enough to say so. An expert will check your photo.",
        "hi": "पौधा स्वस्थ दिखता है, पर मुझे पूरा भरोसा नहीं है। विशेषज्ञ आपकी फोटो देखेंगे।",
        "mr": "झाड निरोगी दिसते, पण मला पुरेशी खात्री नाही. तज्ज्ञ तुमचा फोटो पाहतील.",
    },
    "AMBIGUOUS_NO_CUE": {
        "en": "I see two possibilities and no simple field check separates them. An expert will look.",
        "hi": "दो संभावनाएँ हैं और खेत की किसी आसान जाँच से इनमें फ़र्क पता नहीं चलता। विशेषज्ञ देखेंगे।",
        "mr": "मला दोन शक्यता दिसत आहेत, आणि शेतातील कोणत्याही सोप्या तपासणीने नेमकी कोणती ते कळत नाही. तज्ज्ञ "
              "पाहतील.",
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
    "BLURRY": {
        "en": "This photo is too blurred to read. Hold the phone still, tap the leaf on the screen to focus, and take it again.",
        "hi": "यह फोटो इतनी धुँधली है कि पहचान नहीं हो सकती। फ़ोन स्थिर रखें, स्क्रीन पर पत्ती को छूकर फ़ोकस "
              "करें और फिर से फोटो लें।",
        "mr": "हा फोटो इतका अस्पष्ट आहे की ओळख होऊ शकत नाही. फोन स्थिर धरा, स्क्रीनवर पानाला स्पर्श करून फोकस करा आणि पुन्हा फोटो घ्या.",
    },
    "OTHER_PLANT": {
        "en": "This looks like another plant, not rice, maize, cotton or soybean. Photograph a leaf of your own crop.",
        "hi": "यह कोई दूसरा पौधा लगता है — धान, मक्का, कपास या सोयाबीन नहीं। अपनी फसल की पत्ती की फोटो लें।",
        "mr": "हे दुसरेच झाड दिसते — भात, मका, कापूस किंवा सोयाबीन नाही. तुमच्या पिकाच्या पानाचा फोटो घ्या.",
    },
    "PHOTO_CHECKS_MISSING": {
        "en": "My photo checks are not ready right now, so I will not guess. An expert will look at your photo.",
        "hi": "अभी मेरी फोटो जाँच तैयार नहीं है, इसलिए मैं अंदाज़ा नहीं लगाऊँगा। विशेषज्ञ आपकी फोटो देखेंगे।",
        "mr": "सध्या माझी फोटो तपासणी तयार नाही, म्हणून मी अंदाज लावणार नाही. तज्ज्ञ तुमचा फोटो पाहतील.",
    },
    "FEW_TEST_PHOTOS": {
        "en": "I have learnt this problem from too few checked photos to advise on it by myself yet. An expert will confirm.",
        "hi": "यह समस्या मैंने अभी बहुत कम जाँची गई फोटो से सीखी है, इसलिए अकेले सलाह नहीं दूँगा। विशेषज्ञ पुष्टि करेंगे।",
        "mr": "तपासलेल्या फारच थोड्या फोटोंवरून मी ही समस्या शिकलो आहे, म्हणून अजून मी स्वतःहून सल्ला देणार "
              "नाही. तज्ज्ञ खात्री करतील.",
    },
    "FEW_TEST_PHOTOS_CONFIRM": {
        "en": "I have learnt this problem from only a few checked photos, so I want one quick check in your field before advising.",
        "hi": "यह समस्या मैंने अभी कुछ ही जाँची गई फोटो से सीखी है, इसलिए सलाह से पहले खेत में एक छोटी जाँच चाहिए।",
        "mr": "तपासलेल्या थोड्याच फोटोंवरून मी ही समस्या शिकलो आहे, म्हणून सल्ल्यापूर्वी शेतात एक छोटी तपासणी हवी.",
    },
    "UNFAMILIAR_PHOTO": {
        "en": "This is a crop photo, but not like the ones I have been taught on, so I will not guess. An expert will look at it.",
        "hi": "यह फसल की फोटो है, पर जिन फोटो से मैंने सीखा है उनसे अलग है, इसलिए मैं अंदाज़ा नहीं लगाऊँगा। "
              "विशेषज्ञ इसे देखेंगे।",
        "mr": "हा पिकाचा फोटो आहे, पण मी ज्या फोटोंवरून शिकलो त्यांच्यासारखा नाही, म्हणून मी अंदाज लावणार नाही. तज्ज्ञ तो पाहतील.",
    },
    "CROP_MISMATCH": {
        "en": "This photo does not match the crop registered for your field. An expert will check it.",
        "hi": "यह फोटो आपके खेत की दर्ज फसल से मेल नहीं खाती। विशेषज्ञ जाँच करेंगे।",
        "mr": "हा फोटो तुमच्या शेतातील नोंदवलेल्या पिकाशी जुळत नाही. तज्ज्ञ तपासतील.",
    },
    "NOT_PHOTO_DIAGNOSABLE": {
        "en": "This problem can't be confirmed from a photo alone. An expert will guide you on what to check.",
        "hi": "यह समस्या केवल फोटो से पक्की नहीं हो सकती। विशेषज्ञ बताएँगे कि क्या जाँचना है।",
        "mr": "ही समस्या फक्त फोटोवरून निश्चित होऊ शकत नाही. काय तपासायचे ते तज्ज्ञ सांगतील.",
    },
    "NO_KB_ENTRY": {
        "en": "I have no verified advice for this yet. An expert will guide you.",
        "hi": "इसके लिए मेरे पास अभी प्रमाणित सलाह नहीं है। विशेषज्ञ मार्गदर्शन करेंगे।",
        "mr": "यासाठी माझ्याकडे अद्याप प्रमाणित सल्ला नाही. तज्ज्ञ मार्गदर्शन करतील.",
    },
    "CROP_NOT_SUPPORTED": {
        "en": "Photo diagnosis for this crop isn't available yet. Your photo goes to an expert; your alerts tell you what to check.",
        "hi": "इस फसल के रोग फोटो से पहचानने की सुविधा अभी उपलब्ध नहीं है। आपकी फोटो विशेषज्ञ के पास जाएगी; "
              "अलर्ट बताएँगे कि क्या जाँचना है।",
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
    "FOLLOWUP_NO_CHANGE": {
        "en": "Twice now it has not changed, so the treatment is not working. An expert will look at your case today.",
        "hi": "दो बार से कोई फ़र्क नहीं पड़ा, यानी उपचार काम नहीं कर रहा। विशेषज्ञ आज आपका मामला देखेंगे।",
        "mr": "दोनदा काहीच फरक पडला नाही, म्हणजे उपचार लागू पडत नाही. तज्ज्ञ आज तुमचे प्रकरण पाहतील.",
    },
    "LIVE_FEW_VIEWS": {
        "en": "Seen in the live check, but not in enough views to be sure. An expert will look at the photos.",
        "hi": "लाइव जाँच में दिखा, पर इतनी बार नहीं कि पक्का कहा जा सके। विशेषज्ञ फोटो देखेंगे।",
        "mr": "थेट तपासणीत दिसले, पण खात्रीसाठी पुरेशा दृश्यांत नाही. तज्ज्ञ फोटो पाहतील.",
    },
    "INSPECTION_FOUND": {
        "en": "Thanks for checking. An expert will confirm what you found.",
        "hi": "जाँच के लिए धन्यवाद। आपको जो मिला, विशेषज्ञ उसकी पुष्टि करेंगे।",
        "mr": "तपासणीबद्दल धन्यवाद. तुम्हाला जे आढळले त्याची खात्री तज्ज्ञ करतील.",
    },
}


def msg(code: str, lang: str) -> str:
    return tr(MESSAGES.get(code), lang)


#: Why a photo is not advised on, without the promise that follows it in
#: MESSAGES ("An expert will look at your photo"). An example is sent nowhere,
#: so on an example that promise would be false; the reason still holds, and
#: is the part worth showing: the app said it would not guess.
EXAMPLE_WHY = {
    "BELOW_FLOOR": {
        "en": "I am not sure what this is, so I will not guess.",
        "hi": "मुझे पक्का नहीं पता कि यह क्या है, इसलिए मैं अंदाज़ा नहीं लगाऊँगा।",
        "mr": "हे काय आहे याची मला खात्री नाही, म्हणून मी अंदाज लावणार नाही.",
    },
    "BELOW_GATE": {
        "en": "I have a likely answer but I am not confident enough to advise spraying.",
        "hi": "मेरे पास संभावित उत्तर है, पर छिड़काव की सलाह देने लायक भरोसा नहीं।",
        "mr": "माझ्याकडे संभाव्य उत्तर आहे, पण फवारणीचा सल्ला देण्याइतकी खात्री नाही.",
    },
    "LAB_CLASS_BELOW_GATE": {
        "en": "This may be a disease I learnt from lab photos, and I am not sure enough on a field photo.",
        "hi": "यह ऐसा रोग हो सकता है जो मैंने प्रयोगशाला की फोटो से सीखा है; खेत की फोटो पर मुझे पूरा भरोसा नहीं।",
        "mr": "हा कदाचित मी प्रयोगशाळेतील फोटोंवरून शिकलेला रोग असू शकतो, पण शेतातील फोटोवरून मला पुरेशी "
              "खात्री नाही.",
    },
    "HEALTHY_BELOW_GATE": {
        "en": "The plant looks healthy, but I am not sure enough to say so.",
        "hi": "पौधा स्वस्थ दिखता है, पर मुझे पूरा भरोसा नहीं है।",
        "mr": "झाड निरोगी दिसते, पण मला पुरेशी खात्री नाही.",
    },
    "AMBIGUOUS_NO_CUE": {
        "en": "I see two possibilities and no simple field check separates them.",
        "hi": "दो संभावनाएँ हैं और खेत की किसी आसान जाँच से इनमें फ़र्क पता नहीं चलता।",
        "mr": "मला दोन शक्यता दिसत आहेत, आणि शेतातील कोणत्याही सोप्या तपासणीने नेमकी कोणती ते कळत नाही.",
    },
    "ANSWER_DID_NOT_DISCRIMINATE": {
        "en": "That's all right — I won't guess.",
        "hi": "कोई बात नहीं — मैं अंदाज़ा नहीं लगाऊँगा।",
        "mr": "हरकत नाही — मी अंदाज लावणार नाही.",
    },
    "UNFAMILIAR_PHOTO": {
        "en": "This is a crop photo, but not like the ones I have been taught on, so I will not guess.",
        "hi": "यह फसल की फोटो है, पर जिन फोटो से मैंने सीखा है उनसे अलग है, इसलिए मैं अंदाज़ा नहीं लगाऊँगा।",
        "mr": "हा पिकाचा फोटो आहे, पण मी ज्या फोटोंवरून शिकलो त्यांच्यासारखा नाही, म्हणून मी अंदाज लावणार नाही.",
    },
    "CROP_MISMATCH": {
        "en": "This photo does not match the crop registered for this field.",
        "hi": "यह फोटो इस खेत की दर्ज फसल से मेल नहीं खाती।",
        "mr": "हा फोटो या शेतातील नोंदवलेल्या पिकाशी जुळत नाही.",
    },
    "NOT_PHOTO_DIAGNOSABLE": {
        "en": "This problem can't be confirmed from a photo alone.",
        "hi": "यह समस्या केवल फोटो से पक्की नहीं हो सकती।",
        "mr": "ही समस्या फक्त फोटोवरून निश्चित होऊ शकत नाही.",
    },
    "NO_KB_ENTRY": {
        "en": "I have no verified advice for this yet.",
        "hi": "इसके लिए मेरे पास अभी प्रमाणित सलाह नहीं है।",
        "mr": "यासाठी माझ्याकडे अद्याप प्रमाणित सल्ला नाही.",
    },
    "CROP_NOT_SUPPORTED": {
        "en": "Photo diagnosis for this crop isn't available yet.",
        "hi": "इस फसल के रोग फोटो से पहचानने की सुविधा अभी उपलब्ध नहीं है।",
        "mr": "या पिकासाठी फोटो निदान अद्याप उपलब्ध नाही.",
    },
}

#: What would have happened instead, said as a condition and not as a fact.
EXAMPLE_THEN = {
    "en": "If this were a photo of your own field, an expert would look at it.",
    "hi": "अगर यह आपके अपने खेत की फोटो होती, तो विशेषज्ञ इसे देखते।",
    "mr": "हा तुमच्या स्वतःच्या शेताचा फोटो असता, तर तज्ज्ञांनी तो पाहिला असता.",
}


def example_message(code: str, lang: str) -> str:
    """The message an example that would have gone to an expert carries: the
    reason, then what would happen on a farmer's own field. Never msg(), whose
    escalation messages all say an expert WILL look -- and nobody will. A code
    with no authored reason still gets the conditional, never the promise."""
    why = EXAMPLE_WHY.get(code)
    return " ".join(x for x in (tr(why, lang) if why else "", tr(EXAMPLE_THEN, lang)) if x)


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


def season_end_on(kb: KB, farm: Farm, today: date | None = None,
                  harvest: phenology.Harvest | None = None) -> date:
    """The day this field is taken to have gone quiet.

    The predicted harvest plus a grace, so a wet week or a late contractor does
    not make the app give up on a standing crop. A farmer who has said the crop
    is still there holds it open from the day they said so.

    What this replaced read the last stage's upper das bound, which is an open
    sentinel of 400 days: a field was flagged only after more than a year, and
    counted upward the whole time.

    `harvest` is the prediction when the caller has made it already: each one
    reads the field's weather series off disk, and a list of fields asked for
    it three times a field.
    """
    harvest = harvest or expected_harvest(kb, farm, today)
    end = harvest.on + timedelta(days=phenology.HARVEST_GRACE_DAYS)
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
    # Stored for good, so never a date before the crop could have been ready:
    # an early dip (emergence, a flooded paddy) would otherwise be kept as the
    # harvest and the real collapse never looked for again.
    earliest = phenology.earliest_harvest(kb.crops[farm.crop], sown)
    seen = phenology._senesced([{"on": r["on"], "mean": r.get("mean")} for r in series], sown, earliest)
    if seen and seen >= earliest:
        farm.harvest_seen_on = seen
        db.commit()
        return seen
    return None


def settle_season(db: Session, kb: KB, farm: Farm, today: date | None = None,
                  harvest: phenology.Harvest | None = None) -> bool:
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
    if farm.status != "growing" or (today or clock.today()) <= season_end_on(kb, farm, today, harvest):
        return False
    farm.status = "dormant"
    return True


def crop_standing(db: Session, kb: KB, farm: Farm, today: date | None = None) -> bool:
    """Whether there is a crop in this field to talk about today.

    Settles the season first, so a field past its predicted harvest counts as
    bare the day it is bare. Everything that speaks about the crop — its stage,
    irrigating it, spraying it, its greenness from space, the 6 am summary —
    asks this first: 'irrigate your rice' on a field cut a month ago teaches a
    farmer to ignore the next warning, which may be a real one."""
    settle_season(db, kb, farm, today)
    return farm.status == "growing"


def settle_seasons(db: Session, kb: KB, farms: list[Farm], today: date | None = None,
                   harvests: dict[int, phenology.Harvest] | None = None) -> int:
    """settle_season over a list, committing once if anything moved."""
    harvests = harvests or {}
    moved = sum(settle_season(db, kb, f, today, harvests.get(f.id)) for f in farms)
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
    farm.season_check_on = on or clock.today()
    farm.status = "growing"
    db.commit()
    return {"status": farm.status, "season_check_on": farm.season_check_on.isoformat()}


def farm_view(kb: KB, farm: Farm, lang: str, today: date | None = None, *,
              harvest: phenology.Harvest | None = None, seasons: int | None = None) -> dict:
    """One field as every screen shows it.

    `harvest` and `seasons` are for a caller showing many fields at once
    (farm_list_views), which works both out for the whole list in one go
    rather than once per field."""
    # The clock stops at whichever end this field has reached, and neither
    # needs anyone's permission: a harvested field stops at its harvest, a
    # dormant one at its season end. Without that, a rice plot sown in June
    # gains a day every morning for ever, and by spring the app calls it 260
    # days old and reads a maturing stage off bare ground.
    harvest = harvest or expected_harvest(kb, farm, today)
    end = season_end_on(kb, farm, today, harvest)
    # Derived, not just read off the row. settle_season persists this the next
    # time a write-capable path runs, but a field is past its season the day it
    # is past its season — not the day something happens to notice. Reading it
    # only from the stored status is how a single farm's own screen went on
    # saying 380 days while the list said 160.
    over = farm.status == "dormant" or (
        farm.status == "growing" and (today or clock.today()) > end)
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
        "irrigation": farm.irrigation,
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
        "seasons": db_seasons_count(farm) if seasons is None else seasons,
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


def name_of(kb: KB, target: str, lang: str) -> str:
    """What a target, a crop's healthy class or an unknown class is called in
    `lang`, the same way a result names it."""
    return _pred_view(kb, gate.Prediction(target, 1.0), lang)["name"]


def farm_list_views(db: Session, kb: KB, farms: list[Farm], lang: str) -> list[dict]:
    """A farmer's whole list of fields, settled and shown.

    Each field's harvest is predicted once — it reads that field's weather
    series off disk — and shared by the settling and the view, where it used
    to be worked out three times. The finished-season counts come from one
    GROUP BY instead of loading every field's history to count it."""
    harvests = {f.id: expected_harvest(kb, f) for f in farms}
    # Any field that has run past its crop's season goes quiet here, on the
    # way out. It is the farmer's own list, so this is the read that is
    # guaranteed to happen, and it means the settling needs no scheduler.
    settle_seasons(db, kb, farms, harvests=harvests)
    ids = [f.id for f in farms]
    counts = dict(db.execute(select(Season.farm_id, func.count(Season.id))
                             .where(Season.farm_id.in_(ids)).group_by(Season.farm_id)).all()) if ids else {}
    # What is standing against each field, so the picker can answer its own
    # question rather than listing names. One query for the whole list.
    flags = farm_flags(db, kb, ids, lang)
    return [farm_view(kb, f, lang, harvest=harvests[f.id], seasons=counts.get(f.id, 0)) | {"alert": flags.get(f.id)}
            for f in farms]


def db_seasons_count(farm: Farm) -> int:
    """How many seasons this field has finished. Lazily loaded, so a view that
    does not ask pays nothing."""
    return len(farm.seasons)


def close_season(db: Session, farm: Farm, *, on: date | None = None, note: str | None = None) -> dict:
    """The crop is off. The field stays; what grew on it becomes history.

    Nothing is deleted and nothing is cloned: the same row goes quiet until the
    farmer sows again, and the risk engine leaves a fallow field alone rather
    than warning about a crop that is not there.

    Once. A second "harvested" tap — a double tap, a retry on a slow line —
    added a season that never grew and moved the season count on again, so
    the field's history showed a crop that was never sown. The flip to fallow
    is a conditional update, so two taps racing each other cannot both pass."""
    on = on or clock.today()
    taken = db.execute(sql_update(Farm).where(Farm.id == farm.id, Farm.status != "fallow")
                       .values(status="fallow")).rowcount
    if not taken:
        db.rollback()
        db.refresh(farm)
        return {"status": farm.status, "harvested_on": farm.harvested_on.isoformat() if farm.harvested_on else None,
                "season_no": farm.season_no}
    db.refresh(farm)
    ending = farm.season_no
    db.add(Season(farm_id=farm.id, season_no=ending, crop=farm.crop, variety=farm.variety,
                  sowing_date=farm.sowing_date, date_basis=farm.date_basis, harvested_on=on,
                  note=(note or "").strip()[:200] or None))
    farm.status, farm.harvested_on = "fallow", on
    farm.season_check_on = farm.harvest_seen_on = None

    # An open problem belongs to the season that has just ended, and a
    # follow-up is a question about a crop that is no longer in the ground.
    # Every problem the field has had, not only the ones still open: a farmer
    # who said "it improved" while the sample was away settled the problem and
    # left its case waiting on the laboratory, and the result, a fortnight
    # after the harvest, then changed the verdict and warned the neighbours.
    problems = db.scalars(select(Problem).where(Problem.farm_id == farm.id)).all()
    for p in problems:
        if p.status == "open":
            p.status = "closed"
    if problems:
        pids = [p.id for p in problems]
        db.execute(sql_delete(FollowUp).where(
            FollowUp.problem_id.in_(pids), FollowUp.response.is_(None)))
        # And the officer's side of the same question. A case left open on a
        # field whose crop is off sits in a district queue being counted,
        # routed and chased, for a plant nobody can go and look at — the
        # officer's time is the scarcest thing in this system.
        now = clock.now()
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


def sowing_not_in_future(value: date) -> date:
    """A crop sown on a day that has not come yet has a negative age: every
    stage-keyed warning, spray timing and harvest estimate is then wrong, and
    Home said the crop was "-12 days old". Refused where a field is made.
    "Today" is India's (clock.today), not the server's: a host on UTC said
    tomorrow was today after 18:30 there, and today was the future before
    05:30 here."""
    if value > clock.today():
        raise ValueError("the sowing date cannot be in the future")
    return value


def sow_again(db: Session, kb: KB, farm: Farm, *, crop: str, sowing_date: date,
              date_basis: str = "sown", variety: str | None = None) -> dict:
    """The next season on the same field.

    This is the whole point of the status: a farmer who grows rice again in
    June does not register the field a second time, so their list of farms
    stays the list of their fields."""
    if crop not in kb.crops:
        raise ValueError(f"unknown crop {crop}")
    if sowing_date > clock.today():
        raise ValueError("sowing date is in the future")
    if farm.status != "fallow":
        # A field that went dormant is closed at the season end it stopped at,
        # not at today: that is the honest date for the crop that was on it.
        assumed = expected_harvest(kb, farm).on if farm.status == "dormant" else clock.today()
        close_season(db, farm, on=min(assumed, sowing_date, clock.today()))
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
    from app import office, polygons  # noqa: PLC0415  (both read this module's siblings)

    pids = list(db.scalars(select(Problem.id).where(Problem.farm_id == farm.id)))
    cids = list(db.scalars(select(Case.id).where(Case.problem_id.in_(pids)))) if pids else []
    # Read before the rows go: once they have, nothing names these files, and
    # a later erasure of the account could not find them either.
    photos = erasure.photos_of(db, pids)
    office.forget_words(db, farm_ids=[farm.id], problem_ids=pids)
    polygons.let_go(db, farm)

    # A referral points at a case, a problem and a confirmation, so it goes
    # before all three.
    if pids:
        db.execute(sql_delete(LabReferral).where(LabReferral.problem_id.in_(pids)))
    # Confirmations point at both a case and a problem, so they go next.
    if cids:
        db.execute(sql_delete(Confirmation).where(Confirmation.case_id.in_(cids)))
    if pids:
        db.execute(sql_delete(Confirmation).where(Confirmation.problem_id.in_(pids)))
    # What was asked and answered on those cases, and every call and visit.
    if cids:
        for model in (CaseMessage, CaseOpinion):
            db.execute(sql_delete(model).where(model.case_id.in_(cids)))
        db.execute(sql_update(FarmerContact).where(FarmerContact.case_id.in_(cids)).values(case_id=None))
    db.execute(sql_delete(FarmerContact).where(FarmerContact.farm_id == farm.id))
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
    # A farmer's phone hears about all their fields, so removing the field it
    # was turned on from must not switch it off for the others: it moves to
    # one of them, and goes only with the farmer's last field.
    other = db.scalar(select(Farm.id).where(Farm.user_id == farm.user_id, Farm.id != farm.id)
                      .order_by(Farm.id)) if farm.user_id else None
    if other is not None:
        db.execute(sql_update(PushSubscription).where(
            PushSubscription.farm_id == farm.id, PushSubscription.user_id == farm.user_id)
            .values(farm_id=other))
    # The device keys too: a probe must not be left holding a live key to a
    # field that is gone. After the counts, which say which trap sent them.
    for model in (Season, TrapReading, FarmDevice, SensorReading, LiveScan, Notice,
                  PushSubscription, SprayLog, EmailLog):
        db.execute(sql_delete(model).where(model.farm_id == farm.id))
    db.delete(farm)
    db.commit()
    erasure.forget_photos(photos)   # the photographs too, not only their rows
    polygons.after_commit(db)       # and the square around it at the satellite provider


ALERT_EXPIRED = "expired"
ALERT_OPEN = (None, "snoozed")
"""Outcomes of an alert still waiting for the farmer."""


def unanswered():
    """SQL: nobody has said what they found, whether the alert is still open or
    closed with no answer. What an officer reads: a farmer who never opened the
    app is no less at risk the day after tomorrow."""
    return or_(Alert.outcome.is_(None), Alert.outcome.in_(("snoozed", ALERT_EXPIRED)))


def expire_stale_alerts(db: Session, farm_ids: list[int] | None = None, today: date | None = None) -> int:
    """Close every alert that went unanswered past ALERT_OPEN_DAYS, counted
    from the last day its weather was still going on (_keep_open).

    Stored, not just hidden: the officer's numbers read "no answer" from it,
    and it can still be answered afterwards (a farmer ringing the office)."""
    today = today or clock.today()
    q = (sql_update(Alert)
         .where(or_(Alert.outcome.is_(None), Alert.outcome == "snoozed"),
                func.coalesce(Alert.still_on, Alert.issued_on) < today - timedelta(days=ALERT_OPEN_DAYS))
         .values(outcome=ALERT_EXPIRED, outcome_at=clock.now())
         .execution_options(synchronize_session=False))
    if farm_ids is not None:
        q = q.where(Alert.farm_id.in_(farm_ids))
    n = db.execute(q).rowcount or 0
    db.commit()
    return n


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
    since = (today or clock.today()) - timedelta(days=PICKER_DAYS)
    rows = db.scalars(
        select(Alert).where(Alert.farm_id.in_(farm_ids), Alert.live_since(since),
                            or_(Alert.outcome.is_(None), Alert.outcome != ALERT_EXPIRED))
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
            "answered": a.outcome in ("found", "nothing_found"),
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
    being confident about. A routine audit of the model's advice is not a
    farmer waiting, so it stands behind none of them."""
    return (select(Case.id)
            .join(Problem, Problem.id == Case.problem_id)
            .join(Farm, Farm.id == Problem.farm_id)
            .where(Case.status == "open", Case.reason != AI_AUDIT,
                   Farm.district == farm.district,
                   Farm.is_demo.is_(bool(farm.is_demo))))


def _queue_position(db: Session, case: Case) -> int:
    if case.reason == AI_AUDIT:
        return 0   # nobody is waiting on an audit, so it has no place in a farmer's line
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
        .where(Case.status == "open", Case.reason != AI_AUDIT).order_by(Case.id)).all()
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
            "queue_position": pos,
            "assigned_to": c.assigned_to, "assigned_name": names.get(c.assigned_to),
            # The clock the case moves on by. An officer should be able to see
            # what they are being held to, not discover it when the case leaves;
            # and it is what the farmer is told, in place of "about 20 minutes"
            # (queue position times twenty), a promise nothing in the system
            # kept — the desk has eight office hours, and none at 11 pm.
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
    # whoever can take it rather than to nobody. A verdict an officer gave
    # stays theirs to read, wherever the case was routed, until the case is
    # open again: then it is the work of whoever holds it, and this is the gate
    # for answering and setting aside as well as for reading.
    return case.assigned_to in (None, user.id) or (case.status != "open" and case.resolved_by == user.id)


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
    now = clock.now()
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


def eligible_officer(db: Session, user_id: int, farm: Farm) -> User:
    """The officer a case may be placed with by name, or ValueError.

    The router only ever offers verified officers on the farm's side of the
    demo line (officers_for). Naming one by hand skipped both checks, so a real
    farmer's case could be parked on a demo desk that never sees it, or on a
    sign-up the district office has not let in yet. Same two lines here."""
    officer = db.get(User, user_id)
    profile = db.get(ExpertProfile, user_id) if officer else None
    if (officer is None or officer.role != "expert" or profile is None or not profile.verified
            or bool(officer.is_demo) != bool(farm.is_demo)):
        raise ValueError("not an officer")
    return officer


def place_case(db: Session, case: Case, user_id: int, *, why: str = "assigned", by_hand: bool = False,
               now: datetime | None = None) -> None:
    """Put a case on one desk: the holder, a fresh clock, and a message.

    A case placed by name kept whatever response_due_at it already carried, so
    an overdue case a supervisor rescued onto a colleague's desk was already
    late on arrival: the next sweep took it off them and marked them as the
    desk that let it run out. Every placement starts the full window now, in
    office hours (response_hours: longer for an audit nobody is waiting on).

    `why` is "assigned" (a new case, or one handed over by a person) or
    "handed" (the last desk let the clock run out). The message goes once the
    assignment is committed (app.desk), so a rolled-back escalation never
    tells anybody about a case that does not exist.

    `by_hand` is a person choosing this desk — a supervisor naming it, or the
    officer taking the case. That choice outranks the record of having once
    let the clock run out, so the desk comes off the passed-over list. The
    router's own fallbacks do not: it may land back on a slow desk only for
    want of anyone else, and that has to stay on the record."""
    from app import desk, talk  # noqa: PLC0415  (both import this module)

    now = now or office_now()
    if case.assigned_to != user_id:
        talk.drop_opinions(db, user_id, case.id)
    case.assigned_to = user_id
    case.assigned_at = now
    # Waiting on the farmer, it is waiting on them for the new desk too, and
    # that desk's time starts when it is back in front of somebody.
    case.response_due_at = office_deadline(max(now, case.snoozed_until or now), response_hours(case))
    case.warned_at = None
    if by_hand and case.passed_over and user_id in case.passed_over:
        case.passed_over = [u for u in case.passed_over if u != user_id]
    desk.tell(db, case, user_id, why, now)
    db.flush()


def reassign_case(db: Session, case: Case, to_user_id: int | None, kb: KB | None = None) -> int | None:
    """Hand a case to a named officer, or let the router pick the freest one."""
    problem = db.get(Problem, case.problem_id)
    if to_user_id is not None:
        eligible_officer(db, to_user_id, problem.farm)
        # A desk handed a case by name gets the same clock, and the same
        # message, as one the router picked: it used to keep the last
        # holder's deadline and find out from the queue, if it looked.
        place_case(db, case, to_user_id, by_hand=True)
        return to_user_id
    holder = case.assigned_to
    case.assigned_to = None  # so the router does not count this case against its current holder
    db.flush()
    # Handing a case on means handing it to somebody else; the holder is only
    # eligible again when they are the district's one officer.
    picked = assign_case(db, case, problem.farm, exclude={holder} if holder else set(), kb=kb)
    return picked if picked is not None else assign_case(db, case, problem.farm, kb=kb)


def take_case(db: Session, case: Case, officer: User) -> None:
    """An officer puts a case on their own desk.

    Only a case nobody holds, or one already theirs: taking a colleague's is
    moving somebody else's work, which stays a supervisor's decision
    (reassign_case by name). The clock starts again for the taker."""
    if case.status != "open":
        raise ValueError("case already resolved")
    if case.assigned_to not in (None, officer.id):
        raise PermissionError("this case is on a colleague's desk; ask a supervisor to move it")
    eligible_officer(db, officer.id, db.get(Problem, case.problem_id).farm)
    place_case(db, case, officer.id, by_hand=True)


def model_read(diagnoses: list[Diagnosis]) -> Diagnosis | None:
    """The newest reading the model gave, for photographs in order.

    A photo the farmer adds later ("it got worse", an answer to the officer)
    is kept as a row with no reading on it, and taking the last row for the
    model's view lost the view: the officer's list of likely causes went empty
    exactly when the farmer had sent more to judge by."""
    return next((d for d in reversed(diagnoses) if d.topk), diagnoses[-1] if diagnoses else None)


def problem_kind(db: Session, problem: Problem | None, kb: KB) -> str | None:
    """What sort of problem a case is about, for the speciality it wants.

    The settled label when there is one. Most cases are escalated precisely
    because nothing is settled — the model was unsure, or the photo did not
    match the crop — and problem.target is empty for them; the model's own
    first guess is then the best evidence there is of whether a pathologist or
    an entomologist should look first. It only orders the candidates, so a
    wrong guess costs a less suitable desk, never an unanswered case."""
    if problem is None:
        return None
    target = problem.target
    if not target:
        last = model_read(db.scalars(select(Diagnosis).where(Diagnosis.problem_id == problem.id)
                                     .order_by(Diagnosis.id)).all())
        target = last.topk[0]["target"] if last and last.topk else None
    return (kb.targets.get(target) or {}).get("kind") if target else None


# --- The office clock ------------------------------------------------------
#
# A desk's clock runs in office hours. On the wall clock a case escalated at
# 6 pm moved on at 2 am and again at 10 am, and both officers were recorded as
# having let it lapse — one of them asleep, neither ever told it existed.

def office_now() -> datetime:
    """Now, on the office's clock (IST, naive like the rest of the case times).

    The server's own clock is UTC in a container, and the watcher sweeps in
    IST. Stamping deadlines in one and checking them in the other moved every
    case five and a half hours early or late. It is the app's one clock
    (app.clock), named here so the desk's tests can set the office's hour."""
    return clock.now()


def _office_day(d: date) -> bool:
    return d.weekday() not in OFFICE_DAYS_OFF


def _day_bounds(t: datetime) -> tuple[datetime, datetime]:
    start, end = OFFICE_HOURS
    day = t.replace(hour=0, minute=0, second=0, microsecond=0)
    return day + timedelta(hours=start), day + timedelta(hours=end)


def office_open(t: datetime) -> bool:
    """Whether `t` is inside an office day."""
    opens, closes = _day_bounds(t)
    return _office_day(t.date()) and opens <= t < closes


def office_deadline(start: datetime, hours: float) -> datetime:
    """`hours` of office time after `start`.

    Eight hours from 5 pm on a Saturday is 4 pm on Monday: one hour on
    Saturday, none on Sunday, seven on Monday."""
    left = timedelta(hours=hours)
    t = start
    while True:
        opens, closes = _day_bounds(t)
        if not _office_day(t.date()) or t >= closes:
            t = opens + timedelta(days=1)
            continue
        t = max(t, opens)
        if left <= closes - t:
            return t + left
        left -= closes - t
        t = opens + timedelta(days=1)


def office_time_between(start: datetime, end: datetime) -> timedelta:
    """How much office time lies between two moments (none if end is first)."""
    total = timedelta()
    t = start
    while t < end:
        opens, closes = _day_bounds(t)
        if _office_day(t.date()):
            lo, hi = max(t, opens), min(end, closes)
            if hi > lo:
                total += hi - lo
        t = opens + timedelta(days=1)
    return total


def assign_case(db: Session, case: Case, farm: Farm, exclude: set[int] | None = None,
                kb: KB | None = None, why: str = "assigned", now: datetime | None = None) -> int | None:
    """Route a case to the officer who should answer it (app.engine.assign).

    Also starts the clock: the officer it lands on has CASE_RESPONSE_HOURS of
    office time to answer and is told the case is theirs; after that
    sweep_overdue_cases moves it on without anybody having to notice.

    The knowledge base is read here rather than trusted to the caller. Only
    the overdue sweep used to pass it, so "a disease to a pathologist, an
    insect to an entomologist" never applied when a case was first opened,
    which is the only routing most cases ever get."""
    from app.kb import get_kb  # noqa: PLC0415  (kb imports nothing of ours, but tests swap it)

    kb = kb or get_kb()
    kind = problem_kind(db, db.get(Problem, case.problem_id), kb)
    candidates = officers_for(db, farm.district, demo=farm.is_demo, crop=farm.crop, kind=kind)
    skip = set(exclude or set()) | set(case.passed_over or [])
    picked = assign.pick(candidates, exclude=skip)
    if picked is not None and picked != case.assigned_to:
        place_case(db, case, picked, why=why, now=now)
    return picked


def sweep_overdue_cases(db: Session, demo: bool = False, kb: KB | None = None,
                        now: datetime | None = None) -> dict:
    """Move every case whose holder let the clock run out, and warn the
    holders whose clock is about to.

    The district promises a farmer 24 hours. One desk gets eight office hours
    of them; past that the case goes to the next eligible officer, and the
    desk that did not answer is recorded and passed over while anyone else is
    eligible. After MAX_CASE_HANDOVERS the passing stops: a case nobody
    answers is a staffing problem, and circulating it forever is how that
    stays invisible."""
    now = now or office_now()
    on_side = (select(Case).join(Problem, Problem.id == Case.problem_id)
               .join(Farm, Farm.id == Problem.farm_id)
               .where(Case.status == "open", Case.assigned_to.is_not(None),
                      Case.response_due_at.is_not(None), Case.handovers < MAX_CASE_HANDOVERS,
                      Farm.is_demo.is_(demo),
                      or_(Case.snoozed_until.is_(None), Case.snoozed_until <= now)))
    overdue = db.scalars(on_side.where(Case.response_due_at < now)).all()
    moved, stuck = 0, 0
    for case in overdue:
        problem = db.get(Problem, case.problem_id)
        if problem is None:
            continue
        held = case.assigned_to
        case.passed_over = [*(case.passed_over or []), held] if held else (case.passed_over or [])
        picked = assign_case(db, case, problem.farm, kb=kb, why="handed", now=now)
        if picked is None or picked == held:
            # Nobody else is eligible. Leave it where it is, give the desk a
            # fresh clock so it is not swept every half hour, and let the
            # overdue count in front of a supervisor say what is happening.
            case.response_due_at = office_deadline(now, response_hours(case))
            case.warned_at = None
            stuck += 1
            continue
        case.handovers = (case.handovers or 0) + 1
        moved += 1
        office_log = {"from_user_id": held, "to_user_id": picked, "handover": case.handovers}
        db.add(OfficerAction(actor_id=None, actor_name="AnnRakshak", action="auto_handover",
                             subject="case", subject_id=case.id, detail=office_log,
                             is_demo=demo))
    warned = warn_before_handover(db, on_side.where(Case.response_due_at >= now), now)
    db.commit()
    return {"considered": len(overdue), "moved": moved, "stayed": stuck, "warned": warned}


def warn_before_handover(db: Session, cases, now: datetime) -> int:
    """Tell each holder whose case moves on within the hour that it is about to.

    Only in office hours, and once per deadline. The last office hour before
    a 10 am deadline is partly the evening before: that warning waits for the
    morning rather than reaching an officer at home."""
    if not office_open(now):
        return 0
    soon = timedelta(minutes=HANDOVER_WARNING_MINUTES)
    from app import desk  # noqa: PLC0415  desk sends email and push, and those import this module

    n = 0
    for case in db.scalars(cases.where(Case.warned_at.is_(None))).all():
        if office_time_between(now, case.response_due_at) > soon:
            continue
        case.warned_at = now
        desk.tell(db, case, case.assigned_to, "warning", now)
        n += 1
    return n


def escalate(db: Session, problem: Problem, reason: str) -> Case:
    # A case waiting on a plant clinic counts as already with the office: the
    # officer has seen this problem and sent a sample. Opening a second case
    # for it would put the same field in the queue twice and leave the
    # referral attached to the one nobody is looking at. But something has
    # happened that a laboratory cannot answer — the farmer says it is worse —
    # so the case comes back to the desk while the sample is still out.
    existing = db.scalar(select(Case).where(Case.problem_id == problem.id,
                                            Case.status.in_(("open", "pending_lab"))))
    if existing and existing.status == "open" and existing.reason == AI_AUDIT:
        # The farmer has asked for a person (or the crop got worse) while a
        # routine audit of the same problem sat in the queue. It is not routine
        # any more: it takes the farmer's reason, the ordinary clock, and the
        # farmer sees it waiting — an audit is invisible to them by design.
        existing.reason = reason
        _start_news_again(existing, reason)
        if existing.assigned_to is not None:
            place_case(db, existing, existing.assigned_to, why=_why(reason))
        return existing
    if existing:
        if existing.status == "pending_lab":
            _back_to_the_desk(db, existing, problem.farm, reason)
        return existing
    case = Case(problem_id=problem.id, reason=reason)
    db.add(case)
    db.flush()
    assign_case(db, case, problem.farm)
    return case


# --------------------------------------------------------------------------
# A person checks a sample of what the AI advised on its own
# --------------------------------------------------------------------------

AI_AUDIT = "AI_AUDIT"
"""The reason on a case opened to check the model's own advice, not because
anybody asked. The farmer already has the advice and is not waiting, so the
case is out of their sight (problem_views, result_view), behind every case a
farmer is waiting on (the queue's order and its queue positions), outside the
24-hour promise, and on a longer desk clock (AI_AUDIT_RESPONSE_HOURS)."""


def response_hours(case: Case) -> int:
    """How long the desk holding this case has to answer it."""
    return AI_AUDIT_RESPONSE_HOURS if case.reason == AI_AUDIT else CASE_RESPONSE_HOURS


def _audit_draw() -> float:
    """One draw in [0, 1). Its own function so a test can make it certain."""
    return random.random()


def audit_rate(db: Session, farm: Farm, target: str) -> float:
    """How likely this piece of advice is to be checked by a person: the base
    rate, doubled where this district's officers have confirmed the label too
    few times for anybody to know how well the model does on it here."""
    row = db.get(LabelPrior, (farm.district, farm.crop, target))
    proven = row is not None and (row.confirmed or 0) >= AI_AUDIT_PROVEN
    return AI_AUDIT_RATE if proven else AI_AUDIT_RATE_UNPROVEN


def maybe_audit(db: Session, farm: Farm, problem: Problem, target: str) -> Case | None:
    """Put this advice in front of an officer, by lot.

    Random rather than chosen, because a sample the model's own confidence
    picked would measure only what it already doubts. A problem that already
    has an open case, or a sample out, is already in front of somebody."""
    if _audit_draw() >= audit_rate(db, farm, target):
        return None
    if db.scalar(select(Case.id).where(Case.problem_id == problem.id,
                                       Case.status.in_(("open", "pending_lab")))):
        return None
    case = Case(problem_id=problem.id, reason=AI_AUDIT)
    db.add(case)
    db.flush()
    assign_case(db, case, farm)
    return case


def _back_to_the_desk(db: Session, case: Case, farm: Farm, reason: str) -> None:
    """Put a case that was waiting on a laboratory back in the officer's queue.

    With a fresh clock, because the old one ran out while the sample was
    travelling and the sweep would take the case off this desk at once. It goes
    back to the officer who sent the sample: they know what was in the bag."""
    case.status, case.reason, case.snoozed_until = "open", reason, None
    _start_news_again(case, reason)
    if case.assigned_to is None:
        assign_case(db, case, farm)
    else:
        place_case(db, case, case.assigned_to, why=_why(reason))
    db.flush()


def _start_news_again(case: Case, reason: str) -> None:
    """What the farmer said before the case came back is not why it is back:
    "better", from before the sample went, stood on a case that was here
    because it had got worse."""
    why = _why(reason)
    case.news_kind = None if why == "assigned" else why
    case.news_at = None if why == "assigned" else office_now()
    case.news_seen_at = None


def _why(reason: str) -> str:
    """What to tell the officer whose own case is back in front of them."""
    return {"FOLLOWUP_WORSE": "got_worse", "FOLLOWUP_NO_CHANGE": "no_change"}.get(reason, "assigned")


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
    fu = FollowUp(problem_id=problem.id, due_on=(today or clock.today()) + timedelta(days=FOLLOWUP_DUE_DAYS))
    db.add(fu)
    db.flush()
    return fu


SAME_TROUBLE_DAYS = 14
"""How far back an answer about the same disease on the same field still counts
as the answer before this one, when it was given on another photo's record."""


def _same_trouble(problem: Problem):
    """The other records of what this one is about: one field, one season, one
    disease. A farmer who photographs a sick field five times opens five
    problems, and it is still one sick field. A problem nobody has named is
    only ever itself."""
    if problem.target is None:
        return Problem.id == problem.id
    return and_(Problem.farm_id == problem.farm_id, Problem.season_no == problem.season_no,
                Problem.target == problem.target)


def ask_once(db: Session, due: list[FollowUp]) -> list[tuple[FollowUp, list[FollowUp]]]:
    """The questions to put to the farmer, oldest first: one for each disease
    on each field, with every waiting question it stands for.

    `_schedule_followup` keeps one open question on a problem, but every photo
    opens a problem of its own, so seven photos of one false smut asked "how is
    your crop?" seven times on the same morning. The newest record speaks for
    them: its photo and its advice are what the farmer remembers."""
    problems = {p.id: p for p in db.scalars(
        select(Problem).where(Problem.id.in_({f.problem_id for f in due}))).all()} if due else {}
    groups: dict[tuple, list[FollowUp]] = {}
    for f in sorted(due, key=lambda f: f.id):
        p = problems[f.problem_id]
        groups.setdefault((p.farm_id, p.season_no, p.target) if p.target else (p.id,), []).append(f)
    asked = [(max(g, key=lambda f: (f.problem_id, f.id)), g) for g in groups.values()]
    return sorted(asked, key=lambda a: (min(f.due_on for f in a[1]), a[0].id))


def _advise(db: Session, kb: KB, problem: Problem, target: str, source: str, lang: str, farm: Farm) -> dict:
    problem.target = target
    db.add(Advisory(problem_id=problem.id, target=target, source=source))
    fu = _schedule_followup(db, problem)
    return {
        "advisory": advisory_engine.compose(kb, target, lang, farm.area_acres, farm.state),
        "followup": {"id": fu.id, "due_on": fu.due_on.isoformat()},
    }


def read_photo(db: Session, kb: KB, farm: Farm, image_bytes: bytes, scenario: str | None = None):
    """The model's guesses on one photo of this field, and what the gate makes
    of them. Reads the district's confirmed cases for the prior; writes nothing."""
    raw = vision.classify(image_bytes, farm.crop, scenario)
    topk = prior.apply_prior(raw, prior_counts(db, farm.district, farm.crop))
    decision = gate.decide(
        topk,
        farm_crop=farm.crop,
        tier_of=lambda t: kb.targets.get(t, {}).get("tier"),
        has_advisory=lambda t: t in kb.advisories,
        cue_for=kb.cue_for,
    )
    return topk, decision


def _decision_view(kb: KB, topk, decision, lang: str) -> dict:
    """The part of a photo check's answer that is the model's and the gate's,
    shared by a saved check and an example."""
    return {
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


def diagnose(
    db: Session, kb: KB, farm: Farm, image_bytes: bytes, lang: str, scenario: str | None = None,
    client_ref: str | None = None,
) -> dict:
    # One photo, one problem: (farm, client_ref) is unique, so a second send of
    # the same photo racing this one stops here, before the model runs or the
    # photo is written, and the router answers it with this one's result. A
    # problem that holds the name but was never photographed is this photo's.
    problem = None
    if client_ref:
        problem = db.scalar(select(Problem).where(Problem.farm_id == farm.id, Problem.client_ref == client_ref,
                                                  ~Problem.diagnoses.any()))
    if problem is None:
        problem = Problem(farm_id=farm.id, client_ref=client_ref)
        db.add(problem)
    db.flush()
    image_path = save_upload(image_bytes)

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

    topk, decision = read_photo(db, kb, farm, image_bytes, scenario)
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

    result = base | {"diagnosis_id": diag.id} | _decision_view(kb, topk, decision, lang)

    if decision.outcome == "advise":
        top = decision.alternatives[0].target
        if gate.is_healthy(top):
            problem.target, problem.status, problem.severity = top, "resolved", "low"
            problem.resolved_at = clock.now()
            result["healthy_note"] = advisory_engine.healthy_note(lang)
        else:
            result |= _advise(db, kb, problem, top, "model", lang, farm)
            maybe_audit(db, farm, problem, top)
    elif decision.outcome == "clarify":
        cue = next(c for c in kb.cues if c["id"] == decision.cue_id)
        result["clarify"] = _clarify_view(kb, cue, decision.alternatives[0].target, lang)
    elif decision.outcome == "escalate":
        case = escalate(db, problem, decision.reason)
        result["case"] = case_brief(db, case)
    else:  # retake
        problem.status = "resolved"
        problem.resolved_at = clock.now()

    db.commit()
    return result


def example_result(db: Session, kb: KB, farm: Farm, image_bytes: bytes, image_url: str,
                   lang: str) -> dict:
    """What a photo check says about a held-out test photo on this field, kept
    nowhere.

    A shared demo field is read-only: every visitor is handed the same four, so
    a visitor's photo check written onto one would be in front of the next
    visitor, and a judge. But a demo that cannot show a diagnosis does not show
    the app. So a sample photo goes through exactly the model, prior and gate a
    farmer's photo does, and the answer is returned and forgotten: no problem,
    no case, no follow-up, no file. The same shape as diagnose(), with no
    problem_id, so nothing on the screen can act on it as if it were saved."""
    base = {"problem_id": None, "image_url": image_url}
    if not kb.crops[farm.crop]["photo_diagnosis"]:
        return base | {
            "is_stub": False, "model_version": "none",
            "gate": {"outcome": "escalate", "reason": "CROP_NOT_SUPPORTED", "confidence": 0.0,
                     "threshold": 0.0, "alternatives": []},
            "message": example_message("CROP_NOT_SUPPORTED", lang),
        }
    topk, decision = read_photo(db, kb, farm, image_bytes)
    result = base | _decision_view(kb, topk, decision, lang)
    if decision.outcome == "escalate":
        result["message"] = example_message(decision.reason, lang)
    elif decision.outcome == "advise":
        top = decision.alternatives[0].target
        if gate.is_healthy(top):
            result["healthy_note"] = advisory_engine.healthy_note(lang)
        else:
            result["advisory"] = advisory_engine.compose(kb, top, lang, farm.area_acres, farm.state)
    elif decision.outcome == "clarify":
        cue = next(c for c in kb.cues if c["id"] == decision.cue_id)
        result["clarify"] = _clarify_view(kb, cue, decision.alternatives[0].target, lang)
    return result


def example_answer(kb: KB, farm: Farm, cue_id: str, answer: str, lang: str) -> dict:
    """The Doubt Doctor's answer on an example, kept nowhere: the same rule
    answer_clarify() applies (app.engine.doubt), without the problem to record
    it on. Raises ValueError for a question this crop does not have."""
    cue = next((c for c in kb.cues if c["id"] == cue_id), None)
    if cue is None or not any(kb.targets.get(t, {}).get("crop") == farm.crop for t in cue["pair"]):
        raise ValueError(f"unknown cue {cue_id}")
    resolved = doubt.resolve(cue, answer)
    if resolved is None:
        return {"problem_id": None, "outcome": "escalate",
                "message": example_message("ANSWER_DID_NOT_DISCRIMINATE", lang)}
    return {"problem_id": None, "outcome": "advise", "resolved_target": resolved,
            "advisory": advisory_engine.compose(kb, resolved, lang, farm.area_acres, farm.state)}


def _clarify_view(kb: KB, cue: dict, top: str, lang: str) -> dict:
    """The question and the two answers it can lead to: the model's own guess
    first, then the other half of the pair the question separates — which is
    the runner-up for two close guesses, and the usual look-alike for a
    confirmation."""
    other = next(t for t in cue["pair"] if t != top) if top in cue["pair"] else cue["pair"][1]
    first = top if top in cue["pair"] else cue["pair"][0]
    return {"cue_id": cue["id"], "question": tr(cue["question"], lang),
            "candidates": [kb.target_view(first, lang), kb.target_view(other, lang)]}


def opened_reason(db: Session, case: Case) -> str:
    """Why the case went to a person, as the farmer was told it.

    Case.reason is the officer's. A re-read after a model ships (app.redecide)
    rewrites it to say why the case is in front of them now, sometimes in
    words no farmer is ever shown (MODEL_NOW_CONFIDENT, PHOTOS_DISAGREE), and
    the farmer's "sent to an expert" panel went blank in every language. The
    re-read keeps the opening reason on its note; a case re-read by a pass that
    did not falls back to the photo check that opened it."""
    note = case.model_note or {}
    if note.get("opened_reason"):
        return note["opened_reason"]
    if not note:
        return case.reason
    first = db.scalars(select(Diagnosis.gate_reason).where(Diagnosis.problem_id == case.problem_id)
                       .order_by(Diagnosis.id)).first()
    return first if first in MESSAGES else case.reason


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
    # An audit of the model's advice is the office checking itself; the
    # farmer's result is still the advice they were given.
    case = db.scalars(select(Case).where(Case.problem_id == problem.id, Case.reason != AI_AUDIT)
                      .order_by(Case.id.desc())).first()
    advisory = db.scalars(select(Advisory).where(Advisory.problem_id == problem.id)
                          .order_by(Advisory.id.desc())).first()
    if case is not None:  # asked for an expert, or the answer didn't settle it
        why = opened_reason(db, case)
        out["gate"] |= {"outcome": "escalate", "reason": why}
        out |= {"message": msg(why, lang), "case": case_brief(db, case)}
    elif advisory is not None:
        fu = db.scalars(select(FollowUp).where(FollowUp.problem_id == problem.id).order_by(FollowUp.id.desc())).first()
        out["gate"]["outcome"] = "advise"
        out |= {"advisory": advisory_engine.compose(kb, advisory.target, lang, problem.farm.area_acres,
                                                    problem.farm.state),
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


class AnswerRefused(Exception):
    """A Doubt Doctor answer this photo check cannot take: it asked no
    question, it asked another one, or it has had its answer already. The
    router says 409, because the request is well-formed and the state is not."""


def _question_asked(db: Session, kb: KB, problem: Problem) -> dict:
    """The one cue this photo check put to the farmer, worked out again from
    what was stored — the same rule result_view uses to show it.

    The cue id in a request is only the phone's word for which question it
    showed. Taken on trust, a stale screen or a hand-made call could answer a
    maize question on a rice field and move the diagnosis to a maize disease,
    with maize spray advice to follow; and a second answer stacked a second
    advisory on the first. So the answer must be to this question, once."""
    diag = db.scalars(select(Diagnosis).where(Diagnosis.problem_id == problem.id).order_by(Diagnosis.id)).first()
    if diag is None or diag.gate_outcome != "clarify" or len(diag.topk) < 2:
        raise AnswerRefused("this photo check asked no question")
    if problem.status != "open":
        raise AnswerRefused("this problem is closed")
    answered = db.scalar(select(Observation.id).where(
        Observation.problem_id == problem.id, Observation.kind == "doubt_doctor").limit(1))
    if answered is not None:
        raise AnswerRefused("this question has been answered already")
    if db.scalar(select(Case.id).where(Case.problem_id == problem.id).limit(1)) is not None:
        raise AnswerRefused("this photo is with an expert already")
    top1, top2 = diag.topk[0]["target"], diag.topk[1]["target"]
    cue = gate.clarify_cue(diag.gate_reason, top1, top2, kb.cue_for)
    if cue is None:
        raise AnswerRefused("this photo check asked no question")
    return cue


def answer_clarify(db: Session, kb: KB, problem: Problem, cue_id: str, answer: str, lang: str) -> dict:
    if not any(c["id"] == cue_id for c in kb.cues):
        raise ValueError(f"unknown cue {cue_id}")
    # One answer at a time: two taps that arrive together both read "not
    # answered yet", and each left its own advice.
    one_at_a_time(db, f"clarify:{problem.id}")
    db.refresh(problem)
    cue = _question_asked(db, kb, problem)
    if cue["id"] != cue_id:
        raise AnswerRefused("that is not the question this photo check asked")
    db.add(Observation(
        problem_id=problem.id, kind="doubt_doctor", cue_id=cue_id,
        question=tr(cue["question"], "en"), answer=answer,
    ))
    resolved = doubt.resolve(cue, answer)
    farm = problem.farm
    # A question authored for one crop's pair can only settle on that crop.
    # Should a cue ever pair across crops, the field's own crop wins and an
    # expert looks, rather than another crop's spray reaching this field.
    reason = ("ANSWER_DID_NOT_DISCRIMINATE" if resolved is None
              else "CROP_MISMATCH" if gate.crop_of(resolved) != farm.crop else None)
    if reason is not None:
        case = escalate(db, problem, reason)
        db.commit()
        return {
            "problem_id": problem.id, "outcome": "escalate",
            "message": msg(reason, lang), "case": case_brief(db, case),
        }
    out = _advise(db, kb, problem, resolved, "doubt_doctor", lang, farm)
    # The farmer's answer settled it, but no person has looked: the same
    # chance of a check as advice the model gave on its own.
    maybe_audit(db, farm, problem, resolved)
    db.commit()
    return {"problem_id": problem.id, "outcome": "advise", "resolved_target": resolved, **out}


# Unicode blocks of the scripts the app's languages are written in. Devanagari
# is shared by Hindi and Marathi, so for it the writer's own language decides.
_SCRIPTS = (
    (0x0980, 0x09FF, "bn"), (0x0A00, 0x0A7F, "pa"), (0x0A80, 0x0AFF, "gu"), (0x0B00, 0x0B7F, "od"),
    (0x0B80, 0x0BFF, "ta"), (0x0C00, 0x0C7F, "te"), (0x0C80, 0x0CFF, "kn"), (0x0D00, 0x0D7F, "ml"),
)
NOTE_TRANSLATION_DAYS = 30
NOTE_RETRY_SECONDS = 300
"""A failed translation is tried again after five minutes, not never. The old
cache kept the failure — the untranslated note — for the life of the process,
so one outage of the translator left a note in English for good."""


def note_lang(text: str | None, hint: str | None = None) -> str:
    """The language a note is written in, read off its script.

    Notes were assumed to be English, so a Marathi note was sent to the
    translator as English and came back garbled. The script settles every
    language but two; Hindi and Marathi share Devanagari, and there the writer
    says which (`hint`: the officer's own choice, or the console's language),
    with Hindi as the reading when nobody does."""
    counts: Counter[str] = Counter()
    for ch in text or "":
        cp = ord(ch)
        if 0x0900 <= cp <= 0x097F:
            counts["deva"] += 1
        elif ch.isalpha() and cp < 0x0250:
            counts["en"] += 1
        else:
            for lo, hi, lang in _SCRIPTS:
                if lo <= cp <= hi:
                    counts[lang] += 1
                    break
    if not counts:
        return "en"
    script = counts.most_common(1)[0][0]
    if script == "deva":
        return hint if hint in ("hi", "mr") else "hi"
    return script


def translate_note(text: str, lang: str, source: str = "en") -> tuple[str, bool]:
    """An officer's own words, in the reader's language (Bhashini or
    Sarvam-Translate, app.voice). Falls back to the original text, flagged
    False, rather than failing the whole view when the service is down.

    Kept in the shared cache, so a note is translated once rather than once
    per screen that shows it; a failure is kept only long enough not to hammer
    a translator that is down."""
    if lang == source or not text.strip():
        return text, False
    import hashlib  # noqa: PLC0415

    from app import cache  # noqa: PLC0415

    key = "note:" + hashlib.sha256(f"{source}>{lang}:{text}".encode()).hexdigest()[:32]
    hit = cache.get_json(key)
    if isinstance(hit, str):
        return hit, True
    if cache.get_json(key + ":failed"):
        return text, False
    try:
        from app import voice  # noqa: PLC0415

        out = voice.translate(text, source, lang)
    except Exception:  # noqa: BLE001  no translator is not a broken screen
        cache.set_json(key + ":failed", 1, NOTE_RETRY_SECONDS)
        return text, False
    if not (out or "").strip():
        cache.set_json(key + ":failed", 1, NOTE_RETRY_SECONDS)
        return text, False
    cache.set_json(key, out, NOTE_TRANSLATION_DAYS * 86400)
    return out, True


def note_in(conf: Confirmation, lang: str) -> tuple[str, bool]:
    """A verdict's note in `lang`: the copy kept on the verdict when there is
    one, else translated (and cached) now."""
    kept = (conf.notes_i18n or {}).get(lang)
    if kept:
        return kept, True
    return translate_note(conf.notes, lang, conf.notes_lang or "en")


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
    # An open audit is the office checking the model, not the farmer waiting
    # on a person; showing it would turn advice they already have into
    # "awaiting expert". Its verdict, once there is one, is theirs to see.
    cases = _latest(db, Case, ids, or_(Case.reason != AI_AUDIT, Case.status != "open"))
    confs = _latest(db, Confirmation, ids)
    fus = _latest(db, FollowUp, ids, FollowUp.response.is_(None))
    labs = _latest(db, LabReferral, ids)
    from app import talk  # noqa: PLC0415  (talk reads this module)

    asked: dict[int, list[dict]] = {}
    for q in talk.for_farmer(db, kb, lang, CaseMessage.problem_id.in_(ids)):
        asked.setdefault(q["problem_id"], []).append(q)
    return [_problem_view(db, kb, p, lang, diags.get(p.id), advs.get(p.id), cases.get(p.id),
                          confs.get(p.id), fus.get(p.id), labs.get(p.id)) | {"questions": asked.get(p.id, [])}
            for p in problems]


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
    notes, translated = note_in(conf, lang) if conf.notes and not by_lab else (None, False)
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
    # An officer who looked and said "healthy" or "something else" has
    # overruled whatever advice came before — the model's, on a case that was
    # sampled for audit. Showing that advice beside the verdict would tell the
    # farmer to treat a disease a person says is not there.
    shown_advice = advisory_row if not (conf and conf.final_label in SPECIAL_VERDICTS) else None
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
        "advisory_source": advisory_row.source if shown_advice else None,
        "advisory": advisory_engine.compose(kb, advisory_row.target, lang, problem.farm.area_acres,
                                            problem.farm.state)
        if shown_advice else None,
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
                     "due": fu.due_on <= clock.today()} if fu else None,
    }


def _unchanged_before(db: Session, fu: FollowUp) -> bool:
    """Whether the answer before this one, about the same disease on the same
    field, was also 'the same' — on this record, or lately on another photo's."""
    problem = db.get(Problem, fu.problem_id)
    prev = db.scalar(select(FollowUp).join(Problem, Problem.id == FollowUp.problem_id).where(
        _same_trouble(problem), FollowUp.id != fu.id, FollowUp.response.is_not(None),
        # "The same" from a field nobody had treated yet is not a treatment failing.
        or_(FollowUp.treated.is_(None), FollowUp.treated != "no"),
        or_(FollowUp.problem_id == fu.problem_id,
            FollowUp.responded_at >= clock.now() - timedelta(days=SAME_TROUBLE_DAYS)))
        .order_by(FollowUp.responded_at.desc().nulls_last(), FollowUp.id.desc()))
    return prev is not None and prev.response == "no_change"


TREATED = ("yes", "partly", "no")
"""What a farmer can say about whether they did what was advised."""


def _case_in_hand(db: Session, problems: list[Problem]) -> Case | None:
    """The case an officer already has open about this trouble, on this photo's
    record or another's of the same disease on the same field: the first given."""
    ids = [p.id for p in problems]
    held = {c.problem_id: c for c in db.scalars(select(Case).where(
        Case.problem_id.in_(ids), Case.status == "open", Case.reason != AI_AUDIT).order_by(Case.id)).all()}
    return next((held[i] for i in ids if i in held), None)


def respond_followup(db: Session, kb: KB, fu: FollowUp, response: str, lang: str,
                     *, image_bytes: bytes | None = None, note: str | None = None,
                     treated: str | None = None, by: User | None = None) -> dict:
    """How the crop is doing, from the farmer's tap, their text, or the officer
    who rang them (`by`).

    Where an officer has a case open about it, the answer goes onto that case
    and they are told: "worse" used to change nothing they could see, and
    "better" left them working on a crop that had recovered."""
    from app import talk  # noqa: PLC0415  (talk reads this module)

    fu.response, fu.treated = response, treated
    fu.recorded_by = by.id if by else None
    fu.responded_at = clock.now()
    problem = db.get(Problem, fu.problem_id)
    out: dict = {"followup_id": fu.id, "response": response}
    # One answer settles the question for every photo of this disease on this
    # field: the others are withdrawn, not answered, so the office counts one
    # farmer's one answer once.
    others = [p for p in db.scalars(select(Problem).where(_same_trouble(problem))).all() if p.id != problem.id]
    if others:
        db.execute(sql_delete(FollowUp).where(
            FollowUp.problem_id.in_([p.id for p in others]), FollowUp.response.is_(None)))
    in_hand, case = _case_in_hand(db, [problem, *others]), None
    if response == "improved":
        problem.status, problem.resolved_at = "resolved", clock.now()
        # A record an expert still has open is theirs to close.
        with_expert = set(db.scalars(select(Case.problem_id).where(
            Case.problem_id.in_([p.id for p in others]), Case.reason != AI_AUDIT,
            Case.status.in_(("open", "pending_lab")))).all()) if others else set()
        for p in others:
            if p.status == "open" and p.id not in with_expert:
                p.status, p.resolved_at = "resolved", clock.now()
    elif response == "got_worse":
        # Onto the case an officer has, whichever photo it was opened for: a
        # second case would put one sick field in the queue twice.
        about = db.get(Problem, in_hand.problem_id) if in_hand else problem
        problem.severity = about.severity = "high"
        attach_report(db, about, image_bytes=image_bytes, note=note, reason="FOLLOWUP_WORSE")
        case = in_hand or escalate(db, problem, "FOLLOWUP_WORSE")
        out |= {"case": case_brief(db, case), "message": msg("FOLLOWUP_WORSE", lang)}
    elif treated == "no":
        # Nothing has been tried, so nothing has failed: ask again, rather than
        # send an officer a treatment that "is not working".
        nxt = _schedule_followup(db, problem)
        out["next_followup"] = {"id": nxt.id, "due_on": nxt.due_on.isoformat()}
    elif _unchanged_before(db, fu):
        # "The same" a second time in a row is a treatment that is not
        # working. Asked again every four days for ever, it never reached an
        # expert; eight days of no change is the expert's business.
        attach_report(db, db.get(Problem, in_hand.problem_id) if in_hand else problem,
                      image_bytes=image_bytes, note=note, reason="FOLLOWUP_NO_CHANGE")
        case = in_hand or escalate(db, problem, "FOLLOWUP_NO_CHANGE")
        out |= {"case": case_brief(db, case), "message": msg("FOLLOWUP_NO_CHANGE", lang)}
    else:
        nxt = _schedule_followup(db, problem)
        out["next_followup"] = {"id": nxt.id, "due_on": nxt.due_on.isoformat()}
    if in_hand is not None:
        talk.news(db, in_hand, response, by=by)
    elif case is not None and by is not None and case.assigned_to == by.id:
        case.news_seen_at = case.news_at  # they took the answer down themselves
    db.commit()
    return out


def says_better(db: Session, case: Case) -> bool:
    """Whether the farmer's last word on this trouble, since the case was
    opened, is that the crop is better."""
    problem = db.get(Problem, case.problem_id)
    last = db.scalar(select(FollowUp).join(Problem, Problem.id == FollowUp.problem_id).where(
        _same_trouble(problem), FollowUp.response.is_not(None), FollowUp.responded_at >= case.created_at)
        .order_by(FollowUp.responded_at.desc(), FollowUp.id.desc()).limit(1))
    return last is not None and last.response == "improved"


def close_better(db: Session, case: Case, by: User | None) -> None:
    """Close a case because the farmer says the crop has recovered.

    With no verdict: nobody has said what it was, and writing one down to be
    rid of the case would teach the model and the district's counts a guess.
    Only where the farmer has said so themselves (says_better)."""
    from app import office, talk  # noqa: PLC0415

    status = db.scalar(select(Case.status).where(Case.id == case.id).with_for_update())
    if status != "open":
        raise ValueError("this case is already closed")
    if not says_better(db, case):
        raise ValueError("the farmer has not said the crop is better")
    problem = db.get(Problem, case.problem_id)
    case.status, case.resolved_at, case.resolved_by = "resolved", clock.now(), by.id if by else None
    problem.status, problem.resolved_at = "resolved", problem.resolved_at or clock.now()
    _stop_asking(db, problem)
    withdraw_referrals(db, [problem.id])
    talk.close_questions(db, case)
    office.record(db, actor=by, demo=None if by else bool(problem.farm.is_demo), action="close_better",
                  subject="case", subject_id=case.id)
    db.commit()


# --------------------------------------------------------------------------
# Expert
# --------------------------------------------------------------------------


def _live_reading(kb: KB, case: Case, lang: str) -> dict | None:
    """How the model now deployed reads this photo (app.redecide), named, for
    the officer to act on — or None when nothing has re-read it."""
    note = case.model_note
    if not note or not note.get("outcome"):  # never re-read, or looked at and could not be read
        return None
    target = note.get("target")
    return note | {"name": kb.target_view(target, lang)["name"] if target in kb.targets else None}


def _closed_better(db: Session, case: Case) -> dict | None:
    if case.status != "resolved" or case.resolved_by is None:
        return None
    by = db.get(User, case.resolved_by)
    return {"by": by.name if by else None, "at": case.resolved_at.isoformat() if case.resolved_at else None}


def case_bundle(db: Session, kb: KB, case: Case, lang: str = "en", viewer: User | None = None) -> dict:
    from app import office  # noqa: PLC0415  (office reads services lazily too)

    problem = db.get(Problem, case.problem_id)
    farm = problem.farm
    from app import evidence, talk  # noqa: PLC0415  (both read this module)

    diags = problem.diagnoses
    last = model_read(diags)
    # Each photograph once. Earlier re-reads of the queue (app.redecide) added a
    # reading per pass on the same file, and the officer saw one leaf three times.
    seen: set[str] = set()
    shown = [d for d in diags if d.image_path and not (d.image_path in seen or seen.add(d.image_path))]
    obs = problem.observations
    traps = db.scalars(
        select(TrapReading).where(TrapReading.farm_id == farm.id, TrapReading.season_no == farm.season_no)
        .order_by(TrapReading.recorded_on.desc())
    ).all()[:10]
    alerts = db.scalars(
        select(Alert).where(Alert.farm_id == farm.id, Alert.season_no == farm.season_no)
        .order_by(Alert.issued_on.desc())
    ).all()[:10]
    fus = db.scalars(select(FollowUp).where(FollowUp.problem_id == problem.id).order_by(FollowUp.id)).all()
    # What has gone onto the field already, asked before anything more is advised.
    sprays = db.scalars(select(SprayLog).where(SprayLog.farm_id == farm.id, SprayLog.season_no == farm.season_no)
                        .order_by(SprayLog.sprayed_at.desc()).limit(10)).all()
    history = db.scalars(
        select(Confirmation).join(Problem, Confirmation.problem_id == Problem.id)
        .where(Problem.farm_id == farm.id, Problem.season_no == farm.season_no, Problem.id != problem.id)
    ).all()
    own = db.scalar(select(Confirmation).where(Confirmation.case_id == case.id))
    return {
        "case": case_brief(db, case) | {"created_at": case.created_at.isoformat() if case.created_at else None},
        # Closed on the farmer's word that it is better, with no verdict.
        "closed_better": _closed_better(db, case) if own is None else None,
        # Who to ring, once the case is theirs: calling the farmer back is the
        # most ordinary act in extension work. A case nobody has taken is read
        # by every officer in the state, and the number is not theirs yet.
        "farm": farm_view(kb, farm, lang) | office.farmer_contact(db, farm, viewer),
        # What was decided on this case, by whom — a resolved case showed
        # "Resolved" and nothing else, so an officer could not read back the
        # verdict they or a colleague gave.
        "verdict": case_verdict(kb, own, lang, latest_referrals(db, [problem.id]).get(problem.id)),
        "problem": {"id": problem.id, "severity": problem.severity, "status": problem.status},
        "photos": [_image_url(d.image_path) for d in shown],
        "heatmaps": [d.heatmap for d in shown],  # aligned with photos; null = none
        "model": {
            "version": last.model_version if last else None,
            "is_stub": last.is_stub if last else None,
            "gate_reason": last.gate_reason if last else case.reason,
            "hypotheses": [
                _pred_view(kb, gate.Prediction(p["target"], p["confidence"]), lang) for p in (last.topk if last else [])
            ],
            "live_reading": _live_reading(kb, case, lang),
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
        "followups": [{"due_on": f.due_on.isoformat(), "response": f.response, "treated": f.treated,
                       "on": f.responded_at.date().isoformat() if f.responded_at else None,
                       "by_phone": f.recorded_by is not None} for f in fus],
        "sprays": [spray_view(s) for s in sprays],
        # Everything said between the office and the farmer about this case.
        "news": talk.row_marks(db, [case])[case.id],
        "says_better": case.status == "open" and says_better(db, case),
        "conversation": talk.for_officer(db, kb, case, lang),
        "contacts": talk.contacts(db, farm, viewer),
        "opinions": talk.opinions(db, kb, case, lang),
        "may_ask_colleague": case.status == "open" and bool(talk.advisers(db, kb, case, viewer)),
        "evidence": evidence.for_case(db, kb, case, last, lang),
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


def spray_view(s: SprayLog) -> dict:
    return {"product": s.product, "on": s.sprayed_at.date().isoformat()}


def farmer_phone(db: Session, farm: Farm) -> str | None:
    """The number to ring about this field: the field's own, else the account's."""
    if farm.phone:
        return farm.phone
    owner = db.get(User, farm.user_id) if farm.user_id else None
    return owner.phone if owner else None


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
        stage, _ = kb.stage_of(farm, clock.today())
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
        # An expert does not refer the farmer to a product the farmer's own
        # spray check refuses on this crop and problem (Bt NBAIR-BT25 on maize).
        for x in labelcheck.split_by_register(kb, kb.technologies_for(target=t), t)[0]:
            if x["id"] not in seen:
                seen.add(x["id"])
                out.append(kb.tech_view(x, lang) | {"for_target": t})
    # Crop-level entries name no problem, so no register question applies:
    # every microbial pesticide in the catalogue is linked to its targets.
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

NEW_PHOTO_VERDICT = "new_photo"
"""The photo cannot be judged: not a crop, too far, too dark. The officer asks
the farmer for a new one, in their language, and the case is closed as
answered. It says nothing about the model — nobody could tell from that photo
either — so it is not counted as the model being right or wrong, teaches the
label prior nothing and is never a training label. This is how a case that
app.redecide marks "not a crop photo" is closed: by a person, with a word to
the farmer, never by the re-read itself."""

SPECIAL_VERDICTS = (HEALTHY_VERDICT, OTHER_VERDICT, NEW_PHOTO_VERDICT)

#: What an expert's two non-disease verdicts are called, for the farmer.
#: Neither is a knowledge-base label, so problem.target is cleared when one is
#: recorded — which left the farmer's own history showing a dash where the
#: answer should be. "Your crop is fine" is the most reassuring thing this app
#: can say, and it was the one verdict rendered as nothing at all.
VERDICT_NAMES = {
    HEALTHY_VERDICT: {
        "en": "Crop is healthy", "hi": "फसल ठीक है", "mr": "पीक ठीक आहे",
        "bn": "ফসল সুস্থ", "ta": "பயிர் ஆரோக்கியமாக உள்ளது", "te": "పంట బాగుంది",
        "kn": "ಬೆಳೆ ಆರೋಗ್ಯವಾಗಿದೆ", "ml": "വിളയ്ക്ക് കുഴപ്പമില്ല", "gu": "પાક તંદુરસ્ત છે",
        "pa": "ਫਸਲ ਸਿਹਤਮੰਦ ਹੈ",
    },
    OTHER_VERDICT: {
        "en": "Something else", "hi": "कुछ और", "mr": "दुसरे काहीतरी",
        "bn": "অন্য কিছু", "ta": "வேறு ஏதோ ஒன்று", "te": "వేరే సమస్య",
        "kn": "ಬೇರೆ ಏನೋ", "ml": "മറ്റെന്തോ", "gu": "બીજું કંઈક",
        "pa": "ਕੁਝ ਹੋਰ",
    },
}

NEW_PHOTO_NAME = {"en": "Please take another photo", "hi": "कृपया दूसरी फोटो लें", "mr": "कृपया दुसरा फोटो घ्या"}
"""What a request for a new photo is called, for the farmer. Authored in the
three hand-written languages; the others come from the translation memory
(translate_i18n.py), as every other backend message does."""


def judged(column):
    """A filter for the verdicts that say whether the model was right: every
    one but a request for a new photo, which says only that the photo could
    not be read. `column` is Confirmation.final_label."""
    return column != NEW_PHOTO_VERDICT


LABORATORY = {"en": "the laboratory", "hi": "प्रयोगशाला", "mr": "प्रयोगशाळा"}
"""For a clinic that has since left the directory and has no name to give."""


def verdict_name(final_label: str | None, lang: str) -> str | None:
    """The farmer-facing name of a verdict that is not a disease."""
    table = NEW_PHOTO_NAME if final_label == NEW_PHOTO_VERDICT else VERDICT_NAMES.get(final_label or "")
    return tr(table, lang) if table else None



def bump_prior(db: Session, district: str, crop: str, target: str, field: str, by: int = 1) -> None:
    """Add to one label-prior count, in the database rather than in Python.

    It read the row, added one and wrote it back, so two verdicts landing at
    once could both read 4 and both write 5, and the first verdict on a new
    label could fail outright with both inserting the same key. An UPSERT is
    one statement either way. A negative `by` takes a count back (a verdict
    amended) and never takes it below nothing."""
    col = LabelPrior.__table__.c[field]
    if by < 0:
        db.execute(LabelPrior.__table__.update()
                   .where(LabelPrior.district == district, LabelPrior.crop == crop,
                          LabelPrior.target == target)
                   .values({field: case_when((col + by > 0, col + by), else_=0)}))
        return
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert  # noqa: PLC0415
    else:
        from sqlalchemy.dialects.sqlite import insert  # noqa: PLC0415
    stmt = insert(LabelPrior).values(district=district, crop=crop, target=target,
                                     **{"confirmed": 0, "corrected": 0, field: by})
    db.execute(stmt.on_conflict_do_update(
        index_elements=["district", "crop", "target"], set_={field: col + by}))


def _teaches(farm: Farm, final_label: str) -> bool:
    """Whether a verdict teaches the label prior at all.

    Not one on a shared demo farm: those farms sit in real districts and the
    prior is keyed by district, so a judge pressing Confirm on a walkthrough
    would move what every real farmer there is told. Nor a request for a new
    photo: it says the photo could not be read, not that the model's guess
    was wrong."""
    return not farm.is_demo and final_label != NEW_PHOTO_VERDICT


def _teach(db: Session, kb: KB, farm: Farm, conf: Confirmation) -> None:
    """Put this verdict's lesson into the label prior, and note on the row
    whether it had one, so that only a lesson that was given is taken back."""
    conf.taught_prior = _teaches(farm, conf.final_label)
    if conf.taught_prior:
        _teach_prior(db, kb, farm, conf.final_label, conf.model_label, +1)


def _unteach(db: Session, kb: KB, farm: Farm, conf: Confirmation) -> None:
    """Take this verdict's lesson back out: a supervisor, a laboratory or the
    officer's own second look has changed it, and one case is one answer. NULL
    is a verdict from before taught_prior was kept, which taught (the boot has
    already settled the demo ones)."""
    if conf.taught_prior is not False:
        _teach_prior(db, kb, farm, conf.final_label, conf.model_label, -1)


def _teach_prior(db: Session, kb: KB, farm: Farm, final_label: str, model_label: str | None,
                 by: int) -> None:
    """What one verdict teaches the label prior: the label the officer named was
    right here, and the label the model put forward instead was wrong. A
    sentinel verdict is not one of the model's labels, so it teaches nothing
    about what to predict — but being wrong still counts against the label the
    model did put forward. `by` is -1 to take a verdict's lesson back."""
    if final_label not in SPECIAL_VERDICTS:
        bump_prior(db, farm.district, farm.crop, final_label, "confirmed", by)
    if model_label and model_label != final_label and model_label in kb.targets:
        bump_prior(db, farm.district, farm.crop, model_label, "corrected", by)


def _check_label(kb: KB, farm: Farm, final_label: str, notes: str | None) -> None:
    if final_label not in SPECIAL_VERDICTS and (
            final_label not in kb.targets or kb.targets[final_label]["crop"] != farm.crop):
        raise ValueError(f"{final_label} is not a {farm.crop} target")
    if final_label == OTHER_VERDICT and not (notes or "").strip():
        raise ValueError("say what it is: a note naming the problem is required")


def _stop_asking(db: Session, problem: Problem) -> None:
    """Take back the question that has not been answered yet.

    The verdict withdrew the advice, so nothing is being treated and there is
    nothing to ask after. Left in place, the question came due on Home, by push
    and by SMS four days later, asking how the treatment of "Crop is healthy"
    had gone. An answer the farmer already gave is part of the record and stays."""
    db.execute(sql_delete(FollowUp).where(FollowUp.problem_id == problem.id, FollowUp.response.is_(None)))


def _settle_problem(db: Session, kb: KB, problem: Problem, farm: Farm, final_label: str,
                    case_id: int, today: date | None, *, waiting: bool = False,
                    warn: bool = True) -> tuple[dict, int]:
    """Put a verdict into effect: advice and warnings for a named problem,
    nothing for one that is not a disease.

    `waiting` is a sample on its way to a clinic. A sentinel with one is not a
    finished problem: "something else" is precisely what the clinic is being
    asked. `warn` is False when the neighbours have heard this verdict."""
    if final_label in SPECIAL_VERDICTS:
        problem.target = None  # no sentinel is a label the rest of the app can act on
        _stop_asking(db, problem)
        if not waiting:
            problem.status = "resolved"
            problem.resolved_at = clock.now()
        return {"followup": None}, 0
    advice = _advise(db, kb, problem, final_label, "expert", farm.lang, farm)
    if not warn:
        return advice, 0
    return advice, propagate(db, kb, farm, final_label, case_id, today)


def _notify_verdict(db: Session, kb: KB, farm: Farm, problem: Problem, final_label: str) -> None:
    """propagate() warns the farms *around* this one — it excludes the origin
    by design. Which left the farmer who actually asked as the only party the
    verdict never reached. notify imports this module, so it is taken here
    rather than at the top; delivery must never be the reason a verdict that is
    already committed fails to return."""
    try:
        from app import notify  # noqa: PLC0415
        notify.verdict_reached(db, kb, farm, problem.id,
                               None if final_label in SPECIAL_VERDICTS else final_label,
                               new_photo=final_label == NEW_PHOTO_VERDICT, other=final_label == OTHER_VERDICT)
    except Exception:  # noqa: BLE001  a dead push endpoint is not a failed verdict
        log.exception("verdict notification failed for farm %s", farm.id)


def _deliver_spread(db: Session, case_id: int) -> None:
    """The farms around a confirmed case hear now, not at the watcher's next
    pass: an outbreak an expert just confirmed 3 km away is the most real-time
    thing this app has to say. Now, but not on this request: there may be
    dozens of them, and the officer is waiting for "saved"."""
    try:
        from app import notify  # noqa: PLC0415
        notify.deliver_after_commit(list(db.scalars(select(Alert.id).where(
            Alert.source_case_id == case_id, Alert.trigger == "spread", Alert.outcome.is_(None))).all()))
    except Exception:  # noqa: BLE001  the verdict stands whatever the push service says
        log.exception("outbreak alerts after case %s", case_id)


def _translate_for_farmer(db: Session, conf: Confirmation, lang: str) -> None:
    """Translate the note into the farmer's language once, now, and keep it —
    after the verdict is committed, so a slow translator holds no lock and a
    failed one costs only the translation."""
    if not conf.notes or not lang:
        return
    text, done = translate_note(conf.notes, lang, conf.notes_lang or "en")
    if done:
        conf.notes_i18n = {**(conf.notes_i18n or {}), lang: text}
        db.commit()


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


REASONS = ("photo", "field_answer", "weather", "nearby", "farmer_call", "visit", "lab", "experience")
"""What a verdict may rest on, as the officer ticks it."""


def resolve_case(
    db: Session, kb: KB, case: Case, *, verdict: str, final_label: str, expert_name: str,
    notes: str | None, referred_to_lab: bool, lab_id: str | None = None, today: date | None = None,
    expert: User | None = None, notes_lang: str | None = None, reasons: list[str] | None = None,
) -> dict:
    from app import office, talk  # noqa: PLC0415  (both read services lazily too)

    # The row, locked, and its status read again under the lock: two officers
    # answering the same case at once must not both get past this line.
    # (SQLite has no row locks; the unique index on confirmation.case_id is
    # the guard there, below.)
    status = db.scalar(select(Case.status).where(Case.id == case.id).with_for_update())
    if status == "pending_lab":
        # Not "already resolved": it is answered and waiting, and what the
        # officer in front of it needs is the result form, not a second verdict.
        raise ValueError("this case is already with a laboratory — record the result instead")
    if status != "open":
        raise ValueError("case already resolved")
    problem = db.get(Problem, case.problem_id)
    farm = problem.farm
    _check_label(kb, farm, final_label, notes)
    if lab_id and not referred_to_lab:
        raise ValueError("a lab was named but the sample is not being referred")
    out_already = pending_referral(db, problem.id)
    if out_already and referred_to_lab:
        raise ValueError("a sample from this problem is with a laboratory — record or withdraw that one first")
    last = model_read(problem.diagnoses)
    model_label = last.topk[0]["target"] if last and last.topk else None
    if verdict == "confirmed" and model_label and model_label != final_label:
        verdict = "corrected"

    # A case that came back from the laboratory already has a verdict on it. One
    # case is one answer, so that row is amended: a second one would count this
    # field twice in the district's prior and in the model's accuracy.
    conf = db.scalar(select(Confirmation).where(Confirmation.case_id == case.id))
    before = conf.final_label if conf else None
    if conf is None:
        conf = Confirmation(case_id=case.id, problem_id=problem.id)
        db.add(conf)
    else:
        _unteach(db, kb, farm, conf)
        if before != final_label:
            _withdraw_spread(db, kb, case.id, before)
            conf.amended_at = clock.now()
    conf.officer_label = None  # whatever a laboratory said before, this is the officer's answer
    conf.verdict, conf.model_label, conf.final_label = verdict, model_label, final_label
    conf.expert_name, conf.expert_user_id = expert_name, expert.id if expert else None
    conf.notes, conf.notes_i18n = notes, None
    conf.notes_lang = note_lang(notes, notes_lang) if notes else None
    conf.referred_to_lab = bool(conf.referred_to_lab or referred_to_lab)
    conf.reasons = [r for r in REASONS if r in reasons] if reasons else null()
    conf.told_at, conf.seen_at = clock.now(), None
    try:
        db.flush()  # the referral below points at this confirmation
    except IntegrityError:
        db.rollback()
        raise ValueError("case already resolved") from None
    referral = (refer_to_lab(db, kb, case, conf, farm, lab_id=lab_id, expert_name=expert_name)
                if referred_to_lab else out_already)
    # A case waiting on a clinic is not a closed case. It leaves the officer's
    # queue — there is nothing to do but wait — and it is not counted as
    # answered either, because the answer is a fortnight away in a jiffy bag.
    if referral is not None:
        case.status = "pending_lab"
    else:
        case.status, case.resolved_at = "resolved", clock.now()
    case.resolved_by = expert.id if expert else None
    talk.close_questions(db, case)

    _teach(db, kb, farm, conf)
    # The neighbours were warned the first time; the same verdict given again
    # is not news to them.
    advice, spread = _settle_problem(db, kb, problem, farm, final_label, case.id, today,
                                     waiting=referral is not None, warn=before != final_label)
    # The office's most consequential decision belongs in its own record, with
    # the name of whoever made it.
    office.record(db, actor=expert, demo=None if expert else bool(farm.is_demo),
                  action="resolve_case", subject="case", subject_id=case.id,
                  detail={"verdict": verdict, "final_label": final_label, "model_label": model_label,
                          "audit": case.reason == AI_AUDIT, "spread_alerts": spread,
                          **({"by": conf.reasons} if reasons else {})})
    db.commit()
    _translate_for_farmer(db, conf, farm.lang)
    _notify_verdict(db, kb, farm, problem, final_label)
    if spread:
        _deliver_spread(db, case.id)
    return {
        "confirmation_id": conf.id, "verdict": verdict, "final_label": final_label,
        "model_label": model_label, "spread_alerts": spread, "followup": advice["followup"],
        # The console said "within 5 km" in its own words; the radius is ours.
        "radius_km": SPREAD_RADIUS_KM,
        "lab_referral": referral_view(kb, referral, farm.lang, district=farm.district,
                                      target_kind=kb.targets.get(final_label, {}).get("kind"))
        if referral else None,
    }


def amend_case(db: Session, kb: KB, case: Case, *, final_label: str, notes: str | None,
               referred_to_lab: bool, reason: str, by: User, notes_lang: str | None = None,
               lab_id: str | None = None, today: date | None = None) -> dict:
    """Change a verdict that has already gone out.

    A verdict does three things at once — it advises the farmer, it teaches
    the label prior, and it warns every farm within the spread radius — and
    there was no way to take a wrong one back: the case refused a second
    verdict and nothing else could reach it. Amending undoes what the old
    label did (its prior counts, and any warning it raised that nobody has
    answered yet, which is withdrawn rather than deleted) and then does what
    the new one does. Supervisor's work, with a reason, and recorded with the
    verdict as it stood before.

    A supervisor may also be the one who wants a laboratory to look. Then it is
    a real referral, to a named clinic, and the case waits for the answer like
    any other: a tick that sent the sample nowhere is what referrals replaced."""
    from app import office  # noqa: PLC0415

    if case.status != "resolved":
        raise ValueError("only a resolved case can be amended")
    if not reason.strip():
        raise ValueError("say why the verdict is being changed")
    conf = db.scalar(select(Confirmation).where(Confirmation.case_id == case.id).with_for_update())
    if conf is None:
        raise ValueError("this case has no verdict to amend")
    problem = db.get(Problem, case.problem_id)
    farm = problem.farm
    _check_label(kb, farm, final_label, notes)
    before = {"final_label": conf.final_label, "verdict": conf.verdict, "notes": conf.notes,
              "referred_to_lab": conf.referred_to_lab, "expert": conf.expert_name}
    relabelled = final_label != conf.final_label
    sending = referred_to_lab and not conf.referred_to_lab
    if lab_id and not sending:
        raise ValueError("a lab was named but no new sample is being referred")

    withdrawn, spread = 0, 0
    if relabelled:
        _unteach(db, kb, farm, conf)
        withdrawn = _withdraw_spread(db, kb, case.id, conf.final_label)
        if conf.model_label:
            conf.verdict = "confirmed" if conf.model_label == final_label else "corrected"
        conf.final_label = final_label
        _teach(db, kb, farm, conf)
        _, spread = _settle_problem(db, kb, problem, farm, final_label, case.id, today, waiting=sending)
    # Whatever a laboratory had said, the verdict is the supervisor's now.
    conf.officer_label = None
    if notes != conf.notes:
        conf.notes = notes
        conf.notes_lang = note_lang(notes, notes_lang) if notes else None
        conf.notes_i18n = None
    if sending:
        refer_to_lab(db, kb, case, conf, farm, lab_id=lab_id, expert_name=by.name[:80])
        case.status, case.resolved_at = "pending_lab", None
    # Never unticked: the sample went, and what came back is on the record.
    conf.referred_to_lab = bool(conf.referred_to_lab or referred_to_lab)
    conf.expert_name, conf.expert_user_id = by.name[:80], by.id
    conf.amended_at = clock.now()
    if relabelled:
        conf.told_at, conf.seen_at = clock.now(), None
    office.record(db, actor=by, action="amend_verdict", subject="case", subject_id=case.id,
                  detail={"before": before, "after": {"final_label": conf.final_label,
                                                      "verdict": conf.verdict, "notes": conf.notes,
                                                      "referred_to_lab": conf.referred_to_lab},
                          "reason": reason.strip(), "withdrawn_alerts": withdrawn,
                          "spread_alerts": spread})
    db.commit()
    _translate_for_farmer(db, conf, farm.lang)
    if relabelled:
        _notify_verdict(db, kb, farm, problem, final_label)
    if spread:
        _deliver_spread(db, case.id)
    return {"confirmation_id": conf.id, "verdict": conf.verdict, "final_label": conf.final_label,
            "withdrawn_alerts": withdrawn, "spread_alerts": spread}


def case_verdict(kb: KB, conf: Confirmation | None, lang: str,
                 referral: LabReferral | None = None) -> dict | None:
    """A case's verdict as an officer reads it back: what was decided, by whom,
    when, and whether it has since been changed. One a laboratory overruled is
    the laboratory's (verdict_by)."""
    if conf is None:
        return None
    return {
        "verdict": conf.verdict, "final_label": conf.final_label, "model_label": conf.model_label,
        "final_name": (tr(kb.targets[conf.final_label]["names"], lang) if conf.final_label in kb.targets
                       else verdict_name(conf.final_label, lang)),
        "expert_name": verdict_by(kb, conf, referral, lang), "notes": verdict_note(conf, referral),
        "by_laboratory": conf.officer_label is not None, "referred_to_lab": conf.referred_to_lab,
        "on": conf.created_at.isoformat() if conf.created_at else None,
        "amended_at": conf.amended_at.isoformat() if conf.amended_at else None,
        "reasons": conf.reasons or [],
        # Only for a verdict sent since this was kept: before that, not knowing
        # whether it was opened is not the same as knowing it was not.
        "told_at": conf.told_at.isoformat() if conf.told_at else None,
        "seen_at": conf.seen_at.isoformat() if conf.seen_at else None,
    }


def referral_view(kb: KB, referral: LabReferral, lang: str, *, district: str | None = None,
                  target_kind: str | None = None) -> dict:
    """A referral as the farmer and the officer both read it: where the sample
    goes, what to do with it, and what came back."""
    lab = kb.lab(referral.lab_id)
    notes, translated = (translate_note(referral.result_notes, lang,
                                        referral.notes_lang or note_lang(referral.result_notes))
                         if referral.result_notes else (None, False))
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
        "result_notes": notes, "result_notes_translated": translated,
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


def _still_confirmed_near(db: Session, target: str, farm: Farm, not_case: int) -> list[tuple[int, float, bool]]:
    """The other cases this season with this target confirmed, close enough to
    warn this field: (case id, distance in km, whether both fields were located
    by GPS so that the distance is a measured one), nearest first."""
    rows = db.execute(
        select(Case.id, Farm.lat, Farm.lon, Farm.location_source)
        .join(Confirmation, Confirmation.case_id == Case.id)
        .join(Problem, Problem.id == Case.problem_id)
        .join(Farm, Farm.id == Problem.farm_id)
        .where(Confirmation.final_label == target, Case.id != not_case, Farm.id != farm.id,
               Farm.is_demo.is_(bool(farm.is_demo)), Problem.season_no == Farm.season_no)
    ).all()
    near = [(cid, haversine_km(lat, lon, farm.lat, farm.lon), source == "gps" and farm.location_source == "gps")
            for cid, lat, lon, source in rows]
    return sorted((x for x in near if x[1] <= SPREAD_RADIUS_KM), key=lambda x: x[1])


def _withdraw_spread(db: Session, kb: KB, case_id: int, target: str) -> int:
    """Take back the warnings a corrected verdict sent to the neighbours.

    They were told to look for a disease that was not there. Withdrawn, not
    deleted: the farm was told, and the record keeps saying so. Only the ones
    nobody has acted on: a farmer who walked the field and answered has made a
    record of their own, and it stays.

    A neighbour warned once is not warned again the same day by the next case
    (propagate), so this warning may be standing in for another field that
    really does have it. Then it is handed to that case, with that case's
    distance, and not taken away. Returns how many were taken back."""
    rows = db.scalars(select(Alert).where(
        Alert.source_case_id == case_id, Alert.target == target, Alert.trigger == "spread",
        unanswered())).all()
    withdrawn = 0
    for row in rows:
        farm = db.get(Farm, row.farm_id)
        others = _still_confirmed_near(db, target, farm, case_id)
        warned_already = others and db.scalar(select(Alert.id).where(
            Alert.farm_id == farm.id, Alert.target == target, Alert.trigger == "spread",
            Alert.source_case_id.in_([o[0] for o in others]),
            Alert.outcome.is_distinct_from("withdrawn")).limit(1))
        if not others or warned_already:
            row.outcome, row.outcome_at = "withdrawn", clock.now()
            withdrawn += 1
        else:
            row.source_case_id, km, measured = others[0]
            row.reason = risk.spread_reason(kb.targets[target]["names"], kb.crops[farm.crop]["names"], km,
                                            measured=measured)
    db.flush()
    return withdrawn


def record_lab_result(db: Session, kb: KB, referral: LabReferral, *, result_label: str,
                      notes: str | None, officer_name: str, notes_lang: str | None = None,
                      today: date | None = None) -> dict:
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

    And only while somebody is still waiting. A case closed because the crop is
    off, or because its farmer has left the app, has nobody to advise and no
    crop to protect, so a letter that comes afterwards changes nothing: not the
    verdict, not the district's counts, not the neighbours' warnings.
    """
    # The case's row first, locked: two officers holding the same letter, or a
    # letter and a harvest at the same moment, must not both get past this.
    # Read afresh, over whatever this session loaded before it had the lock.
    case = db.scalar(select(Case).where(Case.id == referral.case_id).with_for_update()
                     .execution_options(populate_existing=True))
    db.refresh(referral)
    if referral.status != "pending":
        raise ValueError("this referral already has a result")
    if case is None or case.status not in ("open", "pending_lab"):
        raise ValueError("this case is already closed, so there is nothing left for a result to change")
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
        _unteach(db, kb, farm, conf)
        conf.officer_label = before
        conf.final_label = result_label
        _teach(db, kb, farm, conf)
        conf.verdict = "corrected" if conf.model_label and conf.model_label != result_label else "confirmed"
        _withdraw_spread(db, kb, referral.case_id, before)
    if conf is not None:
        conf.told_at, conf.seen_at = clock.now(), None

    referral.status = "result_recorded"
    referral.result_label = result_label
    referral.result_notes = notes
    referral.notes_lang = note_lang(notes, notes_lang) if notes else None
    referral.result_by = officer_name
    referral.result_at = clock.now()
    still_open = case.status == "open"
    if case.status == "pending_lab":
        case.status, case.resolved_at = "resolved", clock.now()

    spread, advice = 0, {"followup": None}
    if special:
        problem.target = None
        if not still_open:
            problem.status = "resolved"
            problem.resolved_at = clock.now()
        _stop_asking(db, problem)
    elif changed or problem.target != result_label:
        advice = _advise(db, kb, problem, result_label, "expert", farm.lang, farm)
        spread = propagate(db, kb, farm, result_label, referral.case_id, today)
    db.commit()
    try:
        from app import notify  # noqa: PLC0415  notify imports this module
        notify.lab_result_reached(db, kb, farm, problem.id, result_label)
    except Exception:  # noqa: BLE001  a dead push endpoint is not a lost result
        log.exception("lab result notification failed for farm %s", farm.id)
    if spread:
        _deliver_spread(db, referral.case_id)
    return referral_view(kb, referral, farm.lang) | {
        "label_changed": changed, "spread_alerts": spread, "followup": advice["followup"],
        "case_open": still_open,
    }


def propagate(db: Session, kb: KB, origin: Farm, target: str, case_id: int, today: date | None = None) -> int:
    """Only expert-confirmed cases reach here. An unconfirmed model output must
    never trigger a village-wide alarm."""
    today = today or clock.today()
    rule = kb.rules[target]
    t = kb.targets[target]
    # A box around the origin, in the database, before any distance is worked
    # out: the radius is five kilometres, and reading every growing farm of
    # the crop in the state to measure each one was the whole cost of
    # resolving a case.
    dlat = SPREAD_RADIUS_KM / 111.0
    dlon = SPREAD_RADIUS_KM / (111.32 * max(math.cos(math.radians(origin.lat)), 0.01))
    # The neighbours this warns are every farm of the crop within the radius —
    # so the query has to carry the two lines the rest of the app keeps. A
    # demonstration field and a real one are not neighbours whatever the
    # distance between them: without this a visitor resolving a demo case put
    # a high alert on real farmers' fields, and a real case warned the demo
    # fields the next visitor walks into. And a field whose crop is already off
    # has nothing to inspect, so warning it is noise its owner learns to ignore.
    near = db.scalars(select(Farm).where(
        Farm.crop == origin.crop,
        Farm.id != origin.id,
        Farm.is_demo.is_(bool(origin.is_demo)),
        Farm.status == "growing",
        Farm.lat.between(origin.lat - dlat, origin.lat + dlat),
        Farm.lon.between(origin.lon - dlon, origin.lon + dlon),
    )).all()
    # Who already carries today's warning about this, in one query.
    warned = {fid for (fid,) in db.execute(select(Alert.farm_id).where(
        Alert.farm_id.in_([f.id for f in near]), Alert.target == target,
        Alert.trigger == "spread", Alert.issued_on == today,
        # A warning taken back is not one they carry: if the disease turns out
        # to be here after all, they are told again.
        Alert.outcome.is_distinct_from("withdrawn"))).all()} if near else set()
    issued = 0
    for farm in near:
        km = haversine_km(origin.lat, origin.lon, farm.lat, farm.lon)
        if km > SPREAD_RADIUS_KM or farm.id in warned:
            continue
        measured = origin.location_source == "gps" and farm.location_source == "gps"
        db.add(Alert(
            farm_id=farm.id, target=target, trigger="spread", level="high",
            reason=risk.spread_reason(t["names"], kb.crops[origin.crop]["names"], km, measured=measured),
            tasks=rule["tasks"], issued_on=today, source_case_id=case_id,
        ))
        issued += 1
    db.flush()
    return issued


# --------------------------------------------------------------------------
# Risk
# --------------------------------------------------------------------------

REISSUE_AFTER_DAYS = {"weather": 3, "weather+phenology": 3, "phenology": 7, "trap": 1}
ARRIVAL_REISSUE_DAYS = 7
SPELL_MEMORY_DAYS = 14
"""How far back a weather alert is remembered when deciding whether a spell
is news. Twice the window, so a spell can never outlive the memory of it."""


def _spell(reason: dict | None) -> tuple[date, date] | None:
    """The (first, last) days of the weather spell an alert was about."""
    try:
        args = (reason or {})["_parts"][0]["args"]
        return date.fromisoformat(args["first"]), date.fromisoformat(args["last"])
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def _same(farm: Farm, s: risk.Score) -> tuple:
    """SQL: this season's alerts on this field for the same thing. A crop sown
    again is a new crop, and nobody has been warned about it yet."""
    return (Alert.farm_id == farm.id, Alert.season_no == farm.season_no,
            Alert.target == s.target, Alert.trigger == s.trigger)


def _already_warned(db: Session, farm: Farm, s: risk.Score, today: date) -> Alert | None:
    """The alert that has already told this farm about this, if one has.

    A weather alert is about a spell of days, so it is news once per spell: a
    timer of three days let the same spell, still inside the seven-day window,
    be warned about a second time, while a fresh spell starting the day after
    an old one waited. A new alert goes out when its spell does not overlap one
    already warned about. Everything else keeps its re-issue timer."""
    if s.trigger in ("weather", "weather+phenology") and s.detail.get("first"):
        first, last = date.fromisoformat(s.detail["first"]), date.fromisoformat(s.detail["last"])
        timer = REISSUE_AFTER_DAYS[s.trigger]
        for a in db.scalars(select(Alert).where(
                *_same(farm, s), Alert.issued_on > today - timedelta(days=SPELL_MEMORY_DAYS))
                .order_by(Alert.issued_on.desc(), Alert.id.desc())).all():
            # A spell that grew from medium to high is news again: only a high
            # alert goes by SMS and email, so silence here meant a farmer on a
            # basic phone never heard about the worst of it.
            if _LEVEL_RANK.get(a.level, 0) < _LEVEL_RANK.get(s.level, 0):
                continue
            spell = _spell(a.reason)
            if spell is None:  # an alert from before spells were recorded keeps its old timer
                if a.issued_on > today - timedelta(days=timer):
                    return a
            elif spell[0] <= last and first <= spell[1]:
                return a
        return None
    # The moths' arrival is news once a week, not every night they keep coming.
    window_days = ARRIVAL_REISSUE_DAYS if s.detail.get("arrival") else REISSUE_AFTER_DAYS.get(s.trigger, 3)
    return db.scalars(select(Alert).where(
        *_same(farm, s), Alert.issued_on > today - timedelta(days=window_days),
    ).order_by(Alert.issued_on.desc(), Alert.id.desc())).first()


def _close_others(db: Session, farm: Farm, s: risk.Score, keep: int | None) -> None:
    """One card for one disease: the others about the same thing are spoken for."""
    for a in db.scalars(select(Alert).where(
            *_same(farm, s), Alert.id != (keep or 0),
            or_(Alert.outcome.is_(None), Alert.outcome == "snoozed"))).all():
        a.outcome, a.outcome_at, a.still_on = ALERT_EXPIRED, clock.now(), None


def _keep_open(db: Session, farm: Farm, a: Alert, s: risk.Score, today: date) -> None:
    """The weather this unanswered alert is about has not ended, so neither has
    the alert.

    Left to close after a day (expire_stale_alerts) and warned about only once,
    it was gone from the farmer's list for most of a wet fortnight, and an empty
    list reads as the all-clear. The same alert stays, rather than a new one
    every few days: a repeat is another text, and it takes one of the day's
    places from a threat the farmer has not been told about."""
    if not s.trigger.startswith("weather") or a.outcome not in (*ALERT_OPEN, ALERT_EXPIRED):
        return
    if s.detail.get("last") and date.fromisoformat(s.detail["last"]) >= today:
        a.still_on = today
        if a.outcome == ALERT_EXPIRED:   # the sweep missed a day or two
            a.outcome = a.outcome_at = None
        _close_others(db, farm, s, a.id)


def _no_place_today(db: Session, farm: Farm, s: risk.Score, today: date) -> None:
    """The day's places are gone, so the card a new alert would have replaced
    stays, if it is about the weather that is still going on."""
    a = db.scalars(select(Alert).where(
        *_same(farm, s), Alert.issued_on > today - timedelta(days=SPELL_MEMORY_DAYS))
        .order_by(Alert.issued_on.desc(), Alert.id.desc())).first()
    if a is None or not s.detail.get("first"):
        return
    spell = _spell(a.reason)
    known_to = max(d for d in (a.issued_on, a.still_on, spell and spell[1]) if d)
    if date.fromisoformat(s.detail["first"]) <= known_to:
        _keep_open(db, farm, a, s, today)


def store_sensor_readings(db: Session, farm: Farm, readings: list[dict]) -> int:
    """Write daily sensor summaries for one field, newest value winning.

    One SELECT for the whole batch rather than one per day: a device catching
    up after a week without signal posts seven days at once, and the database
    is a network hop away. Only the fields a reading actually carried are
    written, so a probe that reports soil pH alone does not wipe the day's
    weather with nulls. A null is "not read today", never "erase": the farmer's
    form sends a blank box as one, and typing only the rain used to wipe the
    humidity and temperatures a probe had already given for that day.

    A day that has not happened yet is refused outright. A sensor day replaces
    the forecast, so a probe with a wrong clock would otherwise overwrite next
    week's weather with last week's reading.
    """
    if not readings:
        return 0
    days = [r["on"] for r in readings]
    if max(days) > clock.today():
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
            if key != "on" and value is not None:
                setattr(row, key, value)
    return len(readings)


def weather_for(db: Session, farm: Farm, *, saved: bool = False):
    """This field's weather. `saved` takes only what is already stored, and
    only while it is still about now."""
    try:
        window = saved_window(farm.lat, farm.lon) if saved else fetch_window(farm.lat, farm.lon)
    except WeatherUnavailable:
        return None
    if saved and (window is None or too_old(window, clock.today())):
        return None
    # Satellite-observed rain for past days (INSAT-3DS via MOSDAC), then the
    # farmer's own sensor or gauge on top: the closer to the field, the later.
    # A window read off the weather bundle has the satellite's rain in it
    # already, blended hour by hour; only the archive's needs it put in (also
    # where the archive's past sits in front of a forecast-only bundle), and
    # then the unread share of a day keeps the archive's own rain.
    if window is not None and window.source in ("archive", "archive+live"):
        from app import mosdac
        model_days = {d.on: d.rain_mm for d in window.days}
        observed = {d: mm for d, mm in mosdac.trusted(mosdac.observed_days(db, farm.lat, farm.lon),
                                                      model_days=model_days).items()
                    if d < clock.today()}
        window = merge_rain(window, observed)
    since = clock.today() - timedelta(days=14)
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

    # Weather saved weeks ago is not today's weather. A window too old, or one
    # that stops before today, scores no weather rule: the traps below still
    # count, because a farmer counted those moths this week.
    if window is not None and too_old(window, today):
        window = None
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
            # This season's catches only: last season's moths are not this
            # crop's, however recent the date.
            readings = db.scalars(select(TrapReading).where(
                TrapReading.farm_id == farm.id, TrapReading.target == target,
                TrapReading.season_no == farm.season_no,
                TrapReading.recorded_on >= today - timedelta(days=14),
                TrapReading.recorded_on <= today,
            ).order_by(TrapReading.id)).all()
            ts = risk.score_traps(target, rule, [
                {"recorded_on": r.recorded_on, "count": r.count, "traps": r.traps, "nights": r.nights,
                 "device_id": r.device_id, "trap_type": r.trap_type}
                for r in readings
            ], today, target_name=kb.targets[target]["names"])
            if ts.fired:
                scores.append(ts)

    order = {"high": 0, "medium": 1, "low": 2}
    scores.sort(key=lambda s: order[s.level])
    return scores


def run_risk(db: Session, kb: KB, farm: Farm, today: date | None = None, window=...,
             satellite: dict | None = None) -> dict:
    today = today or clock.today()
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
        told = _already_warned(db, farm, s, today)
        if told is not None:
            _keep_open(db, farm, told, s, today)
            continue
        # One alert a day for one thing on one field (uq_alert_daily). A danger
        # that grew since this morning raises this morning's alert: a second
        # row was refused by the database, and with it went every text, push
        # and email this field had waiting.
        earlier = db.scalars(select(Alert).where(
            Alert.farm_id == farm.id, Alert.target == s.target, Alert.trigger == s.trigger,
            Alert.issued_on == today)).first()
        if earlier is not None:
            if earlier.outcome in (*ALERT_OPEN, ALERT_EXPIRED):   # answered today: tomorrow is soon enough
                if _LEVEL_RANK.get(s.level, 0) > _LEVEL_RANK.get(earlier.level, 0):
                    earlier.notified_at = earlier.emailed_at = None
                    issued.append(earlier.id)
                earlier.level, earlier.reason, earlier.season_no = s.level, s.reason, farm.season_no
                earlier.outcome = earlier.outcome_at = None
                _close_others(db, farm, s, earlier.id)
            continue
        if is_calendar and calendar_count >= MAX_RISK_ALERTS_PER_FARM_PER_DAY:
            _no_place_today(db, farm, s, today)
            continue
        a = Alert(
            farm_id=farm.id, target=s.target, trigger=s.trigger, level=s.level, reason=s.reason,
            tasks=kb.rules[s.target]["tasks"], issued_on=today,
        )
        _close_others(db, farm, s, None)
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
    today = today or clock.today()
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
    month_name = i18n_month(clock.today().month, lang)
    sub_name = rc["subdivision"].title().replace("&", "and")
    rc["text"] = tr(RAIN_CONTEXT, lang).format(
        month=month_name, obs=rc["observed_mm"], exp=rc["expected_to_date_mm"], sub=sub_name,
        dep=rc["departure_pct"],
    )
    return rc


def weather_summary(window) -> dict | None:
    if window is None:
        return {"source": "unavailable", "days": []}
    today = clock.today()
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


FINAL_ALERT_OUTCOMES = ("found", "nothing_found")
"""What the farmer found when they walked the field is a fact, said once.
"Remind me later" is the only answer that can be changed afterwards."""


def record_alert_outcome(db: Session, kb: KB, alert: Alert, outcome: str, lang: str,
                         *, image_bytes: bytes | None = None, note: str | None = None) -> dict:
    """Record the farmer's answer to a field check.

    Once. A double tap or a retry on a slow line used to open a new problem
    and a new expert case per tap for an inspection-tier pest, which filled an
    officer's queue with copies of one finding and counted it as several. The
    first final answer is kept, and asking again returns what it produced.
    The update is conditional, so two taps racing each other cannot both get
    past the check."""
    now = clock.now()
    if outcome == "snoozed":
        taken = db.execute(sql_update(Alert).where(Alert.id == alert.id, Alert.outcome.is_(None))
                           .values(outcome=outcome, outcome_at=now)).rowcount
    else:
        taken = db.execute(sql_update(Alert).where(
            Alert.id == alert.id, unanswered(),   # closed with no answer still takes one: a farmer rings later
        ).values(outcome=outcome, outcome_at=now)).rowcount
    if not taken:
        db.rollback()
        db.refresh(alert)
        return _alert_outcome_view(db, alert, lang)
    db.refresh(alert)
    t = kb.targets[alert.target]
    if outcome == "found" and not (t["tier"] == "diagnosable" and kb.crops[t["crop"]]["photo_diagnosis"]):
        # Inspection-tier finding: a human confirms it; no photo gate to pass.
        problem = Problem(farm_id=alert.farm_id, target=None, severity="medium")
        db.add(problem)
        db.flush()
        alert.problem_id = problem.id
        db.add(Observation(problem_id=problem.id, kind="field_note", cue_id=None,
                           question=f"Alert {alert.target}: inspection tasks", answer="yes"))
        attach_report(db, problem, image_bytes=image_bytes, note=note, reason="INSPECTION_FOUND")
        escalate(db, problem, "INSPECTION_FOUND")
    db.commit()
    return _alert_outcome_view(db, alert, lang)


def _alert_outcome_view(db: Session, alert: Alert, lang: str) -> dict:
    """The answer as it stands, with the case a "found it" opened, if any."""
    out: dict = {"alert_id": alert.id, "outcome": alert.outcome}
    if alert.problem_id is not None:
        case = db.scalars(select(Case).where(Case.problem_id == alert.problem_id).order_by(Case.id.desc())).first()
        out["problem_id"] = alert.problem_id
        out["message"] = msg("INSPECTION_FOUND", lang)
        if case is not None:
            out["case"] = case_brief(db, case)
    return out
