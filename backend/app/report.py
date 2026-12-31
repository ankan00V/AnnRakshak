# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The farmer's own record, as a document they can read.

The Act calls it the right to access. A farmer calls it wanting to see what an
app knows about them — and what they get back has to be readable by the person
who asked, not by a parser. This renders `erasure.export_account` as a PDF in
the farmer's own language, with the app's stamp on it, so it can be kept,
printed, or handed to somebody at a Krishi Vigyan Kendra.

Two things make that harder than it sounds, and both are handled here.

**Script.** Marathi and Hindi need Devanagari, and the other seven languages
need their own scripts. A PDF carries its own fonts or it renders nothing, and
a container has no Indic fonts installed, so Noto Sans ships with the app
(`assets/fonts`). Devanagari is the primary face — it also carries the Latin,
digits and ₹ the English report uses — and the rest are registered as
per-glyph fallbacks.

**Shaping.** Devanagari is not written in the order it is typed: the ि in
शिवार is stored after the श and drawn before it, and क + ् + ष becomes the
single conjunct क्ष. Without shaping the text comes out as detached pieces,
which is worse than English because it looks like a bug in the farmer's own
language. `set_text_shaping` turns HarfBuzz on for every line here.

**Weight.** Only Devanagari ships in bold. The other seven scripts are regular
faces, so bold text in them must be allowed to fall back to a regular face
(`exact_match=False`); asked for an exact bold match, fpdf found none and drew
nothing at all, and a Tamil farmer's copy had no title and no headings.

**Words, not codes.** Every value the database stores as a code — a disease id,
a gate outcome, a status, a crop, a language, a unit — is said in the farmer's
language here. "advise / ABOVE_GATE" means nothing to the person holding the
paper. Dates carry the month's name in their language too.
"""

from __future__ import annotations

from datetime import date, datetime
from io import BytesIO
from pathlib import Path

from fpdf import FPDF
from fpdf.enums import Align, MethodReturnValue, XPos, YPos

from app.i18n import LANGS, local_date
from app.kb import KB, tr
from app import clock, talk

ASSETS = Path(__file__).parent / "assets"
FONTS = ASSETS / "fonts"
EMBLEM = ASSETS / "emblem-512.png"

PRIMARY = "noto"
"""Devanagari + Latin: hi, mr and en all render from this one face."""

FALLBACKS = {
    "bn": "NotoSansBengali-Regular.ttf",
    "gu": "NotoSansGujarati-Regular.ttf",
    "pa": "NotoSansGurmukhi-Regular.ttf",
    "kn": "NotoSansKannada-Regular.ttf",
    "ml": "NotoSansMalayalam-Regular.ttf",
    "ta": "NotoSansTamil-Regular.ttf",
    "te": "NotoSansTelugu-Regular.ttf",
}

INK = (31, 41, 36)
MUTED = (110, 120, 114)
LEAF = (47, 93, 63)
RULE = (214, 220, 214)

LINE = 4.4
"""Height of one line of table text, in mm."""

THUMB = 18.0
"""A photograph's side in the report, in mm: enough to know which photo it is."""

LANG_NAMES = {"en": "English", "hi": "हिन्दी", "mr": "मराठी", "bn": "বাংলা", "ta": "தமிழ்", "te": "తెలుగు",
              "kn": "ಕನ್ನಡ", "ml": "മലയാളം", "gu": "ગુજરાતી", "pa": "ਪੰਜਾਬੀ", "od": "ଓଡ଼ିଆ"}
"""Each language in its own script: the name a reader of it recognises."""

# Every word the report says, authored in the three languages this project
# writes by hand. tr() takes the other seven from the reviewed translation
# memory and falls back to English rather than to another language's text.
L = {
    "title": {"en": "Your data", "hi": "आपका डेटा", "mr": "तुमची माहिती"},
    "subtitle": {"en": "Everything AnnRakshak holds about you",
                 "hi": "AnnRakshak आपके बारे में जो कुछ रखता है",
                 "mr": "AnnRakshak तुमच्याबद्दल जे काही ठेवते"},
    "prepared_for": {"en": "Prepared for", "hi": "किसके लिए", "mr": "कोणासाठी"},
    "prepared_on": {"en": "Prepared on", "hi": "कब बनाया", "mr": "कधी तयार केले"},
    "account": {"en": "Your account", "hi": "आपका खाता", "mr": "तुमचे खाते"},
    "name": {"en": "Name", "hi": "नाम", "mr": "नाव"},
    "phone": {"en": "Mobile", "hi": "मोबाइल", "mr": "मोबाइल"},
    "unconfirmed": {"en": "not yet confirmed", "hi": "अभी पक्का नहीं", "mr": "अजून पडताळणी नाही"},
    "email": {"en": "Email", "hi": "ईमेल", "mr": "ईमेल"},
    "language": {"en": "Language", "hi": "भाषा", "mr": "भाषा"},
    "joined": {"en": "Joined", "hi": "कब जुड़े", "mr": "कधी जोडले"},
    "last_sign_in": {"en": "Last signed in", "hi": "आखिरी बार साइन इन", "mr": "शेवटचे साइन इन"},
    "role": {"en": "Account for", "hi": "खाता किसका", "mr": "खाते कोणाचे"},
    "role_farmer": {"en": "Farmer", "hi": "किसान", "mr": "शेतकरी"},
    "role_expert": {"en": "Officer or expert", "hi": "अधिकारी या विशेषज्ञ", "mr": "अधिकारी किंवा तज्ज्ञ"},
    "emails_setting": {"en": "Emails", "hi": "ईमेल", "mr": "ईमेल"},
    "sms_setting": {"en": "SMS", "hi": "SMS", "mr": "SMS"},
    "pref_off": {"en": "Off", "hi": "बंद", "mr": "बंद"},
    "pref_warnings": {"en": "Warnings only", "hi": "सिर्फ़ चेतावनियाँ", "mr": "फक्त इशारे"},
    "pref_all": {"en": "Everything", "hi": "सब कुछ", "mr": "सर्व काही"},
    "pref_digest": {"en": "A daily summary", "hi": "रोज़ का सारांश", "mr": "रोजचा सारांश"},
    "pref_unset": {"en": "Not chosen yet", "hi": "अभी चुना नहीं", "mr": "अजून निवडले नाही"},
    "yes": {"en": "Yes", "hi": "हाँ", "mr": "हो"},
    "no": {"en": "No", "hi": "नहीं", "mr": "नाही"},
    "place": {"en": "Your place", "hi": "आपकी जगह", "mr": "तुमचे ठिकाण"},
    "state": {"en": "State", "hi": "राज्य", "mr": "राज्य"},
    "district": {"en": "District", "hi": "ज़िला", "mr": "जिल्हा"},
    "taluka": {"en": "Taluka", "hi": "तालुका", "mr": "तालुका"},
    "village": {"en": "Village", "hi": "गाँव", "mr": "गाव"},
    "land": {"en": "Total land", "hi": "कुल ज़मीन", "mr": "एकूण जमीन"},
    "smartphone": {"en": "Smartphone with internet", "hi": "इंटरनेट वाला स्मार्टफ़ोन",
                   "mr": "इंटरनेट असलेला स्मार्टफोन"},
    "consent": {"en": "You agreed on", "hi": "आपने सहमति दी", "mr": "तुम्ही संमती दिली"},
    "acres": {"en": "{n} acres", "hi": "{n} एकड़", "mr": "{n} एकर"},
    "farms": {"en": "Your fields", "hi": "आपके खेत", "mr": "तुमची शेते"},
    "crop": {"en": "Crop", "hi": "फसल", "mr": "पीक"},
    "variety": {"en": "Variety", "hi": "किस्म", "mr": "वाण"},
    "area": {"en": "Area", "hi": "रकबा", "mr": "क्षेत्र"},
    "sown": {"en": "Sown", "hi": "बुवाई", "mr": "पेरणी"},
    "transplanted": {"en": "Transplanted", "hi": "रोपाई", "mr": "पुनर्लागवड"},
    "where": {"en": "Where", "hi": "कहाँ", "mr": "कुठे"},
    "located_by": {"en": "Located by", "hi": "जगह कैसे मिली", "mr": "जागा कशी मिळाली"},
    "loc_gps": {"en": "Your phone's GPS", "hi": "आपके फ़ोन का GPS", "mr": "तुमच्या फोनचा GPS"},
    "loc_place": {"en": "The village and district you gave", "hi": "आपके बताए गाँव और ज़िले से",
                  "mr": "तुम्ही दिलेल्या गाव व जिल्ह्यावरून"},
    "water": {"en": "Water", "hi": "पानी", "mr": "पाणी"},
    "irr_rainfed": {"en": "Rain only", "hi": "सिर्फ़ बारिश", "mr": "फक्त पाऊस"},
    "irr_canal": {"en": "Canal", "hi": "नहर", "mr": "कालवा"},
    "irr_borewell": {"en": "Borewell", "hi": "बोरवेल", "mr": "बोअरवेल"},
    "irr_open_well": {"en": "Open well", "hi": "कुआँ", "mr": "विहीर"},
    "irr_farm_pond": {"en": "Farm pond", "hi": "खेत तालाब", "mr": "शेततळे"},
    "irr_drip": {"en": "Drip", "hi": "ड्रिप", "mr": "ठिबक"},
    "irr_sprinkler": {"en": "Sprinkler", "hi": "स्प्रिंकलर", "mr": "तुषार"},
    "soil": {"en": "Soil", "hi": "मिट्टी", "mr": "माती"},
    "soil_ph": {"en": "Soil pH", "hi": "मिट्टी का pH", "mr": "मातीचा सामू (pH)"},
    "status": {"en": "Status", "hi": "स्थिति", "mr": "स्थिती"},
    "field_growing": {"en": "Crop standing", "hi": "फसल खड़ी है", "mr": "पीक उभे आहे"},
    "field_dormant": {"en": "Between crops", "hi": "दो फसलों के बीच", "mr": "दोन पिकांच्या मध्ये"},
    "field_closed": {"en": "Closed", "hi": "बंद", "mr": "बंद"},
    "harvested": {"en": "Harvested", "hi": "कटाई", "mr": "कापणी"},
    "seasons": {"en": "Your past seasons", "hi": "आपके पिछले सीज़न", "mr": "तुमचे मागील हंगाम"},
    "season": {"en": "Season", "hi": "सीज़न", "mr": "हंगाम"},
    "your_note": {"en": "Your note", "hi": "आपका नोट", "mr": "तुमची नोंद"},
    "problems": {"en": "Problems you reported", "hi": "आपकी बताई समस्याएँ",
                 "mr": "तुम्ही सांगितलेल्या समस्या"},
    "problem": {"en": "Problem", "hi": "समस्या", "mr": "समस्या"},
    "not_named": {"en": "Not named yet", "hi": "अभी नाम नहीं पता", "mr": "अजून नाव ठरलेले नाही"},
    "opened": {"en": "Opened", "hi": "कब दर्ज हुई", "mr": "कधी उघडली"},
    "closed": {"en": "Closed", "hi": "कब बंद हुई", "mr": "कधी बंद झाली"},
    "st_open": {"en": "Open", "hi": "जारी", "mr": "उघडी"},
    "st_resolved": {"en": "Closed", "hi": "बंद", "mr": "बंद"},
    "photographs": {"en": "Your photographs", "hi": "आपकी फोटो", "mr": "तुमचे फोटो"},
    "photo": {"en": "Photo", "hi": "फोटो", "mr": "फोटो"},
    "taken": {"en": "Sent", "hi": "कब भेजी", "mr": "कधी पाठवला"},
    "what_said": {"en": "What the app said", "hi": "ऐप ने क्या कहा", "mr": "ॲपने काय सांगितले"},
    "why": {"en": "What it told you", "hi": "आपको क्या बताया", "mr": "तुम्हाला काय सांगितले"},
    "what_seen": {"en": "What it saw", "hi": "उसे क्या दिखा", "mr": "त्याला काय दिसले"},
    "no_photo_file": {"en": "Photo not kept", "hi": "फोटो नहीं रखी गई", "mr": "फोटो ठेवला नाही"},
    "out_advise": {"en": "Gave advice", "hi": "सलाह दी", "mr": "सल्ला दिला"},
    "out_clarify": {"en": "Asked you one question", "hi": "आपसे एक सवाल पूछा", "mr": "तुम्हाला एक प्रश्न विचारला"},
    "out_escalate": {"en": "Sent it to an expert", "hi": "विशेषज्ञ को भेजा", "mr": "तज्ज्ञांकडे पाठवले"},
    "out_retake": {"en": "Asked for a new photo", "hi": "नई फोटो माँगी", "mr": "नवीन फोटो मागितला"},
    "answers": {"en": "Your answers and notes", "hi": "आपके जवाब और नोट", "mr": "तुमची उत्तरे आणि नोंदी"},
    "question": {"en": "Question", "hi": "सवाल", "mr": "प्रश्न"},
    "answer": {"en": "Your answer", "hi": "आपका जवाब", "mr": "तुमचे उत्तर"},
    "your_words": {"en": "In your words", "hi": "आपके शब्दों में", "mr": "तुमच्या शब्दांत"},
    "advice": {"en": "Advice you were given", "hi": "आपको दी गई सलाह", "mr": "तुम्हाला दिलेला सल्ला"},
    "from": {"en": "From", "hi": "किसने", "mr": "कोणी"},
    "from_model": {"en": "The app", "hi": "ऐप", "mr": "ॲप"},
    "from_expert": {"en": "An expert", "hi": "विशेषज्ञ", "mr": "तज्ज्ञ"},
    "expert_reviews": {"en": "When an expert looked", "hi": "जब विशेषज्ञ ने देखा", "mr": "जेव्हा तज्ज्ञांनी पाहिले"},
    "why_sent": {"en": "Why it went to an expert", "hi": "विशेषज्ञ के पास क्यों गया", "mr": "तज्ज्ञांकडे का गेले"},
    "verdict": {"en": "The expert's answer", "hi": "विशेषज्ञ का जवाब", "mr": "तज्ज्ञांचे उत्तर"},
    "expert": {"en": "Expert", "hi": "विशेषज्ञ", "mr": "तज्ज्ञ"},
    "expert_note": {"en": "What the expert wrote", "hi": "विशेषज्ञ ने क्या लिखा", "mr": "तज्ज्ञांनी काय लिहिले"},
    "lab": {"en": "Sent to a lab", "hi": "जाँच के लिए प्रयोगशाला भेजा", "mr": "प्रयोगशाळेकडे पाठवले"},
    "waiting": {"en": "Still waiting for an expert", "hi": "अभी विशेषज्ञ का इंतज़ार", "mr": "अजून तज्ज्ञांची वाट"},
    "closed_unanswered": {"en": "Closed without an answer", "hi": "बिना जवाब बंद", "mr": "उत्तराशिवाय बंद"},
    "healthy": {"en": "Crop is healthy", "hi": "फसल ठीक है", "mr": "पीक ठीक आहे"},
    "other": {"en": "Something else", "hi": "कुछ और", "mr": "दुसरे काहीतरी"},
    "new_photo": {"en": "Please take another photo", "hi": "कृपया दूसरी फोटो लें", "mr": "कृपया दुसरा फोटो घ्या"},
    "expert_questions": {
        "en": "What the officer asked you", "hi": "अधिकारी ने आपसे क्या पूछा",
        "mr": "अधिकाऱ्यांनी तुम्हाला काय विचारले", "bn": "আধিকারিক আপনাকে যা জিজ্ঞাসা করেছেন",
        "ta": "அதிகாரி உங்களிடம் கேட்டவை", "te": "అధికారి మిమ్మల్ని అడిగినవి",
        "kn": "ಅಧಿಕಾರಿ ನಿಮ್ಮನ್ನು ಕೇಳಿದ್ದು", "ml": "ഉദ്യോഗസ്ഥൻ നിങ്ങളോട് ചോദിച്ചത്",
        "gu": "અધિકારીએ તમને શું પૂછ્યું", "pa": "ਅਧਿਕਾਰੀ ਨੇ ਤੁਹਾਨੂੰ ਕੀ ਪੁੱਛਿਆ"},
    "question_asked": {
        "en": "Question", "hi": "सवाल", "mr": "प्रश्न", "bn": "প্রশ্ন", "ta": "கேள்வி", "te": "ప్రశ్న",
        "kn": "ಪ್ರಶ್ನೆ", "ml": "ചോദ്യം", "gu": "પ્રશ્ન", "pa": "ਸਵਾਲ"},
    "sent_photo": {
        "en": "You sent a photo", "hi": "आपने फोटो भेजी", "mr": "तुम्ही फोटो पाठवला",
        "bn": "আপনি ছবি পাঠিয়েছেন", "ta": "நீங்கள் படம் அனுப்பினீர்கள்", "te": "మీరు ఫోటో పంపారు",
        "kn": "ನೀವು ಫೋಟೋ ಕಳುಹಿಸಿದ್ದೀರಿ", "ml": "നിങ്ങൾ ഫോട്ടോ അയച്ചു", "gu": "તમે ફોટો મોકલ્યો",
        "pa": "ਤੁਸੀਂ ਫੋਟੋ ਭੇਜੀ"},
    "second_opinions": {
        "en": "When one officer asked another", "hi": "जब एक अधिकारी ने दूसरे से राय ली",
        "mr": "एका अधिकाऱ्याने दुसऱ्याचे मत घेतले तेव्हा", "bn": "যখন এক আধিকারিক অন্যজনের মতামত নিয়েছেন",
        "ta": "ஒரு அதிகாரி மற்றவரின் கருத்தைக் கேட்டபோது", "te": "ఒక అధికారి మరొకరి అభిప్రాయం అడిగినప్పుడు",
        "kn": "ಒಬ್ಬ ಅಧಿಕಾರಿ ಮತ್ತೊಬ್ಬರ ಅಭಿಪ್ರಾಯ ಕೇಳಿದಾಗ",
        "ml": "ഒരു ഉദ്യോഗസ്ഥൻ മറ്റൊരാളുടെ അഭിപ്രായം ചോദിച്ചപ്പോൾ",
        "gu": "એક અધિકારીએ બીજાનો અભિપ્રાય લીધો ત્યારે", "pa": "ਜਦੋਂ ਇੱਕ ਅਧਿਕਾਰੀ ਨੇ ਦੂਜੇ ਦੀ ਰਾਏ ਲਈ"},
    "opinion_of": {
        "en": "Asked of", "hi": "किससे पूछा", "mr": "कोणाला विचारले", "bn": "কাকে জিজ্ঞাসা",
        "ta": "யாரிடம் கேட்டார்", "te": "ఎవరిని అడిగారు", "kn": "ಯಾರನ್ನು ಕೇಳಿದರು", "ml": "ആരോട് ചോദിച്ചു",
        "gu": "કોને પૂછ્યું", "pa": "ਕਿਸ ਨੂੰ ਪੁੱਛਿਆ"},
    "calls_and_visits": {
        "en": "Calls and visits to you", "hi": "आपको किए फ़ोन और खेत के दौरे",
        "mr": "तुम्हाला केलेले फोन आणि शेतभेटी", "bn": "আপনাকে করা ফোন ও খেত পরিদর্শন",
        "ta": "உங்களுக்கு வந்த அழைப்புகளும் வயல் வருகைகளும்", "te": "మీకు చేసిన ఫోన్లు, పొలం సందర్శనలు",
        "kn": "ನಿಮಗೆ ಮಾಡಿದ ಕರೆಗಳು ಮತ್ತು ಹೊಲದ ಭೇಟಿಗಳು",
        "ml": "നിങ്ങൾക്കുള്ള ഫോൺ വിളികളും കൃഷിയിട സന്ദർശനങ്ങളും", "gu": "તમને કરેલા ફોન અને ખેતરની મુલાકાતો",
        "pa": "ਤੁਹਾਨੂੰ ਕੀਤੇ ਫ਼ੋਨ ਅਤੇ ਖੇਤ ਦੇ ਦੌਰੇ"},
    "ct_call": {
        "en": "Phone call", "hi": "फ़ोन", "mr": "फोन", "bn": "ফোন", "ta": "தொலைபேசி அழைப்பு", "te": "ఫోన్",
        "kn": "ಫೋನ್ ಕರೆ", "ml": "ഫോൺ വിളി", "gu": "ફોન", "pa": "ਫ਼ੋਨ"},
    "ct_visit": {
        "en": "Visit to the field", "hi": "खेत का दौरा", "mr": "शेतभेट", "bn": "খেত পরিদর্শন",
        "ta": "வயல் வருகை", "te": "పొలం సందర్శన", "kn": "ಹೊಲದ ಭೇಟಿ", "ml": "കൃഷിയിട സന്ദർശനം",
        "gu": "ખેતરની મુલાકાત", "pa": "ਖੇਤ ਦਾ ਦੌਰਾ"},
    "ct_reached": {
        "en": "Spoke with you", "hi": "आपसे बात हुई", "mr": "तुमच्याशी बोलणे झाले",
        "bn": "আপনার সঙ্গে কথা হয়েছে", "ta": "உங்களுடன் பேசினார்", "te": "మీతో మాట్లాడారు",
        "kn": "ನಿಮ್ಮೊಂದಿಗೆ ಮಾತನಾಡಿದರು", "ml": "നിങ്ങളുമായി സംസാരിച്ചു", "gu": "તમારી સાથે વાત થઈ",
        "pa": "ਤੁਹਾਡੇ ਨਾਲ ਗੱਲ ਹੋਈ"},
    "ct_no_answer": {
        "en": "No answer", "hi": "फ़ोन नहीं उठा", "mr": "उत्तर मिळाले नाही", "bn": "উত্তর মেলেনি",
        "ta": "பதில் இல்லை", "te": "సమాధానం రాలేదు", "kn": "ಉತ್ತರ ಸಿಗಲಿಲ್ಲ", "ml": "മറുപടി കിട്ടിയില്ല",
        "gu": "જવાબ મળ્યો નહીં", "pa": "ਜਵਾਬ ਨਹੀਂ ਮਿਲਿਆ"},
    "followups": {"en": "Follow-up questions", "hi": "बाद में पूछे गए सवाल", "mr": "नंतर विचारलेले प्रश्न"},
    "due": {"en": "Asked on", "hi": "कब पूछा", "mr": "कधी विचारले"},
    "fu_improved": {"en": "Better", "hi": "बेहतर", "mr": "बरे"},
    "fu_no_change": {"en": "Same", "hi": "वैसी ही", "mr": "तसेच"},
    "fu_got_worse": {"en": "Worse", "hi": "बिगड़ी", "mr": "बिघडले"},
    "not_answered": {"en": "Not answered", "hi": "जवाब नहीं दिया", "mr": "उत्तर दिले नाही"},
    "live_walks": {"en": "Your live field walks", "hi": "आपकी लाइव खेत जाँच", "mr": "तुमची थेट शेत तपासणी"},
    "frames": {"en": "Views", "hi": "दृश्य", "mr": "दृश्ये"},
    "found_in_walk": {"en": "What it found", "hi": "क्या मिला", "mr": "काय आढळले"},
    "nothing_seen": {"en": "Nothing found", "hi": "कुछ नहीं मिला", "mr": "काही आढळले नाही"},
    "trap_readings": {"en": "Your trap counts", "hi": "आपके ट्रैप की गिनती", "mr": "तुमच्या सापळा नोंदी"},
    "count": {"en": "Insects", "hi": "कीट", "mr": "कीटक"},
    "traps": {"en": "Traps", "hi": "ट्रैप", "mr": "सापळे"},
    "nights": {"en": "Nights", "hi": "रातें", "mr": "रात्री"},
    "sensor_readings": {"en": "Sensor readings from your field", "hi": "आपके खेत के सेंसर की रीडिंग",
                        "mr": "तुमच्या शेतातील सेन्सरच्या नोंदी"},
    "humidity": {"en": "Humidity %", "hi": "नमी %", "mr": "आर्द्रता %"},
    "temp": {"en": "Temperature °C", "hi": "तापमान °C", "mr": "तापमान °C"},
    "rain": {"en": "Rain mm", "hi": "बारिश मिमी", "mr": "पाऊस मिमी"},
    "alerts": {"en": "Alerts we sent you", "hi": "हमारी भेजी चेतावनियाँ",
               "mr": "आम्ही पाठवलेले इशारे"},
    "level": {"en": "Level", "hi": "स्तर", "mr": "पातळी"},
    "lv_high": {"en": "High risk", "hi": "अधिक जोखिम", "mr": "जास्त धोका"},
    "lv_medium": {"en": "Medium risk", "hi": "मध्यम जोखिम", "mr": "मध्यम धोका"},
    "lv_low": {"en": "Low risk", "hi": "कम जोखिम", "mr": "कमी धोका"},
    "issued": {"en": "Sent on", "hi": "कब भेजी", "mr": "कधी पाठवले"},
    "found": {"en": "What you found", "hi": "आपको क्या मिला", "mr": "तुम्हाला काय आढळले"},
    "oc_found": {"en": "You found it", "hi": "आपको मिला", "mr": "तुम्हाला आढळले"},
    "oc_nothing_found": {"en": "You found nothing", "hi": "कुछ नहीं मिला", "mr": "काही आढळले नाही"},
    "oc_snoozed": {"en": "Reminded later", "hi": "बाद में याद दिलाया", "mr": "नंतर आठवण केली"},
    "oc_expired": {"en": "Closed without an answer", "hi": "बिना जवाब बंद हुई", "mr": "उत्तराशिवाय बंद झाला"},
    "oc_withdrawn": {"en": "We took it back", "hi": "हमने वापस ली", "mr": "आम्ही मागे घेतला"},
    "oc_open": {"en": "Not checked yet", "hi": "अभी जाँचा नहीं", "mr": "अजून तपासले नाही"},
    "weather_notices": {"en": "Weather warnings we sent you", "hi": "हमारी भेजी मौसम चेतावनियाँ",
                        "mr": "आम्ही पाठवलेले हवामान इशारे"},
    "warning": {"en": "Warning", "hi": "चेतावनी", "mr": "इशारा"},
    "read_on": {"en": "You read it", "hi": "आपने कब पढ़ी", "mr": "तुम्ही वाचले"},
    "laboratory_samples": {"en": "Samples sent to a laboratory", "hi": "प्रयोगशाला भेजे गए नमूने",
                           "mr": "प्रयोगशाळेत पाठवलेले नमुने"},
    "laboratory": {"en": "Laboratory", "hi": "प्रयोगशाला", "mr": "प्रयोगशाळा"},
    "result": {"en": "Result", "hi": "परिणाम", "mr": "निकाल"},
    "lr_pending": {"en": "Not answered yet", "hi": "अभी जवाब नहीं आया", "mr": "अजून उत्तर आले नाही"},
    "lr_cancelled": {"en": "No result came", "hi": "कोई परिणाम नहीं आया", "mr": "निकाल आला नाही"},
    "field_devices": {"en": "Traps and sensors in your fields", "hi": "आपके खेतों के ट्रैप और सेंसर",
                      "mr": "तुमच्या शेतातील सापळे व सेन्सर"},
    "readings": {"en": "Readings", "hi": "रीडिंग", "mr": "नोंदी"},
    "sprays": {"en": "Sprays you recorded", "hi": "आपके दर्ज किए छिड़काव",
               "mr": "तुम्ही नोंदवलेली फवारणी"},
    "product": {"en": "Product", "hi": "उत्पाद", "mr": "उत्पादन"},
    "at": {"en": "When", "hi": "कब", "mr": "कधी"},
    "emails": {"en": "Emails we sent you", "hi": "हमारे भेजे ईमेल", "mr": "आम्ही पाठवलेले ईमेल"},
    "subject": {"en": "Subject", "hi": "विषय", "mr": "विषय"},
    "to": {"en": "To", "hi": "किसे", "mr": "कोणाला"},
    "mk_alert": {"en": "Warning", "hi": "चेतावनी", "mr": "इशारा"},
    "mk_digest": {"en": "Daily summary", "hi": "रोज़ का सारांश", "mr": "रोजचा सारांश"},
    "mk_test": {"en": "Test", "hi": "टेस्ट ईमेल", "mr": "चाचणी"},
    "sms": {"en": "Text messages, both ways", "hi": "SMS, भेजे और मिले", "mr": "SMS, पाठवलेले आणि आलेले"},
    "message": {"en": "Message", "hi": "संदेश", "mr": "संदेश"},
    "sms_out": {"en": "We sent", "hi": "हमने भेजा", "mr": "आम्ही पाठवले"},
    "sms_in": {"en": "You sent", "hi": "आपने भेजा", "mr": "तुम्ही पाठवले"},
    "sk_otp": {"en": "Sign-in code (not kept)", "hi": "साइन इन कोड (रखा नहीं गया)", "mr": "साइन-इन कोड (ठेवला नाही)"},
    "sk_warning": {"en": "Warning", "hi": "चेतावनी", "mr": "इशारा"},
    "sk_followup": {"en": "Follow-up question", "hi": "बाद में पूछा गया सवाल", "mr": "नंतर विचारलेला प्रश्न"},
    "sk_verdict": {"en": "Expert's answer", "hi": "विशेषज्ञ का जवाब", "mr": "तज्ज्ञांचे उत्तर"},
    "sk_answer": {"en": "Your answer", "hi": "आपका जवाब", "mr": "तुमचे उत्तर"},
    "sk_switch": {"en": "SMS on or off", "hi": "SMS चालू या बंद", "mr": "SMS चालू किंवा बंद"},
    "sk_other": {"en": "Message", "hi": "संदेश", "mr": "संदेश"},
    "kind": {"en": "Kind", "hi": "प्रकार", "mr": "प्रकार"},
    "devices": {"en": "Phones that get your warnings", "hi": "जिन फ़ोन पर चेतावनी आती है",
                "mr": "ज्या फोनवर इशारे येतात"},
    "added": {"en": "Added", "hi": "कब जोड़ा", "mr": "कधी जोडला"},
    "last_reached": {"en": "Last reached", "hi": "आखिरी बार पहुँचा", "mr": "शेवटचे पोहोचले"},
    "known_browsers": {"en": "Browsers the app recognises", "hi": "ऐप जिन ब्राउज़रों को पहचानता है",
                       "mr": "ॲप ओळखत असलेले ब्राउझर"},
    "browser": {"en": "Browser", "hi": "ब्राउज़र", "mr": "ब्राउझर"},
    "first_seen": {"en": "First used", "hi": "पहली बार", "mr": "पहिल्यांदा"},
    "one_tap_until": {"en": "One-tap sign-in until", "hi": "एक टैप साइन-इन कब तक", "mr": "एका टॅपने साइन-इन कधीपर्यंत"},
    "sign_ins": {"en": "Where you signed in", "hi": "आपने कहाँ साइन इन किया", "mr": "तुम्ही कुठे साइन इन केले"},
    "started": {"en": "Signed in", "hi": "साइन इन", "mr": "साइन इन"},
    "last_seen": {"en": "Last used", "hi": "आखिरी उपयोग", "mr": "शेवटचा वापर"},
    "device": {"en": "Device", "hi": "डिवाइस", "mr": "उपकरण"},
    "officer_profile": {"en": "Your officer details", "hi": "अधिकारी के रूप में आपका विवरण", "mr": "तुमचा अधिकारी तपशील"},
    "salutation": {"en": "Title", "hi": "संबोधन", "mr": "संबोधन"},
    "designation": {"en": "Post", "hi": "पद", "mr": "पद"},
    "department": {"en": "Department", "hi": "विभाग", "mr": "विभाग"},
    "organisation": {"en": "Office", "hi": "कार्यालय", "mr": "कार्यालय"},
    "employee_id": {"en": "Employee ID", "hi": "कर्मचारी ID", "mr": "कर्मचारी आयडी"},
    "qualification": {"en": "Qualification", "hi": "योग्यता", "mr": "पात्रता"},
    "experience": {"en": "Years of experience", "hi": "अनुभव के वर्ष", "mr": "अनुभवाची वर्षे"},
    "districts": {"en": "Districts", "hi": "ज़िले", "mr": "जिल्हे"},
    "crops": {"en": "Crops", "hi": "फसलें", "mr": "पिके"},
    "specialities": {"en": "Specialities", "hi": "विशेषज्ञता", "mr": "तज्ज्ञता"},
    "languages": {"en": "Languages", "hi": "भाषाएँ", "mr": "भाषा"},
    "verified": {"en": "Verified by the district office", "hi": "ज़िला कार्यालय द्वारा सत्यापित",
                 "mr": "जिल्हा कार्यालयाने पडताळलेले"},
    "supervisor": {"en": "Supervisor", "hi": "पर्यवेक्षक", "mr": "पर्यवेक्षक"},
    "office_address": {"en": "Office address", "hi": "कार्यालय का पता", "mr": "कार्यालयाचा पत्ता"},
    "office_phone": {"en": "Office phone", "hi": "कार्यालय का फ़ोन", "mr": "कार्यालयाचा फोन"},
    "pincode": {"en": "PIN code", "hi": "पिन कोड", "mr": "पिन कोड"},
    "block": {"en": "Block", "hi": "ब्लॉक", "mr": "तालुका / गट"},
    "in_service_since": {"en": "In service since", "hi": "सेवा में कब से", "mr": "सेवेत कधीपासून"},
    "posted_since": {"en": "Posted here since", "hi": "यहाँ कब से", "mr": "इथे कधीपासून"},
    "reports_to": {"en": "Reports to", "hi": "किसे रिपोर्ट करते हैं", "mr": "कोणाला अहवाल देतात"},
    "declared": {"en": "Declaration signed", "hi": "घोषणा पर हस्ताक्षर", "mr": "घोषणापत्रावर स्वाक्षरी"},
    "officer_actions": {"en": "What you did as an officer", "hi": "अधिकारी के रूप में आपने क्या किया",
                        "mr": "अधिकारी म्हणून तुम्ही काय केले"},
    "action": {"en": "Action", "hi": "कार्रवाई", "mr": "कृती"},
    "officer_advisories": {"en": "Advisories you issued", "hi": "आपकी जारी की हुई सलाह",
                           "mr": "तुम्ही जारी केलेले सल्ले"},
    "note": {"en": "Note", "hi": "नोट", "mr": "नोंद"},
    "nothing": {"en": "Nothing here yet.", "hi": "अभी यहाँ कुछ नहीं।", "mr": "इथे अजून काही नाही."},
    "page": {"en": "Page", "hi": "पृष्ठ", "mr": "पृष्ठ"},
    "of": {"en": "of", "hi": "/", "mr": "/"},
    "footer_note": {
        "en": "This is your copy. If you delete your account, everything named here goes "
              "with it — including the photographs as files, not only as rows.",
        "hi": "यह आपकी प्रति है। अपना खाता हटाने पर यहाँ लिखी हर चीज़ भी मिट जाएगी — फोटो की फ़ाइलें भी, "
              "सिर्फ़ उनका रिकॉर्ड नहीं।",
        "mr": "ही तुमची प्रत आहे. तुम्ही खाते हटवल्यास इथे लिहिलेले सर्व काही त्यासोबत पुसले जाईल — फक्त "
              "नोंदीच नाहीत, तर फोटोंच्या फाइलसुद्धा."},
    "stamp_line": {"en": "Issued by AnnRakshak", "hi": "AnnRakshak द्वारा जारी",
                   "mr": "AnnRakshak कडून जारी"},
}

SECTIONS = ("account", "profile", "officer_profile", "farms", "seasons", "problems", "photographs",
            "answers", "advice", "expert_reviews", "laboratory_samples",
            "expert_questions", "second_opinions", "calls_and_visits", "followups", "live_walks",
            "field_devices", "trap_readings", "sensor_readings", "alerts", "weather_notices", "sprays", "emails_we_sent", "sms", "devices",
            "sign_ins", "known_browsers", "officer_actions", "officer_advisories")
"""Every section of erasure.export_account this report prints, in order."""


def _t(key: str, lang: str) -> str:
    return tr(L[key], lang)


def _say(prefix: str, code: str | None, lang: str, fallback: str = "—") -> str:
    """A stored code said in words: L[prefix + code], or the fallback."""
    if code is None or code == "":
        return fallback
    entry = L.get(f"{prefix}{code}")
    return tr(entry, lang) if entry else str(code).replace("_", " ").capitalize()


def _when(value, lang: str) -> date | None:
    if not value:
        return None
    if isinstance(value, (date, datetime)):
        return value if isinstance(value, date) and not isinstance(value, datetime) else value.date()
    try:
        return datetime.fromisoformat(str(value)).date()
    except ValueError:
        return None


def _day(value, lang: str = "en") -> str:
    """A date as a farmer reads one: the day, the month's name in their
    language, the year — not '2026-09-14', and not 'Sep' in a Marathi copy."""
    d = _when(value, lang)
    return local_date(d, lang) if d else "—"


class _Words:
    """What the knowledge base calls things, in the reader's language."""

    def __init__(self, kb: KB, lang: str):
        self.kb, self.lang = kb, lang

    def target(self, target: str | None) -> str:
        if not target:
            return _t("not_named", self.lang)
        if target == "healthy":
            return _t("healthy", self.lang)
        if target == "other":
            return _t("other", self.lang)
        if target == "new_photo":
            return _t("new_photo", self.lang)
        t = self.kb.targets.get(target)
        return tr(t["names"], self.lang) if t else target.replace("_", " ")

    def crop(self, crop: str | None) -> str:
        c = self.kb.crops.get(crop or "")
        return tr(c["names"], self.lang) if c else (crop or "—")

    def acres(self, n) -> str:
        return _t("acres", self.lang).format(n=f"{n:g}") if isinstance(n, (int, float)) and n else "—"

    def yes_no(self, v) -> str:
        return "—" if v is None else _t("yes" if v else "no", self.lang)

    def pref(self, v) -> str:
        return _say("pref_", v, self.lang, _t("pref_unset", self.lang))

    def why(self, reason: str | None) -> str:
        """What the app told the farmer about this reading, in their language."""
        from app.services import msg  # noqa: PLC0415  services imports a great deal; the report needs one table

        return (msg(reason, self.lang) if reason else "") or "—"


class _Report(FPDF):
    """The page furniture: a rule and a wordmark at the top, the page number
    and the promise about deletion at the foot."""

    def __init__(self, lang: str):
        super().__init__(format="A4", unit="mm")
        self.lang = lang
        self.set_auto_page_break(auto=True, margin=22)
        self.set_margins(18, 18, 18)
        self.add_font(PRIMARY, "", str(FONTS / "NotoSansDevanagari-Regular.ttf"))
        self.add_font(PRIMARY, "B", str(FONTS / "NotoSansDevanagari-Bold.ttf"))
        names = []
        for code, filename in FALLBACKS.items():
            path = FONTS / filename
            if path.exists():
                self.add_font(f"noto_{code}", "", str(path))
                names.append(f"noto_{code}")
        # Not exact: the seven fallbacks are regular faces only, and bold text
        # in their scripts must still be drawn, in regular weight.
        self.set_fallback_fonts(names, exact_match=False)
        # Devanagari is not drawn in the order it is typed; without this the
        # farmer's own language comes out as detached pieces.
        self.set_text_shaping(True)
        self.usable = self.w - self.l_margin - self.r_margin
        self.label_w = self._label_width()

    def _label_width(self) -> float:
        """Wide enough for this language's longest label, so a label never runs
        into its value — a fixed column did, in Tamil. Capped, and a label
        longer than the cap wraps inside it instead."""
        self.set_font(PRIMARY, "", 8.5)
        widest = max(self.get_string_width(_t(k, self.lang)) for k in PAIR_LABELS)
        return min(max(widest + 4, 34.0), self.usable * 0.42)

    def header(self) -> None:
        if self.page_no() == 1:
            return
        self.set_font(PRIMARY, "B", 9)
        self.set_text_color(*MUTED)
        self.cell(0, 6, "AnnRakshak", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_draw_color(*RULE)
        self.line(self.l_margin, self.get_y() + 1, self.w - self.r_margin, self.get_y() + 1)
        self.ln(5)

    def footer(self) -> None:
        self.set_y(-18)
        self.set_font(PRIMARY, "", 7)
        self.set_text_color(*MUTED)
        self.multi_cell(0, 3.4, _t("footer_note", self.lang), align=Align.L)
        self.set_y(-9)
        self.cell(0, 5, f"{_t('page', self.lang)} {self.page_no()} {_t('of', self.lang)} {{nb}}",
                  align=Align.R)


PAIR_LABELS = ("prepared_for", "prepared_on", "name", "phone", "email", "language", "joined", "last_sign_in",
               "role", "emails_setting", "sms_setting", "state", "district", "taluka", "village", "land",
               "smartphone", "consent", "crop", "variety", "area", "sown", "transplanted", "where", "located_by",
               "water", "soil", "soil_ph", "status", "harvested", "salutation", "designation", "department", "organisation",
               "employee_id", "qualification", "experience", "districts", "crops", "specialities", "languages",
               "verified", "supervisor", "office_address", "office_phone", "pincode", "block",
               "in_service_since", "posted_since", "reports_to", "declared")
"""Every label that stands beside a value, measured to size the label column."""


def _fit(pdf: _Report, text: str, width: float, size: float, smallest: float = 4.5) -> None:
    """Set a font size at which this text fits the width, down to a floor.

    The stamp is a fixed box, and "Issued by AnnRakshak" is three times longer
    in some languages than in English; it ran out of the box."""
    pdf.set_font(PRIMARY, "", size)
    while size > smallest and pdf.get_string_width(text) > width:
        size -= 0.5
        pdf.set_font(PRIMARY, "", size)


def _stamp(pdf: _Report, lang: str, when: date) -> None:
    """The mark that says this came from the app, and when.

    A farmer may hand this to somebody at a KVK or an office, so it should
    look issued rather than printed off a web page."""
    x, y, w, h = pdf.w - pdf.r_margin - 54, 18, 54, 26
    pdf.set_draw_color(*LEAF)
    pdf.set_line_width(0.5)
    pdf.rect(x, y, w, h, round_corners=True, corner_radius=3)
    if EMBLEM.exists():
        pdf.image(str(EMBLEM), x=x + 4, y=y + 5.5, w=11, h=11)
    pdf.set_xy(x + 17, y + 5)
    pdf.set_font(PRIMARY, "B", 8)
    pdf.set_text_color(*LEAF)
    pdf.cell(w - 20, 4.5, "AnnRakshak", new_x=XPos.LEFT, new_y=YPos.NEXT)
    pdf.set_x(x + 17)
    pdf.set_text_color(*MUTED)
    line = _t("stamp_line", lang)
    _fit(pdf, line, w - 21, 6)
    pdf.cell(w - 20, 4, line)
    pdf.set_xy(x + 4, y + h - 8.5)
    stamp_day = local_date(when, lang)
    _fit(pdf, stamp_day, w - 8, 6.5)
    pdf.cell(w - 8, 4, stamp_day, align=Align.C)
    pdf.set_line_width(0.2)


def _heading(pdf: _Report, text: str) -> None:
    if pdf.get_y() > pdf.h - 50:   # a heading alone at the foot of a page says nothing
        pdf.add_page()
    pdf.ln(3)
    pdf.set_font(PRIMARY, "B", 12)
    pdf.set_text_color(*LEAF)
    pdf.multi_cell(0, 7, text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_draw_color(*RULE)
    pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
    pdf.ln(2.5)


def _pair(pdf: _Report, label: str, value: str) -> None:
    """One fact: what it is, then what it says. The label wraps in its own
    column rather than running into the value."""
    if pdf.get_y() > pdf.h - 30:
        pdf.add_page()
    x, y = pdf.l_margin, pdf.get_y()
    pdf.set_font(PRIMARY, "", 8.5)
    pdf.set_text_color(*MUTED)
    pdf.set_xy(x, y)
    pdf.multi_cell(pdf.label_w - 3, 5.6, label, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    below_label = pdf.get_y()
    pdf.set_xy(x + pdf.label_w, y)
    pdf.set_font(PRIMARY, "", 9.5)
    pdf.set_text_color(*INK)
    pdf.multi_cell(0, 5.6, value or "—", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_y(max(below_label, pdf.get_y()))


def _empty(pdf: _Report, lang: str) -> None:
    pdf.set_font(PRIMARY, "", 9)
    pdf.set_text_color(*MUTED)
    pdf.cell(0, 6, _t("nothing", lang), new_x=XPos.LMARGIN, new_y=YPos.NEXT)


def _entry(pdf: _Report, pairs: list[tuple[str, str]]) -> None:
    """One field or season, as a small block of its own."""
    if pdf.get_y() > pdf.h - 45:
        pdf.add_page()
    for label, value in pairs:
        _pair(pdf, label, value)
    pdf.set_draw_color(*RULE)
    pdf.line(pdf.l_margin, pdf.get_y() + 1.5, pdf.w - pdf.r_margin, pdf.get_y() + 1.5)
    pdf.ln(4)


def _lines(pdf: _Report, text: str, width: float) -> list[str]:
    """How fpdf would wrap this text in this width, as lines."""
    return pdf.multi_cell(width, LINE, text, dry_run=True, output=MethodReturnValue.LINES) or [""]


def _table(pdf: _Report, headers: list[str], widths: list[float], rows: list[list],
           images: list[bytes | None] | None = None) -> None:
    """The sections that repeat. A farmer can hold ninety-nine alerts and a
    hundred and thirty emails; as a labelled block each that is a twenty-five
    page document nobody reads. The same rows as a table are a page or two.

    Nothing is cut to get there. A cell wraps onto as many lines as it needs:
    an SMS or a note is the farmer's own words, and a copy that ends them
    with "…" is not everything we hold. (Cutting them was also the slow part:
    it measured the string again for every character it removed.)

    `images`, when given, puts one small picture at the start of each row."""
    pic = THUMB + 3 if images is not None else 0.0
    usable = pdf.usable - pic
    widths = [w / sum(widths) * usable for w in widths]

    def head() -> None:
        pdf.set_font(PRIMARY, "B", 7.5)
        pdf.set_text_color(*MUTED)
        y = pdf.get_y()
        wrapped = [_lines(pdf, h, w - 1.5) for h, w in zip(headers, widths)]
        x = pdf.l_margin + pic
        for lines, w in zip(wrapped, widths):
            for i, line in enumerate(lines):
                pdf.set_xy(x, y + i * 3.8)
                pdf.cell(w - 1.5, 3.8, line)
            x += w
        pdf.set_y(y + max(len(x) for x in wrapped) * 3.8 + 1)
        pdf.set_draw_color(*RULE)
        pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
        pdf.ln(1.5)

    head()
    for n, row in enumerate(rows):
        pdf.set_font(PRIMARY, "", 8.5)
        texts = [str(v) if v not in (None, "") else "—" for v in row]
        wrapped = [_lines(pdf, text, w - 1.5) for text, w in zip(texts, widths)]
        height = max(max(len(x) for x in wrapped) * LINE, THUMB if images is not None else 0)
        if pdf.get_y() + height > pdf.h - 24:
            pdf.add_page()
            head()
            pdf.set_font(PRIMARY, "", 8.5)
        y = pdf.get_y()
        if images is not None and images[n]:
            pdf.image(BytesIO(images[n]), x=pdf.l_margin, y=y, w=THUMB, h=THUMB, keep_aspect_ratio=True)
        pdf.set_text_color(*INK)
        x = pdf.l_margin + pic
        for lines, w in zip(wrapped, widths):
            for i, line in enumerate(lines):
                pdf.set_xy(x, y + i * LINE)
                pdf.cell(w - 1.5, LINE, line)
            x += w
        pdf.set_y(y + height + 1.2)
    pdf.ln(2)


def _thumbnail(name: str | None) -> bytes | None:
    """A small JPEG of an uploaded photograph, or None when the file is gone.

    Small on purpose: a farmer's copy with a hundred photos is still a file
    that goes by WhatsApp, and each photo only has to be recognisable."""
    if not name:
        return None
    from PIL import Image  # noqa: PLC0415

    from app.config import UPLOAD_DIR  # noqa: PLC0415

    path = UPLOAD_DIR / name
    if not path.is_file():
        return None
    try:
        with Image.open(path) as img:
            img.draft("RGB", (240, 240))   # decode a JPEG at a fraction of its size
            img = img.convert("RGB")
            img.thumbnail((240, 240))
            out = BytesIO()
            img.save(out, "JPEG", quality=70)
            return out.getvalue()
    except (OSError, ValueError):
        return None


def _section(pdf: _Report, key: str, rows: list, draw) -> None:
    _heading(pdf, _t(key, pdf.lang))
    if not rows:
        _empty(pdf, pdf.lang)
    else:
        draw(rows)


def _notice_title(kb: KB, n: dict, lang: str) -> str:
    """A weather warning's title, rendered as the farmer saw it."""
    from app.engine import agromet  # noqa: PLC0415

    try:
        adv = {"rule": n["rule"], "severity": n.get("severity"), "category": n.get("category"), "notify": True,
               "key": n.get("key"), "values": n.get("values") or {},
               "valid_until": (n.get("valid_until") or "")[:16]}
        sent = datetime.fromisoformat(n["sent"]) if n.get("sent") else clock.now()
        return agromet.render(adv, kb.agromet, lang, n.get("crop") or "", sent)["title"]
    except (KeyError, ValueError, StopIteration, TypeError):
        return _t("warning", lang)


def build(data: dict, lang: str = "en", kb: KB | None = None) -> _Report:
    """`erasure.export_account`'s answer, laid out; render() turns it into bytes."""
    if kb is None:
        from app.kb import get_kb  # noqa: PLC0415

        kb = get_kb()
    lang = lang if lang in LANGS else "en"
    say = _Words(kb, lang)
    pdf = _Report(lang)
    pdf.set_title(_t("title", lang))
    pdf.set_author("AnnRakshak")
    pdf.add_page()

    when = clock.today()
    _stamp(pdf, lang, when)

    account = data.get("account") or {}
    pdf.set_xy(pdf.l_margin, 22)
    pdf.set_font(PRIMARY, "B", 24)
    pdf.set_text_color(*INK)
    pdf.multi_cell(pdf.usable - 58, 11, _t("title", lang), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font(PRIMARY, "", 10)
    pdf.set_text_color(*MUTED)
    pdf.multi_cell(pdf.usable - 58, 5.5, _t("subtitle", lang), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_y(max(pdf.get_y(), 46))
    pdf.ln(2)
    _pair(pdf, _t("prepared_for", lang), account.get("name") or "—")
    _pair(pdf, _t("prepared_on", lang), local_date(when, lang))

    pending = f" ({_t('unconfirmed', lang)})"
    _heading(pdf, _t("account", lang))
    _pair(pdf, _t("name", lang), account.get("name") or "—")
    _pair(pdf, _t("role", lang), _say("role_", account.get("role"), lang))
    _pair(pdf, _t("phone", lang), account.get("phone")
          or (account["pending_phone"] + pending if account.get("pending_phone") else "—"))
    _pair(pdf, _t("email", lang), account.get("email")
          or (account["email_not_yet_confirmed"] + pending if account.get("email_not_yet_confirmed") else "—"))
    _pair(pdf, _t("language", lang), LANG_NAMES.get(account.get("language") or "", "—"))
    _pair(pdf, _t("emails_setting", lang), say.pref(account.get("email_pref")))
    if account.get("role") == "farmer":
        _pair(pdf, _t("sms_setting", lang), say.pref(account.get("sms_pref")))
    _pair(pdf, _t("joined", lang), _day(account.get("joined"), lang))
    _pair(pdf, _t("last_sign_in", lang), _day(account.get("last_sign_in"), lang))

    profile = data.get("profile") or {}
    if profile:
        _heading(pdf, _t("place", lang))
        _pair(pdf, _t("state", lang), profile.get("state") or "—")
        _pair(pdf, _t("district", lang), profile.get("district") or "—")
        _pair(pdf, _t("taluka", lang), profile.get("taluka") or "—")
        _pair(pdf, _t("village", lang), profile.get("village") or "—")
        _pair(pdf, _t("land", lang), say.acres(profile.get("total_land_acres")))
        _pair(pdf, _t("smartphone", lang), say.yes_no(profile.get("has_smartphone_data")))
        _pair(pdf, _t("consent", lang), _day(profile.get("consent_given_at"), lang))

    officer = data.get("officer_profile") or {}
    if officer:
        _officer(pdf, officer, say)

    farms = data.get("farms") or []
    _heading(pdf, _t("farms", lang))
    if not farms:
        _empty(pdf, lang)
    for f in farms:
        loc = f.get("location") or {}
        where = ", ".join(x for x in (f.get("village"), f.get("taluka"), f.get("district"), f.get("state")) if x)
        if loc.get("lat") is not None:
            where = f"{where or '—'}  ({loc['lat']:.4f}, {loc['lon']:.4f})"
        _entry(pdf, [
            (_t("crop", lang), say.crop(f.get("crop"))),
            (_t("variety", lang), f.get("variety") or "—"),
            (_t("area", lang), say.acres(f.get("area_acres"))),
            (_t("transplanted" if f.get("date_basis") == "transplanted" else "sown", lang),
             _day(f.get("sowing_date"), lang)),
            (_t("status", lang), _say("field_", f.get("status"), lang)),
            (_t("harvested", lang), _day(f.get("harvested_on"), lang)),
            (_t("where", lang), where or "—"),
            (_t("located_by", lang), _t("loc_gps" if f.get("location_source") == "gps" else "loc_place", lang)),
            (_t("water", lang), _say("irr_", f.get("irrigation"), lang)),
            (_t("soil", lang), f.get("soil") or "—"),
            (_t("soil_ph", lang), f"{f['soil_ph']:g}" if f.get("soil_ph") is not None else "—"),
            (_t("phone", lang), f.get("phone") or "—"),
            (_t("email", lang), f.get("email") or "—"),
        ])

    _section(pdf, "seasons", data.get("seasons") or [], lambda rows: _table(
        pdf, [_t("season", lang), _t("crop", lang), _t("sown", lang), _t("harvested", lang), _t("your_note", lang)],
        [0.8, 1.2, 1.3, 1.3, 3],
        [[s.get("season_no"), say.crop(s.get("crop")) + (f" ({s['variety']})" if s.get("variety") else ""),
          _day(s.get("sowing_date"), lang), _day(s.get("harvested_on"), lang), s.get("note")] for s in rows]))

    _section(pdf, "problems", data.get("problems") or [], lambda rows: _table(
        pdf, [_t("problem", lang), _t("crop", lang), _t("status", lang), _t("opened", lang), _t("closed", lang)],
        [3, 1.2, 1, 1.3, 1.3],
        [[say.target(p.get("target")), say.crop(p.get("crop")), _say("st_", p.get("status"), lang),
          _day(p.get("opened"), lang), _day(p.get("resolved"), lang)] for p in rows]))

    photos = data.get("photographs") or []
    _section(pdf, "photographs", photos, lambda rows: _table(
        pdf, [_t("taken", lang), _t("what_said", lang), _t("what_seen", lang), _t("why", lang)],
        [1.2, 1.4, 1.6, 3],
        [[_day(ph.get("taken"), lang), _say("out_", ph.get("what_the_app_said"), lang),
          say.target(ph.get("what_it_saw")) if ph.get("what_it_saw") else "—",
          say.why(ph.get("why"))] for ph in rows],
        images=[_thumbnail(ph.get("file")) for ph in rows]))

    _section(pdf, "answers", data.get("answers") or [], lambda rows: _table(
        pdf, [_t("question", lang), _t("answer", lang), _t("at", lang)], [3, 3, 1.2],
        [[o.get("question") if o.get("kind") != "field_note" else _t("your_words", lang), o.get("answer"),
          _day(o.get("at"), lang)] for o in rows]))

    _section(pdf, "advice", data.get("advice") or [], lambda rows: _table(
        pdf, [_t("problem", lang), _t("from", lang), _t("at", lang)], [3, 1.2, 1.2],
        [[say.target(a.get("target")), _t("from_expert" if a.get("from") == "expert" else "from_model", lang),
          _day(a.get("at"), lang)] for a in rows]))

    _section(pdf, "expert_reviews", data.get("expert_reviews") or [], lambda rows: _table(
        pdf, [_t("opened", lang), _t("why_sent", lang), _t("verdict", lang), _t("expert", lang),
              _t("expert_note", lang)],
        [1.1, 2.4, 1.8, 1.2, 2.4],
        [[_day(c.get("opened"), lang), say.why(c.get("why")), _verdict(c, say), c.get("expert"),
          (c.get("notes") or "—") + (f" — {_t('lab', lang)}" if c.get("referred_to_lab") else "")]
         for c in rows]))

    _section(pdf, "laboratory_samples", data.get("laboratory_samples") or [], lambda rows: _table(
        pdf, [_t("laboratory", lang), _t("result", lang), _t("at", lang)], [2.4, 3, 1.2],
        [[kb.lab_name(kb.lab(x.get("laboratory")), lang) if kb.lab(x.get("laboratory")) else x.get("laboratory"),
          " — ".join(v for v in (say.target(x["result"]) if x.get("result") else _say("lr_", x.get("status"), lang),
                                 x.get("notes")) if v),
          _day(x.get("sent"), lang)] for x in rows]))

    def asked(q: dict) -> str:
        """The question as the farmer read it."""
        if q.get("in_their_words"):
            return q["in_their_words"]
        key = q.get("question") or ""
        cue = next((c for c in kb.cues if key == talk.CUE + c["id"]), None)
        return tr(cue["question"] if cue else talk.READY[key]["text"], lang) if cue or key in talk.READY else key

    def said(q: dict) -> str:
        name = tr(talk.CHOICES[q["answer"]], lang) if q.get("answer") in talk.CHOICES else None
        return " · ".join(x for x in (name, _t("sent_photo", lang) if q.get("photo") else None, q.get("your_words"))
                          if x) or _t("not_answered", lang)

    _section(pdf, "expert_questions", data.get("expert_questions") or [], lambda rows: _table(
        pdf, [_t("question_asked", lang), _t("answer", lang), _t("at", lang)], [3, 2.4, 1.2],
        [[asked(q), said(q), _day(q.get("asked"), lang)] for q in rows]))

    _section(pdf, "second_opinions", data.get("second_opinions") or [], lambda rows: _table(
        pdf, [_t("opinion_of", lang), _t("answer", lang), _t("at", lang)], [1.8, 3, 1.2],
        [[o.get("asked_of"), " · ".join(x for x in (say.target(o.get("label")) if o.get("label") else None,
                                                    o.get("reply")) if x) or _t("not_answered", lang),
          _day(o.get("asked"), lang)] for o in rows]))

    _section(pdf, "calls_and_visits", data.get("calls_and_visits") or [], lambda rows: _table(
        pdf, [_t("kind", lang), _t("answer", lang), _t("at", lang)], [1.4, 3.4, 1.2],
        [[_say("ct_", c.get("kind"), lang),
          " · ".join(x for x in (_say("ct_", c.get("outcome"), lang), c.get("note")) if x),
          _day(c.get("at"), lang)] for c in rows]))

    _section(pdf, "followups", data.get("followups") or [], lambda rows: _table(
        pdf, [_t("due", lang), _t("answer", lang), _t("at", lang)], [1.2, 2, 1.2],
        [[_day(f.get("due_on"), lang), _say("fu_", f.get("response"), lang, _t("not_answered", lang)),
          _day(f.get("answered"), lang)] for f in rows]))

    _section(pdf, "live_walks", data.get("live_walks") or [], lambda rows: _table(
        pdf, [_t("at", lang), _t("where", lang), _t("frames", lang), _t("found_in_walk", lang)],
        [1.2, 1.8, 0.7, 3],
        [[_day(w.get("started"), lang),
          f"{w['location']['lat']:.4f}, {w['location']['lon']:.4f}"
          if (w.get("location") or {}).get("lat") is not None else "—",
          w.get("frames"),
          ", ".join(say.target(t) for t in (w.get("found") or []) + (w.get("possible") or []))
          or _t("nothing_seen", lang)] for w in rows]))

    _section(pdf, "field_devices", data.get("field_devices") or [], lambda rows: _table(
        pdf, [_t("device", lang), _t("readings", lang), _t("added", lang)], [3, 1, 1.2],
        [[x.get("name"), x.get("readings") or 0, _day(x.get("added"), lang)] for x in rows]))

    _section(pdf, "trap_readings", data.get("trap_readings") or [], lambda rows: _table(
        pdf, [_t("problem", lang), _t("count", lang), _t("traps", lang), _t("nights", lang), _t("at", lang)],
        [3, 0.8, 0.8, 0.8, 1.2],
        [[say.target(t.get("target")), t.get("count"), t.get("traps"), t.get("nights"),
          _day(t.get("recorded_on"), lang)] for t in rows]))

    _section(pdf, "sensor_readings", data.get("sensor_readings") or [], lambda rows: _table(
        pdf, [_t("at", lang), _t("humidity", lang), _t("temp", lang), _t("rain", lang), _t("soil_ph", lang)],
        [1.2, 1, 1.4, 1, 1],
        [[_day(r.get("on"), lang), r.get("rh_max"),
          "–".join(f"{v:g}" for v in (r.get("t_min"), r.get("t_max")) if v is not None) or None,
          r.get("rain_mm"), r.get("soil_ph")] for r in rows]))

    _section(pdf, "alerts", data.get("alerts") or [], lambda rows: _table(
        pdf, [_t("problem", lang), _t("level", lang), _t("issued", lang), _t("found", lang)],
        [3, 1.2, 1.4, 1.6],
        [[say.target(a.get("target")), _say("lv_", a.get("level"), lang), _day(a.get("issued_on"), lang),
          _say("oc_", a.get("what_you_found") or "open", lang)] for a in rows]))

    _section(pdf, "weather_notices", data.get("weather_notices") or [], lambda rows: _table(
        pdf, [_t("warning", lang), _t("issued", lang), _t("read_on", lang)], [4, 1.2, 1.2],
        [[_notice_title(kb, n, lang), _day(n.get("sent"), lang), _day(n.get("read"), lang)] for n in rows]))

    _section(pdf, "sprays", data.get("sprays") or [], lambda rows: _table(
        pdf, [_t("product", lang), _t("at", lang)], [3, 1.4],
        [[x.get("product"), _day(x.get("at"), lang)] for x in rows]))

    _section(pdf, "emails", data.get("emails_we_sent") or [], lambda rows: _table(
        pdf, [_t("subject", lang), _t("kind", lang), _t("to", lang), _t("at", lang)], [4, 1.1, 1.8, 1.2],
        [[e.get("subject"), _say("mk_", e.get("kind"), lang), e.get("to"), _day(e.get("at"), lang)]
         for e in rows]))

    _section(pdf, "sms", data.get("sms") or [], lambda rows: _table(
        pdf, [_t("message", lang), _t("kind", lang), _t("from", lang), _t("at", lang)], [4, 1.3, 1.1, 1.2],
        [[m.get("text"), _say("sk_", m.get("kind") if f"sk_{m.get('kind')}" in L else "other", lang),
          _t("sms_in" if m.get("direction") == "in" else "sms_out", lang), _day(m.get("at"), lang)]
         for m in rows]))

    _section(pdf, "devices", data.get("devices") or [], lambda rows: _table(
        pdf, [_t("added", lang), _t("last_reached", lang)], [1, 1],
        [[_day(d.get("added"), lang), _day(d.get("last_reached"), lang)] for d in rows]))

    _section(pdf, "sign_ins", data.get("sign_ins") or [], lambda rows: _table(
        pdf, [_t("started", lang), _t("last_seen", lang), _t("device", lang)], [1.2, 1.2, 4],
        [[_day(x.get("started"), lang), _day(x.get("last_seen"), lang), x.get("device")] for x in rows]))

    _section(pdf, "known_browsers", data.get("known_browsers") or [], lambda rows: _table(
        pdf, [_t("browser", lang), _t("first_seen", lang), _t("last_seen", lang), _t("one_tap_until", lang)],
        [2.4, 1.2, 1.2, 1.6],
        [[x.get("browser"), _day(x.get("first_seen"), lang), _day(x.get("last_seen"), lang),
          _day(x.get("one_tap_until"), lang)] for x in rows]))

    if officer or data.get("officer_actions") or data.get("officer_advisories"):
        _section(pdf, "officer_actions", data.get("officer_actions") or [], lambda rows: _table(
            pdf, [_t("action", lang), _t("at", lang)], [3, 1.2],
            [[str(a.get("action") or "").replace("_", " ").capitalize()
              + (f" #{a['subject_id']}" if a.get("subject_id") else ""), _day(a.get("at"), lang)] for a in rows]))
        _section(pdf, "officer_advisories", data.get("officer_advisories") or [], lambda rows: _table(
            pdf, [_t("problem", lang), _t("districts", lang), _t("note", lang), _t("at", lang)], [2, 2, 3, 1.2],
            [[say.target(a.get("target")), ", ".join(a.get("districts") or []), a.get("note"),
              _day(a.get("at"), lang)] for a in rows]))
    return pdf


def _verdict(c: dict, say: _Words) -> str:
    """What the expert concluded, or where the request stands."""
    if c.get("final_label"):
        return say.target(c["final_label"])
    return _t("waiting" if c.get("status") == "open" else "closed_unanswered", say.lang)


def _officer(pdf: _Report, o: dict, say: _Words) -> None:
    """An officer's own details, as they gave them at sign-up."""
    from app.db import SALUTATIONS  # noqa: PLC0415
    from app.routers.auth import DEPARTMENTS, DESIGNATIONS, QUALIFICATIONS, SPECIALITIES  # noqa: PLC0415

    lang = say.lang
    _heading(pdf, _t("officer_profile", lang))
    rows = [
        ("salutation", SALUTATIONS.get(o.get("salutation") or "")),
        ("designation", DESIGNATIONS.get(o.get("designation") or "", o.get("designation"))),
        ("department", DEPARTMENTS.get(o.get("department") or "", o.get("department"))),
        ("organisation", o.get("organisation")),
        ("employee_id", o.get("employee_id")),
        ("qualification", o.get("qualification_other")
         or QUALIFICATIONS.get(o.get("qualification") or "", o.get("qualification"))),
        ("experience", o.get("experience_years")),
        ("districts", ", ".join(o.get("districts") or [])),
        ("crops", ", ".join(say.crop(c) for c in o.get("crops") or [])),
        ("specialities", ", ".join(
            o["speciality_other"] if x == "other" and o.get("speciality_other") else SPECIALITIES.get(x, x)
            for x in o.get("specialities") or [])),
        ("languages", ", ".join(LANG_NAMES.get(x, x) for x in o.get("languages") or [])),
        ("verified", say.yes_no(o.get("verified"))),
        ("supervisor", say.yes_no(o.get("supervisor"))),
        ("office_address", o.get("office_address")),
        ("block", o.get("block")),
        ("state", o.get("state")),
        ("pincode", o.get("pincode")),
        ("office_phone", o.get("office_phone")),
        ("in_service_since", _day(o.get("joined_service_on"), lang)),
        ("posted_since", _day(o.get("posted_since"), lang)),
        ("reports_to", ", ".join(x for x in (o.get("reporting_name"), o.get("reporting_designation"),
                                             o.get("reporting_contact")) if x)),
        ("declared", _day(o.get("declared_at"), lang)),
    ]
    for key, value in rows:
        _pair(pdf, _t(key, lang), str(value) if value not in (None, "") else "—")


def render(data: dict, lang: str = "en", kb: KB | None = None) -> bytes:
    """`erasure.export_account`'s answer, as a document the farmer can keep."""
    return bytes(build(data, lang, kb).output())
