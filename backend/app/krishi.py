# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Krishi, the in-app helper.

Krishi answers questions about the app itself — how to check a plant, what a
screen or an alert means — about the farmer's own field right now (can I
spray, will it rain, should I water, what did the expert say), and about a pest,
a disease, a product or a home preparation (app.cropqa). Without a language
model every answer is an authored topic from kb/krishi.json, a sentence built
from the same data the screens show, or the advisory's own words in a template.

With one, it is grounded generation, not a free chatbot: the model reads the
question and phrases what the app's own lookups returned (app.assistant), and
the answer is checked in code before the farmer sees it (app.grounding) —
any number, amount, pesticide or trade name, or pest or disease name no lookup
gave sends it back for the fixed answer. A pesticide reaches the farmer only
from the advisory's ladder (CIB&RC-checked, chemical last) or the spray check's
verdict. When a question matches nothing well enough Krishi says so and offers
the Kisan Call Centre, rather than inventing an answer.

Matching is TF-IDF over word and character-trigram features of each topic's
example questions and keywords in every language (so "spray kab karu" and
"फवारणी कधी करू" both land on the spray window), with a small boost for
topics about the screen the farmer is on.
"""

from __future__ import annotations

import json
import math
import re
import logging
import unicodedata
from collections import Counter
from datetime import date, datetime, timedelta
from functools import lru_cache

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import assistant, cache, cropqa, desk, llm, names, services, voice
from app.i18n import local_date
from app.config import KB_DIR
from app.db import lending
from app.engine import agromet, agroweather
from app.i18n import LANGS
from app.kb import KB, tr, trl
from app.models import Alert, Farm, FarmerProfile, FollowUp, Problem
from app import clock

log = logging.getLogger("annrakshak.krishi")

MATCH_MIN = 0.14
"""Below this similarity Krishi says it didn't understand instead of guessing."""
CONFIDENT = 0.30
"""At or above this the matcher is trusted on its own and no model is called:
the common questions stay instant and work with the network down."""
PERSONAL = "my_details"
"""Not an authored topic — the id the router returns for "what crops do I grow",
"where is my field", "how much land do I have". Answered from the signed-in
farmer's own rows and nothing else (see `facts` and `_personal`)."""
SCREEN_BOOST = 0.05
KEYWORD_BOOST = 0.08
FARM_TOPICS = ("today", "weather_now", "spray_now", "irrigate_now", "risks_now", "my_cases", "my_farm")
"""Answered from the farmer's own field: they need a farm open."""
LIVE_TOPICS = (*FARM_TOPICS, "crop_support")
AUTHORED_LANGS = ("en", "hi", "mr")

# What each screen offers first, as suggestion chips.
SCREEN_CHIPS = {
    "home": ["today", "scan_photo", "weather_now", "live_check"],
    "scan": ["scan_photo", "photo_tips", "live_check", "crop_support"],
    "live": ["live_check", "photo_tips"],
    "result": ["confidence", "advice_ladder", "expert_wait", "spray_check"],
    "weather": ["spray_now", "irrigate_now", "spray_window", "weather_screen"],
    "spray": ["spray_check", "spray_now", "never_safe", "which_pesticide"],
    "alerts": ["today", "notifications", "traps", "alert_levels"],
    "history": ["my_cases", "followup", "expert_wait", "history"],
    "onboard": ["switch_farm", "language", "crop_support", "what_is_app"],
    "login": ["no_code", "signup_email", "signup_role", "privacy"],
    "signup": ["signup_role", "signup_email", "signup_location", "soil_card"],
}

# Sentences Krishi builds from live data. Other languages come from the
# translation memory (translate_i18n.py reads this module).
TEXT = {
    "hello": {"en": "Namaste{name}! I'm Krishi. Ask me anything about the app, or tap a question.",
              "hi": "नमस्ते{name}! मैं कृषि हूँ। ऐप के बारे में कुछ भी पूछें, या कोई सवाल दबाएँ।",
              "mr": "नमस्कार{name}! मी कृषी. ॲपबद्दल काहीही विचारा, किंवा एखादा प्रश्न दाबा."},
    "not_sure": {"en": "Sorry, I didn't understand that. I help with using AnnRakshak — try one of these, or ask in other words. "
                       "For anything else, call the Kisan Call Centre on 1800-180-1551 (free).",
                 "hi": "माफ़ कीजिए, मैं समझ नहीं पाया। मैं AnnRakshak चलाने में मदद करता हूँ — इनमें से कोई चुनें, या दूसरे शब्दों में पूछें। "
                       "बाकी किसी बात के लिए किसान कॉल सेंटर 1800-180-1551 (निःशुल्क) पर फ़ोन करें।",
                 "mr": "माफ करा, मला समजले नाही. मी AnnRakshak वापरण्यात मदत करतो — यापैकी एखादा निवडा, किंवा वेगळ्या शब्दांत विचारा. "
                       "इतर कशासाठीही किसान कॉल सेंटर 1800-180-1551 (मोफत) वर फोन करा."},
    "demo_farmer": {"en": "Namaste{name}! This is a demo account, so I don't answer questions here. Register your own field and I will answer about your crop, its weather and its pests.",
                    "hi": "नमस्ते{name}! यह एक डेमो खाता है, इसलिए मैं यहाँ सवालों के जवाब नहीं देता। अपना खेत दर्ज करें, फिर मैं आपकी फसल, उसके मौसम और कीटों के बारे में जवाब दूँगा।",
                    "mr": "नमस्कार{name}! हे डेमो खाते आहे, त्यामुळे मी इथे प्रश्नांची उत्तरे देत नाही. तुमचे "
                          "स्वतःचे शेत नोंदवा, मग मी तुमचे पीक, तिथले हवामान आणि किडी यांबद्दल उत्तर देईन."},
    "demo_officer": {"en": "Namaste{name}! This is a demo account, so I don't answer questions here. Register as an officer to get answers about your own district.",
                     "hi": "नमस्ते{name}! यह एक डेमो खाता है, इसलिए मैं यहाँ सवालों के जवाब नहीं देता। अपने "
                           "ज़िले के बारे में जवाब पाने के लिए अधिकारी के रूप में पंजीकरण करें।",
                     "mr": "नमस्कार{name}! हे डेमो खाते आहे, त्यामुळे मी इथे प्रश्नांची उत्तरे देत नाही. "
                           "तुमच्या जिल्ह्याबद्दल उत्तरे मिळवण्यासाठी अधिकारी म्हणून नोंदणी करा."},
    "demo_go_farmer": {"en": "Register your field", "hi": "अपना खेत दर्ज करें", "mr": "तुमचे शेत नोंदवा"},
    "demo_go_officer": {"en": "Register as an officer", "hi": "अधिकारी के रूप में पंजीकरण करें", "mr": "अधिकारी म्हणून नोंदणी करा"},
    "need_farm": {"en": "Open one of your fields first, then I can answer that from its weather and crop.",
                  "hi": "पहले अपना कोई खेत खोलें, फिर मैं उसके मौसम और फसल के हिसाब से इसका जवाब दे पाऊँगा।",
                  "mr": "आधी तुमचे एखादे शेत उघडा, मग मी तिथल्या हवामानावरून आणि पिकावरून याचे उत्तर देऊ शकेन."},
    "no_weather": {"en": "Weather for your field isn't reachable right now. Try again in a little while, or open Weather.",
                   "hi": "अभी आपके खेत का मौसम नहीं मिल रहा। थोड़ी देर में फिर कोशिश करें, या मौसम खोलें।",
                   "mr": "सध्या तुमच्या शेताचे हवामान मिळत नाही. थोड्या वेळाने पुन्हा प्रयत्न करा, किंवा हवामान उघडा."},
    "today_intro": {"en": "Today for your {crop} ({stage}, day {das}):",
                    "hi": "आज आपकी {crop} फसल के लिए ({stage}, दिन {das}):",
                    "mr": "आज तुमच्या {crop} साठी ({stage}, दिवस {das}):"},
    "today_alert": {"en": "Check for {name}: {task}", "hi": "{name} के लिए देखें: {task}",
                    "mr": "{name} साठी तपासा: {task}"},
    "today_followup": {"en": "Tell us how your crop is after treating {name} (Better / Same / Worse on Home).",
                       "hi": "{name} के इलाज के बाद फसल कैसी है, बताएँ (होम पर बेहतर / वैसी ही / बिगड़ी)।",
                       "mr": "{name} वरील उपचारानंतर पीक कसे आहे ते सांगा (होमवर बरे / तसेच / बिघडले)."},
    "today_calm": {"en": "No field checks are due and there are no weather warnings. A normal walk through the field is enough today.",
                   "hi": "कोई खेत जाँच बाकी नहीं है और मौसम की कोई चेतावनी नहीं है। आज खेत में सामान्य चक्कर काफ़ी है।",
                   "mr": "कोणतीही शेत तपासणी बाकी नाही आणि हवामानाचा इशारा नाही. आज शेतात साधी फेरी पुरेशी आहे."},
    "weather_line": {"en": "Right now {temp}°C, humidity {rh}%, {prob}% chance of rain in the next 3 hours.",
                     "hi": "अभी {temp}°C, नमी {rh}%, अगले 3 घंटों में बारिश की संभावना {prob}%।",
                     "mr": "आत्ता {temp}°C, आर्द्रता {rh}%, पुढच्या 3 तासांत पावसाची शक्यता {prob}%."},
    "weather_days": {"en": "Next 3 days: about {mm} mm of rain in all.",
                     "hi": "अगले 3 दिन: कुल लगभग {mm} मिमी बारिश।",
                     "mr": "पुढील 3 दिवस: एकूण सुमारे {mm} मिमी पाऊस."},
    "weather_dry": {"en": "Next 3 days: little or no rain expected.", "hi": "अगले 3 दिन: बारिश कम या नहीं।",
                    "mr": "पुढील 3 दिवस: पाऊस कमी किंवा नाही."},
    "spray_good": {"en": "Yes — now is a good time to spray.", "hi": "हाँ — अभी छिड़काव का अच्छा समय है।",
                   "mr": "हो — आत्ता फवारणीसाठी चांगली वेळ आहे."},
    "spray_caution": {"en": "You can spray now, but with care: {why}.", "hi": "अभी छिड़काव कर सकते हैं, पर सावधानी से: {why}।",
                      "mr": "आत्ता फवारणी करू शकता, पण काळजीपूर्वक: {why}."},
    "spray_avoid": {"en": "No — don't spray now: {why}.", "hi": "नहीं — अभी छिड़काव न करें: {why}।",
                    "mr": "नाही — आत्ता फवारणी करू नका: {why}."},
    "spray_next": {"en": "Next good time: {when}.", "hi": "अगला अच्छा समय: {when}।", "mr": "पुढची चांगली वेळ: {when}."},
    "spray_none": {"en": "There's no good spraying window in the next 48 hours.",
                   "hi": "अगले 48 घंटों में छिड़काव का कोई अच्छा समय नहीं है।",
                   "mr": "पुढच्या 48 तासांत फवारणीसाठी चांगली वेळ नाही."},
    "spray_first": {"en": "Before any spray, check the product in Spray check.",
                    "hi": "कोई भी छिड़काव करने से पहले 'छिड़काव जाँच' में दवा जाँच लें।",
                    "mr": "कोणतीही फवारणी करण्यापूर्वी 'फवारणी तपासणी'त औषध तपासा."},
    "today": {"en": "today", "hi": "आज", "mr": "आज"},
    "tomorrow": {"en": "tomorrow", "hi": "कल", "mr": "उद्या"},
    "water_irrigate": {"en": "Yes, your {crop} likely needs water: it used about {etc} mm this week and useful rain gave {rain} mm. "
                             "Check that the soil is dry 5 cm down, then irrigate.",
                       "hi": "हाँ, आपकी {crop} फसल को शायद पानी चाहिए: इस हफ़्ते उसने लगभग {etc} मिमी पानी "
                             "लिया और काम की बारिश {rain} मिमी हुई। देखें कि मिट्टी 5 सेमी नीचे तक सूखी है, "
                             "फिर सिंचाई करें।",
                       "mr": "हो, तुमच्या {crop} पिकाला बहुधा पाणी हवे: या आठवड्यात त्याने सुमारे {etc} मिमी "
                             "पाणी वापरले आणि उपयोगी पाऊस {rain} मिमी झाला. माती 5 सेमी खोलीपर्यंत कोरडी आहे "
                             "का ते पाहा, मग पाणी द्या."},
    "water_hold_rain": {"en": "Hold irrigation — useful rain is expected in the next 3 days ({mm} mm).",
                        "hi": "सिंचाई रोकें — अगले 3 दिनों में काम की बारिश ({mm} मिमी) की उम्मीद है।",
                        "mr": "सिंचन थांबवा — पुढच्या 3 दिवसांत उपयोगी पाऊस ({mm} मिमी) अपेक्षित आहे."},
    "water_ok": {"en": "No irrigation needed now — the week's rain has covered what your crop used.",
                 "hi": "अभी सिंचाई की ज़रूरत नहीं — हफ़्ते की बारिश ने फसल की ज़रूरत पूरी कर दी है।",
                 "mr": "आत्ता सिंचनाची गरज नाही — आठवड्याच्या पावसाने पिकाची गरज भागवली आहे."},
    "water_stop_stage": {"en": "Your crop is maturing — irrigation is normally stopped at this stage.",
                         "hi": "फसल पक रही है — इस अवस्था में आम तौर पर सिंचाई बंद कर दी जाती है।",
                         "mr": "पीक पक्व होत आहे — या अवस्थेत सहसा सिंचन थांबवले जाते."},
    # A rainfed field: no well or canal, so the answer is never 'irrigate'.
    "water_dry": {"en": "Your {crop} is short of water: it used about {etc} mm this week and useful rain gave {rain} mm. "
                        "Hoe lightly between rows and mulch with crop residue to keep the moisture in; hold fertiliser until it rains.",
                  "hi": "आपकी {crop} फसल को पानी कम मिल रहा है: इस हफ़्ते लगभग {etc} मिमी पानी लगा और काम की "
                        "बारिश से {rain} मिमी मिला। नमी बचाने के लिए कतारों के बीच हल्की गुड़ाई करें और फसल "
                        "अवशेष बिछाएँ; बारिश तक खाद रोकें।",
                  "mr": "तुमच्या {crop} पिकाला पाणी कमी पडत आहे: या आठवड्यात सुमारे {etc} मिमी पाणी लागले आणि उपयोगी पावसातून {rain} मिमी मिळाले. "
                        "ओलावा टिकवण्यासाठी ओळींमध्ये हलकी कोळपणी करा व पिकाचे अवशेष पसरा; पाऊस येईपर्यंत खत थांबवा."},
    "water_rain_due": {"en": "Your crop is short of water, but useful rain is expected in the next 3 days ({mm} mm).",
                       "hi": "फसल को पानी कम मिला है, पर अगले 3 दिनों में काम की बारिश की उम्मीद है ({mm} मिमी)।",
                       "mr": "पिकाला पाणी कमी पडले आहे, पण पुढील 3 दिवसांत उपयोगी पावसाचा अंदाज आहे ({mm} मिमी)."},
    "water_unknown": {"en": "There isn't enough recent weather for your field to judge water yet. Push a finger 5 cm into the soil: if it's dry, irrigate.",
                      "hi": "आपके खेत के पानी का अंदाज़ा लगाने के लिए अभी मौसम के पर्याप्त आँकड़े नहीं हैं। "
                            "मिट्टी में उंगली 5 सेमी अंदर तक डालें: सूखी हो तो सिंचाई करें।",
                      "mr": "तुमच्या शेताला पाणी हवे का ते ठरवण्यासाठी अद्याप पुरेशी हवामान माहिती नाही. मातीत "
                            "5 सेमी खोल बोट घाला: कोरडी असेल तर पाणी द्या."},
    "risks_intro": {"en": "The weather and your crop's growth stage favour these now:",
                    "hi": "अभी का मौसम और फसल की अवस्था इनके लिए अनुकूल है:",
                    "mr": "सध्याचे हवामान आणि पिकाची अवस्था पुढील किडी-रोगांना पोषक आहे:"},
    "risks_none": {"en": "Nothing is favoured strongly right now. AnnRakshak keeps checking every day and will alert you.",
                   "hi": "अभी मौसम किसी कीट या रोग के लिए ज़्यादा अनुकूल नहीं है। AnnRakshak रोज़ जाँचता रहता "
                         "है और आपको अलर्ट करेगा।",
                   "mr": "सध्या कोणत्याही किडीसाठी किंवा रोगासाठी परिस्थिती फारशी पोषक नाही. AnnRakshak रोज "
                         "तपासत राहते आणि तुम्हाला सूचना देईल."},
    "level_high": {"en": "high risk", "hi": "अधिक जोखिम", "mr": "जास्त धोका"},
    "level_medium": {"en": "risk", "hi": "जोखिम", "mr": "धोका"},
    "level_low": {"en": "watch", "hi": "नज़र रखें", "mr": "लक्ष ठेवा"},
    "cases_none": {"en": "You haven't reported any problems on this field yet. Photograph a sick plant to start.",
                   "hi": "आपने इस खेत पर अभी कोई समस्या दर्ज नहीं की है। शुरू करने के लिए बीमार पौधे की फोटो लें।",
                   "mr": "तुम्ही या शेतावर अद्याप कोणतीही समस्या नोंदवली नाही. सुरुवात करण्यासाठी आजारी रोपाचा फोटो घ्या."},
    "cases_intro": {"en": "Your latest problems:", "hi": "आपकी हाल की समस्याएँ:", "mr": "तुमच्या अलीकडील समस्या:"},
    "case_waiting": {"en": "{name}: with an expert, who answers by {when}.",
                     "hi": "{name}: विशेषज्ञ के पास है, जवाब {when}।",
                     "mr": "{name}: तज्ज्ञांकडे आहे, उत्तर {when}."},
    "case_unplaced": {"en": "{name}: waiting for an expert to take it — number {pos} in the queue.",
                      "hi": "{name}: किसी विशेषज्ञ के लेने का इंतज़ार — कतार में नंबर {pos}।",
                      "mr": "{name}: अजून कोणत्याही तज्ज्ञाने हे पाहायला घेतलेले नाही — रांगेत क्रमांक {pos}."},
    "case_at_lab": {"en": "The sample is with {lab}; the result has not come yet.",
                    "hi": "नमूना {lab} के पास है; परिणाम अभी नहीं आया है।",
                    "mr": "नमुना {lab} येथे आहे; निकाल अजून आलेला नाही."},
    "case_lab_found": {"en": "{name}: this is what {lab} found in the sample.",
                       "hi": "{name}: नमूने की जाँच में यह मिला — {lab}।",
                       "mr": "{name}: नमुन्याच्या तपासणीत हे आढळले — {lab}."},
    "case_confirmed": {"en": "{name}: confirmed by {expert}.", "hi": "{name}: {expert} ने पुष्टि की।",
                       "mr": "{name}: {expert} यांनी खात्री केली."},
    "case_corrected": {"en": "{name}: corrected by {expert}.", "hi": "{name}: {expert} ने सुधारा।",
                       "mr": "{name}: {expert} यांनी दुरुस्त केले."},
    "case_advised": {"en": "{name}: advice given — see What to do.", "hi": "{name}: सलाह दी गई — 'क्या करें' देखें।",
                     "mr": "{name}: सल्ला दिला — 'काय करावे' पाहा."},
    "case_open": {"en": "{name}: open.", "hi": "{name}: अभी जारी है।", "mr": "{name}: चालू आहे."},
    "case_resolved": {"en": "{name}: resolved.", "hi": "{name}: सुलझ गई।", "mr": "{name}: सुटली."},
    "case_unknown": {"en": "Photo sent for checking", "hi": "जाँच के लिए भेजी गई फोटो", "mr": "तपासणीसाठी पाठवलेला फोटो"},
    "case_note": {"en": "Expert's note: {note}", "hi": "विशेषज्ञ की टिप्पणी: {note}", "mr": "तज्ज्ञांची टीप: {note}"},
    "crops_photo": {"en": "A photo or a live check identifies diseases and pests on {crops}.",
                    "hi": "फोटो या लाइव जाँच {crops} के रोग और कीट पहचानती है।",
                    "mr": "फोटो किंवा थेट तपासणी {crops} चे रोग व किडी ओळखते."},
    "crops_other": {"en": "{crops}: everything else works — weather warnings, pest-risk alerts, trap counts, spray "
                          "and water advice — and you can send close-ups to an expert. Photo checks for them are being added.",
                    "hi": "{crops}: बाकी सब चलता है — मौसम चेतावनी, कीट-खतरे के अलर्ट, ट्रैप की गिनती, छिड़काव "
                          "और पानी की सलाह — और आप पास से ली गई फोटो विशेषज्ञ को भेज सकते हैं। इनकी फोटो जाँच "
                          "जोड़ी जा रही है।",
                    "mr": "{crops}: बाकी सर्व चालते — हवामान इशारे, किडीच्या धोक्याच्या सूचना, सापळा नोंद, "
                          "फवारणी व पाण्याचा सल्ला — आणि जवळून घेतलेले फोटो तज्ज्ञांना पाठवता येतात. त्यांची "
                          "फोटो तपासणी जोडली जात आहे."},
    "crops_trained": {"en": "The model is trained on ICAR photos and field photos from Indian fields.",
                      "hi": "मॉडल ने ICAR की तस्वीरों और भारतीय खेतों की फोटो से सीखा है।",
                      "mr": "मॉडेल ICAR च्या फोटोंवर आणि भारतीय शेतांतील फोटोंवर शिकले आहे."},
    "farm_line": {"en": "Crop: {crop}. Place: {place}. Sown on {sown}. Age: {das} days. Stage: {stage}. Field: {area} acres.",
                  "hi": "फसल: {crop}। जगह: {place}। बुवाई: {sown}। उम्र: {das} दिन। अवस्था: {stage}। खेत: {area} एकड़।",
                  "mr": "पीक: {crop}. ठिकाण: {place}. पेरणी: {sown}. वय: {das} दिवस. अवस्था: {stage}. क्षेत्र: {area} एकर."},
}

# Buttons Krishi attaches to live answers.
GO = {
    "home": {"to": "/app", "label": {"en": "Open Home", "hi": "होम खोलें", "mr": "होम उघडा"}},
    "weather": {"to": "/app/weather", "label": {"en": "Open Weather", "hi": "मौसम खोलें", "mr": "हवामान उघडा"}},
    "alerts": {"to": "/app/alerts", "label": {"en": "Open Alerts", "hi": "अलर्ट खोलें", "mr": "सूचना उघडा"}},
    "spray": {"to": "/app/spray", "label": {"en": "Open Spray check", "hi": "छिड़काव जाँच खोलें",
                                            "mr": "फवारणी तपासणी उघडा"}},
    "scan": {"to": "/app/scan", "label": {"en": "Open Scan", "hi": "जाँच खोलें", "mr": "तपासणी उघडा"}},
    "history": {"to": "/app/history", "label": {"en": "Open History", "hi": "इतिहास खोलें", "mr": "इतिहास उघडा"}},
}


def _t(key: str, lang: str, **kw) -> str:
    return tr(TEXT[key], lang).format(**kw)


# --------------------------------------------------------------------------
# Knowledge base and index
# --------------------------------------------------------------------------

def load() -> dict:
    return json.loads((KB_DIR / "krishi.json").read_text(encoding="utf-8"))


def validate(data: dict) -> list[str]:
    """Problems with kb/krishi.json; the app refuses to start on any."""
    errors: list[str] = []
    screens, routes = set(data["screens"]), set(data["routes"])
    ids = [t["id"] for t in data["topics"]]
    if len(ids) != len(set(ids)):
        errors.append("duplicate topic ids")
    for t in data["topics"]:
        tid = t["id"]
        live = t.get("live", False)
        if live and tid not in LIVE_TOPICS:
            errors.append(f"{tid}: marked live but no live answer is implemented")
        if not live and not all(t.get("answer", {}).get(lang) for lang in AUTHORED_LANGS):
            errors.append(f"{tid}: answer missing in one of {AUTHORED_LANGS}")
        if not all(t.get("ask", {}).get(lang) for lang in AUTHORED_LANGS):
            errors.append(f"{tid}: example questions missing in one of {AUTHORED_LANGS}")
        if "steps" in t and not all(t["steps"].get(lang) for lang in AUTHORED_LANGS):
            errors.append(f"{tid}: steps missing in one of {AUTHORED_LANGS}")
        for s in t["screens"]:
            if s not in screens:
                errors.append(f"{tid}: unknown screen {s}")
        for g in t.get("go", []):
            if g["to"] not in routes or not all(g["label"].get(lang) for lang in AUTHORED_LANGS):
                errors.append(f"{tid}: bad button {g}")
    known = set(ids)
    for screen, chips in SCREEN_CHIPS.items():
        errors += [f"chip {c} on {screen}: no such topic" for c in chips if c not in known]
    return errors


_SPACE = re.compile(r"\s+")


def normalise(text: str) -> str:
    """Lower case, NFC, punctuation and symbols to spaces. Keeps letters, marks
    (Indic vowel signs) and digits of every script."""
    text = unicodedata.normalize("NFC", text or "").lower()
    out = "".join(" " if unicodedata.category(ch)[0] in "PSZC" else ch for ch in text)
    return _SPACE.sub(" ", out).strip()


# Words that carry no meaning for matching (question filler in English,
# Hindi, Marathi and their romanised spellings).
STOP = frozenset("""
a an the is are am was were be to of in on at for with and or my me i you your it this that these those do does
did can could should would will shall how what why when where which who please tell about there here any some
kya kyu kyon hai hain ka ki ke ko se me mein mai main mera meri mere tum aap kar karo karna aur ya bhi ho hoga
kay kaay aahe ahe ka ki la na ne va ani mi majha majhi maze tumhi kasa kashi kase kiti
क्या है हैं का की के को से में मैं मेरा मेरी मेरे आप कर करें और या भी हो
काय आहे आहेत का ची चा चे ला ने व आणि मी माझा माझी माझे तुम्ही कसा कशी कसे
""".split())


def features(text: str) -> Counter:
    words = [w for w in normalise(text).split() if w not in STOP]
    f: Counter = Counter()
    for w in words:
        f["w:" + w] += 1
        padded = f" {w} "
        if len(w) < 3:
            continue
        for i in range(len(padded) - 2):
            f[padded[i:i + 3]] += 1
    return f


class Index:
    def __init__(self, topics: list[dict], langs: tuple[str, ...] = LANGS):
        self.topics = {t["id"]: t for t in topics}
        docs: dict[str, Counter] = {}
        self.keys: dict[str, set[str]] = {}
        for t in topics:
            text = []
            for lang in langs:  # machine languages come from the translation memory
                text += trl(t["ask"], lang) if lang not in AUTHORED_LANGS else t["ask"].get(lang, [])
            text += t.get("keys", [])
            docs[t["id"]] = features(" . ".join(text))
            self.keys[t["id"]] = {normalise(k) for k in t.get("keys", []) if normalise(k)}
        df: Counter = Counter()
        for f in docs.values():
            df.update(f.keys())
        n = len(docs)
        self.idf = {k: math.log((n + 1) / (v + 1)) + 1 for k, v in df.items()}
        self.vecs = {tid: self._weigh(f) for tid, f in docs.items()}

    def _weigh(self, f: Counter) -> dict[str, float]:
        v = {k: (1 + math.log(c)) * self.idf.get(k, 0.0) for k, c in f.items() if k in self.idf}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {k: x / norm for k, x in v.items()}

    def rank(self, query: str, screen: str | None) -> list[tuple[str, float]]:
        q = self._weigh(features(query))
        if not q:
            return []
        words = f" {normalise(query)} "
        scores = []
        for tid, v in self.vecs.items():
            s = sum(x * v.get(k, 0.0) for k, x in q.items())
            if any(f" {k} " in words for k in self.keys[tid]):
                s += KEYWORD_BOOST
            if screen and screen in self.topics[tid]["screens"]:
                s += SCREEN_BOOST
            scores.append((tid, round(s, 4)))
        return sorted(scores, key=lambda x: -x[1])


@lru_cache(maxsize=1)
def index() -> Index:
    data = load()
    errors = validate(data)
    if errors:
        raise ValueError("kb/krishi.json: " + "; ".join(errors))
    return Index(data["topics"])


@lru_cache(maxsize=1)
def _odia_index() -> Index:
    """Odia questions are matched against Odia and English only. Odia is in no
    app menu (Bhashini cannot speak it), so its phrasings stay out of the shared
    index, where every language added dilutes the others."""
    return Index(load()["topics"], ("en", "od"))


def index_for(lang: str) -> Index:
    return _odia_index() if lang == "od" else index()


# --------------------------------------------------------------------------
# Answers
# --------------------------------------------------------------------------

def _chip(t: dict, lang: str) -> dict:
    return {"id": t["id"], "text": (trl(t["ask"], lang) if lang not in AUTHORED_LANGS else t["ask"][lang])[0]}


def _go(items: list[dict], lang: str) -> list[dict]:
    return [{"to": g["to"], "label": tr(g["label"], lang)} for g in items]


def suggestions(screen: str | None, lang: str, exclude: tuple[str, ...] = ()) -> list[dict]:
    idx = index()
    ids = SCREEN_CHIPS.get(screen or "", SCREEN_CHIPS["home"])
    return [_chip(idx.topics[i], lang) for i in ids if i not in exclude][:4]


def hello(screen: str | None, lang: str, name: str | None) -> dict:
    first = name.split()[0] if name and not name.lower().startswith("demo") else ""
    return {"text": _t("hello", lang, name=f" {first}" if first else ""), "suggestions": suggestions(screen, lang)}


# --------------------------------------------------------------------------
# Answering in the farmer's own voice
# --------------------------------------------------------------------------

SCRIPTS = [  # Unicode block -> language
    ((0x0980, 0x09FF), "bn"), ((0x0A00, 0x0A7F), "pa"), ((0x0A80, 0x0AFF), "gu"), ((0x0B80, 0x0BFF), "ta"),
    ((0x0B00, 0x0B7F), "od"), ((0x0C00, 0x0C7F), "te"), ((0x0C80, 0x0CFF), "kn"), ((0x0D00, 0x0D7F), "ml"), ((0x0900, 0x097F), "deva"),
]

ROMAN = {  # everyday words farmers type in English letters, per language
    "hi": "kya kyaa hai h hain hoga hogi aaj aj kal mera meri mere kab karu karoon karna nahi nhi kaise kitna "
          "kitni ka ki ke ko mein mausam barish baarish dawa dawai khet fasal paani pani chhidkav kyu kyun "
          "batao bata sakta sakte abhi raha rahi gaya kaun konsi",
    "mr": "kay kaay ahe aahe majha majhi maza mazi kadhi kasa kashi paus sheti pik kiti karaycha udya "
          "fawarni favarni havaman zala nahi",
    "bn": "ache achhe amar amake kobe kemon kothay kichu brishti chas jol korbo hobe bolo keno",
    "ta": "enna epdi eppadi naan enaku inniku indru naalai mazhai vayal payir thanni eppo sollu iruku irukku",
    "te": "emi ela naaku ivala eeroju repu varsham panta polam neellu eppudu cheppu undi ledu",
    "kn": "enu hege nanna nange indu naale male bele hola neeru yavaga heli ide",
    "ml": "enthu entha engane ente enikku innu mazha vila vellam eppol parayu undo",
    "gu": "shu kem che chhe maru mari aaje kale varsad khetar paak kyare kaho nathi",
    "pa": "kiven ajj meenh kado dasso kinna",
}
_ROMAN = {lang: set(words.split()) for lang, words in ROMAN.items()}


def register(text: str | None, app_lang: str) -> tuple[str, bool]:
    """The language the farmer wrote in, and whether in English letters.

    An Indian script decides the language (Devanagari follows the app between
    Hindi and Marathi). English letters are English unless the words are a
    romanised Indian language ("aj ka weather kya h" is Hindi); a tie goes to
    the app's language. No question text (a tapped chip): the app's language."""
    s = (text or "").strip()
    if not s:
        return app_lang, False
    counts: Counter = Counter()
    latin = 0
    for ch in s:
        o = ord(ch)
        if ch.isascii() and ch.isalpha():
            latin += 1
            continue
        for (lo, hi), code in SCRIPTS:
            if lo <= o <= hi:
                counts[code] += 1
                break
    if counts and counts.most_common(1)[0][1] >= latin:
        code = counts.most_common(1)[0][0]
        if code == "deva":
            code = app_lang if app_lang in ("hi", "mr") else "hi"
        return code, False
    words = set(re.findall(r"[a-z]+", s.lower()))
    scores = {lang: len(words & vocab) for lang, vocab in _ROMAN.items()}
    top = max(scores.values())
    if top == 0:
        return "en", False
    tied = [lang for lang, n in scores.items() if n == top]
    return (app_lang if app_lang in tied else tied[0]), True


def demo_reply(user, text: str | None, lang: str) -> dict:
    """A demo account gets a greeting and the way to a real one, whatever it asks.

    A demo is someone looking around: answering them from seeded fields would
    pass off made-up farms as theirs, and every answer costs a model call. So
    the one thing said is how to make it real — register a field, or register
    as an officer — in the language they asked in."""
    said, _ = register(text, lang)
    officer = getattr(user, "role", "farmer") != "farmer"
    first = (getattr(user, "name", "") or "").split()
    name = f", {first[0]}" if first and first[0].lower() != "demo" else ""
    key = "officer" if officer else "farmer"
    return {"topic": "demo", "score": 1.0, "lang": said, "text": _t(f"demo_{key}", said, name=name), "steps": [],
            "go": [{"to": "/signup/expert" if officer else "/signup/farmer", "label": _t(f"demo_go_{key}", said)}],
            "suggestions": demo_chips(said)}


ACCOUNT_SCREENS = ("login", "signup")
DEMO_CHIPS = ("signup_role", "account")


def _account_topics() -> set[str]:
    """What Krishi answers about getting in: the topics of the sign-in and
    sign-up screens, and logging out."""
    return {tid for tid, t in index().topics.items() if set(t.get("screens", [])) & set(ACCOUNT_SCREENS)} | {"account"}


def demo_chips(lang: str) -> list[dict]:
    """A demo account's questions to tap: how to register, and how to log out of the demo."""
    return [_chip(index().topics[tid], lang) for tid in DEMO_CHIPS if tid in index().topics]


def demo_allows(text: str | None, topic: str | None, screen: str | None) -> bool:
    """Whether a demo account's question is answered after all. Krishi helps
    anyone sign in or sign up: on those screens it answers as for a visitor,
    and anywhere else a question about the account (which one to make, the
    code, logging out) is answered too. The rest gets the register message."""
    if screen in ACCOUNT_SCREENS:
        return True
    account = _account_topics()
    if topic:
        return topic in account
    ranked = index().rank(text or "", None)  # the account topics belong to other screens
    return bool(ranked) and ranked[0][0] in account and ranked[0][1] >= MATCH_MIN


def answer(db: Session, kb: KB, *, text: str | None, topic: str | None, screen: str | None, lang: str,
           farm: Farm | None, user=None, farms: list[Farm] | None = None,
           prev_text: str | None = None, prev_topic: str | None = None) -> dict:
    """Answer in the language and letters the farmer used: a Tamil question gets
    Tamil, English gets English, and "aj ka weather kya h" gets Hindi in English
    letters. `speak` keeps the proper-script text for the voice.

    Nothing the model is sent while answering carries the farmer's name,
    phone, email or village, whoever typed it. One set of markers serves the
    whole answer (`withheld`): what the question is masked with is what the
    answer is filled from."""
    private = withheld(db, kb, user, farms or [], lang)
    with llm.withholding(private.mask), llm.one_question(), lending(db):
        return _answer_in_their_words(db, kb, text=text, topic=topic, screen=screen, lang=lang, farm=farm,
                                      user=user, farms=farms, prev_text=prev_text, prev_topic=prev_topic,
                                      private=private)


def withheld(db: Session, kb: KB, user, farms: list[Farm], lang: str) -> assistant.Private:
    """Every detail of this farmer's that the model is not sent while
    answering them, as markers: their name, phone, email and villages
    (assistant.own) and what the field sheet holds back (facts). With no
    model nothing is sent, and the sheet is not read for nothing."""
    if user is None or not llm.configured():
        return assistant.own(db, user, farms)
    return facts(db, kb, user, farms, lang)[1]


def _answer_in_their_words(db: Session, kb: KB, *, text: str | None, topic: str | None, screen: str | None,
                           lang: str, farm: Farm | None, user, farms: list[Farm] | None,
                           prev_text: str | None, prev_topic: str | None,
                           private: assistant.Private = assistant.NO_PRIVATE) -> dict:
    said, roman = register(text, lang)
    before = None
    if prev_text or prev_topic:  # the chat so far, for a follow-up ("no, it's not that")
        before = (f'the farmer asked "{" ".join((prev_text or "").split())[:200]}"' if prev_text else "the farmer tapped a question") + \
                 (f" and was answered with topic {prev_topic}" if prev_topic else "")
    out = _answer(db, kb, text=text, topic=topic, screen=screen, lang=said, farm=farm, user=user, farms=farms,
                  before=before, private=private)
    fixed = out
    # The assistant takes the questions the fixed answers cannot: one with two
    # parts, one nothing matched, one matched only loosely. It looks things up
    # in the same functions and is checked against them (app.assistant); when
    # it cannot answer, the fixed answer above stands.
    if (text or "").strip() and topic is None and _wants_assistant(text or "", out) and llm.enabled():
        helped = assistant.krishi(db, kb, question=(f"{before}. Now: " if before else "") + (text or ""),
                                  lang=said, user=user, farms=farms or [], farm=farm, private=private)
        if helped is not None:
            out = {**helped, "suggestions": out.get("suggestions", [])}
    out["lang"] = said
    out.pop("private", None)
    if roman and said != "en":
        native = [out.get("text") or "", *(out.get("steps") or [])]
        styled = _restyle_keeping_names(kb, text or "", native, said)
        if styled:
            out["speak"] = " ".join(x for x in native if x)
            out["text"], out["steps"] = styled[0], styled[1:]
            # Buttons in the same letters as the answer: the English labels.
            out["go"] = [{"to": g["to"], "label": _english_label(g["to"], out.get("topic")) or g["label"]}
                         for g in out.get("go") or []]
    # The farmer's own details go back in last, after every model has seen
    # the answer (the romanised rewrite is a model too).
    if private.unfilled(out.get("text") or "", out.get("speak") or "", *(out.get("steps") or [])) \
            and out is not fixed:
        # Each model step is checked where it answers; this is the last
        # line: a marker never reaches the farmer, the fixed answer does.
        log.warning("krishi answer with an unfilled marker dropped")
        out = {**fixed, "lang": said}
        out.pop("private", None)
    for key in ("text", "speak"):
        if out.get(key):
            out[key] = private.fill(out[key])
    out["steps"] = [private.fill(x) for x in out.get("steps") or []]
    return out


OUT_OF_SCOPE = ("price", "mandi", "bhav", "bhaav", "rate", "loan", "scheme", "yojana", "subsidy", "insurance",
                "भाव", "मंडी", "बाजार", "कर्ज", "योजना", "अनुदान", "विमा", "बीमा")


def _wants_assistant(text: str, out: dict) -> bool:
    topic, score = out.get("topic"), out.get("score") or 0.0
    words = f" {normalise(text)} "
    if topic is None or assistant.compound(text) or any(f" {w}" in words for w in OUT_OF_SCOPE):
        return True
    if isinstance(topic, str) and topic.startswith(("crop:", "prep:")):
        return False  # a pest, a product or a recipe: answered from the advisories already
    t = index().topics.get(topic)
    if t is None or topic in ("greeting", "thanks"):
        return False
    # "Which crops are supported" catches any question with a crop word in it;
    # it has to be a strong match to stand. A live answer matched weakly is
    # better looked up. An authored help topic the matcher or router chose stands.
    if topic in ("crop_support", "diagnose_problem"):
        return score < 0.40
    return bool(t.get("live")) and score < CONFIDENT


def _restyle_keeping_names(kb: KB, question: str, lines: list[str], lang: str) -> list[str] | None:
    """The romanised rewrite, with every pest and disease name held out of the
    model's hands: each is swapped for a marker before and back — as its English
    name, which is how people write them in English letters — after. A rewrite
    once turned "Maydis leaf blight" into "Medis leaf burn"; a lost marker means
    the whole rewrite is refused and the proper-script answer stands."""
    names = sorted({tr(t["names"], lang): tr(t["names"], "en") for t in kb.targets.values()}.items(),
                   key=lambda kv: -len(kv[0]))  # longest first: "rice leaf blast" before "leaf blast"
    held: list[str] = []
    marked = []
    for line in lines:
        for native_name, english in names:
            if native_name and native_name in line:
                line = line.replace(native_name, f"<<{len(held)}>>")
                held.append(english)
        marked.append(line)
    styled = llm.restyle(question, marked, lang)
    if not styled:
        return None
    joined = "\n".join(styled)
    if any(joined.count(f"<<{i}>>") < 1 for i in range(len(held))):
        return None
    given = set(re.findall(r"<<[^<>]+>>", "\n".join(marked)))
    if any(m not in joined for m in given - {f"<<{i}>>" for i in range(len(held))}):
        return None  # the farmer's own name or village was dropped
    if set(re.findall(r"<<[^<>]+>>", joined)) - given:
        return None  # a marker it was not given: nothing would fill it
    for i, english in enumerate(held):
        styled = [x.replace(f"<<{i}>>", english) for x in styled]
    return styled


def _english_label(to: str, topic: str | None = None) -> str | None:
    """The button's English label: the answering topic's own first, then the
    shared buttons, then any topic's."""
    own = index().topics.get(topic or "", {}).get("go") or []
    for g in [*own, *GO.values(), *(g for t in index().topics.values() for g in t.get("go") or [])]:
        if g["to"] == to:
            return tr(g["label"], "en")
    return None


def _answer(db: Session, kb: KB, *, text: str | None, topic: str | None, screen: str | None, lang: str,
            farm: Farm | None, user=None, farms: list[Farm] | None = None, before: str | None = None,
            private: assistant.Private | None = None) -> dict:
    """`user` and `farms` are the signed-in farmer and their own fields, and are
    the only place a personal answer may come from."""
    idx = index_for(lang)
    ranked: list[tuple[str, float]] = []
    area = getattr(farm, "area_acres", None)
    # A tapped follow-up about a pest ("Organic options only") or a recipe.
    if topic and (topic.startswith("crop:") or topic.startswith("prep:")):
        out = cropqa.from_topic(kb, topic, lang, area, getattr(farm, "state", None), getattr(farm, "crop", None))
        if out is not None:
            return out
        topic = None
    # A question about a pest, a disease, a product or a home preparation is
    # answered from the advisories (app.cropqa) — unless it is plainly a
    # question about the app itself, which the authored topics answer.
    if topic is None and (text or "").strip():
        app = idx.rank(text or "", screen)
        # "I can't tell a disease from words" and "which crops" are what a crop
        # question used to fall to; they do not outrank a real answer to it.
        app_score = app[0][1] if app and app[0][0] not in ("diagnose_problem", "crop_support") else 0.0
        # Pest names, crops and "organic" are written in English, Hindi and
        # Marathi only; a question in another language is also read in English.
        said = text or ""
        if lang not in AUTHORED_LANGS and not said.isascii():
            said = f"{said} {_english(said, lang) or ''}".strip()
        crop_out = cropqa.answer(kb, said, lang, farm, app_score=app_score)
        if crop_out is not None:
            return crop_out
    if topic in idx.topics:
        best, score = topic, 1.0
    elif topic == PERSONAL:
        best, score = PERSONAL, 1.0
    else:
        ranked = idx.rank(text or "", screen)
        best, score = ranked[0] if ranked else (None, 0.0)
        # The matcher is fast, offline and right about the common questions. It
        # is weak on the way farmers really type ("mera dhan me patta pila ho
        # raha hai"), so below CONFIDENT the model reads the question instead —
        # and only ever answers with one of our own topic ids.
        if score < CONFIDENT and (text or "").strip():
            routed = _route(text or "", idx, before)
            if routed in idx.topics:
                best, score, ranked = routed, max(score, MATCH_MIN), []
            elif routed == PERSONAL:
                best, score, ranked = PERSONAL, 1.0, []
            elif routed is None and not llm.answered_none() and lang not in AUTHORED_LANGS:
                # No model answered. For a machine-translated language the
                # question is also read in English (Bhashini) and each topic
                # scores on both — Krishi still understands without the model.
                fused = _fused_rank(idx, text or "", lang, screen)
                if fused and fused[0][1] >= CONFIDENT:
                    ranked, (best, score) = fused, fused[0]
                elif score < MATCH_MIN:
                    best = None
            elif routed is None and score < MATCH_MIN:
                best = None  # off topic, or nothing we have an authored answer for
    if best == PERSONAL:
        out = _personal(db, kb, user, farms or [], text or "", lang, screen, private)
        if out is not None:
            return out
        best, score = (ranked[0] if ranked else (None, 0.0))
    if best is None or score < MATCH_MIN:
        return {"topic": None, "score": score, "text": _t("not_sure", lang), "steps": [],
                "go": [], "suggestions": suggestions(screen, lang)}
    t = idx.topics[best]
    if t.get("live"):
        body = _live(db, kb, best, lang, farm)
    else:
        body = {"text": tr(t["answer"], lang), "steps": trl(t["steps"], lang) if "steps" in t else [],
                "go": _go(t.get("go", []), lang)}
    # Other close matches first ("did you mean"), then the screen's own chips.
    near = [tid for tid, s in ranked[1:4] if s >= MATCH_MIN and tid != best]
    more = [_chip(idx.topics[tid], lang) for tid in near]
    more += [c for c in suggestions(screen, lang, exclude=(best, *near))]
    return {"topic": best, "score": score, **body, "suggestions": more[:4]}


def _live(db: Session, kb: KB, topic: str, lang: str, farm: Farm | None) -> dict:
    if topic == "crop_support":
        return _crops(kb, lang)
    if farm is None:
        return {"text": _t("need_farm", lang), "steps": [], "go": []}
    fn = {"today": _today, "weather_now": _weather, "spray_now": _spray, "irrigate_now": _water,
          "risks_now": _risks, "my_cases": _cases, "my_farm": _farm_line}[topic]
    return fn(db, kb, farm, lang)


def _crops(kb: KB, lang: str) -> dict:
    """Which crops the camera can identify — read from the knowledge base, so it
    is right the day a crop's photo model ships."""
    def names(want: bool) -> str:
        return ", ".join(tr(c["names"], lang) for c in kb.crops.values() if c["photo_diagnosis"] is want)

    text = _t("crops_photo", lang, crops=names(True)) + " " + _t("crops_trained", lang)
    rest = names(False)
    steps = [_t("crops_other", lang, crops=rest)] if rest else []
    return {"text": text, "steps": steps, "go": _go([GO["scan"]], lang)}


def _weather_view(db: Session, kb: KB, farm: Farm, lang: str) -> dict | None:
    try:
        b = agroweather.bundle(farm.lat, farm.lon)
    except agroweather.AgroWeatherUnavailable:
        return None
    from app import notify  # noqa: PLC0415  (imports the push stack; only needed here)

    now = clock.now()
    stage, _ = kb.stage_of(farm, now.date())
    return agromet.view(b, kb.agromet, farm.crop, stage, now, lang, sprays=notify.recent_sprays(db, farm, now),
                        needs_spray=notify.needs_spray(db, farm), irrigation=farm.irrigation,
                        irrigated_on=farm.irrigated_on)


def _crop(kb: KB, farm: Farm, lang: str) -> str:
    return tr(kb.crops[farm.crop]["names"], lang)


def _today(db: Session, kb: KB, farm: Farm, lang: str) -> dict:
    today = clock.today()
    stage, das = kb.stage_of(farm, today)
    steps: list[str] = []
    alerts = db.scalars(select(Alert).where(Alert.farm_id == farm.id, Alert.outcome.is_(None),
                                            Alert.live_since(today - timedelta(days=2)))
                        .order_by(Alert.issued_on.desc(), Alert.id.desc())).all()
    seen: set[str] = set()
    for a in alerts:
        if a.target in seen or a.target not in kb.targets:
            continue
        seen.add(a.target)
        tasks = trl(a.tasks, lang)
        steps.append(_t("today_alert", lang, name=tr(kb.targets[a.target]["names"], lang), task=tasks[0] if tasks else ""))
        if len(seen) == 3:
            break
    v = _weather_view(db, kb, farm, lang)
    if v and not v["outdated"]:
        for adv in sorted(v["advisories"], key=lambda x: x["severity"] != "warning")[:2]:
            steps.append(adv["title"])
    due = db.scalars(select(FollowUp).join(Problem, FollowUp.problem_id == Problem.id)
                     .where(Problem.farm_id == farm.id, FollowUp.response.is_(None), FollowUp.due_on <= today)).first()
    if due:
        p = db.get(Problem, due.problem_id)
        name = tr(kb.targets[p.target]["names"], lang) if p and p.target in kb.targets else _crop(kb, farm, lang)
        steps.append(_t("today_followup", lang, name=name))
    intro = _t("today_intro", lang, crop=_crop(kb, farm, lang), stage=kb.stage_name(farm.crop, stage, lang), das=das)
    if not steps:
        return {"text": f"{intro} {_t('today_calm', lang)}", "steps": [], "go": _go([GO["weather"]], lang)}
    return {"text": intro, "steps": steps, "go": _go([GO["alerts"], GO["weather"]], lang)}


def _weather(db: Session, kb: KB, farm: Farm, lang: str) -> dict:
    v = _weather_view(db, kb, farm, lang)
    # A copy hours old has no "now" in it: the Weather screen shows it with its
    # date, and an answer about this minute would have to make one up.
    if v is None or v["outdated"]:
        return {"text": _t("no_weather", lang), "steps": [], "go": _go([GO["weather"]], lang)}
    cur = v["current"]
    parts = [_t("weather_line", lang, temp=round(cur["temp"]), rh=cur["rh"], prob=cur.get("prob_3h") or 0)]
    today = clock.now().date()
    nxt = [d for d in v["daily"] if date.fromisoformat(d["on"]) > today][:3]
    mm = round(sum(d.get("rain") or 0 for d in nxt))
    parts.append(_t("weather_days", lang, mm=mm) if mm >= 2 else _t("weather_dry", lang))
    steps = [a["title"] for a in sorted(v["advisories"], key=lambda x: x["severity"] != "warning")[:3]]
    return {"text": " ".join(parts), "steps": steps, "go": _go([GO["weather"]], lang)}


def _when(iso: str, lang: str) -> str:
    t = datetime.fromisoformat(iso)
    today = clock.now().date()
    day = _t("today", lang) if t.date() == today else _t("tomorrow", lang) if t.date() == today + timedelta(days=1) \
        else local_date(t.date(), lang, year=False)
    return f"{day} {t:%H:%M}"


def _spray(db: Session, kb: KB, farm: Farm, lang: str) -> dict:
    v = _weather_view(db, kb, farm, lang)
    if v is None or v["outdated"]:
        return {"text": _t("no_weather", lang), "steps": [], "go": _go([GO["weather"]], lang)}
    sp = v["spray"]
    status = (sp.get("now") or {}).get("status", "avoid")
    why = sp.get("reasons_text") or ""
    text = _t("spray_good", lang) if status == "good" else _t(f"spray_{status}", lang, why=why)
    steps = []
    if status != "good":
        w = sp.get("windows") or []
        steps.append(_t("spray_next", lang, when=f"{_when(w[0]['start'], lang)}–{datetime.fromisoformat(w[0]['end']):%H:%M}")
                     if w else _t("spray_none", lang))
    steps.append(_t("spray_first", lang))
    return {"text": text, "steps": steps, "go": _go([GO["weather"], GO["spray"]], lang)}


def _water(db: Session, kb: KB, farm: Farm, lang: str) -> dict:
    v = _weather_view(db, kb, farm, lang)
    if v is None or v["outdated"]:
        return {"text": _t("no_weather", lang), "steps": [], "go": _go([GO["weather"]], lang)}
    w = v.get("water") or {}
    if not w.get("available"):
        return {"text": _t("water_unknown", lang), "steps": [], "go": _go([GO["weather"]], lang)}
    verdict = w["verdict"]
    text = {
        "irrigate": lambda: _t("water_irrigate", lang, crop=_crop(kb, farm, lang), etc=round(w["etc_week"]),
                               rain=round(w["eff_rain_week"])),
        "hold_rain": lambda: _t("water_hold_rain", lang, mm=round(w["next3_rain"])),
        "ok": lambda: _t("water_ok", lang),
        "stop_stage": lambda: _t("water_stop_stage", lang),
        "dry": lambda: _t("water_dry", lang, crop=_crop(kb, farm, lang), etc=round(w["etc_week"]),
                          rain=round(w["eff_rain_week"])),
        "rain_due": lambda: _t("water_rain_due", lang, mm=round(w["next3_rain"])),
    }[verdict]()
    return {"text": text, "steps": [], "go": _go([GO["weather"]], lang)}


def _risks(db: Session, kb: KB, farm: Farm, lang: str) -> dict:
    today = clock.today()
    scores = services.risk_scores(db, kb, farm, today, services.weather_for(db, farm))
    if not scores:
        return {"text": _t("risks_none", lang), "steps": [], "go": _go([GO["alerts"]], lang)}
    steps = [f"{tr(kb.targets[s.target]['names'], lang)} — {_t('level_' + s.level, lang)}" for s in scores[:4]]
    return {"text": _t("risks_intro", lang), "steps": steps, "go": _go([GO["alerts"], GO["weather"]], lang)}


def _case_waiting(case: dict, name: str, lang: str) -> str:
    """When the expert answers by: the desk's own deadline, in office hours.
    Never a number of minutes nobody is holding to (it said "about 20 min"
    at 11 pm). A case no expert has taken yet says so."""
    if not case.get("respond_by"):
        return _t("case_unplaced", lang, name=name, pos=case["queue_position"])
    due = datetime.fromisoformat(case["respond_by"])
    return _t("case_waiting", lang, name=name, when=desk.when_words(due, services.office_now(), lang))


def _cases(db: Session, kb: KB, farm: Farm, lang: str) -> dict:
    problems = db.scalars(select(Problem).where(Problem.farm_id == farm.id).order_by(Problem.id.desc())).all()[:3]
    if not problems:
        return {"text": _t("cases_none", lang), "steps": [], "go": _go([GO["scan"]], lang)}
    steps = []
    for p in services.problem_views(db, kb, problems, lang):
        name = p["name"] or _t("case_unknown", lang)
        if p["expert"]:
            by = p["expert"]["expert_name"]
            line = (_t("case_lab_found", lang, name=name, lab=by) if p["expert"]["by_laboratory"]
                    else _t(f"case_{p['expert']['verdict']}", lang, name=name, expert=by))
            if p["expert"].get("notes"):
                line += " " + _t("case_note", lang, note=p["expert"]["notes"])
            sample = p["lab_referral"]
            if sample and sample["status"] == "pending" and sample["lab"]:
                line += " " + _t("case_at_lab", lang, lab=sample["lab"]["name"])
        elif p["case"] and p["case"]["status"] == "open":
            line = _case_waiting(p["case"], name, lang)
        elif p["status"] == "resolved":
            line = _t("case_resolved", lang, name=name)
        elif p["advisory"]:
            line = _t("case_advised", lang, name=name)
        else:
            line = _t("case_open", lang, name=name)
        steps.append(line)
    return {"text": _t("cases_intro", lang), "steps": steps, "go": _go([GO["history"]], lang)}


# --------------------------------------------------------------------------
# The farmer's own details
#
# Krishi is a personal assistant after sign-in, which makes the boundary the
# important part: everything below is built from `user` and `farms`, and the
# caller resolves those from the session cookie alone (routers/krishi.py). No
# id from the request body reaches this code, so one farmer's question cannot
# read another farmer's rows — there is no query here that could.
# --------------------------------------------------------------------------

def facts(db: Session, kb: KB, user, farms: list[Farm], lang: str) -> tuple[str, assistant.Private]:
    """Everything Krishi may say about this farmer, as plain lines, and the
    details the model is not sent. Nothing here is generated: each line is a
    column of their own rows.

    The sheet goes to the language model, so the farmer's name, sign-in email,
    phone, home village and each field's village, and the names of the experts
    who answered them, are markers in it ("<<name>>"); the second value holds
    what each stands for, and the server fills it in after the answer has been
    checked (assistant.Private). It holds the farmer's own villages and the
    names on their fields too (assistant.own), as the question is masked
    with them: a model repeating "<<village 1>>" from the question is filled."""
    if user is None:
        return "", assistant.NO_PRIVATE
    out: list[str] = []
    private: dict[str, str] = {}

    def hide(marker: str, value: str | None) -> str:
        private[f"<<{marker}>>"] = value or ""
        return f"<<{marker}>>"

    prof = db.get(FarmerProfile, user.id)
    place = ", ".join(x for x in (prof.village, prof.taluka, prof.district, prof.state) if x) if prof else ""
    if user.name:
        out.append(f"Farmer's name: {hide('name', user.name)}")
    if user.email:
        out.append(f"Sign-in email: {hide('email', user.email)}")
    if user.phone:
        out.append(f"Phone on the account: {hide('phone', user.phone)}")
    if place:
        out.append(f"Home village/district: {hide('home', place)}")
    if prof and prof.total_land_acres:
        out.append(f"Total land: {prof.total_land_acres} acres")
    out.append(f"App language: {lang}")
    out.append(f"Number of fields registered: {len(farms)}")

    today = clock.today()
    experts: dict[str, str] = {}
    for i, f in enumerate(farms, 1):
        stage, das = kb.stage_of(f, today)
        where = ", ".join(x for x in (f.village, f.taluka, f.district, f.state) if x)
        # Saved before varieties were checked, one may hold a dose, and this
        # sheet is what the answer may quote.
        variety = f" variety {f.variety}" if names.is_variety(f.variety) else ""
        line = (f"Field {i}: {tr(kb.crops[f.crop]['names'], 'en')}{variety}, {f.area_acres} acres, at "
                f"{hide(f'place of field {i}', where)}. "
                f"{'Transplanted' if f.date_basis == 'transplanted' else 'Sown'} "
                f"{f.sowing_date.strftime('%d %b %Y')}, {das} days after sowing, now at the "
                f"{kb.stage_name(f.crop, stage, 'en')} stage.")
        if f.irrigation:
            line += f" Watered by: {f.irrigation}."
        if f.soil_ph:
            line += f" Soil pH {f.soil_ph}."
        line += (" Photo diagnosis is available for this crop."
                 if kb.crops[f.crop]["photo_diagnosis"] else
                 " Photo diagnosis is not available for this crop yet; it still gets risk alerts and expert help.")
        out.append(line)
        for p in services.problem_views(db, kb, db.scalars(
                select(Problem).where(Problem.farm_id == f.id).order_by(Problem.id.desc())).all()[:3], "en"):
            name = p["name"] or "an unidentified problem"
            if p["expert"]:
                said = p["expert"]
                if said["by_laboratory"]:   # a public institution, not a person: its name may be sent
                    who = f"found in the sample by the laboratory, {said['expert_name']}."
                else:
                    marker = experts.setdefault(said["expert_name"],
                                                hide(f"expert {len(experts) + 1}", said["expert_name"]))
                    who = f"the expert {marker} {said['verdict']} it."
                sample = p["lab_referral"]
                out.append(f"  Field {i} problem: {name} — {who}"
                           + (" A sample is with a laboratory and its result has not come yet."
                              if sample and sample["status"] == "pending" else ""))
            elif p["case"] and p["case"]["status"] == "open":
                out.append(f"  Field {i} problem: {name} — waiting for an expert.")
            else:
                out.append(f"  Field {i} problem: {name} — {p['status']}.")
    return "\n".join(out), assistant.own(db, user, farms).joined(assistant.Private(private))


def grounded(kb: KB, reply: str, source: str, question: str = "",
             private: assistant.Private = assistant.NO_PRIVATE) -> bool:
    """True when `reply` says nothing the farmer's own rows do not (app.grounding).

    A model asked to answer from facts mostly does, and occasionally rounds an
    acre, invents a day, or adds a pesticide or a disease of its own. Any of
    those sends the answer back and the templated one is shown.

    Numbers are compared by value, not by spelling: "3 acres" is a fair way to
    say "3.0 acres" and "6 July" to say "06 Jul", and rejecting those would
    throw away good answers. An invented 5 acres still has no 5 to match."""
    return assistant.grounded(kb, reply, source, question, private)


def _personal(db: Session, kb: KB, user, farms: list[Farm], question: str, lang: str, screen: str | None,
              private: assistant.Private | None = None) -> dict | None:
    """Answer a question about the farmer's own field from their own rows.
    `private` is the answer's own markers (krishi.answer)."""
    if user is None or not llm.enabled():
        return None
    sheet, sheet_private = facts(db, kb, user, farms, lang)
    if not sheet:
        return None
    private = sheet_private if private is None else sheet_private.joined(private)
    asked = private.mask(assistant.plain(question))
    said = llm.say(asked, sheet, lang)
    if said is None:
        return None
    text, steps = said
    if not grounded(kb, " ".join([text, *steps]), sheet, asked, private) or private.unfilled(text, *steps):
        return None
    return {"topic": PERSONAL, "score": 1.0, "text": text, "steps": steps, "go": _go([GO["home"]], lang),
            "suggestions": suggestions(screen, lang), "private": private}


def _english(text: str, lang: str) -> str | None:
    """The question in English (Bhashini), kept a week: how a question in a
    machine-translated language is matched against names authored in English,
    Hindi and Marathi. None when no translation came back."""
    key = f"krishi:en:{lang}:{' '.join(text.lower().split())[:200]}"
    en = cache.get_json(key)
    if en is None:
        try:
            en = voice.translate(text, lang, "en") or ""
        except Exception:  # noqa: BLE001 — no translation: the farmer's own words stand
            return None
        cache.set_json(key, en, 7 * 24 * 3600)
    return en or None


def _fused_rank(idx: Index, text: str, lang: str, screen: str | None) -> list[tuple[str, float]]:
    """Topics scored on the farmer's own words plus their English translation."""
    en = _english(text, lang)
    if en is None:
        return []
    total: Counter = Counter()
    for tid, sc in idx.rank(text, screen) + idx.rank(en, screen):
        total[tid] += sc
    return total.most_common()


def _route(text: str, idx: Index, before: str | None = None) -> str | None:
    """What the farmer meant, read by the model, as one of our own topic ids."""
    topics = [(tid, " / ".join(t["ask"]["en"][:3]) + " | " + ", ".join(t.get("keys", [])[:10]))
              for tid, t in idx.topics.items()]
    topics.append((PERSONAL, "what crops do I grow / where is my field / how big is my land / "
                             "when did I sow / what is my name, village, phone | my, mera, majha, apna"))
    return llm.route(text, topics, before)


def _farm_line(db: Session, kb: KB, farm: Farm, lang: str) -> dict:
    stage, das = kb.stage_of(farm, clock.today())
    place = ", ".join(x for x in (farm.village, farm.district) if x)
    crop = _crop(kb, farm, lang) + (f" ({farm.variety})" if farm.variety else "")
    text = _t("farm_line", lang, crop=crop,
              place=place, sown=local_date(farm.sowing_date, lang), das=das,
              stage=kb.stage_name(farm.crop, stage, lang), area=farm.area_acres)
    return {"text": text, "steps": [], "go": _go([GO["home"]], lang)}
