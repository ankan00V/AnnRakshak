# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Sign-up, sign-in and sign-out for the two roles.

  GET  /api/auth/options          choices for the sign-up forms (districts, crops, designations ...)
  POST /api/auth/otp              send a one-time code by SMS or email (sign-up, or login by mobile or email)
  POST /api/auth/signup/farmer    verify the code; create the farmer, their profile and first farm
  POST /api/auth/signup/expert    verify the code; create the expert and their profile
  POST /api/auth/login            verify the code; start a session
  POST /api/auth/demo             sign in as the demo farmer or demo expert (demo builds only)
  GET  /api/auth/me               who is signed in
  POST /api/auth/logout

The two sign-ups ask different things because the two people need different
things from the app. A farmer's answers set up the farm the whole advisory runs
on — where it is (weather, district prior, spread radius), the crop and sowing
date (crop stage), area, how it is watered, and Soil Health Card pH. An expert's
answers decide which cases reach them and whether their verdicts can be trusted
— designation, organisation, employee ID, qualification, experience, the
districts and crops they cover, their specialities and the languages they can
answer farmers in.

Both give a mobile number. Where the code goes follows who is signing in:

- A farmer's mobile number gets the code by SMS whenever a provider is
  configured (app/sms.py), and then the mobile number is all a farmer needs:
  most smallholders have no email, and an app that demanded one turned them
  away at the door. An email they give is kept for alerts and as the way in
  when SMS is down.
- An email address gets the code by email, and so does an officer, always:
  an officer's account opens farmers' cases, and their work email is what the
  district office checks them against.
- When SMS is off, or the SMS did not go, the code falls back to the account's
  email (config.OTP_CHANNEL), and the answer says which channel it took.
"""

from __future__ import annotations

import hmac
import logging
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import AfterValidator, BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import auth, browsers, cache, config, erasure, geo, mailer, names, notify, report, services, sms, turnstile
from app.db import SALUTATIONS, SUPERVISOR_DESIGNATIONS, get_db
from app.i18n import LANGS
from app.kb import KB, get_kb, tr
from app.limits import caller, client_ip, limit, place, remote_address
from app.models import ExpertProfile, Farm, FarmerProfile, KnownDevice, PushSubscription, User
from app import clock

log = logging.getLogger("annrakshak")
router = APIRouter(prefix="/api/auth", tags=["auth"])

Role = Literal["farmer", "expert"]
Irrigation = Literal["rainfed", "canal", "borewell", "open_well", "farm_pond", "drip", "sprinkler"]
DESIGNATIONS = {
    "kvk_scientist": "KVK scientist / Subject Matter Specialist",
    "agri_officer": "Agriculture officer (Taluka / District / Circle)",
    "agri_assistant": "Agriculture assistant (Krishi Sahayak)",
    "university": "Agricultural university scientist",
    "icar": "ICAR institute scientist",
    "private_agronomist": "Private agronomist / FPO advisor",
}
DEPARTMENTS = {
    "state_agri": "State Department of Agriculture",
    "kvk": "Krishi Vigyan Kendra (ICAR)",
    "icar": "ICAR institute",
    "sau": "State Agricultural University",
    "atma": "ATMA / extension project",
    "other": "Other (FPO, NGO, private advisory)",
}
"""Which service an officer belongs to. A district office verifying a stranger
asks this first, because where somebody works decides who can vouch for them."""

QUALIFICATIONS = {
    # Diplomas, from state agricultural universities and polytechnics
    "diploma": "Diploma in Agriculture",
    "diploma_horti": "Diploma in Horticulture",
    "diploma_allied": "Diploma in Seed / Plant protection / Agri engineering",
    # Bachelor's: the degrees ICAR's Deans' Committee frames for agricultural
    # universities, then the general science degrees many extension staff hold
    "bsc_agri": "B.Sc. (Hons.) Agriculture",
    "bsc_horti": "B.Sc. (Hons.) Horticulture",
    "bsc_forestry": "B.Sc. (Hons.) Forestry",
    "bsc_community": "B.Sc. (Hons.) Community Science / Home Science",
    "bsc_sericulture": "B.Sc. (Hons.) Sericulture",
    "bsc_abm": "B.Sc. (Hons.) Agribusiness Management",
    "btech_agengg": "B.Tech. Agricultural Engineering",
    "btech_biotech": "B.Tech. Biotechnology",
    "btech_food": "B.Tech. Food / Dairy Technology",
    "bfsc": "B.F.Sc. (Fisheries Science)",
    "bvsc": "B.V.Sc. & A.H. (Veterinary)",
    "bsc_science": "B.Sc. (Botany, Zoology, Chemistry, Microbiology)",
    # Master's
    "msc_agri": "M.Sc. (Agri)",
    "msc_horti": "M.Sc. (Horticulture)",
    "msc_forestry": "M.Sc. (Forestry)",
    "mtech_agengg": "M.Tech. Agricultural Engineering",
    "mba_agri": "MBA / PGDM (Agribusiness)",
    "mvsc_mfsc": "M.V.Sc. / M.F.Sc.",
    "msc_science": "M.Sc. (Botany, Zoology, Microbiology, Biotechnology)",
    # Doctoral
    "phd": "Ph.D. (Agricultural sciences)",
    "phd_science": "Ph.D. (Other sciences)",
    "other": "Other (type it in)",
}
QUALIFICATION_GROUPS = {"Diploma": ["diploma", "diploma_horti", "diploma_allied"],
                        "Bachelor's": ["bsc_agri", "bsc_horti", "bsc_forestry", "bsc_community", "bsc_sericulture",
                                       "bsc_abm", "btech_agengg", "btech_biotech", "btech_food", "bfsc", "bvsc",
                                       "bsc_science"],
                        "Master's": ["msc_agri", "msc_horti", "msc_forestry", "mtech_agengg", "mba_agri",
                                     "mvsc_mfsc", "msc_science"],
                        "Doctorate": ["phd", "phd_science"]}

# The ids case routing reads (engine/assign.SPECIALITY_FOR_KIND) stay as
# they were: plant_pathology, entomology, agronomy, weed_science.
SPECIALITIES = {"plant_pathology": "Plant pathology (diseases)", "entomology": "Entomology (pests)",
                "nematology": "Nematology", "agronomy": "Agronomy", "soil_science": "Soil science",
                "weed_science": "Weed science", "horticulture": "Horticulture",
                "plant_breeding": "Genetics & plant breeding", "seed_science": "Seed science & technology",
                "plant_physiology": "Plant physiology", "microbiology": "Agricultural microbiology",
                "agrometeorology": "Agrometeorology", "agri_engineering": "Agricultural engineering",
                "extension": "Extension", "agri_economics": "Agricultural economics",
                "natural_farming": "Organic / natural farming", "other": "Other (type it in)"}
MESSAGES = {
    "bad_email": {"en": "Enter a valid email address.", "hi": "सही ईमेल पता डालें।", "mr": "योग्य ईमेल पत्ता टाका."},
    "bad_phone": {"en": "Enter a 10-digit Indian mobile number.", "hi": "10 अंकों का भारतीय मोबाइल नंबर डालें।",
                  "mr": "10 अंकी भारतीय मोबाइल नंबर टाका."},
    "email_taken": {"en": "This email is already registered. Please log in.",
                    "hi": "यह ईमेल पहले से पंजीकृत है। कृपया लॉग इन करें।",
                    "mr": "हा ईमेल आधीच नोंदणीकृत आहे. कृपया लॉग इन करा."},
    "phone_taken": {"en": "This mobile number is already registered. Please log in.",
                    "hi": "यह मोबाइल नंबर पहले से पंजीकृत है। कृपया लॉग इन करें।",
                    "mr": "हा मोबाइल नंबर आधीच नोंदणीकृत आहे. कृपया लॉग इन करा."},
    "device_needs_code": {"en": "To trust this device, sign in with a one-time code first.",
                          "hi": "इस डिवाइस पर भरोसा करने के लिए पहले एक बार के कोड से साइन-इन करें।",
                          "mr": "या डिव्हाइसवर विश्वास ठेवण्यासाठी आधी एकदाच चालणाऱ्या कोडने साइन इन करा."},
    "device_unknown": {"en": "This device can no longer sign you in with one tap. Use a one-time code instead.",
                       "hi": "यह डिवाइस अब एक टैप से साइन-इन नहीं कर सकता। कृपया एक बार का कोड इस्तेमाल करें।",
                       "mr": "या डिव्हाइसवर आता एका टॅपने साइन इन होत नाही. कृपया एकदाच चालणारा कोड वापरा."},
    "device_unreadable": {"en": "This browser could not be recognised, so it cannot be trusted. You can keep signing in with a code.",
                          "hi": "यह ब्राउज़र पहचाना नहीं जा सका, इसलिए इस पर भरोसा नहीं किया जा सकता। आप कोड से साइन-इन करते रहें।",
                          "mr": "हा ब्राउझर ओळखता आला नाही, त्यामुळे त्यावर विश्वास ठेवता येत नाही. तुम्ही "
                                "यापुढेही कोडने साइन इन करू शकता."},
    "no_account": {"en": "No account of this kind with this mobile number or email. Check it, choose "
                         "the other option above (Farmer or Officer), or sign up.",
                   "hi": "इस मोबाइल नंबर या ईमेल से इस तरह का कोई खाता नहीं है। नंबर जाँचें, ऊपर दूसरा "
                         "विकल्प (किसान या अधिकारी) चुनें, या साइन अप करें।",
                   "mr": "या मोबाइल नंबरने किंवा ईमेलने या प्रकारचे खाते नाही. ते तपासा, वर दुसरा पर्याय "
                         "(शेतकरी किंवा अधिकारी) निवडा, किंवा साइन अप करा."},
    "no_email": {"en": "This account has no email to send the code to. Call the Kisan Call Centre, 1800-180-1551.",
                 "hi": "इस खाते में कोड भेजने के लिए ईमेल नहीं है। किसान कॉल सेंटर 1800-180-1551 पर फ़ोन करें।",
                 "mr": "या खात्यात कोड पाठवण्यासाठी ईमेल नाही. किसान कॉल सेंटर 1800-180-1551 वर फोन करा."},
    "mail_failed": {"en": "We could not send the email just now. Please try again.",
                    "hi": "अभी ईमेल नहीं भेज पाए। कृपया फिर से कोशिश करें।",
                    "mr": "आत्ता ईमेल पाठवता आला नाही. कृपया पुन्हा प्रयत्न करा."},
    "sms_failed": {"en": "We could not send the SMS just now. Please try again.",
                   "hi": "अभी SMS नहीं भेज पाए। कृपया फिर से कोशिश करें।",
                   "mr": "आत्ता SMS पाठवता आला नाही. कृपया पुन्हा प्रयत्न करा.",
                   "bn": "এখন SMS পাঠানো গেল না। আবার চেষ্টা করুন।",
                   "ta": "இப்போது SMS அனுப்ப முடியவில்லை. மீண்டும் முயற்சிக்கவும்.",
                   "te": "ఇప్పుడు SMS పంపలేకపోయాం. దయచేసి మళ్లీ ప్రయత్నించండి.",
                   "kn": "ಈಗ SMS ಕಳುಹಿಸಲು ಆಗಲಿಲ್ಲ. ದಯವಿಟ್ಟು ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಿ.",
                   "ml": "ഇപ്പോൾ SMS അയയ്ക്കാനായില്ല. ദയവായി വീണ്ടും ശ്രമിക്കുക.",
                   "gu": "હમણાં SMS મોકલી શકાયો નહીં. મહેરબાની કરીને ફરી પ્રયાસ કરો.",
                   "pa": "ਅਸੀਂ ਹੁਣੇ SMS ਨਹੀਂ ਭੇਜ ਸਕੇ। ਕਿਰਪਾ ਕਰਕੇ ਦੁਬਾਰਾ ਕੋਸ਼ਿਸ਼ ਕਰੋ।"},
    "need_email": {"en": "Codes cannot go by SMS yet. Enter an email to get your code.",
                   "hi": "अभी कोड SMS से नहीं जा सकता। कोड पाने के लिए ईमेल डालें।",
                   "mr": "सध्या कोड SMS ने जाऊ शकत नाही. कोड मिळवण्यासाठी ईमेल टाका.",
                   "bn": "এখনও SMS-এ কোড পাঠানো যায় না। কোড পেতে ইমেল দিন।",
                   "ta": "இப்போது SMS மூலம் குறியீடு அனுப்ப முடியாது. குறியீட்டைப் பெற மின்னஞ்சலை உள்ளிடவும்.",
                   "te": "ప్రస్తుతం SMS ద్వారా కోడ్ పంపలేం. కోడ్ పొందడానికి ఇమెయిల్ ఇవ్వండి.",
                   "kn": "ಸದ್ಯ SMS ಮೂಲಕ ಕೋಡ್ ಕಳುಹಿಸಲು ಆಗದು. ಕೋಡ್ ಪಡೆಯಲು ಇಮೇಲ್ ನೀಡಿ.",
                   "ml": "ഇപ്പോൾ SMS വഴി കോഡ് അയയ്ക്കാനാവില്ല. കോഡ് ലഭിക്കാൻ ഇമെയിൽ നൽകുക.",
                   "gu": "હજુ SMS થી કોડ મોકલી શકાતો નથી. કોડ મેળવવા તમારું ઇમેઇલ સરનામું લખો.",
                   "pa": "ਕੋਡ ਹਾਲੇ SMS ਰਾਹੀਂ ਨਹੀਂ ਭੇਜੇ ਜਾ ਸਕਦੇ। ਆਪਣਾ ਕੋਡ ਲੈਣ ਲਈ ਈਮੇਲ ਭਰੋ।"},
    "code_other_phone": {"en": "This code was sent to a different mobile number. Ask for a new code.",
                         "hi": "यह कोड किसी दूसरे मोबाइल नंबर पर भेजा गया था। नया कोड माँगें।",
                         "mr": "हा कोड दुसऱ्या मोबाइल नंबरवर पाठवला होता. नवीन कोड मागा.",
                         "bn": "এই কোডটি অন্য মোবাইল নম্বরে পাঠানো হয়েছিল। নতুন কোড চেয়ে নিন।",
                         "ta": "இந்தக் குறியீடு வேறொரு மொபைல் எண்ணுக்கு அனுப்பப்பட்டது. புதிய குறியீட்டைக் "
                               "கேளுங்கள்.",
                         "te": "ఈ కోడ్‌ను వేరే మొబైల్ నంబర్‌కు పంపాం. కొత్త కోడ్ అడగండి.",
                         "kn": "ಈ ಕೋಡ್ ಅನ್ನು ಬೇರೆ ಮೊಬೈಲ್ ಸಂಖ್ಯೆಗೆ ಕಳುಹಿಸಲಾಗಿತ್ತು. ಹೊಸ ಕೋಡ್ ಕೇಳಿ.",
                         "ml": "ഈ കോഡ് മറ്റൊരു മൊബൈൽ നമ്പറിലേക്കാണ് അയച്ചത്. പുതിയ കോഡ് ആവശ്യപ്പെടുക.",
                         "gu": "આ કોડ બીજા મોબાઇલ નંબર પર મોકલાયો હતો. નવો કોડ મંગાવો.",
                         "pa": "ਇਹ ਕੋਡ ਕਿਸੇ ਹੋਰ ਮੋਬਾਈਲ ਨੰਬਰ ਉੱਤੇ ਭੇਜਿਆ ਗਿਆ ਸੀ। ਨਵਾਂ ਕੋਡ ਮੰਗੋ।"},
    "other_code": {"en": "This code was for a different kind of account. Ask for a new code.",
                   "hi": "यह कोड किसी दूसरे प्रकार के खाते के लिए था। नया कोड माँगें।",
                   "mr": "हा कोड दुसऱ्या प्रकारच्या खात्यासाठी होता. नवीन कोड मागा."},
    "phone_shared": {"en": "More than one account gave this mobile number. Log in with your email instead.",
                     "hi": "यह मोबाइल नंबर एक से ज़्यादा खातों में दिया गया है। इसकी जगह अपने ईमेल से लॉग इन करें।",
                     "mr": "हा मोबाइल नंबर एकापेक्षा जास्त खात्यांत दिलेला आहे. त्याऐवजी तुमच्या ईमेलने लॉग इन करा."},
    "no_phone_to_prove": {"en": "There is no mobile number waiting to be confirmed on this account.",
                          "hi": "इस खाते में पुष्टि के लिए कोई मोबाइल नंबर बाकी नहीं है।",
                          "mr": "या खात्यात पडताळणीसाठी कोणताही मोबाइल नंबर बाकी नाही."},
    "sms_off": {"en": "This server cannot send SMS yet, so the number cannot be confirmed now.",
                "hi": "यह सर्वर अभी SMS नहीं भेज सकता, इसलिए नंबर की पुष्टि अभी नहीं हो सकती।",
                "mr": "हा सर्व्हर अजून SMS पाठवू शकत नाही, त्यामुळे नंबरची पडताळणी आत्ता होऊ शकत नाही."},
    "phone_code_other": {"en": "This code was for a different mobile number. Ask for a new code.",
                         "hi": "यह कोड किसी दूसरे मोबाइल नंबर के लिए था। नया कोड माँगें।",
                         "mr": "हा कोड दुसऱ्या मोबाइल नंबरसाठी होता. नवीन कोड मागा."},
    "email_code_other": {"en": "This code was for a different email address. Ask for a new code.",
                         "hi": "यह कोड किसी दूसरे ईमेल पते के लिए था। नया कोड माँगें।",
                         "mr": "हा कोड दुसऱ्या ईमेल पत्त्यासाठी होता. नवीन कोड मागा."},
    "declaration": {"en": "Please confirm the undertaking before continuing.",
                    "hi": "जारी रखने से पहले कृपया घोषणा की पुष्टि करें।",
                    "mr": "पुढे जाण्यापूर्वी कृपया घोषणापत्राला संमती द्या."},
    "not_a_person": {"en": "Please complete the check above and try again.",
                     "hi": "कृपया ऊपर दी गई जाँच पूरी करें और फिर कोशिश करें।",
                     "mr": "कृपया वरील तपासणी पूर्ण करा आणि पुन्हा प्रयत्न करा."},
    "consent": {"en": "Please agree to how your data is used.", "hi": "कृपया अपने डेटा के उपयोग के लिए सहमति दें।",
                "mr": "कृपया माहितीच्या वापराला संमती द्या."},
    "districts_are_granted": {
        "en": "The district office adds a district to an officer's patch: {items}. You can drop one here.",
        "hi": "किसी अधिकारी के क्षेत्र में ज़िला जोड़ना ज़िला कार्यालय का काम है: {items}। यहाँ आप ज़िला हटा सकते हैं।",
        "mr": "अधिकाऱ्याच्या कार्यक्षेत्रात जिल्हा जोडणे हे जिल्हा कार्यालयाचे काम आहे: {items}. इथे तुम्ही जिल्हा काढू शकता.",
    },
    "pick_lists": {"en": "Please choose from the lists: {items}", "hi": "कृपया सूची में से चुनें: {items}",
                   "mr": "कृपया यादीतून निवडा: {items}"},
    "bad_district": {"en": "Please choose your district from the list, or type its name in letters.",
                     "hi": "कृपया सूची से अपना ज़िला चुनें, या उसका नाम अक्षरों में लिखें।",
                     "mr": "कृपया यादीतून तुमचा जिल्हा निवडा, किंवा त्याचे नाव अक्षरांत लिहा."},
    "bad_name": names.BAD_NAME,
    "bad_village": names.BAD_VILLAGE,
    "bad_variety": names.BAD_VARIETY,
    "no_place": {"en": "We could not find that place. Allow location while you are in the field, or check the "
                       "district and village spelling.",
                 "hi": "यह जगह नहीं मिली। खेत में रहते हुए स्थान की अनुमति दें, या देख लें कि ज़िले और गाँव का "
                       "नाम सही लिखा है।",
                 "mr": "ही जागा सापडली नाही. शेतात असताना स्थानाची परवानगी द्या, किंवा जिल्ह्याच्या व गावाच्या "
                       "नावाचे स्पेलिंग तपासा."},
}
LANG_NAMES = {"en": "English", "hi": "हिन्दी", "mr": "मराठी", "bn": "বাংলা", "ta": "தமிழ்", "te": "తెలుగు",
              "kn": "ಕನ್ನಡ", "ml": "മലയാളം", "gu": "ગુજરાતી", "pa": "ਪੰਜਾਬੀ"}


def _say(key: str, lang: str, **kw) -> str:
    return tr(MESSAGES[key], lang if lang in LANGS else "en").format(**kw)


def _check_name(name: str, lang: str) -> None:
    if not names.is_person(name):
        raise HTTPException(422, _say("bad_name", lang))


def _check_place(lang: str, *places: str | None) -> None:
    """The village and the taluka, each only when there is one."""
    if any(p and p.strip() and not names.is_village(p) for p in places):
        raise HTTPException(422, _say("bad_village", lang))


def _check_variety(lang: str, *varieties: str | None) -> None:
    if any(v and v.strip() and not names.is_variety(v) for v in varieties):
        raise HTTPException(422, _say("bad_variety", lang))


def _districts() -> list[str]:
    return sorted(services.rainfall_normals()["district_to_subdivision"])


def _official_districts() -> set[str]:
    """Every district the Government publishes — which is the list the sign-up
    form itself offers, from the same file.

    An officer's districts used to be checked against `_districts()` above:
    that is the IMD rainfall map, 36 Maharashtra districts, and it is the right
    list for reading a monsoon normal and the wrong one for saying where a
    person works. So an officer at KVK Kapurthala picked Hoshiarpur and
    Kapurthala out of the form's own list and was told to choose from the list
    — with no way forward, because the form was already right.
    """
    return {d["name"] for v in geo.places().values() for d in v["districts"]}


@router.get("/options")
def options(lang: str = "en", kb: KB = Depends(get_kb)):
    return {
        "districts": _districts(),
        "crops": [{"id": c, "name": tr(v["names"], lang)} for c, v in kb.crops.items()],
        "languages": [{"code": c, "name": LANG_NAMES[c]} for c in LANGS],
        "irrigation": list(Irrigation.__args__),
        "salutations": [{"id": k, "name": v} for k, v in SALUTATIONS.items()],
        "designations": [{"id": k, "name": v} for k, v in DESIGNATIONS.items()],
        "departments": [{"id": k, "name": v} for k, v in DEPARTMENTS.items()],
        "qualifications": [{"id": k, "name": v, "group": next((g for g, ids in QUALIFICATION_GROUPS.items()
                                                               if k in ids), None)}
                           for k, v in QUALIFICATIONS.items()],
        "specialities": [{"id": k, "name": v} for k, v in SPECIALITIES.items()],
        # `channel` is where a farmer's code goes; `sms` tells the sign-up form
        # whether a mobile number alone is enough, or an email is still needed.
        "otp": {"digits": config.OTP_DIGITS, "minutes": config.OTP_TTL_MINUTES,
                "channel": "sms" if sms.enabled("otp") else config.OTP_CHANNEL, "sms": sms.enabled("otp")},
        "demo_login": config.DEMO_LOGIN,
        # The widget's public half. Absent means no box is shown at all.
        "turnstile_sitekey": config.TURNSTILE_SITEKEY if turnstile.configured() else None,
    }


# --------------------------------------------------------------------------
# Identifiers
# --------------------------------------------------------------------------

def _email(raw: str | None, lang: str) -> str:
    e = auth.normalise_email(raw or "")
    if e is None:
        raise HTTPException(422, _say("bad_email", lang))
    return e


def _optional_email(raw: str | None, lang: str) -> str | None:
    """An email a farmer may leave out. Left blank is fine; typed wrong is not."""
    return _email(raw, lang) if (raw or "").strip() else None


def _phone(raw: str | None, lang: str) -> str:
    p = auth.normalise_phone(raw or "")
    if p is None:
        raise HTTPException(422, _say("bad_phone", lang))
    return p


def _by(db: Session, col, value: str) -> User | None:
    return db.scalar(select(User).where(col == value))


def _lookup(db: Session, identifier: str, lang: str) -> User | None:
    """A login identifier: a mobile number or an email.

    A number someone has proved is theirs is found first. Failing that, a
    number still waiting for proof (User.pending_phone) finds the one account
    that typed it; the code then goes to that account's email, which is what
    that account was proved by. Unproved numbers are not unique, so when more
    than one account typed the same one the number says nothing about who is
    asking, and the farmer is sent to their email instead."""
    if "@" in identifier:
        return _by(db, User.email, _email(identifier, lang))
    phone = _phone(identifier, lang)
    user = _by(db, User.phone, phone)
    if user is not None:
        return user
    waiting = list(db.scalars(select(User).where(User.pending_phone == phone).limit(2)).all())
    if len(waiting) > 1:
        raise HTTPException(409, _say("phone_shared", lang))
    return waiting[0] if waiting else None


def _taken(db: Session, email: str | None, phone: str) -> str | None:
    """Which identifier is already on an account, if either is.

    Only a proved number counts. One typed at an email sign-up proves nothing
    about who holds it, and letting it count let anyone register a stranger's
    number and lock that person out of signing up with it — and made /check a
    way to ask whether a number uses AnnRakshak."""
    if email and _by(db, User.email, email):
        return "email"
    if _by(db, User.phone, phone):
        return "phone"
    return None


def _unused(db: Session, email: str | None, phone: str, lang: str) -> None:
    """The last word on a duplicate, held at the moment the account is made.

    The sign-up form asks /check first so it can object on the step that owns
    the field, but two sign-ups can still race between that answer and this
    one, so the guard stays here as well. The detail names the field, because
    an identifier typed on the first step is otherwise reported four steps
    later with nothing to point at.
    """
    field = _taken(db, email, phone)
    if field:
        raise HTTPException(409, {"message": _say(f"{field}_taken", lang), "field": field})


# --------------------------------------------------------------------------
# One-time codes — by SMS to a farmer's mobile, else by email
# --------------------------------------------------------------------------

class OtpIn(BaseModel):
    role: Role
    purpose: Literal["signup", "login"]
    email: str | None = Field(default=None, max_length=200)
    """Sign-up: an officer's code goes here. A farmer's is optional, and is
    where their code goes only when SMS cannot carry it."""
    phone: str | None = Field(default=None, max_length=20)
    """Sign-up: a farmer's code goes here by SMS when SMS is configured; for
    everyone it is checked for an existing account now and saved at sign-up."""
    identifier: str | None = Field(default=None, max_length=200)
    """Login: the mobile number or email on the account."""
    turnstile_token: str | None = Field(default=None, max_length=2048)
    """What the Cloudflare widget hands back. Checked here because this is the
    call that spends money and reaches a real inbox."""
    device: str | None = Field(default=None, max_length=64)
    """An officer's browser, as FingerprintJS names it (app.browsers)."""
    lang: str = "en"


class CheckIn(BaseModel):
    email: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=20)
    turnstile_token: str | None = Field(default=None, max_length=2048)
    lang: str = "en"


@router.post("/check")
def check_identifiers(body: CheckIn, request: Request, db: Session = Depends(get_db)):
    """Is this email or mobile number free? Asked as a sign-up leaves the step
    that collects them.

    Before this, the only check ran inside /otp, on the last step: a number
    typed on step one came back rejected on step four, naming a field that was
    no longer on screen.

    The answer says whether a number holds an account, so it is behind the
    same "are you a person" box as /otp: without it, a phone book run through
    here at the per-address rate was a list of who uses AnnRakshak. Where the
    box is switched on, the form skips this early check (a box's token is good
    for one request, and /otp needs it) and the duplicate is reported when the
    code is asked for, against the step that holds the field.
    """
    # Per address, and generous: farmers on one mobile network share one.
    limit(f"check:ip:{client_ip(request)}", 40, 900)
    lang = body.lang if body.lang in LANGS else "en"
    passed, _why = turnstile.verify(body.turnstile_token, remote_address(request))
    if not passed:
        raise HTTPException(403, _say("not_a_person", lang))
    field = _taken(db, _optional_email(body.email, lang), _phone(body.phone, lang))
    return {"free": field is None, "field": field,
            "message": _say(f"{field}_taken", lang) if field else None}


def _send_code(db: Session, *, channel: str, dest: str, purpose: str, role: str, lang: str,
               request: Request, response: Response):
    """Issue one code and send it by one channel. The challenge on success;
    None when the send failed, with the challenge taken back so that a code
    nobody received is not the one the next screen checks against.

    One request at a time for one number or address (auth.take_turn), up to the
    moment the new code is saved. The message goes out after that, so a slow
    mail server holds up nobody else.

    A code sent here moments ago and still unused is handed back rather than
    refused (see auth.pending_otp), before the rate limit: a second tap is not
    a second message — from the device that asked; anyone else waits."""
    holder = request.cookies.get(auth.OTP_HOLDER_COOKIE)
    auth.take_turn(db, dest)
    held = auth.pending_otp(db, dest=dest, purpose=purpose, role=role, holder=holder)
    if held is not None:
        db.commit()
        return held
    known = request.cookies.get(auth.KNOWN_DEVICE_COOKIE)
    # Five codes a quarter hour for one number, whoever asks -- so a stranger
    # asking five times left its owner without one for the rest of it. A
    # browser the owner has signed in on before has five of its own.
    limit(f"otp:dest:{dest}{':known' if auth.known_device(db, dest, known) else ''}", 5, 900)
    holder = auth.new_holder(holder)
    ch, code = auth.issue_otp(db, channel=channel, dest=dest, purpose=purpose, role=role, holder=holder,
                              ip=place(request), lang=lang, known=known)
    db.commit()
    auth.hold_otp(response, holder)
    if channel == "sms":
        sms_lang = sms.template_lang("otp", lang)
        text, variables = sms.message(sms.otp_text(code, config.OTP_TTL_MINUTES, sms_lang), "otp", sms_lang,
                                      {"otp": code, "mins": config.OTP_TTL_MINUTES})
        status, err = sms.send(dest, text, kind="otp", variables=variables, template="otp", lang=sms_lang)
    else:
        subject, text, html = mailer.otp_message(code, purpose, config.OTP_TTL_MINUTES, lang)
        status, err = mailer.send(dest, subject, text, html)
    ok = status in ("sent", "outbox")
    if ok:
        auth.end_earlier(db, ch)
    else:
        db.delete(ch)
    if channel == "sms":
        # Never the code, never the number: what an office needs to answer
        # "I never got it" is when, how, and what the provider said.
        sms.record(db, number=dest, direction="out", kind="otp", status=status, error=err)
    db.commit()
    return ch if ok else None


@router.post("/otp")
def request_otp(body: OtpIn, request: Request, response: Response, db: Session = Depends(get_db)):
    # The guard that matters is per destination (_send_code), with the widget
    # and the daily wrong-code count behind it. This one only stops a single
    # address spraying codes, and is set for a mobile network's shared address.
    limit(f"otp:ip:{client_ip(request)}", 60, 900)
    # One browser asking for officer codes again and again is held back even
    # when it changes network, which the per-address limit alone cannot see.
    dev = browsers.device_hash(body.device) if body.role == "expert" else None
    if dev:
        limit(f"otp:dev:{dev}", 10, 900)
    lang = body.lang if body.lang in LANGS else "en"
    # Both sign-up and login start here, so one check covers both screens.
    passed, why = turnstile.verify(body.turnstile_token, remote_address(request))
    if not passed:
        raise HTTPException(403, _say("not_a_person", lang))
    # Where the code may go, best first. A farmer's mobile number goes by SMS
    # when SMS can carry it; an email, when there is one, is the way in when
    # SMS is off or the message did not go.
    routes: list[tuple[str, str]] = []
    if body.purpose == "signup":
        phone = _phone(body.phone, lang)
        email = _email(body.email, lang) if body.role == "expert" else _optional_email(body.email, lang)
        _unused(db, email, phone, lang)
        if body.role == "farmer" and sms.enabled("otp"):
            routes.append(("sms", phone))
        if email:
            routes.append(("email", email))
        if not routes:
            raise HTTPException(422, _say("need_email", lang))
    else:
        identifier = body.identifier or ""
        user = _lookup(db, identifier, lang)
        # One answer for "nobody" and "somebody of the other kind". Naming the
        # role told anyone with a phone book which numbers belong to district
        # officers; the person who simply tapped the wrong tab is told to try
        # the other one, which is all they needed.
        if user is None or user.role != body.role:
            raise HTTPException(404, _say("no_account", lang))
        if "@" not in identifier and user.role == "farmer" and user.phone and sms.enabled("otp"):
            routes.append(("sms", user.phone))
        if user.email:
            routes.append(("email", user.email))
        if not routes:
            raise HTTPException(409, _say("no_email", lang))
    ch = None
    for channel, dest in routes:
        ch = _send_code(db, channel=channel, dest=dest, purpose=body.purpose, role=body.role, lang=lang,
                        request=request, response=response)
        if ch is not None:
            break
    if ch is None:
        raise HTTPException(502, _say("sms_failed" if routes[-1][0] == "sms" else "mail_failed", lang))
    return {"challenge_id": ch.public_id, "channel": ch.channel, "sent_to": auth.mask(ch.channel, ch.destination),
            "expires_in": auth.expires_in(ch), "resend_in": auth.resend_in(ch),
            "digits": config.OTP_DIGITS}


def _check(db: Session, request: Request, body, purpose: str, lang: str):
    """The code typed, checked as coming from this browser and this address
    (when the address tells one device from another: limits.place)."""
    return auth.check_otp(db, body.challenge_id, body.code, purpose=purpose, lang=lang,
                          holder=request.cookies.get(auth.OTP_HOLDER_COOKIE), ip=place(request),
                          known=request.cookies.get(auth.KNOWN_DEVICE_COOKIE))


def _signed_in_here(db: Session, user: User, request: Request, response: Response, *, via: str = "code") -> None:
    """A session for a sign-in just proved, by a code or by a trusted browser
    (via="device"), on a browser the account now knows (auth.remember_device)."""
    auth.start_session(db, user, response, request.headers.get("user-agent"), via=via)
    auth.remember_device(db, user, request.cookies.get(auth.KNOWN_DEVICE_COOKIE), response)


def _verified(db: Session, request: Request, body, purpose: str, role: str):
    lang = body.lang if body.lang in LANGS else "en"
    ch = _check(db, request, body, purpose, lang)
    if ch.role != role:
        raise HTTPException(400, _say("other_code", lang))
    return ch


# --------------------------------------------------------------------------
# Sign-up
# --------------------------------------------------------------------------

class FirstFarm(BaseModel):
    crop: str
    variety: str | None = Field(default=None, max_length=80)
    sowing_date: Annotated[date, AfterValidator(services.sowing_not_in_future)]
    date_basis: Literal["sown", "transplanted"] = "sown"
    """What sowing_date means. Rice is transplanted about three weeks after the
    nursery is sown, so a rice farm must say which date this is; for every other
    crop here there is only one date and it is the sowing."""
    area_acres: float = Field(gt=0, le=1000)
    irrigation: Irrigation
    soil_ph: float | None = Field(default=None, ge=3, le=11)
    """From the Soil Health Card, if the farmer has one."""


class FarmerSignup(BaseModel):
    challenge_id: str
    code: str = Field(min_length=4, max_length=8)
    name: str = Field(min_length=2, max_length=120)
    phone: str = Field(max_length=20)
    email: str | None = Field(default=None, max_length=200)
    """Optional when the code came by SMS: kept for email alerts and as a way
    in. When the code came by email, the address it went to is the one saved
    and this is ignored."""
    lang: str = "en"
    state: str | None = Field(default=None, max_length=60)
    district: str = Field(min_length=2, max_length=60)
    """Any district in India (the Government's LGD list, or one typed in)."""
    taluka: str | None = Field(default=None, max_length=80)
    village: str = Field(min_length=2, max_length=80)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    """The phone's GPS at the field. Left out when the farmer refused location:
    the server then looks the place up, because everything the app says is read
    at a point."""
    location_from_gps: bool = False
    """True when the farmer allowed location while standing in the field. The
    app keeps asking until it is, because the weather, the spray window and the
    outbreak radius are all read at this spot."""
    total_land_acres: float | None = Field(default=None, gt=0, le=10000)
    farms: list[FirstFarm] = Field(min_length=1, max_length=6)
    """A farmer usually sows more than one crop — rice on one plot, cotton on
    another. Each is its own field, with its own stage, risks and advice."""
    consent: bool


class ExpertSignup(BaseModel):
    """What an officer gives before they may read a farmer's case.

    It is more than a farmer is asked for, deliberately. A farmer is asked the
    least that lets the app help them; an officer is asking for access to other
    people's fields, photographs and phone numbers, and a district office has
    to be able to check who they are before granting it. Everything here is
    something a state department or KVK portal already asks."""

    challenge_id: str
    code: str = Field(min_length=4, max_length=8)
    name: str = Field(min_length=2, max_length=120)
    salutation: str | None = None
    phone: str = Field(max_length=20)

    # The post
    designation: str
    department: str
    organisation: str = Field(min_length=2, max_length=160)
    employee_id: str = Field(min_length=2, max_length=60)
    joined_service_on: date | None = None
    posted_since: date | None = None

    # The office, so there is somewhere to write to and somewhere to ring
    office_address: str = Field(min_length=4, max_length=240)
    block: str | None = Field(default=None, max_length=80)
    state: str = Field(min_length=2, max_length=60)
    pincode: str = Field(pattern=r"^[1-9][0-9]{5}$")
    office_phone: str | None = Field(default=None, max_length=20)

    # Who can vouch for them. This is what verification actually rests on.
    reporting_name: str = Field(min_length=2, max_length=120)
    reporting_designation: str = Field(min_length=2, max_length=60)
    reporting_contact: str = Field(min_length=5, max_length=120)

    qualification: str
    qualification_other: str | None = Field(default=None, max_length=120)
    experience_years: int = Field(ge=0, le=60)
    # A whole state is a fair answer, and Uttar Pradesh has 75 districts.
    districts: list[str] = Field(min_length=1, max_length=100)
    crops: list[str] = Field(min_length=1)
    specialities: list[str] = Field(min_length=1)
    speciality_other: str | None = Field(default=None, max_length=120)
    languages: list[str] = Field(min_length=1)
    device: str | None = Field(default=None, max_length=64)
    """The browser, as FingerprintJS names it (app.browsers)."""
    declaration: bool
    """They put their name to it: the details are true, and farmers' data is
    handled under their office's rules."""
    lang: str = "en"


def _untitled(name: str, salutation: str | None) -> str:
    """The name without the title they also picked: "Dr." and "Dr. S. Kale"
    would greet them as Dr. Dr. S. Kale."""
    name, title = name.strip(), SALUTATIONS.get(salutation or "", "")
    if title and name.lower().startswith(title.lower() + " "):
        return name[len(title):].strip()
    return name


def _designation_name(designation: str | None) -> str | None:
    """The post as a person reads it. A designation saved before the list was
    settled is titled rather than left blank, so an older profile still names
    its holder's post instead of showing a gap."""
    if not designation:
        return None
    return DESIGNATIONS.get(designation) or designation.replace("_", " ").capitalize()


def _me(db: Session, user: User) -> dict:
    out = {"id": user.id, "role": user.role, "name": user.name, "phone": user.phone, "email": user.email,
           "pending_email": user.pending_email, "pending_phone": user.pending_phone,
           "lang": user.lang, "is_demo": user.is_demo, "email_pref": user.email_pref or "warnings",
           "created_at": user.created_at.isoformat() if user.created_at else None}
    if user.role == "farmer":
        # What the farmer chose, or what they get without choosing; and whether
        # this server can send SMS at all, so a screen offers the switch only
        # where it does something.
        out["sms_pref"] = user.sms_pref or notify.default_sms_pref(user.email)
        out["sms_available"] = sms.enabled("warning")
        p = db.get(FarmerProfile, user.id)
        out["profile"] = {"state": p.state, "district": p.district, "taluka": p.taluka, "village": p.village,
                          "total_land_acres": p.total_land_acres} if p else None
        out["farm_ids"] = sorted(auth.farm_ids_for(db, user) or [])
    else:
        p = db.get(ExpertProfile, user.id)
        # `supervisor` travels with the profile so a screen can show the actions
        # this desk may actually take. Without it the console offered every
        # officer the supervisor-only buttons and let the server refuse them.
        out["profile"] = {"salutation": p.salutation, "salutation_name": SALUTATIONS.get(p.salutation or ""),
                          "designation": p.designation, "designation_name": _designation_name(p.designation),
                          "organisation": p.organisation, "districts": p.districts,
                          # The states those districts sit in. The console says
                          # where it is watching, and it used to say Maharashtra
                          # to an officer in Punjab.
                          "states": geo.states_of(p.districts), "crops": p.crops,
                          "specialities": p.specialities, "languages": p.languages, "verified": p.verified,
                          "supervisor": p.supervisor, "experience_years": p.experience_years,
                          "employee_id": p.employee_id, "qualification": p.qualification,
                          "qualification_name": p.qualification_other or QUALIFICATIONS.get(p.qualification),
                          "speciality_other": p.speciality_other,
                          "department": p.department, "office_address": p.office_address,
                          "block": p.block, "state": p.state, "pincode": p.pincode,
                          "office_phone": p.office_phone,
                          "joined_service_on": p.joined_service_on.isoformat() if p.joined_service_on else None,
                          "posted_since": p.posted_since.isoformat() if p.posted_since else None,
                          "reporting_name": p.reporting_name,
                          "reporting_designation": p.reporting_designation,
                          "reporting_contact": p.reporting_contact} if p else None
    return out


def _place_on_map(db: Session, ch, state: str | None, district: str | None, village: str,
                  lang: str) -> tuple[float, float]:
    """Where the typed place is, asked outside only once the code has proved
    who is asking, and counted against the number or address it proved.

    It used to be asked first, so a stranger posting sign-ups with made-up
    codes spent the whole server's lookups and farmers got none. The code is
    saved as used before going out, so that nothing is held while a geocoder
    is slow; when the place is not found the farmer stands in the field or
    corrects the name, and types the same code again."""
    db.commit()
    at = geo.locate(state, district, village, asker=f"code:{ch.id}")
    if at is None:
        auth.give_back(db, ch)
        raise HTTPException(422, _say("no_place", lang))
    return at["lat"], at["lon"]


@router.post("/signup/farmer", status_code=201)
def signup_farmer(body: FarmerSignup, request: Request, response: Response, db: Session = Depends(get_db),
                  kb: KB = Depends(get_kb)):
    if body.lang not in LANGS:
        raise HTTPException(422, "unknown language")
    if not body.consent:
        raise HTTPException(422, _say("consent", body.lang))
    bad = [f.crop for f in body.farms if f.crop not in kb.crops]
    if bad:
        raise HTTPException(422, _say("pick_lists", body.lang, items=", ".join(bad)))
    _check_name(body.name, body.lang)
    _check_place(body.lang, body.village, body.taluka)
    _check_variety(body.lang, *(f.variety for f in body.farms))
    place = geo.checked_district(body.state, body.district)
    if place is None:
        raise HTTPException(422, _say("bad_district", body.lang))
    state, district = place
    phone = _phone(body.phone, body.lang)
    given_email = _optional_email(body.email, body.lang)
    ch = _verified(db, request, body, "signup", "farmer")
    if ch.channel == "sms":
        # The code proved this number. A different one in the form would be an
        # account on a phone nobody has shown they hold.
        if ch.destination != phone:
            raise HTTPException(400, _say("code_other_phone", body.lang))
        # The code proved the phone, not the email typed beside it. That one
        # waits, unused, until a code sent there comes back (/me/email).
        email, pending = None, given_email
        proved, pending_phone = phone, None
    else:
        # The code proved the email. The number typed beside it waits in the
        # same way, until a text sent to it comes back (/me/phone): until then
        # no SMS goes to it and no field's alerts are tied to it.
        email, pending = ch.destination, None
        proved, pending_phone = None, phone
    _unused(db, email, phone, body.lang)
    lat, lon = body.lat, body.lon
    if lat is None or lon is None:  # location refused: look the place up instead
        lat, lon = _place_on_map(db, ch, state, district, body.village, body.lang)
        _unused(db, email, phone, body.lang)   # the look-up took long enough for somebody else to finish
    name, village, taluka = body.name.strip(), body.village.strip(), (body.taluka or "").strip() or None
    user = User(role="farmer", name=name, phone=proved, pending_phone=pending_phone, email=email,
                pending_email=pending, lang=body.lang)
    db.add(user)
    db.flush()
    if proved:
        _release_claims(db, user, proved)
    db.add(FarmerProfile(user_id=user.id, state=state, district=district, taluka=taluka, village=village,
                         total_land_acres=body.total_land_acres, consent_at=auth.now()))
    for f in body.farms:  # one row per plot: each has its own crop stage, risks and advice
        db.add(Farm(user_id=user.id, farmer_name=name, phone=proved, email=email, lang=body.lang,
                    crop=f.crop, variety=(f.variety or "").strip() or None, sowing_date=f.sowing_date,
                    date_basis=f.date_basis,
                    state=state, district=district, taluka=taluka, village=village, lat=lat, lon=lon,
                    area_acres=f.area_acres, irrigation=f.irrigation, soil_ph=f.soil_ph,
                    location_source="gps" if body.location_from_gps else "district",
                    soil_ph_on=clock.today() if f.soil_ph is not None else None))
    _signed_in_here(db, user, request, response)
    db.commit()
    return _me(db, user)


@router.post("/signup/expert", status_code=201)
def signup_expert(body: ExpertSignup, request: Request, response: Response, db: Session = Depends(get_db),
                  kb: KB = Depends(get_kb)):
    lang = body.lang if body.lang in LANGS else "en"
    districts = _official_districts()
    if not body.declaration:
        raise HTTPException(422, _say("declaration", lang))
    _check_name(body.name, lang)
    bad = [x for x, allowed in ((body.designation, DESIGNATIONS), (body.department, DEPARTMENTS),
                                (body.qualification, QUALIFICATIONS)) if x not in allowed] \
        + [d for d in body.districts if d not in districts] + [c for c in body.crops if c not in kb.crops] \
        + [s for s in body.specialities if s not in SPECIALITIES] + [x for x in body.languages if x not in LANGS]
    if body.salutation is not None and body.salutation not in SALUTATIONS:
        bad.append(body.salutation)
    if bad:
        raise HTTPException(422, _say("pick_lists", lang, items=", ".join(bad[:5])))
    # "Other" means the officer typed their own; a blank one says nothing a
    # district office could check.
    q_other = (body.qualification_other or "").strip() or None
    s_other = (body.speciality_other or "").strip() or None
    if body.qualification == "other" and not q_other:
        raise HTTPException(422, _say("pick_lists", lang, items="qualification_other"))
    if "other" in body.specialities and not s_other:
        raise HTTPException(422, _say("pick_lists", lang, items="speciality_other"))
    phone = _phone(body.phone, lang)
    ch = _verified(db, request, body, "signup", "expert")
    # Officer accounts can open farmers' cases: one browser making many of
    # them in a day is held back whatever network it is on. After the code, so
    # that a mistyped one is not counted as an account.
    dev = browsers.device_hash(body.device)
    if dev:
        limit(f"signup:expert:dev:{dev}", 3, 86400)
    if ch.channel != "email":  # an officer's account is their checked work email; codes never go by SMS
        raise HTTPException(400, _say("other_code", lang))
    _unused(db, ch.destination, phone, lang)
    # The code went to the work email, so the number is only what was typed:
    # it waits like a farmer's does, and blocks nobody.
    user = User(role="expert", name=_untitled(body.name, body.salutation), email=ch.destination, pending_phone=phone,
                lang=body.lang if body.lang in LANGS else "en")
    db.add(user)
    db.flush()
    state, _ = geo.match_district(body.state, body.districts[0])
    db.add(ExpertProfile(user_id=user.id, salutation=body.salutation,
                         designation=body.designation, organisation=body.organisation.strip(),
                         employee_id=body.employee_id.strip(), qualification=body.qualification,
                         qualification_other=q_other if body.qualification == "other" else None,
                         speciality_other=s_other if "other" in body.specialities else None,
                         experience_years=body.experience_years, districts=sorted(set(body.districts)),
                         crops=sorted(set(body.crops)), specialities=sorted(set(body.specialities)),
                         languages=sorted(set(body.languages)), verified=config.EXPERT_AUTO_VERIFY,
                         # The office, so a district has somewhere to write and
                         # somewhere to ring, and the person who can vouch for
                         # them — which is what verification actually rests on.
                         department=body.department, office_address=body.office_address.strip(),
                         block=(body.block or "").strip() or None, state=state or body.state.strip(),
                         pincode=body.pincode, office_phone=(body.office_phone or "").strip() or None,
                         joined_service_on=body.joined_service_on, posted_since=body.posted_since,
                         reporting_name=body.reporting_name.strip(),
                         reporting_designation=body.reporting_designation.strip(),
                         reporting_contact=body.reporting_contact.strip(),
                         declared_at=auth.now(),
                         # The post is a claim, not the rank. Verifying a
                         # colleague, routing a district's backlog and moving
                         # another desk's cases are the three things a
                         # supervisor may do, and an account that picked
                         # "Agriculture officer" out of this dropdown held all
                         # three from its first minute -- which is the same as
                         # nobody granting them. The claim stays on the record
                         # in `designation`, where the district office reads it
                         # on the pending list, rings the reporting officer and
                         # grants the rank itself. A demo build trusts the form,
                         # exactly as it does for `verified` above, so a laptop
                         # and a judge's walkthrough still have a supervisor
                         # without anybody around to appoint one.
                         supervisor=(config.EXPERT_AUTO_VERIFY
                                     and body.designation in SUPERVISOR_DESIGNATIONS)))
    _signed_in_here(db, user, request, response)
    browsers.remember(db, user, body.device, request.headers.get("user-agent"))  # the first: known from now on
    db.commit()
    return _me(db, user)


# --------------------------------------------------------------------------
# Login, demo, me, logout
# --------------------------------------------------------------------------

class LoginIn(BaseModel):
    challenge_id: str
    code: str = Field(min_length=4, max_length=8)
    role: Role
    device: str | None = Field(default=None, max_length=64)
    lang: str = "en"


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ch = _verified(db, request, body, "login", body.role)
    # The account is found by what the code was sent to: the number for an SMS,
    # the address for an email.
    user = _by(db, User.phone if ch.channel == "sms" else User.email, ch.destination)
    if user is None or user.role != ch.role:
        raise HTTPException(404, _say("no_account", body.lang))
    _signed_in_here(db, user, request, response)
    ua = request.headers.get("user-agent")
    new_device = user.role == "expert" and browsers.remember(db, user, body.device, ua)
    db.commit()
    if new_device and user.email:
        _tell_new_device(user, ua)
    return _me(db, user)


def _tell_new_device(user: User, user_agent: str | None) -> None:
    """Email an officer whose account was opened from a browser it has not
    used before. Sign-in has already happened: this is a warning, not a gate,
    and a mail server that is down must not undo it."""
    try:
        lang = user.lang if user.lang in LANGS else "en"
        when = auth.now().strftime("%d %b %Y, %H:%M")
        subject, text, html = mailer.new_device_message(when, browsers.describe(user_agent), lang)
        mailer.send(user.email, subject, text, html)
    except Exception:  # noqa: BLE001
        log.exception("new-device email to user %s failed", user.id)


class DeviceIn(BaseModel):
    device: str | None = Field(default=None, max_length=64)
    role: Role | None = None
    lang: str = "en"


def _who(user: User) -> str | None:
    """Whose account a trusted browser opens, masked: a farmer's number (most
    have no email), an officer's work email."""
    if user.role == "farmer" and user.phone:
        return auth.mask("sms", user.phone)
    return browsers.masked(user.email)


@router.post("/device/check")
def device_check(body: DeviceIn, request: Request, db: Session = Depends(get_db)):
    """Whether this browser may sign in with one tap, and whose account it is
    (masked), so the login screen can offer it. The screen sends the tab it is
    on, so the farmer tab offers only a farmer's account."""
    limit(f"device:check:ip:{client_ip(request)}", 120, 900)
    hit = browsers.trusted(db, request.cookies.get(browsers.TRUST_COOKIE), body.device, body.role)
    if hit is None:
        return {"available": False}
    user, _ = hit
    return {"available": True, "name": user.name.split()[0] if user.name else None,
            "email": browsers.masked(user.email), "who": _who(user)}


@router.post("/device/login")
def device_login(body: DeviceIn, request: Request, response: Response, db: Session = Depends(get_db)):
    """One-tap sign-in on a browser trusted after a code, for a farmer or an
    officer. Refused unless the cookie's secret and this browser's fingerprint
    both match; the one-time code is always there instead."""
    # Set for a mobile network's shared address, as for codes: what guards this
    # door is a random secret in a cookie, not the count.
    limit(f"device:login:ip:{client_ip(request)}", 60, 900)
    hit = browsers.trusted(db, request.cookies.get(browsers.TRUST_COOKIE), body.device, body.role)
    if hit is None:
        raise HTTPException(401, _say("device_unknown", body.lang))
    user, row = hit
    _signed_in_here(db, user, request, response, via="device")
    row.last_seen_at = auth.now()
    browsers.rotate(row, response)
    db.commit()
    return _me(db, user)


@router.post("/device/trust")
def device_trust(body: DeviceIn, request: Request, response: Response, db: Session = Depends(get_db)):
    """After signing in with a code: let this browser sign in with one tap
    for the next 30 days. Either role, and only when asked: nothing is
    trusted, or recorded for a farmer, without the tick."""
    me = auth.signed_in(request, db)
    if me is None:
        raise HTTPException(401, "sign in first")
    # Trust is granted by a code, never by trust. Only a session that began
    # with a one-time code may grant it — not one tap (a stolen cookie must not
    # renew itself), not a demo, and not a session with no record of how it
    # began (older than this check): those sign in with a code first.
    session = auth.session_of(request, db)
    if session is None or session.via != "code":
        raise HTTPException(403, _say("device_needs_code", body.lang))
    if not browsers.trust(db, me, body.device, request.headers.get("user-agent"), response):
        raise HTTPException(422, _say("device_unreadable", body.lang))
    db.commit()
    return {"trusted": True, "days": browsers.TRUST_DAYS}


@router.post("/devices")
def my_devices(body: DeviceIn, request: Request, db: Session = Depends(get_db)):
    """The account's browsers, for the profile page: which one they are on,
    which may sign them in with one tap and until when, and whether this
    session may trust this browser (only one begun with a code may). An
    officer's lists every browser they signed in from; a farmer's, only the
    ones they chose to trust."""
    me = auth.signed_in(request, db)
    if me is None:
        raise HTTPException(401, "sign in first")
    here = browsers.device_hash(body.device)
    rows = db.scalars(select(KnownDevice).where(KnownDevice.user_id == me.id)
                      .order_by(KnownDevice.last_seen_at.desc())).all()
    now = auth.now()
    session = auth.session_of(request, db)
    return {
        "devices": [{"id": d.id, "browser": browsers.describe(d.user_agent),
                     "first_seen": d.first_seen_at.isoformat(), "last_seen": d.last_seen_at.isoformat(),
                     "trusted_until": d.trusted_until.isoformat() if d.trusted_until and d.trusted_until > now else None,
                     "this": bool(here) and hmac.compare_digest(d.device_hash, here)} for d in rows],
        "recognised": here is not None,
        "can_trust": session is not None and session.via == "code",
        "trust_days": browsers.TRUST_DAYS,
    }


@router.post("/devices/{device_id}/untrust")
def untrust_device(device_id: int, request: Request, response: Response, db: Session = Depends(get_db)):
    """Stop one browser signing this account in with one tap. Their own rows
    only; anyone else's id is the same 404 as one that does not exist."""
    me = auth.signed_in(request, db)
    if me is None:
        raise HTTPException(401, "sign in first")
    row = db.get(KnownDevice, device_id)
    if row is None or row.user_id != me.id:
        raise HTTPException(404, "not found")
    browsers.end_trust(db, row, me)
    db.commit()
    return {"untrusted": True}


@router.post("/device/forget")
def device_forget(request: Request, response: Response, db: Session = Depends(get_db)):
    browsers.forget(db, request.cookies.get(browsers.TRUST_COOKIE), response)
    db.commit()
    return {"forgotten": True}


class DemoIn(BaseModel):
    role: Role


DEMO_OFFICE = {
    "department": "kvk",
    "office_address": "Krishi Vigyan Kendra, Sakoli Road",
    "block": "Sakoli",
    "state": "Maharashtra",
    "pincode": "441802",
    "office_phone": "07184255033",
    "joined_service_on": date(2016, 7, 1),
    "posted_since": date(2022, 4, 1),
    "reporting_name": "Smt. A. Deshmukh",
    "reporting_designation": "District Agriculture Officer",
    "reporting_contact": "dao.bhandara@example.gov.in",
}
"""The rest of a district officer's record, for the demo account. Sign-up asks
all of this now and the officer's own record screen shows it, so a demo that
answers none of it is a page of blanks in front of a judge."""


def _drop_visitors_fields(db: Session, user: User) -> None:
    """Take off the shared demo farmer the fields visitors added while they could.

    A demo account may not add one now (routers/farmer.create_farm). One left
    from before is on the shared account itself, so every later visitor was
    shown it as theirs. The seeded demo fields belong to nobody and are never
    on it. Held, because two visitors pressing the button together would both
    set out to delete the same rows."""
    left = select(Farm).where(Farm.user_id == user.id)
    if db.scalar(left.limit(1)) is None:
        return
    token = cache.hold("demo:visitors-fields", 60)
    if token is None:
        return
    try:
        for farm in db.scalars(left).all():
            services.delete_farm(db, farm)
    finally:
        cache.let_go("demo:visitors-fields", token)


def _restore_demo(db: Session, kb: KB, user: User) -> None:
    """Put the shared demo account back the way it was made.

    A demo session can no longer write to it (_refuse_demo), but one made
    before that rule may still carry a visitor's name, village or half-added
    email, and every later visitor would be greeted with it. The officer's
    record also predates sign-up asking where an officer sits and who vouches
    for them, which left half a page of blanks on its own record screen."""
    user.name = "Demo farmer" if user.role == "farmer" else "Demo expert"
    user.pending_email = None
    if user.role == "farmer":
        _drop_visitors_fields(db, user)
        p = db.get(FarmerProfile, user.id)
        if p is not None:
            p.district, p.village, p.taluka, p.total_land_acres = "Bhandara", "Demo", None, None
        return
    p = db.get(ExpertProfile, user.id)
    if p is None:
        return
    p.organisation, p.experience_years = "Demo KVK", 10
    p.districts, p.crops = _districts(), list(kb.crops)
    p.specialities, p.languages = [x for x in SPECIALITIES if x != "other"], ["en", "hi", "mr"]
    for field, value in DEMO_OFFICE.items():
        setattr(p, field, value)


@router.post("/demo")
def demo(body: DemoIn, request: Request, response: Response, db: Session = Depends(get_db),
         kb: KB = Depends(get_kb)):
    """One tap into the seeded demo farms, or the expert console as a demo KVK
    scientist — for judges and field demos. Off when ANNRAKSHAK_DEMO_LOGIN=off."""
    if not config.DEMO_LOGIN:
        raise HTTPException(404, "demo sign-in is off")
    # Each demo session has its own allowances (limits.caller), so the session
    # itself is what has to be scarce: per address, generous for a room. When
    # the address is only the tunnel's (limits.place), thirty for it was thirty
    # for every judge in the hall, and a demo ends with its tab, so each new tab
    # spent one; the presses are then counted together, against a ceiling sized
    # for a hall rather than a room.
    where = place(request)
    if where is None:
        limit("demo:unplaced", config.DEMO_SIGNINS_UNPLACED, 900)
    else:
        limit(f"demo:ip:{where}", config.DEMO_SIGNINS_PER_ADDRESS, 900)
    email = f"demo-{body.role}@annrakshak.local"
    user = _by(db, User.email, email)
    if user is None:
        user = User(role=body.role, name="Demo farmer" if body.role == "farmer" else "Demo expert",
                    email=email, lang="en", is_demo=True)
        db.add(user)
        db.flush()
        if body.role == "farmer":
            db.add(FarmerProfile(user_id=user.id, district="Bhandara", village="Demo", consent_at=auth.now()))
        else:
            db.add(ExpertProfile(user_id=user.id, designation="kvk_scientist", organisation="Demo KVK",
                                 employee_id="DEMO", qualification="msc_agri", experience_years=10,
                                 districts=_districts(), crops=list(kb.crops), specialities=[x for x in SPECIALITIES if x != "other"],
                                 languages=["en", "hi", "mr"], verified=True, supervisor=True,
                                 **DEMO_OFFICE))
    else:
        _restore_demo(db, kb, user)
    auth.start_session(db, user, response, request.headers.get("user-agent"))
    db.commit()
    return _me(db, user)


class ProfileIn(BaseModel):
    """What a person may change about themselves.

    Not everything on the record: an officer cannot verify themselves, promote
    themselves to supervisor, or rewrite the employee ID and the department the
    district office checked them against. Those are the office's to change, and
    a profile screen that offered them would be offering a way around
    verification."""

    # Either role. The phone and the email are deliberately absent: they are
    # what a sign-in code is sent to, so changing one proves nothing unless a
    # code proves it, and that belongs to the sign-in screen.
    name: str | None = Field(default=None, min_length=2, max_length=120)
    lang: str | None = None
    email_pref: Literal["off", "warnings", "all", "digest"] | None = None
    """One switch for every field this person owns. Deliberately on the
    account: a per-field setting means saying "stop emailing me" once per
    field and still hearing from the rest. The same four choices as the
    Alerts screen, which writes this same switch: offered in one place and
    not the other, 'only the summary' set there was quietly undone here."""
    sms_pref: Literal["off", "warnings"] | None = None
    """A farmer's SMS alerts: warnings, the expert's answer and the follow-up
    question ('warnings'), or none ('off'). On the account for the same reason
    as email_pref. An officer has none: SMS alerts are about a farmer's field."""

    # A farmer: where they are, and how much land they work
    state: str | None = Field(default=None, max_length=60)
    district: str | None = Field(default=None, max_length=60)
    taluka: str | None = Field(default=None, max_length=80)
    village: str | None = Field(default=None, max_length=80)
    total_land_acres: float | None = Field(default=None, ge=0, le=100000)

    # An officer: their post's reach and the office they sit in
    organisation: str | None = Field(default=None, min_length=2, max_length=160)
    experience_years: int | None = Field(default=None, ge=0, le=60)
    districts: list[str] | None = None
    crops: list[str] | None = None
    specialities: list[str] | None = None
    speciality_other: str | None = Field(default=None, max_length=120)
    languages: list[str] | None = None
    office_address: str | None = Field(default=None, max_length=240)
    block: str | None = Field(default=None, max_length=80)
    pincode: str | None = Field(default=None, max_length=6)
    office_phone: str | None = Field(default=None, max_length=20)
    # The reporting line is absent on purpose: it is the evidence the district
    # office verified this person against, and a record you can rewrite is not
    # evidence of anything.


DEMO_MAY_CHANGE = {"lang"}
"""All a demo session may change about the account it shares: the language
the app speaks to it in, which a visitor needs in order to read anything."""


def _refuse_demo(user: User) -> None:
    """The demo accounts are one record shared by every visitor who presses the
    button. A name, a village or an email one visitor typed was shown to the
    next — a judge opened the app to "Hello" and whatever the last person
    wrote — and confirming an email moved the account away from its sign-in
    address, so the next press made a fresh demo and the old one, codes and
    all, went to whoever typed that address. The demo is there to be read; a
    visitor who wants their own details on it registers."""
    if user.is_demo:
        raise HTTPException(403, {"code": "demo_read_only"})


@router.patch("/me/profile")
def update_profile(body: ProfileIn, request: Request, db: Session = Depends(get_db),
                   kb: KB = Depends(get_kb)):
    """Change your own details — the same record for both roles, one door.

    Only the fields actually sent are touched, so a screen may save one line
    without having to send the whole profile back."""
    user = auth.current_user(request, db)
    limit(f"profile:{caller(request)}", max_hits=30, window_s=60)
    if user is None:
        raise HTTPException(401, "not signed in")
    sent = body.model_dump(exclude_unset=True)
    if set(sent) - DEMO_MAY_CHANGE:
        _refuse_demo(user)

    # The form sends every line it shows, so a name or a village saved before
    # these rules comes back unchanged with the line that was edited: only a
    # new one is checked.
    if "name" in sent and sent["name"] and sent["name"].strip() != user.name:
        _check_name(sent["name"], user.lang)
        user.name = sent["name"].strip()
    if sent.get("lang"):
        if sent["lang"] not in LANGS:
            raise HTTPException(422, _say("pick_lists", user.lang, items=sent["lang"]))
        user.lang = sent["lang"]
    if sent.get("email_pref"):
        # One switch for every field they own, which is the only way a farmer
        # who says "stop" gets to say it once.
        user.email_pref = sent["email_pref"]
    if sent.get("sms_pref"):
        if user.role != "farmer":
            raise HTTPException(422, _say("pick_lists", user.lang, items="sms_pref"))
        user.sms_pref = sent["sms_pref"]

    if user.role == "farmer":
        p = db.get(FarmerProfile, user.id)
        if p is None:
            raise HTTPException(404, "no profile")
        # What the fields were inheriting before this edit, so a correction can
        # follow through to them instead of changing one row nobody looks at.
        before = {f: getattr(p, f, None) for f in services.PLACE_FIELDS}
        if any(sent.get(f) and sent[f].strip() != getattr(p, f) for f in ("district", "state")):
            place = geo.checked_district(sent.get("state") or p.state, sent.get("district") or p.district)
            if place is None:
                raise HTTPException(422, _say("bad_district", user.lang))
            state, district = place
            p.state, p.district = state, district or p.district
        for f in ("taluka", "village"):
            if f in sent and (sent[f] or "").strip() != (getattr(p, f) or ""):
                _check_place(user.lang, sent[f])
                setattr(p, f, (sent[f] or "").strip() or None)
        if "total_land_acres" in sent:
            p.total_land_acres = sent["total_land_acres"]
        db.flush()
        services.propagate_place(db, user, before, {f: getattr(p, f, None) for f in services.PLACE_FIELDS})
    else:
        p = db.get(ExpertProfile, user.id)
        if p is None:
            raise HTTPException(404, "no profile")
        bad = [d for d in (sent.get("districts") or []) if d not in _official_districts()] \
            + [c for c in (sent.get("crops") or []) if c not in kb.crops] \
            + [x for x in (sent.get("specialities") or []) if x not in SPECIALITIES] \
            + [x for x in (sent.get("languages") or []) if x not in LANGS]
        if bad:
            raise HTTPException(422, _say("pick_lists", user.lang, items=", ".join(bad[:5])))
        # An officer's districts are not a preference, they are reach: a case
        # is routed to whoever covers the district it came from, and that case
        # carries a farmer's name, their village and photographs of their
        # field. Adding one to your own record would be granting yourself the
        # district office's permission, which is the one thing verification
        # exists to withhold. Giving a district up asks for nothing, so it is
        # yours to do; taking one on is granted by a supervisor who covers it
        # (office.grant_districts), and by nobody to themselves. A supervisor
        # used to be let off that, and since the farms they may open are the
        # ones in their districts (auth._officer_farms), picking the whole
        # state here handed them every farmer in it.
        if sent.get("districts") is not None:
            added = [d for d in sent["districts"] if d not in (p.districts or [])]
            if added:
                raise HTTPException(403, _say("districts_are_granted", user.lang,
                                              items=", ".join(sorted(added)[:5])))
        for f in ("districts", "crops", "specialities", "languages"):
            if sent.get(f):
                setattr(p, f, sent[f])
        if "speciality_other" in sent:
            p.speciality_other = (sent["speciality_other"] or "").strip() or None
        if "other" not in (p.specialities or []):
            p.speciality_other = None
        for f in ("organisation", "office_address", "block", "pincode", "office_phone"):
            if f in sent:
                setattr(p, f, (sent[f] or "").strip() or None if isinstance(sent[f], str) else sent[f])
        if sent.get("experience_years") is not None:
            p.experience_years = sent["experience_years"]
    db.commit()
    return _me(db, user)


@router.get("/me")
def me(request: Request, db: Session = Depends(get_db)):
    user = auth.current_user(request, db)
    if user is None:
        raise HTTPException(401, "not signed in")
    return _me(db, user)


class EmailIn(BaseModel):
    email: str | None = Field(default=None, max_length=200)
    lang: str = "en"


class EmailCodeIn(BaseModel):
    challenge_id: str = Field(max_length=64)
    code: str = Field(max_length=12)
    lang: str = "en"


@router.post("/me/email")
def add_email(body: EmailIn, request: Request, response: Response, db: Session = Depends(get_db)):
    """Send a code to an address the signed-in person wants on their account:
    the one they typed when they signed up by SMS, or a new one. It is only
    theirs once that code comes back."""
    user = auth.current_user(request, db)
    if user is None:
        raise HTTPException(401, "not signed in")
    _refuse_demo(user)
    lang = body.lang if body.lang in LANGS else "en"
    limit(f"email-add:user:{user.id}", 5, 3600)
    email = _email(body.email or user.pending_email, lang)
    if email == user.email:
        raise HTTPException(409, _say("email_taken", lang))
    if _by(db, User.email, email) is not None:
        raise HTTPException(409, {"message": _say("email_taken", lang), "field": "email"})
    before, user.pending_email = user.pending_email, email
    ch = _send_code(db, channel="email", dest=email, purpose="email", role=user.role, lang=lang,
                    request=request, response=response)
    if ch is None:
        user.pending_email = before   # nothing reached the new address, so nothing waits on it
        db.commit()
        raise HTTPException(502, _say("mail_failed", lang))
    return {"challenge_id": ch.public_id, "channel": "email", "sent_to": auth.mask("email", email),
            "expires_in": auth.expires_in(ch), "resend_in": auth.resend_in(ch),
            "digits": config.OTP_DIGITS}


@router.post("/me/email/verify")
def verify_email(body: EmailCodeIn, request: Request, db: Session = Depends(get_db)):
    """The code came back: the address is proved, and becomes the account's —
    for signing in, and on every field, for their emails."""
    user = auth.current_user(request, db)
    if user is None:
        raise HTTPException(401, "not signed in")
    _refuse_demo(user)
    lang = body.lang if body.lang in LANGS else "en"
    ch = _check(db, request, body, "email", lang)
    # A code for some other address, or one asked for before the address was
    # changed again, proves nothing about the one now waiting.
    if ch.destination != user.pending_email:
        raise HTTPException(400, _say("email_code_other", lang))
    if _by(db, User.email, ch.destination) is not None:   # taken while the code was on its way
        raise HTTPException(409, {"message": _say("email_taken", lang), "field": "email"})
    user.email, user.pending_email = ch.destination, None
    browsers.revoke_all(db, user.id)  # a new address: browsers trusted under the old one start over
    _carry_to_fields(db, user, "email")
    db.commit()
    return _me(db, user)


def _carry_to_fields(db: Session, user: User, col: str) -> None:
    """Put the account's newly proved email or phone on every one of its fields.

    A field only ever carries its owner's proved address (the boot clears any
    other, db._forget_unproved_contacts). Filling only the fields that had none
    left a changed address's old one on the rest, the boot then cleared it as
    no longer the owner's, and from then on that field's warnings went nowhere
    without anyone being told. A field the farmer does not want mail for says
    so with its email_pref, not by keeping a stale address."""
    new = getattr(user, col)
    for farm in db.scalars(select(Farm).where(Farm.user_id == user.id)).all():
        if getattr(farm, col) == new:
            continue
        setattr(farm, col, new)
        if col == "email":
            farm.email_token = None  # a new address gets a new unsubscribe secret
            notify.ensure_token(farm)


def _release_claims(db: Session, owner: User, phone: str) -> None:
    """A number someone has now proved stops waiting on anyone else's account.

    Those were claims nobody could back, and left there they would keep
    asking the real holder to sign in with an email they do not have."""
    for other in db.scalars(select(User).where(User.pending_phone == phone, User.id != owner.id)).all():
        other.pending_phone = None


class PhoneIn(BaseModel):
    lang: str = "en"


@router.post("/me/phone")
def prove_phone(body: PhoneIn, request: Request, response: Response, db: Session = Depends(get_db)):
    """Text a code to the number waiting on this account.

    A farmer whose sign-up code went by email typed a number nobody has
    checked. Once this server can send SMS, this is how that number becomes
    theirs — the one their field's alerts go to and their SMS replies are
    read from."""
    user = auth.current_user(request, db)
    if user is None:
        raise HTTPException(401, "not signed in")
    lang = body.lang if body.lang in LANGS else "en"
    if not user.pending_phone:
        raise HTTPException(409, _say("no_phone_to_prove", lang))
    if not sms.enabled("otp"):
        raise HTTPException(409, _say("sms_off", lang))
    if _by(db, User.phone, user.pending_phone) is not None:
        raise HTTPException(409, {"message": _say("phone_taken", lang), "field": "phone"})
    limit(f"phone-add:user:{user.id}", 5, 3600)
    ch = _send_code(db, channel="sms", dest=user.pending_phone, purpose="phone", role=user.role, lang=lang,
                    request=request, response=response)
    if ch is None:
        raise HTTPException(502, _say("sms_failed", lang))
    return {"challenge_id": ch.public_id, "channel": "sms", "sent_to": auth.mask("sms", ch.destination),
            "expires_in": auth.expires_in(ch), "resend_in": auth.resend_in(ch),
            "digits": config.OTP_DIGITS}


@router.post("/me/phone/verify")
def verify_phone(body: EmailCodeIn, request: Request, db: Session = Depends(get_db)):
    """The text came back: the number is proved, and becomes the account's —
    for signing in by SMS, and on the fields that had none, for their alerts."""
    user = auth.current_user(request, db)
    if user is None:
        raise HTTPException(401, "not signed in")
    lang = body.lang if body.lang in LANGS else "en"
    ch = _check(db, request, body, "phone", lang)
    if ch.destination != user.pending_phone:
        raise HTTPException(400, _say("phone_code_other", lang))
    if _by(db, User.phone, ch.destination) is not None:   # proved by someone else meanwhile
        raise HTTPException(409, {"message": _say("phone_taken", lang), "field": "phone"})
    user.phone, user.pending_phone = ch.destination, None
    _release_claims(db, user, user.phone)
    _carry_to_fields(db, user, "phone")
    db.commit()
    return _me(db, user)


@router.get("/me/data")
def my_data(request: Request, db: Session = Depends(get_db)):
    """Everything this account holds, as a document the farmer can keep.

    The Act calls it the right to access; a farmer calls it wanting to see
    what an app knows about them. Either way it is one tap in the account
    menu, not a letter to an office.

    It is a PDF in their own language, with the app's stamp on it, because
    the person who asked is the person who has to be able to read it — a
    farmer handed a .json file has been answered without being told."""
    me = auth.signed_in(request, db)
    if me is None:
        raise HTTPException(401, "sign in first")
    # A few copies a minute is more than anyone reading them needs; laying out
    # a long record with every photograph is real work, and repeated it holds
    # a worker that other farmers are waiting on.
    limit(f"my-data:user:{me.id}", 3, 60)
    data = erasure.export_account(db, me)
    name = f"annrakshak-{me.id}-{clock.today().isoformat()}.pdf"
    return Response(content=report.render(data, me.lang),
                    media_type="application/pdf",
                    # Everything about one person: no shared cache, and no
                    # copy left in the browser's, may keep it.
                    headers={"Content-Disposition": f'attachment; filename="{name}"',
                             "Cache-Control": "no-store", "Pragma": "no-cache"})


class EraseIn(BaseModel):
    confirm: str
    """The farmer types DELETE. A tap that cannot be undone should cost more
    than a tap."""


@router.post("/me/erase")
def erase_me(body: EraseIn, request: Request, response: Response, db: Session = Depends(get_db)):
    """Erase the person; keep the district's disease record with nobody in it.

    What goes and what stays is set out in app/erasure.py, and the answer says
    what was removed rather than only that something was."""
    me = auth.signed_in(request, db)
    if me is None:
        raise HTTPException(401, "sign in first")
    if body.confirm.strip().upper() != "DELETE":
        raise HTTPException(422, "type DELETE to confirm")
    if me.is_demo:
        raise HTTPException(403, "the demo account is shared; it is not anyone's to erase")
    # An officer's account goes too: the person is erased, their official acts
    # stay (erasure.close_officer), and the answer says which.
    removed = erasure.close_officer(db, me, itself=True) if me.role == "expert" else erasure.erase_account(db, me)
    response.delete_cookie(auth.COOKIE, path="/")
    for mark in (auth.KNOWN_DEVICE_COOKIE, browsers.TRUST_COOKIE):   # their rows went with the account
        response.delete_cookie(mark, path="/api/auth")
    return {"erased": True, **removed}


class LogoutIn(BaseModel):
    # This browser's push address, if it has one. Sent by the phone that is
    # logging out, so the farm's alerts stop reaching it.
    push_endpoint: str | None = Field(default=None, max_length=2000)


@router.post("/logout")
def logout(request: Request, response: Response, body: LogoutIn | None = None,
           db: Session = Depends(get_db)):
    """End this session, and the notifications this phone was getting for it.

    A push subscription is the browser's, not the session's: before this, the
    farmer who logged out of a shared phone went on having their verdicts and
    pest alerts — the disease by name — shown on its lock screen to whoever
    held it next. Only a subscription on a farm this account can open is
    dropped: the address alone proves nothing about whose it is."""
    me = auth.current_user(request, db)   # logging out never needs a session
    if me is not None and body is not None and body.push_endpoint:
        sub = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == body.push_endpoint))
        farm = db.get(Farm, sub.farm_id) if sub is not None else None
        if farm is not None and auth.can_open_farm(me, farm, db):
            db.delete(sub)
    auth.forget_device(db, me, request.cookies.get(auth.KNOWN_DEVICE_COOKIE), response)
    auth.end_session(db, request.cookies.get(auth.COOKIE), response)
    # Signing out on a shared office computer must not leave a one-tap way
    # back in: it forgets this browser's trust too. Leaving the demo is not
    # signing out, an hour later with its session run out included: the trust
    # belongs to whoever owns the phone.
    leaving = me or auth.owner_of(db, request.cookies.get(auth.COOKIE))
    if leaving is None or not leaving.is_demo:
        browsers.forget(db, request.cookies.get(browsers.TRUST_COOKIE), response)
    db.commit()
    return {"signed_out": True}
