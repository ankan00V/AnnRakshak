# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""SMS: the channel that reaches every farmer, smartphone or not.

A sign-in code for a farmer's mobile number, and the three moments worth an
interruption — a weather warning, the expert's answer, and the day-four
question about whether the treatment worked — go by SMS once a provider is
configured. Replies come back through /api/sms/inbound (routers/sms.py), so a
farmer with a basic phone can answer "3" and reach an expert again.

Delivery backends (config.SMS_BACKEND), like mailer.py's:
  off     nothing is sent; codes go by email and alerts by app, push and email
  outbox  each message is written to DATA_DIR/sms-outbox — a laptop; nothing leaves it
  msg91   MSG91 Flow API, with a DLT template id per kind of message (India)
  twilio  Twilio Messages API

Rules that hold whichever backend is in use:
- send() never raises and returns (status, error), as mailer.send does;
- a full number never reaches a log line or the database (mask());
- one number gets at most SMS_MAX_PER_NUMBER_PER_HOUR messages of any kind;
- a message is trimmed to SMS_MAX_PARTS segments, counting the way a handset
  does: 160 Latin characters, or 70 once there is a single Indian letter in it.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import math
import re
import unicodedata
import uuid

import httpx
from sqlalchemy.orm import Session

from app import cache, config, metrics
from app.kb import tr
from app.models import SmsLog
from app import clock

log = logging.getLogger("annrakshak.sms")

KINDS = ("otp", "warning", "verdict", "followup", "reply")
ALERT_KINDS = ("warning", "verdict", "followup")
"""What the per-field daily cap counts. A sign-in code is asked for by the
person reading it, and a reply answers a message they sent us."""


# --------------------------------------------------------------------------
# What the farmer reads
# --------------------------------------------------------------------------

TEXT = {
    # A sign-in code: the code, how long it lasts, and nothing else. No link:
    # a link in a code message is what a phishing message looks like.
    "otp": {
        "en": "{code} is your AnnRakshak code. It works for {mins} minutes.",
        "hi": "{code} आपका AnnRakshak कोड है। यह {mins} मिनट तक चलेगा।",
        "mr": "{code} हा तुमचा AnnRakshak कोड आहे. तो {mins} मिनिटे चालेल.",
        "bn": "{code} আপনার AnnRakshak কোড। এটি {mins} মিনিট কাজ করবে।",
        "ta": "{code} உங்கள் AnnRakshak குறியீடு. இது {mins} நிமிடங்கள் செல்லும்.",
        "te": "{code} మీ AnnRakshak కోడ్. ఇది {mins} నిమిషాలు పనిచేస్తుంది.",
        "kn": "{code} ನಿಮ್ಮ AnnRakshak ಕೋಡ್. ಇದು {mins} ನಿಮಿಷ ಮಾನ್ಯ.",
        "ml": "നിങ്ങളുടെ AnnRakshak കോഡാണ് {code}. ഇത് {mins} മിനിറ്റ് ഉപയോഗിക്കാം.",
        "gu": "{code} તમારો AnnRakshak કોડ છે. તે {mins} મિનિટ ચાલશે.",
        "pa": "{code} ਤੁਹਾਡਾ AnnRakshak ਕੋਡ ਹੈ। ਇਹ {mins} ਮਿੰਟ ਚੱਲੇਗਾ।",
    },
    # How to answer the follow-up question by SMS.
    "options": {
        "en": "Reply 1 if better, 2 if the same, 3 if worse.",
        "hi": "बेहतर हो तो 1, वैसी ही हो तो 2, बिगड़ी हो तो 3 भेजें।",
        "mr": "बरे असेल तर 1, तसेच असेल तर 2, बिघडले असेल तर 3 पाठवा.",
        "bn": "আগের চেয়ে ভালো হলে 1, একই থাকলে 2, খারাপ হলে 3 লিখে উত্তর দিন।",
        "ta": "நன்றாக இருந்தால் 1, அப்படியே இருந்தால் 2, மோசமானால் 3 அனுப்புங்கள்.",
        "te": "మెరుగైతే 1, అలాగే ఉంటే 2, మరింత పాడైతే 3 అని పంపండి.",
        "kn": "ಸುಧಾರಿಸಿದ್ದರೆ 1, ಹಾಗೆಯೇ ಇದ್ದರೆ 2, ಹದಗೆಟ್ಟಿದ್ದರೆ 3 ಕಳುಹಿಸಿ.",
        "ml": "മെച്ചപ്പെട്ടെങ്കിൽ 1, അതേപോലെയെങ്കിൽ 2, മോശമായെങ്കിൽ 3 എന്ന് മറുപടി അയയ്ക്കുക.",
        "gu": "સુધારો હોય તો 1, એવું જ હોય તો 2, વધુ બગડ્યું હોય તો 3 મોકલો.",
        "pa": "ਪਹਿਲਾਂ ਨਾਲੋਂ ਠੀਕ ਹੈ ਤਾਂ 1, ਉਹੋ ਜਿਹੀ ਹੈ ਤਾਂ 2, ਵੱਧ ਖਰਾਬ ਹੈ ਤਾਂ 3 ਭੇਜੋ।",
    },
    # When nobody is listening for replies: never invite one.
    "in_app": {
        "en": "Tell us in the app:", "hi": "ऐप में बताइए:", "mr": "ॲपमध्ये सांगा:",
        "bn": "অ্যাপে জানান:", "ta": "செயலியில் சொல்லுங்கள்:", "te": "యాప్‌లో మాకు చెప్పండి:",
        "kn": "ಆ್ಯಪ್‌ನಲ್ಲಿ ತಿಳಿಸಿ:", "ml": "ആപ്പിൽ ഞങ്ങളെ അറിയിക്കുക:", "gu": "ઍપમાં જણાવો:", "pa": "ਐਪ ਵਿੱਚ ਦੱਸੋ:",
    },
    "thanks_improved": {
        "en": "Thank you. Glad your crop is better.",
        "hi": "धन्यवाद। अच्छा है कि फसल बेहतर है।",
        "mr": "धन्यवाद. पीक बरे आहे हे ऐकून आनंद झाला.",
        "bn": "ধন্যবাদ। আপনার ফসল এখন আগের চেয়ে ভালো আছে জেনে খুশি হলাম।",
        "ta": "நன்றி. பயிர் நன்றாக இருப்பதில் மகிழ்ச்சி.",
        "te": "ధన్యవాదాలు. మీ పంట మెరుగైనందుకు సంతోషం.",
        "kn": "ಧನ್ಯವಾದ. ಬೆಳೆ ಸುಧಾರಿಸಿರುವುದು ಸಂತೋಷ.",
        "ml": "നന്ദി. നിങ്ങളുടെ വിള മെച്ചപ്പെട്ടതിൽ സന്തോഷം.",
        "gu": "આભાર. પાક સુધર્યો છે એ જાણી આનંદ થયો.",
        "pa": "ਧੰਨਵਾਦ। ਖੁਸ਼ੀ ਹੈ ਕਿ ਤੁਹਾਡੀ ਫਸਲ ਬਿਹਤਰ ਹੈ।",
    },
    "thanks_no_change": {
        "en": "Thank you. We will ask again in {days} days.",
        "hi": "धन्यवाद। हम {days} दिन बाद फिर पूछेंगे।",
        "mr": "धन्यवाद. आम्ही {days} दिवसांनी पुन्हा विचारू.",
        "bn": "ধন্যবাদ। আমরা {days} দিন পরে আবার জিজ্ঞাসা করব।",
        "ta": "நன்றி. {days} நாட்களுக்குப் பிறகு மீண்டும் கேட்போம்.",
        "te": "ధన్యవాదాలు. {days} రోజుల తర్వాత మళ్లీ అడుగుతాం.",
        "kn": "ಧನ್ಯವಾದ. {days} ದಿನಗಳ ನಂತರ ಮತ್ತೆ ಕೇಳುತ್ತೇವೆ.",
        "ml": "നന്ദി. {days} ദിവസത്തിനു ശേഷം ഞങ്ങൾ വീണ്ടും ചോദിക്കും.",
        "gu": "આભાર. અમે {days} દિવસ પછી ફરી પૂછીશું.",
        "pa": "ਧੰਨਵਾਦ। ਅਸੀਂ {days} ਦਿਨਾਂ ਬਾਅਦ ਫਿਰ ਪੁੱਛਾਂਗੇ।",
    },
    "thanks_got_worse": {
        "en": "Thank you. An expert will look at your crop again.",
        "hi": "धन्यवाद। एक विशेषज्ञ आपकी फसल फिर से देखेंगे।",
        "mr": "धन्यवाद. तज्ज्ञ तुमचे पीक पुन्हा पाहतील.",
        "bn": "ধন্যবাদ। একজন বিশেষজ্ঞ আপনার ফসল আবার দেখবেন।",
        "ta": "நன்றி. ஒரு நிபுணர் உங்கள் பயிரை மீண்டும் பார்ப்பார்.",
        "te": "ధన్యవాదాలు. ఒక నిపుణుడు మీ పంటను మళ్లీ పరిశీలిస్తారు.",
        "kn": "ಧನ್ಯವಾದ. ತಜ್ಞರು ನಿಮ್ಮ ಬೆಳೆಯನ್ನು ಮತ್ತೆ ನೋಡುತ್ತಾರೆ.",
        "ml": "നന്ദി. ഒരു വിദഗ്ധൻ നിങ്ങളുടെ വിള വീണ്ടും പരിശോധിക്കും.",
        "gu": "આભાર. નિષ્ણાત તમારો પાક ફરી જોશે.",
        "pa": "ਧੰਨਵਾਦ। ਮਾਹਰ ਤੁਹਾਡੀ ਫਸਲ ਨੂੰ ਦੁਬਾਰਾ ਵੇਖੇਗਾ।",
    },
    # STOP and START: the only switch a farmer without the app can reach.
    "stopped": {
        "en": "You will get no more alerts by SMS. Send START to turn them on again.",
        "hi": "अब आपको SMS से अलर्ट नहीं आएँगे। फिर से चालू करने के लिए START भेजें।",
        "mr": "आता तुम्हाला SMS ने सूचना येणार नाहीत. पुन्हा सुरू करण्यासाठी START पाठवा.",
        "bn": "আপনি আর SMS-এ সতর্কবার্তা পাবেন না। আবার চালু করতে START লিখে পাঠান।",
        "ta": "இனி SMS மூலம் எச்சரிக்கைகள் வராது. மீண்டும் தொடங்க START அனுப்புங்கள்.",
        "te": "మీకు ఇకపై SMS ద్వారా హెచ్చరికలు రావు. వాటిని మళ్లీ ఆన్ చేయడానికి START అని పంపండి.",
        "kn": "ಇನ್ನು SMS ಮೂಲಕ ಎಚ್ಚರಿಕೆಗಳು ಬರುವುದಿಲ್ಲ. ಮತ್ತೆ ಆರಂಭಿಸಲು START ಕಳುಹಿಸಿ.",
        "ml": "ഇനി SMS വഴി മുന്നറിയിപ്പുകൾ വരില്ല. വീണ്ടും തുടങ്ങാൻ START അയയ്ക്കുക.",
        "gu": "હવે તમને SMS થી ચેતવણી નહીં આવે. ફરી શરૂ કરવા START મોકલો.",
        "pa": "ਹੁਣ ਤੁਹਾਨੂੰ SMS ਰਾਹੀਂ ਚੇਤਾਵਨੀਆਂ ਨਹੀਂ ਆਉਣਗੀਆਂ। ਦੁਬਾਰਾ ਚਾਲੂ ਕਰਨ ਲਈ START ਭੇਜੋ।",
    },
    "started": {
        "en": "Alerts by SMS are on again. Send STOP to turn them off.",
        "hi": "SMS से अलर्ट फिर चालू हैं। बंद करने के लिए STOP भेजें।",
        "mr": "SMS ने सूचना पुन्हा सुरू झाल्या. बंद करण्यासाठी STOP पाठवा.",
        "bn": "SMS-এ সতর্কবার্তা আবার চালু হয়েছে। বন্ধ করতে STOP লিখে পাঠান।",
        "ta": "SMS எச்சரிக்கைகள் மீண்டும் தொடங்கின. நிறுத்த STOP அனுப்புங்கள்.",
        "te": "SMS ద్వారా హెచ్చరికలు మళ్లీ ఆన్‌లో ఉన్నాయి. వాటిని ఆపడానికి STOP అని పంపండి.",
        "kn": "SMS ಎಚ್ಚರಿಕೆಗಳು ಮತ್ತೆ ಆರಂಭವಾಗಿವೆ. ನಿಲ್ಲಿಸಲು STOP ಕಳುಹಿಸಿ.",
        "ml": "SMS മുന്നറിയിപ്പുകൾ വീണ്ടും തുടങ്ങി. നിർത്താൻ STOP എന്ന് അയയ്ക്കുക.",
        "gu": "SMS થી ચેતવણી ફરી શરૂ થઈ છે. બંધ કરવા STOP મોકલો.",
        "pa": "SMS ਰਾਹੀਂ ਚੇਤਾਵਨੀਆਂ ਦੁਬਾਰਾ ਚਾਲੂ ਹਨ। ਬੰਦ ਕਰਨ ਲਈ STOP ਭੇਜੋ।",
    },
    "nothing_pending": {
        "en": "Thank you. There is no question waiting for you now.",
        "hi": "धन्यवाद। अभी आपसे कोई सवाल बाकी नहीं है।",
        "mr": "धन्यवाद. सध्या तुमच्यासाठी कोणताही प्रश्न बाकी नाही.",
        "bn": "ধন্যবাদ। এখন আপনার কোনও প্রশ্নের উত্তর দেওয়া বাকি নেই।",
        "ta": "நன்றி. இப்போது உங்களுக்கு எந்தக் கேள்வியும் நிலுவையில் இல்லை.",
        "te": "ధన్యవాదాలు. ఇప్పుడు మీరు జవాబు ఇవ్వాల్సిన ప్రశ్న ఏదీ లేదు.",
        "kn": "ಧನ್ಯವಾದ. ಈಗ ನಿಮಗೆ ಯಾವುದೇ ಪ್ರಶ್ನೆ ಬಾಕಿ ಇಲ್ಲ.",
        "ml": "നന്ദി. ഇപ്പോൾ നിങ്ങൾക്കായി ചോദ്യങ്ങളൊന്നും ബാക്കിയില്ല.",
        "gu": "આભાર. અત્યારે તમારા માટે કોઈ પ્રશ્ન બાકી નથી.",
        "pa": "ਧੰਨਵਾਦ। ਇਸ ਵੇਲੇ ਤੁਹਾਡੇ ਲਈ ਕੋਈ ਸਵਾਲ ਬਾਕੀ ਨਹੀਂ।",
    },
}


def say(key: str, lang: str, **kw) -> str:
    s = tr(TEXT[key], lang)
    return s.format(**kw) if kw else s


def otp_text(code: str, mins: int, lang: str) -> str:
    return say("otp", lang, code=code, mins=mins)


# --------------------------------------------------------------------------
# Length, counted the way the handset counts it
# --------------------------------------------------------------------------

GSM_BASIC = set("@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡"
                "ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà")
GSM_EXTENDED = set("^{}\\[~]|€")
"""The GSM 03.38 alphabet. One character outside both sets — a single Devanagari
letter, an em dash, a degree sign — turns the whole message into UCS-2, and a
segment shrinks from 160 characters to 70."""

_PLAIN = {"—": "-", "–": "-", "‘": "'", "’": "'", "“": '"', "”": '"', "°C": " C", "°": "", "…": "...",
          " ": " "}


def plain(text: str) -> str:
    """Typography that costs a segment and says nothing an SMS needs."""
    for a, b in _PLAIN.items():
        text = text.replace(a, b)
    return re.sub(r"[ \t]+", " ", text).strip()


def is_gsm(text: str) -> bool:
    return all(c in GSM_BASIC or c in GSM_EXTENDED for c in text)


def segments(text: str) -> int:
    if is_gsm(text):
        n = sum(2 if c in GSM_EXTENDED else 1 for c in text)
        return 1 if n <= 160 else math.ceil(n / 153)
    n = sum(2 if ord(c) > 0xFFFF else 1 for c in text)
    return 1 if n <= 70 else math.ceil(n / 67)


def fit(text: str, link: str | None = None, parts: int | None = None) -> tuple[str, str]:
    """(the text, trimmed; the whole message) within `parts` segments.

    The link is never cut — a broken link is worse than none — so the words
    give way, at a word boundary where there is one, and say they were cut."""
    parts = parts or config.SMS_MAX_PARTS
    text = plain(text)
    tail = f" {link}" if link else ""
    if segments(text + tail) <= parts:
        return text, text + tail
    dots = "..." if is_gsm(text + tail) else "…"
    cut = len(text)
    while cut > 0:
        cut -= 1
        head = text[:cut]
        space = head.rfind(" ")
        if space > cut * 0.6:
            head = head[:space]
        head = head.rstrip(" ,.;:-") + dots
        if segments(head + tail) <= parts:
            return head, head + tail
    return "", link or ""


# --------------------------------------------------------------------------
# DLT: the fixed wording an Indian operator lets through
# --------------------------------------------------------------------------

DLT_VAR_MAX = 30
"""The longest a DLT variable may be (portals allow 40). The fixed words of a message
are registered once; only these short slots change. Handing the whole
message over as one variable, as this module once did, is the shape operator
scrubbing rejects — the provider says 'sent' and the farmer gets nothing."""

DLT_LANGS = ("en", "hi", "mr")
"""Languages whose fixed wording is written here and registered on DLT. A
farmer reading another language gets the English template while that
language's wording is not registered: a message they can partly read, rather
than one the operator drops."""

DLT = {
    "otp": ("otp", {
        "en": "{otp} is your AnnRakshak code. It works for {mins} minutes.",
        "hi": "{otp} आपका AnnRakshak कोड है। यह {mins} मिनट तक चलेगा।",
        "mr": "{otp} हा तुमचा AnnRakshak कोड आहे. तो {mins} मिनिटे चालेल.",
    }),
    "warning": ("warning", {
        "en": "AnnRakshak warning for your field: {what}. Details: {link}",
        "hi": "AnnRakshak: आपके खेत के लिए चेतावनी: {what}। जानकारी: {link}",
        "mr": "AnnRakshak: तुमच्या शेतासाठी इशारा: {what}. माहिती: {link}",
    }),
    "alert": ("warning", {
        "en": "AnnRakshak: check your field for {what} today. Why and what to look for: {link}",
        "hi": "AnnRakshak: आज अपने खेत में {what} की जाँच करें। क्यों और क्या देखें: {link}",
        "mr": "AnnRakshak: आज तुमच्या शेतात {what} तपासा. का आणि काय पाहावे: {link}",
    }),
    # The step is the knowledge base's own (advisories.json 'sms_step'),
    # written to fit the slot: a link opens nothing on a basic phone, so
    # without it the farmer learnt the disease's name and not what to do.
    "verdict": ("verdict", {
        "en": "AnnRakshak: an expert found {what} on your crop. First step: {step}. More: {link} "
              "Free help: Kisan Call Centre 1800-180-1551",
        "hi": "AnnRakshak: विशेषज्ञ को आपकी फसल पर {what} मिला। पहला कदम: {step}। पूरी जानकारी: {link} "
              "मुफ़्त मदद: किसान कॉल सेंटर 1800-180-1551",
        "mr": "AnnRakshak: तज्ज्ञांना तुमच्या पिकावर {what} आढळले. पहिले पाऊल: {step}. संपूर्ण माहिती: {link} "
              "मोफत मदत: किसान कॉल सेंटर 1800-180-1551",
    }),
    # An expert who could not see the problem in the photo asks for another.
    "verdict_photo": ("verdict", {
        "en": "AnnRakshak: an expert could not see the problem clearly in your photo. "
              "Please send a close photo of the affected leaf, in daylight. {link}",
        "hi": "AnnRakshak: विशेषज्ञ को आपकी फोटो में समस्या साफ़ नहीं दिखी। कृपया दिन की रोशनी में प्रभावित "
              "पत्ती की पास से फोटो भेजें। {link}",
        "mr": "AnnRakshak: तज्ज्ञांना तुमच्या फोटोत समस्या स्पष्ट दिसली नाही. "
              "कृपया दिवसाच्या उजेडात बाधित पानाचा जवळून फोटो पाठवा. {link}",
    }),
    "verdict_none": ("verdict", {
        "en": "AnnRakshak: an expert looked at your crop and found nothing wrong. {link}",
        "hi": "AnnRakshak: विशेषज्ञ ने आपकी फसल देखी, कोई रोग या कीट नहीं मिला। {link}",
        "mr": "AnnRakshak: तज्ज्ञांनी तुमचे पीक पाहिले, कोणताही रोग किंवा कीड आढळली नाही. {link}",
    }),
    "verdict_other": ("verdict", {
        "en": "AnnRakshak: an expert found something else on your crop. Read what they found: {link}",
        "hi": "AnnRakshak: विशेषज्ञ को आपकी फसल पर कुछ और मिला। उन्हें क्या मिला, यहाँ पढ़ें: {link}",
        "mr": "AnnRakshak: तज्ज्ञांना तुमच्या पिकावर काहीतरी वेगळे आढळले. त्यांना काय आढळले ते इथे वाचा: {link}",
    }),
    # What a plant clinic found in the sample the farmer sent.
    "lab": ("verdict", {
        "en": "AnnRakshak: the laboratory found {what} in your sample. First step: {step}. More: {link} "
              "Free help: Kisan Call Centre 1800-180-1551",
        "hi": "AnnRakshak: प्रयोगशाला को आपके नमूने में {what} मिला। पहला कदम: {step}। पूरी जानकारी: {link} "
              "मुफ़्त मदद: किसान कॉल सेंटर 1800-180-1551",
        "mr": "AnnRakshak: प्रयोगशाळेला तुमच्या नमुन्यात {what} आढळले. पहिले पाऊल: {step}. संपूर्ण माहिती: {link} "
              "मोफत मदत: किसान कॉल सेंटर 1800-180-1551",
    }),
    "lab_none": ("verdict", {
        "en": "AnnRakshak: the laboratory found no disease or pest in your sample. {link}",
        "hi": "AnnRakshak: प्रयोगशाला को आपके नमूने में कोई रोग या कीट नहीं मिला। {link}",
        "mr": "AnnRakshak: प्रयोगशाळेला तुमच्या नमुन्यात कोणताही रोग किंवा कीड आढळली नाही. {link}",
    }),
    "lab_other": ("verdict", {
        "en": "AnnRakshak: the laboratory found something else in your sample. Read what they found: {link}",
        "hi": "AnnRakshak: प्रयोगशाला को आपके नमूने में कुछ और मिला। उन्हें क्या मिला, यहाँ पढ़ें: {link}",
        "mr": "AnnRakshak: प्रयोगशाळेला तुमच्या नमुन्यात काहीतरी वेगळे आढळले. त्यांना काय आढळले ते इथे वाचा: {link}",
    }),
    "followup": ("followup", {
        "en": "AnnRakshak: how is your crop now ({what})? Reply 1 if better, 2 if the same, 3 if worse.",
        "hi": "AnnRakshak: अब आपकी फसल कैसी है ({what})? बेहतर हो तो 1, वैसी ही हो तो 2, बिगड़ी हो तो 3 भेजें।",
        "mr": "AnnRakshak: आता तुमचे पीक कसे आहे ({what})? बरे असेल तर 1, तसेच असेल तर 2, बिघडले असेल तर 3 पाठवा.",
    }),
    "followup_app": ("followup", {
        "en": "AnnRakshak: how is your crop now ({what})? Tell us in the app: {link}",
        "hi": "AnnRakshak: अब आपकी फसल कैसी है ({what})? ऐप में बताइए: {link}",
        "mr": "AnnRakshak: आता तुमचे पीक कसे आहे ({what})? ॲपमध्ये सांगा: {link}",
    }),
}
"""Every message an alert or a code can be, as registered on DLT: name ->
(the kind it is counted as, its fixed wording per language). The slots are
the only parts that change, each at most DLT_VAR_MAX characters, except the
link, which MSG91 shortens. The replies to a farmer's own text (thanks,
STOP, START) are fixed sentences with no slot but the day count; they are
added below from TEXT, so the wording a farmer reads is written once."""

for _key in ("options", "stopped", "started", "nothing_pending", "thanks_improved", "thanks_no_change",
             "thanks_got_worse"):
    DLT[_key] = ("reply", {lang: "AnnRakshak: " + TEXT[_key][lang] for lang in DLT_LANGS})


DLT_TAGS = {"otp": "{#numeric#}", "mins": "{#numeric#}", "days": "{#numeric#}", "link": "{#url#}"}
"""What a slot holds, as the DLT portals ask for it since January 2026: an
untyped {#var#} is refused in a new template. Any other slot is words."""


def dlt_wording(name: str, lang: str) -> str:
    """One message as it is typed into the DLT portal (backend/dlt_sheet.py)."""
    return re.sub(r"{(\w+)}", lambda m: DLT_TAGS.get(m[1], "{#alphanumeric#}"), DLT[name][1][lang])


def clip(value: object) -> str:
    """A DLT variable: one line, at most DLT_VAR_MAX characters, cut at a word."""
    s = plain(str(value)).replace("\n", " ")
    if len(s) <= DLT_VAR_MAX:
        return s
    head = s[:DLT_VAR_MAX - 1]
    space = head.rfind(" ")
    return (head[:space] if space > DLT_VAR_MAX // 2 else head).rstrip(" ,.;:-") + "…"


def template_lang(name: str, lang: str) -> str:
    """The language a templated message actually goes out in: the farmer's,
    when its wording is registered, else English. The caller fills the slots
    in this language, so a sentence is never half one language."""
    if config.SMS_BACKEND != "msg91":
        return lang  # no template: the free text, in every language the app speaks
    return lang if lang in DLT_LANGS and config.MSG91_DLT_TEMPLATES.get(f"{name}:{lang}") else "en"


def template_id(name: str, lang: str) -> str:
    """The MSG91 Flow template for this message in this language.

    MSG91_DLT_TEMPLATES names them one by one ("warning:mr": "<id>"); an
    older setup with one template per kind (MSG91_TEMPLATE_WARNING) is the
    English fallback, and is used only for the messages that have that one
    shape (a code, a warning)."""
    lang = template_lang(name, lang)
    found = config.MSG91_DLT_TEMPLATES.get(f"{name}:{lang}") or config.MSG91_DLT_TEMPLATES.get(f"{name}:en")
    if found:
        return found
    return config.MSG91_TEMPLATES.get(name, "") if name in ("otp", "warning") else ""


def render(name: str, lang: str, variables: dict) -> tuple[str, dict]:
    """(what the farmer reads, the variables MSG91 is sent) for one template.

    The words are rendered here exactly as the registered template renders
    them, so the outbox and sms_log show what a phone receives, not a
    message the operator would have refused."""
    lang = template_lang(name, lang)
    text = DLT[name][1][lang]
    sent = {k: (str(v) if k == "link" else clip(v)) for k, v in variables.items()}
    return text.format(**{k: sent.get(k, "") for k in re.findall(r"{(\w+)}", text)}), sent


# --------------------------------------------------------------------------
# Numbers
# --------------------------------------------------------------------------

def mask(number: str | None) -> str:
    """+91 ••••••1234. The only form a number takes in a log or a table."""
    digits = re.sub(r"\D", "", number or "")
    if len(digits) < 4:
        return "••••"
    return f"+{digits[:-10]} ••••••{digits[-4:]}" if len(digits) > 10 else f"••••••{digits[-4:]}"


# --------------------------------------------------------------------------
# Is it on
# --------------------------------------------------------------------------

def enabled(kind: str = "otp") -> bool:
    """Whether a message of this kind can be sent right now.

    Production refuses to start half-configured (config.sms_problems); a
    laptop may be, and then the kinds without a template simply do not go."""
    backend = config.SMS_BACKEND
    if backend == "outbox":
        return True
    if backend == "msg91":
        return bool(config.MSG91_AUTH_KEY and config.SMS_SENDER_ID and (
            config.MSG91_TEMPLATES.get(kind)
            or any(template_id(name, "en") for name, (k, _) in DLT.items() if k == kind)))
    if backend == "twilio":
        return bool(config.TWILIO_ACCOUNT_SID and config.TWILIO_AUTH_TOKEN and config.TWILIO_FROM)
    return False


def inbound_ready() -> bool:
    """Whether a reply would be read. The follow-up message invites one only
    then: asking a farmer to text "3" into a number nobody listens on is
    worse than not asking."""
    if not enabled("reply"):
        return False
    return bool(config.SMS_INBOUND_SECRET or (config.SMS_BACKEND == "twilio" and config.TWILIO_AUTH_TOKEN))


# --------------------------------------------------------------------------
# Sending
# --------------------------------------------------------------------------

def _key(number: str) -> str:
    """The number as a rate-limit key: a hash, because Redis keys are listed
    by anyone who can run KEYS, and a list of farmers' phone numbers is
    exactly what this module never writes down."""
    return hashlib.sha256(re.sub(r"\D", "", number or "").encode()).hexdigest()[:20]


def _scrub(s: str) -> str:
    """A provider's error text, without anything that looks like a number in it."""
    return re.sub(r"\d{6,}", "…", s or "")[:120]


def _outbox(to: str, text: str, kind: str, variables: dict) -> tuple[str, str | None]:
    folder = config.DATA_DIR / "sms-outbox"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{clock.now():%Y%m%d-%H%M%S}-{kind}-{uuid.uuid4().hex[:6]}.txt"
    head = [f"To: {to}", f"Kind: {kind}", f"Segments: {segments(text)}"]
    head += [f"Var-{k}: {v}" for k, v in variables.items()]
    (folder / name).write_text("\n".join(head) + "\n\n" + text + "\n", encoding="utf-8")
    return "outbox", None


def _msg91(to: str, text: str, kind: str, variables: dict, template: str | None, lang: str,
           receipt: dict) -> tuple[str, str | None]:
    tid = template_id(template, lang) if template else config.MSG91_TEMPLATES.get(kind, "")
    if not tid:
        return "failed", f"no DLT template registered for {template or kind} ({lang})"
    recipient = {"mobiles": re.sub(r"\D", "", to)} | {k: str(v) for k, v in variables.items()}
    # MSG91 shortens a link it is sent, so the one slot longer than a DLT
    # variable allows still fits; whitelisting the short domain is part of
    # registering the template.
    payload = {"template_id": tid, "sender": config.SMS_SENDER_ID,
               "short_url": "1" if variables.get("link") else "0", "recipients": [recipient]}
    r = httpx.post(config.MSG91_FLOW_URL, json=payload, timeout=config.SMS_TIMEOUT_S,
                   headers={"authkey": config.MSG91_AUTH_KEY, "accept": "application/json"})
    if r.status_code >= 400:
        return "failed", f"msg91 HTTP {r.status_code}"
    try:
        body = r.json()
    except ValueError:
        return "failed", "msg91 answered with something that is not JSON"
    if str(body.get("type", "")).lower() == "error":
        return "failed", f"msg91: {_scrub(str(body.get('message', '')))}"
    # MSG91's request id: the delivery report that follows names it, and is
    # what turns this 'sent' into delivered or failed (routers/sms.report).
    if body.get("message"):
        receipt["provider_ref"] = str(body["message"])[:60]
    return "sent", None


def _twilio(to: str, text: str) -> tuple[str, str | None]:
    sid = config.TWILIO_ACCOUNT_SID
    data = {"To": to, "Body": text}
    data["MessagingServiceSid" if config.TWILIO_FROM.startswith("MG") else "From"] = config.TWILIO_FROM
    r = httpx.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json", data=data,
                   auth=(sid, config.TWILIO_AUTH_TOKEN), timeout=config.SMS_TIMEOUT_S)
    if r.status_code >= 400:
        try:
            code = r.json().get("code")
        except ValueError:
            code = None
        return "failed", f"twilio HTTP {r.status_code}{f' code {code}' if code else ''}"
    return "sent", None


def message(text: str, template: str | None, lang: str, variables: dict | None) -> tuple[str, dict]:
    """(the words, the variables) a message really goes out with.

    On MSG91 a templated message is the registered wording with its short
    slots filled (render); anywhere else it is `text`, which can say more —
    the first step of a treatment, the reason for a warning — because no
    operator holds it to a template."""
    if template and config.SMS_BACKEND == "msg91":
        return render(template, lang, variables or {})
    return text, dict(variables or {})


@metrics.counts_outbound("sms")
def send(to: str, text: str, *, kind: str, variables: dict | None = None, template: str | None = None,
         lang: str = "en", receipt: dict | None = None) -> tuple[str, str | None]:
    """Returns (status, error): ('sent'|'outbox', None), ('limited', why) or
    ('failed', why). Never raises: a provider that is down must not turn a
    sign-in or a verdict into a 500.

    `text` is the whole message as the farmer reads it — on MSG91, already the
    rendered template (message()). `template` names the DLT template
    (DLT) and `variables` fill its short slots. `receipt`, when given, is
    filled with the provider's id for the message, for the delivery report."""
    if kind not in KINDS:
        return "failed", f"unknown kind {kind!r}"
    if not enabled(kind):
        return "failed", "sms is not configured for this kind of message"
    if cache.hit(f"sms:to:{_key(to)}", 3600) > config.SMS_MAX_PER_NUMBER_PER_HOUR:
        log.warning("sms %s to %s held back: hourly limit for this number", kind, mask(to))
        return "limited", "too many messages to this number this hour"
    # A template's slots are its variables and nothing else: the whole text
    # as one more variable is what DLT scrubbing refuses.
    variables = dict(variables or {}) if template else {"text": text} | (variables or {})
    try:
        if config.SMS_BACKEND == "outbox":
            status, err = _outbox(to, text, kind, variables | ({"template": template} if template else {}))
        elif config.SMS_BACKEND == "msg91":
            status, err = _msg91(to, text, kind, variables, template, lang, receipt if receipt is not None else {})
        else:
            status, err = _twilio(to, text)
    except (httpx.HTTPError, OSError) as e:
        status, err = "failed", type(e).__name__
    log.info("sms %s to %s: %s%s", kind, mask(to), status, f" ({err})" if err else "")
    return status, err


def record(db: Session, *, number: str, direction: str, kind: str, status: str, farm_id: int | None = None,
           ref: str | None = None, delivered: bool = False, body: str | None = None,
           error: str | None = None, provider_ref: str | None = None) -> SmsLog:
    """One row in sms_log. `delivered` stamps the dedupe key, so that this
    message is never sent again for the same field and moment."""
    row = SmsLog(farm_id=farm_id, direction=direction, kind=kind, number=mask(number),
                 ref=(ref or None) and ref[:80], dedupe_key=(ref[:80] if delivered and ref else None),
                 body=(body or None) and body[:400], status=status, error=(error or None) and error[:200],
                 provider_ref=provider_ref, at=clock.now())
    db.add(row)
    db.flush()
    return row


# --------------------------------------------------------------------------
# Replies
# --------------------------------------------------------------------------

REPLY_WORDS = {
    "improved": [
        "better", "improved", "good", "recovered", "behtar", "accha", "achha", "acha",
        "बेहतर", "अच्छा", "अच्छी", "सुधरा", "सुधरी",
        "बरे", "बरं", "चांगले", "चांगलं", "सुधारले",
        "ভালো", "ভাল",
        "நன்று", "நன்றாக", "நல்லது",
        "మెరుగు", "మెరుగైంది", "బాగుంది",
        "ಉತ್ತಮ", "ಸುಧಾರಿಸಿದೆ", "ಚೆನ್ನಾಗಿದೆ",
        "ഭേദം", "ഭേദമായി", "നല്ലത്",
        "સારું", "સારો", "સુધર્યું",
        "ਬਿਹਤਰ", "ਚੰਗੀ", "ਚੰਗਾ",
    ],
    "no_change": [
        "same", "no change", "unchanged", "waisa", "waise", "vaisa",
        "वैसा ही", "वैसी ही", "वैसे ही", "वैसा", "वही", "समान",
        "तसेच", "तसंच", "सारखे", "तेच",
        "একই", "একই রকম",
        "அதே", "அப்படியே",
        "అలాగే", "అదే",
        "ಹಾಗೆಯೇ", "ಅದೇ",
        "അതുപോലെ", "മാറ്റമില്ല",
        "એવું જ", "એવુંજ", "સરખું",
        "ਉਵੇਂ ਹੀ", "ਉਹੀ",
    ],
    "got_worse": [
        "worse", "worst", "bad", "kharab", "bigda", "bigdi", "bura",
        "बिगड़ा", "बिगड़ी", "बिगडा", "खराब", "ख़राब", "बदतर",
        "बिघडले", "बिघडलं", "वाईट",
        "খারাপ",
        "மோசம்", "மோசமானது",
        "దిగజారింది", "అధ్వాన్నం", "చెడిపోయింది",
        "ಹದಗೆಟ್ಟಿದೆ", "ಕೆಟ್ಟದು", "ಕೆಟ್ಟಿದೆ",
        "മോശം", "വഷളായി",
        "ખરાબ", "બગડ્યું",
        "ਵਿਗੜ", "ਵਿਗੜੀ", "ਖ਼ਰਾਬ", "ਖਰਾਬ", "ਮਾੜਾ", "ਮਾੜੀ",
    ],
}
"""The words for the three answers, in every language the app speaks and the
way Hindi is typed on a phone keypad in Latin letters. Every language's words
are accepted from everyone: a Marathi farmer may well type in Hindi."""

NEGATIONS = {"not", "no", "nahi", "nahin", "nai", "नहीं", "नही", "ना", "नाही", "না", "নয়", "নেই", "இல்லை",
             "లేదు", "ಇಲ್ಲ", "ഇല്ല", "નથી", "ના", "ਨਹੀਂ", "ਨਹੀ"}
"""A word answer with one of these in it is not taken: "not better" read as
"better" would close a case on a crop that is dying. The farmer is sent the
options instead, and a digit is never in doubt."""

SWITCH_WORDS = {
    "off": {"stop", "unsubscribe", "band", "bandh", "बंद", "বন্ধ", "நிறுத்து", "ఆపు", "ನಿಲ್ಲಿಸಿ",
            "നിർത്തുക", "બંધ", "ਬੰਦ"},
    "on": {"start", "subscribe", "chalu", "चालू", "सुरू", "চালু", "தொடங்கு", "ప్రారంభం", "ಆರಂಭ",
           "തുടങ്ങുക", "ચાલુ", "ਚਾਲੂ"},
}
"""STOP and START, and the words a keypad in each script types for them. The
app's profile screen has the same switch; a farmer whose phone runs no app has
only this one, and an alert service nobody can turn off is not one they asked
for."""


def parse_switch(text: str) -> str | None:
    """'off' or 'on' when the whole message is a STOP or a START, else None.
    The whole message, so "stop the spray?" is a question, not an unsubscribe."""
    words = [w for w in _SPLIT.split(unicodedata.normalize("NFC", text or "").casefold()) if w]
    if not words or len(words) > 3:
        return None
    for value, names in SWITCH_WORDS.items():
        if all(w in names or w in ("sms", "alerts", "karo", "करो", "करें", "करा") for w in words) \
                and any(w in names for w in words):
            return value
    return None


DIGIT_ANSWER = {"1": "improved", "2": "no_change", "3": "got_worse"}
_SPLIT = re.compile(r"[\s,.;:!?।॥\"'()\[\]\-_/]+")


def _ascii_digits(s: str) -> str:
    """१, ১, ௧, ൧ ... are all a 1: a phone's keypad types the script it is set to."""
    return "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in s)


def parse_reply(text: str) -> tuple[str | None, str]:
    """(the follow-up answer or None, the rest of what they wrote).

    A leading 1, 2 or 3 decides, and whatever follows it is kept as the
    farmer's own words for the expert. Otherwise exactly one kind of answer
    word must appear, with no negation; anything else is unparsed, and the
    farmer is told the options rather than guessed at."""
    raw = unicodedata.normalize("NFC", (text or "").strip())
    norm = _ascii_digits(raw).casefold()
    m = re.match(r"^\s*([123])(?:[\s,.;:!?।)\-]+|$)", norm)
    if m:
        # The digit is one character in either spelling, so the farmer's own
        # words are whatever follows the first one, in their own script.
        rest = raw.lstrip()[1:].lstrip(" \t\r\n,.;:!?।)-")
        return DIGIT_ANSWER[m.group(1)], rest[:500]
    padded = " " + " ".join(t for t in _SPLIT.split(norm) if t) + " "
    hits = set()
    for answer, words in REPLY_WORDS.items():
        for w in sorted(words, key=len, reverse=True):
            if f" {w.casefold()} " in padded:
                hits.add(answer)
                padded = padded.replace(f" {w.casefold()} ", " ")
    if len(hits) != 1 or set(padded.split()) & NEGATIONS:
        return None, raw[:500]
    return hits.pop(), ""


def twilio_signature_ok(url: str, params: dict[str, str], signature: str) -> bool:
    """Twilio's X-Twilio-Signature: HMAC-SHA1 over the callback URL followed by
    every POST parameter, sorted by name, keyed with the account's auth token."""
    if not config.TWILIO_AUTH_TOKEN or not signature:
        return False
    data = url + "".join(k + params[k] for k in sorted(params))
    mac = hmac.new(config.TWILIO_AUTH_TOKEN.encode(), data.encode("utf-8"), hashlib.sha1).digest()
    return hmac.compare_digest(base64.b64encode(mac).decode(), signature)
