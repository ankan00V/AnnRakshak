# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The officer and the farmer, talking about one open case.

An officer could send a farmer one thing, a verdict, and could be told nothing
back until it was given. Whether the field had been sprayed, or the spots were
on the lower leaves, was either guessed or settled on a telephone call nobody
else in the office knew had been made. And what the farmer did meanwhile — said
it was worse, said it was better — changed nothing on the case in front of the
officer.

Four things live here, all about a case that is still open:

  questions   the officer asks, the farmer answers with a tap, a photo or their
              own words; the case waits on the farmer and comes back answered
  news        what the farmer last did, said on the case and to its officer
  contacts    calls and visits, with what came of them
  opinions    one officer asking another, the case staying where it is
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app import clock, desk
from app.config import UPLOAD_DIR
from app.kb import KB, tr
from app.models import (Case, CaseMessage, CaseOpinion, Confirmation, Diagnosis, Farm, FarmerContact,
                        Observation, Problem, User)

log = logging.getLogger("annrakshak.talk")

NEWS = ("got_worse", "no_change", "improved", "replied")
"""What a farmer can do that their officer must hear about."""

STANDS = {"replied": ("got_worse", "improved"), "no_change": ("got_worse",)}
"""What a piece of news leaves standing: {what came in: what it does not replace}."""

ASK_WAIT_HOURS = 48
"""How long a case waits on the farmer before it is back in front of the
officer unanswered. Two days is a farmer who opens the app every other
evening; past it, somebody should ring."""

MAX_WAITING = 3
"""Questions a farmer may have waiting on one case. More is a form, and a form
is not answered."""

# --------------------------------------------------------------------------
# What can be asked
# --------------------------------------------------------------------------
#
# Written out in all ten languages rather than left to the translator: these
# are the only words an officer sends that a person has not just typed, and
# each is read by a farmer deciding what to do next.

READY: dict[str, dict] = {
    "photo_close": {"kind": "photo", "text": {
        "en": "Please send a close photo of the affected leaf, in daylight.",
        "hi": "कृपया दिन की रोशनी में, प्रभावित पत्ती की पास से फोटो भेजें।",
        "mr": "कृपया दिवसाच्या उजेडात, बाधित पानाचा जवळून फोटो पाठवा.",
        "bn": "দয়া করে দিনের আলোয় আক্রান্ত পাতার কাছ থেকে একটি ছবি তুলে পাঠান।",
        "ta": "பாதிக்கப்பட்ட இலையை, பகல் வெளிச்சத்தில் அருகிலிருந்து படம் எடுத்து அனுப்புங்கள்.",
        "te": "దెబ్బతిన్న ఆకును పగటి వెలుతురులో దగ్గరగా ఫోటో తీసి పంపండి.",
        "kn": "ಹಾನಿಯಾದ ಎಲೆಯ ಫೋಟೋವನ್ನು ಹಗಲಿನ ಬೆಳಕಿನಲ್ಲಿ ಹತ್ತಿರದಿಂದ ತೆಗೆದು ಕಳುಹಿಸಿ.",
        "ml": "കേടുവന്ന ഇലയുടെ ഫോട്ടോ പകൽ വെളിച്ചത്തിൽ അടുത്തുനിന്ന് എടുത്ത് അയയ്ക്കുക.",
        "gu": "અસર પામેલા પાનનો ફોટો દિવસના અજવાળામાં નજીકથી પાડીને મોકલો.",
        "pa": "ਖ਼ਰਾਬ ਹੋਏ ਪੱਤੇ ਦੀ ਫੋਟੋ ਦਿਨ ਦੀ ਰੌਸ਼ਨੀ ਵਿੱਚ ਨੇੜਿਓਂ ਖਿੱਚ ਕੇ ਭੇਜੋ।"}},
    "photo_under": {"kind": "photo", "text": {
        "en": "Please send a photo of the underside of the leaf.",
        "hi": "कृपया पत्ती के नीचे वाले हिस्से की फोटो भेजें।",
        "mr": "कृपया पानाच्या खालच्या बाजूचा फोटो पाठवा.",
        "bn": "দয়া করে পাতার নিচের দিকের একটি ছবি পাঠান।",
        "ta": "இலையின் அடிப்பக்கத்தைப் படம் எடுத்து அனுப்புங்கள்.",
        "te": "ఆకు అడుగు భాగాన్ని ఫోటో తీసి పంపండి.",
        "kn": "ಎಲೆಯ ಕೆಳಭಾಗದ ಫೋಟೋ ತೆಗೆದು ಕಳುಹಿಸಿ.",
        "ml": "ഇലയുടെ അടിവശത്തിന്റെ ഫോട്ടോ എടുത്ത് അയയ്ക്കുക.",
        "gu": "પાનની નીચેની બાજુનો ફોટો પાડીને મોકલો.",
        "pa": "ਪੱਤੇ ਦੇ ਹੇਠਲੇ ਪਾਸੇ ਦੀ ਫੋਟੋ ਖਿੱਚ ਕੇ ਭੇਜੋ।"}},
    "photo_field": {"kind": "photo", "text": {
        "en": "Please send a photo of the field, standing a little farther back.",
        "hi": "कृपया थोड़ा पीछे खड़े होकर खेत की फोटो भेजें।",
        "mr": "कृपया थोडे मागे उभे राहून शेताचा फोटो पाठवा.",
        "bn": "দয়া করে একটু পিছনে দাঁড়িয়ে খেতের একটি ছবি তুলে পাঠান।",
        "ta": "சற்றுத் தள்ளி நின்று வயலைப் படம் எடுத்து அனுப்புங்கள்.",
        "te": "కొంచెం దూరంగా నిలబడి పొలాన్ని ఫోటో తీసి పంపండి.",
        "kn": "ಸ್ವಲ್ಪ ದೂರ ನಿಂತು ಹೊಲದ ಫೋಟೋ ತೆಗೆದು ಕಳುಹಿಸಿ.",
        "ml": "അല്പം മാറി നിന്ന് കൃഷിയിടത്തിന്റെ ഫോട്ടോ എടുത്ത് അയയ്ക്കുക.",
        "gu": "થોડા દૂર ઊભા રહીને ખેતરનો ફોટો પાડીને મોકલો.",
        "pa": "ਥੋੜ੍ਹਾ ਪਿੱਛੇ ਖੜ੍ਹ ਕੇ ਖੇਤ ਦੀ ਫੋਟੋ ਖਿੱਚ ਕੇ ਭੇਜੋ।"}},
    "spread": {"kind": "choice", "choices": ("few", "half", "most"), "text": {
        "en": "How much of the field has this problem?",
        "hi": "खेत के कितने हिस्से में यह समस्या है?",
        "mr": "शेताच्या किती भागात ही समस्या आहे?",
        "bn": "খেতের কতটা অংশে এই সমস্যা হয়েছে?",
        "ta": "வயலில் எவ்வளவு பகுதியில் இந்தப் பிரச்சினை உள்ளது?",
        "te": "పొలంలో ఎంత భాగంలో ఈ సమస్య ఉంది?",
        "kn": "ಹೊಲದ ಎಷ್ಟು ಭಾಗದಲ್ಲಿ ಈ ಸಮಸ್ಯೆ ಇದೆ?",
        "ml": "കൃഷിയിടത്തിന്റെ എത്ര ഭാഗത്ത് ഈ പ്രശ്നമുണ്ട്?",
        "gu": "ખેતરના કેટલા ભાગમાં આ સમસ્યા છે?",
        "pa": "ਖੇਤ ਦੇ ਕਿੰਨੇ ਹਿੱਸੇ ਵਿੱਚ ਇਹ ਸਮੱਸਿਆ ਹੈ?"}},
    "started": {"kind": "choice", "choices": ("days2", "week", "longer"), "text": {
        "en": "When did you first see this?",
        "hi": "आपने इसे पहली बार कब देखा?",
        "mr": "तुम्ही हे पहिल्यांदा कधी पाहिले?",
        "bn": "আপনি এটি প্রথম কবে দেখেছেন?",
        "ta": "இதை முதலில் எப்போது பார்த்தீர்கள்?",
        "te": "దీన్ని మీరు మొదట ఎప్పుడు చూశారు?",
        "kn": "ನೀವು ಇದನ್ನು ಮೊದಲು ಯಾವಾಗ ನೋಡಿದಿರಿ?",
        "ml": "ഇത് ആദ്യമായി കണ്ടത് എപ്പോഴാണ്?",
        "gu": "તમે આ પહેલી વાર ક્યારે જોયું?",
        "pa": "ਤੁਸੀਂ ਇਹ ਪਹਿਲੀ ਵਾਰ ਕਦੋਂ ਦੇਖਿਆ?"}},
    "sprayed": {"kind": "choice", "choices": ("yes", "no"), "text": {
        "en": "Have you sprayed anything for this?",
        "hi": "क्या आपने इसके लिए कोई दवा छिड़की है?",
        "mr": "यासाठी तुम्ही काही फवारले आहे का?",
        "bn": "এর জন্য আপনি কি কিছু স্প্রে করেছেন?",
        "ta": "இதற்காக ஏதாவது மருந்து தெளித்தீர்களா?",
        "te": "దీని కోసం మీరు ఏదైనా మందు పిచికారీ చేశారా?",
        "kn": "ಇದಕ್ಕಾಗಿ ನೀವು ಏನಾದರೂ ಸಿಂಪಡಿಸಿದ್ದೀರಾ?",
        "ml": "ഇതിനായി നിങ്ങൾ എന്തെങ്കിലും തളിച്ചിട്ടുണ്ടോ?",
        "gu": "આ માટે તમે કોઈ દવા છાંટી છે?",
        "pa": "ਕੀ ਤੁਸੀਂ ਇਸ ਲਈ ਕੋਈ ਸਪਰੇਅ ਕੀਤੀ ਹੈ?"}},
    "insects": {"kind": "choice", "choices": ("yes", "no", "unknown"), "text": {
        "en": "Do you see any insects on the plants?",
        "hi": "क्या पौधों पर कोई कीड़े दिख रहे हैं?",
        "mr": "झाडांवर काही किडी दिसत आहेत का?",
        "bn": "গাছে কি কোনো পোকা দেখতে পাচ্ছেন?",
        "ta": "செடிகளில் பூச்சிகள் ஏதாவது தெரிகின்றனவா?",
        "te": "మొక్కల మీద పురుగులు ఏమైనా కనిపిస్తున్నాయా?",
        "kn": "ಗಿಡಗಳ ಮೇಲೆ ಕೀಟಗಳು ಕಾಣಿಸುತ್ತಿವೆಯೇ?",
        "ml": "ചെടികളിൽ കീടങ്ങളെ കാണുന്നുണ്ടോ?",
        "gu": "છોડ પર કોઈ જીવાત દેખાય છે?",
        "pa": "ਕੀ ਬੂਟਿਆਂ ਉੱਤੇ ਕੋਈ ਕੀੜੇ ਦਿਖਾਈ ਦਿੰਦੇ ਹਨ?"}},
    "water": {"kind": "choice", "choices": ("yes", "no"), "text": {
        "en": "Is water standing in the field?",
        "hi": "क्या खेत में पानी भरा हुआ है?",
        "mr": "शेतात पाणी साचले आहे का?",
        "bn": "খেতে কি জল জমে আছে?",
        "ta": "வயலில் தண்ணீர் தேங்கி நிற்கிறதா?",
        "te": "పొలంలో నీరు నిలిచి ఉందా?",
        "kn": "ಹೊಲದಲ್ಲಿ ನೀರು ನಿಂತಿದೆಯೇ?",
        "ml": "കൃഷിയിടത്തിൽ വെള്ളം കെട്ടിനിൽക്കുന്നുണ്ടോ?",
        "gu": "ખેતરમાં પાણી ભરાયેલું છે?",
        "pa": "ਕੀ ਖੇਤ ਵਿੱਚ ਪਾਣੀ ਖੜ੍ਹਾ ਹੈ?"}},
}

CHOICES: dict[str, dict[str, str]] = {
    "yes": {"en": "Yes", "hi": "हाँ", "mr": "हो", "bn": "হ্যাঁ", "ta": "ஆம்", "te": "అవును", "kn": "ಹೌದು",
            "ml": "അതെ", "gu": "હા", "pa": "ਹਾਂ"},
    "no": {"en": "No", "hi": "नहीं", "mr": "नाही", "bn": "না", "ta": "இல்லை", "te": "లేదు", "kn": "ಇಲ್ಲ",
           "ml": "ഇല്ല", "gu": "ના", "pa": "ਨਹੀਂ"},
    "unknown": {"en": "Can't tell", "hi": "पता नहीं", "mr": "सांगता येत नाही", "bn": "বলতে পারছি না",
                "ta": "தெரியவில்லை", "te": "తెలియడం లేదు", "kn": "ಗೊತ್ತಾಗುತ್ತಿಲ್ಲ", "ml": "അറിയില്ല",
                "gu": "ખબર નથી", "pa": "ਪਤਾ ਨਹੀਂ"},
    "few": {"en": "A few plants", "hi": "कुछ ही पौधे", "mr": "थोडीच झाडे", "bn": "অল্প কয়েকটি গাছ",
            "ta": "சில செடிகள் மட்டும்", "te": "కొన్ని మొక్కలు మాత్రమే", "kn": "ಕೆಲವು ಗಿಡಗಳು ಮಾತ್ರ",
            "ml": "കുറച്ച് ചെടികൾ മാത്രം", "gu": "થોડા જ છોડ", "pa": "ਥੋੜ੍ਹੇ ਜਿਹੇ ਬੂਟੇ"},
    "half": {"en": "About half", "hi": "लगभग आधा खेत", "mr": "साधारण अर्धे शेत", "bn": "প্রায় অর্ধেক খেত",
             "ta": "ஏறக்குறைய பாதி வயல்", "te": "దాదాపు సగం పొలం", "kn": "ಸುಮಾರು ಅರ್ಧ ಹೊಲ",
             "ml": "ഏകദേശം പകുതി", "gu": "લગભગ અડધું ખેતર", "pa": "ਲਗਭਗ ਅੱਧਾ ਖੇਤ"},
    "most": {"en": "Most of the field", "hi": "ज़्यादातर खेत", "mr": "बहुतेक शेत", "bn": "খেতের বেশিরভাগ",
             "ta": "வயலின் பெரும்பகுதி", "te": "పొలంలో ఎక్కువ భాగం", "kn": "ಹೊಲದ ಹೆಚ್ಚಿನ ಭಾಗ",
             "ml": "കൂടുതൽ ഭാഗവും", "gu": "ખેતરનો મોટો ભાગ", "pa": "ਖੇਤ ਦਾ ਬਹੁਤਾ ਹਿੱਸਾ"},
    "days2": {"en": "Today or yesterday", "hi": "आज या कल", "mr": "आज किंवा काल", "bn": "আজ বা গতকাল",
              "ta": "இன்று அல்லது நேற்று", "te": "ఈ రోజు లేదా నిన్న", "kn": "ಇಂದು ಅಥವಾ ನಿನ್ನೆ",
              "ml": "ഇന്നോ ഇന്നലെയോ", "gu": "આજે કે ગઈકાલે", "pa": "ਅੱਜ ਜਾਂ ਕੱਲ੍ਹ"},
    "week": {"en": "In the last week", "hi": "पिछले एक हफ़्ते में", "mr": "गेल्या आठवड्यात", "bn": "গত এক সপ্তাহে",
             "ta": "கடந்த ஒரு வாரத்தில்", "te": "గత వారంలో", "kn": "ಕಳೆದ ಒಂದು ವಾರದಲ್ಲಿ",
             "ml": "കഴിഞ്ഞ ഒരാഴ്ചയ്ക്കുള്ളിൽ", "gu": "છેલ્લા એક અઠવાડિયામાં", "pa": "ਪਿਛਲੇ ਇੱਕ ਹਫ਼ਤੇ ਵਿੱਚ"},
    "longer": {"en": "Longer ago", "hi": "उससे भी पहले", "mr": "त्याआधी", "bn": "তারও আগে", "ta": "அதற்கும் முன்பு",
               "te": "అంతకంటే ముందు", "kn": "ಅದಕ್ಕೂ ಮೊದಲು", "ml": "അതിനും മുമ്പ്", "gu": "તેનાથી પણ પહેલાં",
               "pa": "ਉਸ ਤੋਂ ਵੀ ਪਹਿਲਾਂ"},
}

LEAF_PHOTOS = ("photo_close", "photo_under")
"""The photos that show the trouble itself. A picture of the whole field, or
one sent with a sentence, is evidence for a person and not an example of the
disease for the model to learn from (ml/export_confirmed.py)."""

ASKED = {"en": "The officer has a question", "hi": "अधिकारी का एक सवाल है", "mr": "अधिकाऱ्यांचा एक प्रश्न आहे",
         "bn": "আধিকারিকের একটি প্রশ্ন আছে", "ta": "அதிகாரி ஒரு கேள்வி கேட்டுள்ளார்",
         "te": "అధికారి ఒక ప్రశ్న అడిగారు", "kn": "ಅಧಿಕಾರಿ ಒಂದು ಪ್ರಶ್ನೆ ಕೇಳಿದ್ದಾರೆ",
         "ml": "ഉദ്യോഗസ്ഥൻ ഒരു ചോദ്യം ചോദിച്ചിട്ടുണ്ട്", "gu": "અધિકારીએ એક પ્રશ્ન પૂછ્યો છે",
         "pa": "ਅਧਿਕਾਰੀ ਦਾ ਇੱਕ ਸਵਾਲ ਹੈ"}

CUE = "cue:"
OWN = "own"


def _cue(kb: KB, key: str) -> dict | None:
    return next((c for c in kb.cues if key == CUE + c["id"]), None) if key.startswith(CUE) else None


def shape(kb: KB, key: str) -> tuple[str, tuple[str, ...]]:
    """(photo | choice | words, the choices)."""
    if key == OWN:
        return "words", ()
    if key.startswith(CUE):
        return "choice", ("yes", "no", "unknown")
    ready = READY[key]
    return ready["kind"], tuple(ready.get("choices", ()))


def question_in(kb: KB, m: CaseMessage, lang: str) -> str:
    """The question in the reader's language."""
    from app import services  # noqa: PLC0415  (services reads this module)

    if m.question_key == OWN:
        kept = (m.text_i18n or {}).get(lang)
        return kept or services.translate_note(m.text or "", lang, m.text_lang or "en")[0]
    cue = _cue(kb, m.question_key)
    if cue is not None:
        return tr(cue["question"], lang)
    ready = READY.get(m.question_key)
    return tr(ready["text"], lang) if ready else ""


def ready_questions(kb: KB, lang: str) -> list[dict]:
    """The questions an officer can press rather than type."""
    return [{"key": k, "kind": q["kind"], "text": tr(q["text"], lang),
             "choices": [tr(CHOICES[c], lang) for c in q.get("choices", ())]} for k, q in READY.items()]


# --------------------------------------------------------------------------
# News: what the farmer did, on the case and to its officer
# --------------------------------------------------------------------------

def news(db: Session, case: Case, kind: str, now: datetime | None = None, by: User | None = None) -> None:
    """Put what the farmer just did on the case, and tell its officer.

    A case set aside comes back, with a full clock: it was waiting for something
    to happen, and something has. One already on the desk keeps the deadline it
    had, so a farmer who writes in every day is not put back every day."""
    from app import services  # noqa: PLC0415  (services reads this module)

    now = now or services.office_now()
    # An answer to a question says nothing about whether the crop is still
    # getting worse, and "the same" after "worse" is still worse: a farmer who
    # did what the officer asked used to lose their place at the top for it.
    if case.news_kind not in STANDS.get(kind, ()):
        case.news_kind = kind
    case.news_at = now
    if case.snoozed_until is not None and case.snoozed_until > now:
        case.snoozed_until = None
        case.response_due_at = services.office_deadline(now, services.response_hours(case))
        case.warned_at = None
    theirs = by is not None and by.id == case.assigned_to
    case.news_seen_at = now if theirs else None   # they wrote it down themselves
    if not theirs and case.assigned_to is not None:
        desk.tell(db, case, case.assigned_to, kind, now)


def is_unread(case: Case) -> bool:
    return bool(case.news_at and (case.news_seen_at is None or case.news_seen_at < case.news_at))


def read(db: Session, case: Case, viewer: User | None) -> None:
    """The officer whose case it is has it open: its news is read. A supervisor
    looking over a colleague's case has read nothing on their behalf."""
    if viewer is None or viewer.is_demo or case.assigned_to != viewer.id or not is_unread(case):
        return
    from app import services  # noqa: PLC0415

    case.news_seen_at = services.office_now()
    db.commit()


# --------------------------------------------------------------------------
# Questions
# --------------------------------------------------------------------------

def waiting(db: Session, *where) -> list[CaseMessage]:
    """Questions still in front of a farmer: not answered, not taken back, on a
    case nobody has settled. The case is read here rather than each closure
    having to remember to withdraw them."""
    return list(db.scalars(
        select(CaseMessage).join(Case, Case.id == CaseMessage.case_id)
        .where(CaseMessage.answered_at.is_(None), CaseMessage.withdrawn_at.is_(None), Case.status == "open", *where)
        .order_by(CaseMessage.id)).all())


def ask(db: Session, kb: KB, case: Case, by: User | None, *, key: str, text: str | None = None,
        lang: str | None = None) -> CaseMessage:
    """Put a question to the farmer and set the case down until they answer."""
    from app import office, services  # noqa: PLC0415  (both read this module's siblings)

    status = db.scalar(select(Case.status).where(Case.id == case.id).with_for_update())
    if status != "open":
        raise ValueError("this case is already answered")
    problem = db.get(Problem, case.problem_id)
    farm = problem.farm
    cue = _cue(kb, key)
    if key == OWN:
        text = " ".join((text or "").split())
        if len(text) < 3:
            raise ValueError("write the question")
    elif cue is not None:
        if not any(kb.targets.get(t, {}).get("crop") == farm.crop for t in cue["pair"]):
            raise ValueError("that field check is for another crop")
    elif key not in READY:
        raise ValueError("no such question")
    open_now = waiting(db, CaseMessage.case_id == case.id)
    if key != OWN and any(m.question_key == key for m in open_now):
        raise ValueError("the farmer already has that question")
    if len(open_now) >= MAX_WAITING:
        raise ValueError("the farmer has enough questions waiting")
    if case.assigned_to is None and by is not None:
        # Asking is working the case, so it is theirs from here: the answer has
        # to come back to somebody.
        services.take_case(db, case, by)
    now = services.office_now()
    m = CaseMessage(case_id=case.id, problem_id=problem.id, question_key=key,
                    text=text[:300] if key == OWN else None,
                    text_lang=services.note_lang(text, lang) if key == OWN else None,
                    asked_by=by.id if by else None, asked_name=(by.name if by else "system")[:80], asked_at=now)
    db.add(m)
    set_down(case, now, hours=ASK_WAIT_HOURS)
    db.flush()
    office.record(db, actor=by, demo=None if by else bool(farm.is_demo), action="ask_farmer", subject="case",
                  subject_id=case.id, detail={"question": key})
    db.commit()
    if key == OWN and farm.lang and farm.lang != m.text_lang:
        said, done = services.translate_note(m.text, farm.lang, m.text_lang or "en")
        if done:
            m.text_i18n = {farm.lang: said}
            db.commit()
    try:
        from app import notify  # noqa: PLC0415  notify imports services
        notify.question_asked(db, farm, problem.id, m.id, tr(ASKED, farm.lang or "en"),
                              question_in(kb, m, farm.lang or "en"))
    except Exception:  # noqa: BLE001  a dead push endpoint is not a lost question
        log.exception("telling farm %s about question %s failed", farm.id, m.id)
    return m


def set_down(case: Case, now: datetime, *, hours: float) -> None:
    """Take a case off the desk for a while, and give the desk its full time
    when it is back. The clock used to run on while the case was away, so it
    came back already late and the next sweep handed it to somebody else."""
    from app import services  # noqa: PLC0415

    case.snoozed_until = now + timedelta(hours=hours)
    case.response_due_at = services.office_deadline(case.snoozed_until, services.response_hours(case))
    case.warned_at = None


def withdraw(db: Session, m: CaseMessage, by: User | None) -> None:
    """Take a question back before it is answered."""
    from app import office, services  # noqa: PLC0415

    case = db.get(Case, m.case_id)
    _lock(db, case, m)
    if m.answered_at is not None or m.withdrawn_at is not None:
        raise ValueError("that question is no longer waiting")
    m.withdrawn_at = services.office_now()
    db.flush()
    if case.status == "open" and not waiting(db, CaseMessage.case_id == case.id):
        bring_back(case)
    office.record(db, actor=by, demo=None if by else office.case_is_demo(db, case), action="withdraw_question",
                  subject="case", subject_id=case.id, detail={"question": m.question_key})
    db.commit()


def bring_back(case: Case) -> None:
    from app import services  # noqa: PLC0415

    now = services.office_now()
    case.snoozed_until = None
    case.response_due_at = services.office_deadline(now, services.response_hours(case))
    case.warned_at = None


def close_questions(db: Session, case: Case) -> None:
    """The case is answered: whatever was still being asked no longer matters."""
    for m in db.scalars(select(CaseMessage).where(CaseMessage.case_id == case.id, CaseMessage.answered_at.is_(None),
                                                  CaseMessage.withdrawn_at.is_(None))).all():
        m.withdrawn_at = clock.now()


class AlreadyAnswered(ValueError):
    """The question is answered, taken back, or its case is settled."""


def _lock(db: Session, case: Case, m: CaseMessage) -> None:
    """Hold the case, then the question, and see both as they are now. Always
    in that order, which is the one a verdict takes them in: the other way
    round, an answer and a verdict each waited for what the other held."""
    db.refresh(case, with_for_update=True)
    db.refresh(m, with_for_update=True)


def answer(db: Session, kb: KB, m: CaseMessage, *, choice: str | None = None, text: str | None = None,
           image_bytes: bytes | None = None, lang: str = "en") -> CaseMessage:
    """The farmer's answer, onto the same case and back to the same officer."""
    from app import services  # noqa: PLC0415

    case = db.get(Case, m.case_id)

    def still_waiting() -> None:
        if m.answered_at is not None or m.withdrawn_at is not None or case.status != "open":
            raise AlreadyAnswered("that question is no longer waiting")

    still_waiting()
    kind, choices = shape(kb, m.question_key)
    said = " ".join((text or "").split())[:500]
    if kind == "photo" and not image_bytes:
        raise ValueError("send the photo that was asked for")
    if kind == "choice" and choice not in choices:
        raise ValueError("choose one of the answers")
    if kind == "words" and not said and not image_bytes:
        raise ValueError("write an answer, or send a photo")
    problem = db.get(Problem, m.problem_id)
    # Read before anything is locked: the model takes seconds, and an officer
    # pressing their verdict meanwhile would wait on it.
    path = services.save_upload(image_bytes) if image_bytes else None
    reading = _reading(db, kb, problem.farm, image_bytes) if image_bytes else None
    _lock(db, case, m)
    try:
        still_waiting()
    except AlreadyAnswered:
        if path:
            (UPLOAD_DIR / path).unlink(missing_ok=True)   # no row will ever name it
        raise
    if path:
        # The photo joins the case's others, so it is kept, shown and erased
        # exactly as they are; the model's view of it stays on the answer.
        m.image_path = path
        db.add(Diagnosis(problem_id=problem.id, image_path=m.image_path, topk=[], gate_outcome="escalate",
                         gate_reason="ANSWERED_OFFICER" if m.question_key in LEAF_PHOTOS else "ANSWERED_FIELD_VIEW",
                         confidence=0.0, model_version="none", is_stub=False))
        m.reading = reading
    m.answer = choice if kind == "choice" else "photo" if path else "words"
    m.answer_text = said or None
    m.answer_lang = services.note_lang(said, lang) if said else None
    m.answered_at = services.office_now()
    m.seen_at = m.seen_at or m.answered_at
    cue = _cue(kb, m.question_key)
    if cue is not None:
        # A field check answered for the officer is the same evidence as one
        # answered for the model, and is weighed as it is.
        db.add(Observation(problem_id=problem.id, kind="doubt_doctor", cue_id=cue["id"],
                           question=tr(cue["question"], "en"), answer=choice))
    news(db, case, "replied")
    db.commit()
    return m


def _reading(db: Session, kb: KB, farm: Farm, image_bytes: bytes) -> dict | None:
    """The model's view of a photo an officer asked for. Never the reason the
    answer is lost: a photo it cannot read is still a photo a person can."""
    from app import services  # noqa: PLC0415

    try:
        with db.begin_nested():
            topk, decision = services.read_photo(db, kb, farm, image_bytes)
    except Exception:  # noqa: BLE001
        log.exception("could not read the photo sent in answer for farm %s", farm.id)
        return None
    if decision.outcome == "retake" or not topk.predictions:
        return {"outcome": decision.outcome, "target": None, "confidence": None, "is_stub": topk.is_stub}
    top = topk.predictions[0]
    return {"outcome": decision.outcome, "target": top.target, "confidence": round(top.confidence, 4),
            "is_stub": topk.is_stub}


def seen(db: Session, problem: Problem) -> bool:
    """The farmer has this problem open: what was sent about it has been read."""
    now, changed = clock.now(), False
    conf = db.scalar(select(Confirmation).where(Confirmation.problem_id == problem.id)
                     .order_by(Confirmation.id.desc()).limit(1))
    if conf is not None and conf.told_at is not None and conf.seen_at is None:
        conf.seen_at, changed = now, True
    for m in waiting(db, CaseMessage.problem_id == problem.id, CaseMessage.seen_at.is_(None)):
        m.seen_at, changed = now, True
    if changed:
        db.commit()
    return changed


def question_seen(db: Session, m: CaseMessage) -> bool:
    """The farmer has this one question on their screen, wherever that is. The
    verdict on the same problem is another matter: they have not opened it."""
    if m.seen_at is not None or m.answered_at is not None or m.withdrawn_at is not None:
        return False
    m.seen_at = clock.now()
    db.commit()
    return True


def for_farmer(db: Session, kb: KB, lang: str, *where) -> list[dict]:
    """The questions on a farmer's screen."""
    out = []
    for m in waiting(db, *where):
        kind, choices = shape(kb, m.question_key)
        out.append({"id": m.id, "problem_id": m.problem_id, "case_id": m.case_id, "key": m.question_key,
                    "kind": kind, "question": question_in(kb, m, lang), "asked_by": m.asked_name,
                    "asked_at": m.asked_at.isoformat(),
                    "choices": [{"key": c, "text": tr(CHOICES[c], lang)} for c in choices],
                    # The name of the product is what makes "yes" useful.
                    "wants_words": m.question_key == "sprayed"})
    return out


def of_farm(farm: Farm):
    """A clause for `waiting`: this farm's questions, this season's."""
    return CaseMessage.problem_id.in_(
        select(Problem.id).where(Problem.farm_id == farm.id, Problem.season_no == farm.season_no))


def for_officer(db: Session, kb: KB, case: Case, lang: str) -> list[dict]:
    """The whole exchange on a case, oldest first, in the officer's language."""
    from app import services  # noqa: PLC0415

    out = []
    for m in db.scalars(select(CaseMessage).where(CaseMessage.case_id == case.id).order_by(CaseMessage.id)).all():
        kind, _ = shape(kb, m.question_key)
        words, translated = (services.translate_note(m.answer_text, lang, m.answer_lang or "en")
                             if m.answer_text else (None, False))
        reading = m.reading
        if reading and reading.get("target"):
            reading = reading | {"name": services.name_of(kb, reading["target"], lang)}
        out.append({
            "id": m.id, "key": m.question_key, "kind": kind,
            "question": m.text if m.question_key == OWN else question_in(kb, m, lang),
            "asked_by": m.asked_name, "asked_at": m.asked_at.isoformat(),
            "seen_at": m.seen_at.isoformat() if m.seen_at else None,
            "withdrawn": m.withdrawn_at is not None,
            "waiting": m.answered_at is None and m.withdrawn_at is None and case.status == "open",
            "answer": m.answer,
            "answer_name": tr(CHOICES[m.answer], lang) if m.answer in CHOICES else None,
            "answer_text": words, "translated": translated,
            "photo": services._image_url(m.image_path), "reading": reading,
            "answered_at": m.answered_at.isoformat() if m.answered_at else None,
        })
    return out


# --------------------------------------------------------------------------
# Calls and visits
# --------------------------------------------------------------------------

def contacted(db: Session, farm: Farm, by: User | None, *, kind: str, outcome: str, note: str | None = None,
              case_id: int | None = None) -> FarmerContact:
    """Write down a call or a visit. The caller commits."""
    from app import office  # noqa: PLC0415

    row = FarmerContact(farm_id=farm.id, case_id=case_id, kind=kind, outcome=outcome,
                        note=(note or "").strip()[:400] or None, actor_id=by.id if by else None,
                        actor_name=(by.name if by else "system")[:80], at=clock.now())
    db.add(row)
    office.record(db, actor=by, demo=None if by else bool(farm.is_demo), action=f"farmer_{kind}", subject="farm",
                  subject_id=farm.id, detail={"outcome": outcome, "case_id": case_id})
    db.flush()
    return row


def contacts(db: Session, farm: Farm, viewer: User | None, limit: int = 12) -> list[dict]:
    """The calls and visits, for whoever the field is work for. What a farmer
    said on the telephone is theirs and that officer's; a case nobody has taken
    is read by every officer in the state."""
    from app import auth  # noqa: PLC0415

    if not auth.works_farm(viewer, farm, db):
        return []
    rows = db.scalars(select(FarmerContact).where(FarmerContact.farm_id == farm.id)
                      .order_by(FarmerContact.id.desc()).limit(limit)).all()
    return [{"id": c.id, "case_id": c.case_id, "kind": c.kind, "outcome": c.outcome, "note": c.note,
             "by": c.actor_name, "at": c.at.isoformat()} for c in rows]


# --------------------------------------------------------------------------
# A second opinion
# --------------------------------------------------------------------------

def advisers(db: Session, kb: KB, case: Case, by: User | None) -> list:
    """The colleagues who could be asked: any officer the case could have been
    routed to, but for the one asking and the one holding it."""
    from app import services  # noqa: PLC0415

    problem = db.get(Problem, case.problem_id)
    farm = problem.farm
    skip = {case.assigned_to, by.id if by else None}
    return [c for c in services.officers_for(db, farm.district, demo=farm.is_demo, crop=farm.crop,
                                             kind=services.problem_kind(db, problem, kb))
            if c.user_id not in skip]


def ask_colleague(db: Session, kb: KB, case: Case, by: User, note: str | None) -> CaseOpinion:
    """Put the case in front of the best-suited colleague, for a view and not a
    verdict. The router chooses, as it chooses whose case it is."""
    from app import office, services  # noqa: PLC0415
    from app.engine import assign  # noqa: PLC0415

    if case.status != "open":
        raise ValueError("this case is already answered")
    # Asked, and never said: after two days the request is let go, and somebody
    # else asked. It used to hold the case's one place for ever.
    asked_now = db.scalars(select(CaseOpinion).where(CaseOpinion.case_id == case.id,
                                                     CaseOpinion.answered_at.is_(None))).all()
    late = clock.now() - timedelta(hours=ASK_WAIT_HOURS)
    if any(o.asked_at > late for o in asked_now):
        raise ValueError("a colleague is already looking at this case")
    if case.assigned_to is None:
        services.take_case(db, case, by)   # the answer has to come back to somebody
    silent = {o.asked_to for o in asked_now}
    pool = advisers(db, kb, case, by)
    # Somebody who has already said is not asked twice while there is anyone else.
    asked = silent | set(db.scalars(select(CaseOpinion.asked_to).where(CaseOpinion.case_id == case.id)).all())
    picked = assign.pick(pool, exclude=asked)
    if picked is None:
        raise ValueError("there is no colleague to ask yet")
    colleague = db.get(User, picked)
    for o in asked_now:
        db.delete(o)
    op = CaseOpinion(case_id=case.id, asked_by=by.id, asked_name=by.name[:80], asked_to=picked,
                     adviser_name=colleague.name[:80], note=(note or "").strip()[:400] or None, asked_at=clock.now())
    db.add(op)
    office.record(db, actor=by, action="ask_opinion", subject="case", subject_id=case.id,
                  detail={"to_user_id": picked})
    desk.tell(db, case, picked, "opinion", services.office_now())
    db.commit()
    return op


def give_opinion(db: Session, kb: KB, op: CaseOpinion, by: User, *, label: str, reply: str | None) -> CaseOpinion:
    from app import office, services  # noqa: PLC0415

    case = db.get(Case, op.case_id)
    if op.answered_at is not None or case.status != "open":
        raise ValueError("this is no longer waiting for an opinion")
    farm = db.get(Problem, case.problem_id).farm
    services._check_label(kb, farm, label, reply)
    op.label, op.reply, op.answered_at = label, (reply or "").strip()[:400] or None, clock.now()
    office.record(db, actor=by, action="give_opinion", subject="case", subject_id=case.id, detail={"label": label})
    # To whoever asked, or whoever has the case now if it has left them.
    asker = db.get(User, op.asked_by) if op.asked_by else None
    reads = asker is not None and services.case_is_visible_to(db, case, asker)
    desk.tell(db, case, op.asked_by if reads else case.assigned_to, "opinion_back", services.office_now())
    db.commit()
    return op


def advises(db: Session, case_id: int, user: User | None) -> bool:
    """Whether this officer has been asked about this case and has not said yet.
    It ends when they answer, when the case does, and when the office no longer
    vouches for them."""
    return _asked_of(db, user, CaseOpinion.case_id == case_id)


def advises_photo(db: Session, name: str, user: User | None) -> bool:
    """The same, for a photograph of that case's problem and no other on the
    farm (main.media)."""
    return _asked_of(db, user, Case.problem_id.in_(
        select(Diagnosis.problem_id).where(Diagnosis.image_path == name)))


def _asked_of(db: Session, user: User | None, *where) -> bool:
    from app import auth  # noqa: PLC0415

    profile = auth.expert_profile(db, user)
    return profile is not None and bool(profile.verified) and db.scalar(
        select(CaseOpinion.id).join(Case, Case.id == CaseOpinion.case_id)
        .where(CaseOpinion.asked_to == user.id, CaseOpinion.answered_at.is_(None), Case.status == "open", *where)
        .limit(1)) is not None


def opinions(db: Session, kb: KB, case: Case, lang: str) -> list[dict]:
    from app import services  # noqa: PLC0415

    rows = db.scalars(select(CaseOpinion).where(CaseOpinion.case_id == case.id).order_by(CaseOpinion.id)).all()
    return [{"id": o.id, "asked_by": o.asked_name, "adviser_id": o.asked_to, "adviser": o.adviser_name,
             "note": o.note, "label": o.label,
             "name": (services.verdict_name(o.label, lang) or services.name_of(kb, o.label, lang))
             if o.label else None, "reply": o.reply,
             # Left two days: somebody else may be asked (ask_colleague).
             "overdue": o.answered_at is None and o.asked_at <= clock.now() - timedelta(hours=ASK_WAIT_HOURS),
             "answered_at": o.answered_at.isoformat() if o.answered_at else None} for o in rows]


def drop_opinions(db: Session, user_id: int, case_id: int | None = None) -> None:
    """Nobody waits on a view this officer will not give: they have left, or
    the case (`case_id`) is now theirs to decide."""
    of_case = [CaseOpinion.case_id == case_id] if case_id is not None else []
    for o in db.scalars(select(CaseOpinion).where(CaseOpinion.asked_to == user_id,
                                                  CaseOpinion.answered_at.is_(None), *of_case)).all():
        db.delete(o)


# --------------------------------------------------------------------------
# The queue's own view of all this
# --------------------------------------------------------------------------

def row_marks(db: Session, cases: list[Case]) -> dict[int, dict]:
    """What a queue row says about the farmer: the last news, whether it has
    been read, and how many questions are waiting. One query for the list."""
    ids = [c.id for c in cases if c.status == "open"]
    asked = dict(db.execute(
        select(CaseMessage.case_id, func.count(CaseMessage.id))
        .where(CaseMessage.case_id.in_(ids), CaseMessage.answered_at.is_(None), CaseMessage.withdrawn_at.is_(None))
        .group_by(CaseMessage.case_id)).all()) if ids else {}
    return {c.id: {"news": c.news_kind, "news_at": c.news_at.isoformat() if c.news_at else None,
                   "news_unread": is_unread(c), "waiting_on_farmer": asked.get(c.id, 0)} for c in cases}


def urgent():
    """SQL: the farmer says it is getting worse, and nobody has answered yet.
    Not once they have said it is better, whatever the case was opened for."""
    return or_(Case.news_kind == "got_worse",
               and_(Case.reason == "FOLLOWUP_WORSE", or_(Case.news_kind.is_(None), Case.news_kind != "improved")))


def is_urgent(case: Case) -> bool:
    """The same, of a case in hand."""
    return case.news_kind == "got_worse" or (case.reason == "FOLLOWUP_WORSE" and case.news_kind != "improved")
