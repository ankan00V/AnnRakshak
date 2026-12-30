# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Telling an officer that a case is theirs.

Farmers hear about everything the moment it happens; the officers who have to
act heard about nothing. A case was routed to a desk, an eight-hour clock
started, and the only sign of it was a queue that refreshed while it happened
to be open — so a case escalated in the evening moved on overnight and the
officer it left was recorded as having let it lapse without ever knowing it
existed. Now the holder is told when a case lands (by email, and as a phone
notification on any browser they turned that on in), when the last desk let
one run out and it moved to them, and an office hour before it moves on.

Delivery happens after the assignment is committed, off the request thread:
an escalation is answered to the farmer at once, and a rolled-back one never
tells anybody about a case that does not exist.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app import mailer
from app.config import CASE_RESPONSE_HOURS, PUBLIC_APP_URL, VAPID_SUBJECT
from app.i18n import local_date
from app.kb import tr

log = logging.getLogger("annrakshak.desk")

PENDING = "desk_news"
"""Where a session keeps the messages its transaction owes (Session.info)."""

KINDS = ("assigned", "handed", "warning",
         # What the farmer did about a case already here (app.talk.NEWS).
         "got_worse", "no_change", "improved", "replied",
         # Between two officers: a view asked for, and given.
         "opinion", "opinion_back")

TO_A_COLLEAGUE = ("opinion", "opinion_back")
"""Messages for an officer the case is not assigned to."""

T = {
    "today": {"en": "today {time}", "hi": "आज {time} तक", "mr": "आज {time} पर्यंत"},
    "tomorrow": {"en": "tomorrow {time}", "hi": "कल {time} तक", "mr": "उद्या {time} पर्यंत"},
    "on_day": {"en": "{day}, {time}", "hi": "{day}, {time} तक", "mr": "{day}, {time} पर्यंत"},
    "assigned_title": {"en": "New case for you: {crop}, {place}", "hi": "आपके लिए नया मामला: {crop}, {place}",
                       "mr": "तुमच्यासाठी नवीन प्रकरण: {crop}, {place}"},
    "handed_title": {"en": "A case moved to you: {crop}, {place}", "hi": "एक मामला आपके पास आया: {crop}, {place}",
                     "mr": "एक प्रकरण तुमच्याकडे आले: {crop}, {place}"},
    "warning_title": {"en": "Case #{id} moves on {when}", "hi": "मामला #{id} {when} आपके पास है, फिर आगे चला जाएगा",
                      "mr": "प्रकरण #{id}: {when} उत्तर न दिल्यास दुसऱ्याकडे जाईल"},
    "assigned_body": {"en": "{problem}. Answer by {when} ({hours} office hours).",
                      "hi": "{problem}। {when} जवाब दें ({hours} दफ़्तरी घंटे)।",
                      "mr": "{problem}. {when} उत्तर द्या ({hours} कार्यालयीन तास)."},
    "handed_body": {"en": "{problem}. The last desk ran out of time. Answer by {when}.",
                    "hi": "{problem}। पिछली डेस्क का समय खत्म हो गया। {when} जवाब दें।",
                    "mr": "{problem}. आधीच्या अधिकाऱ्याची वेळ संपली. {when} उत्तर द्या."},
    "warning_body": {"en": "{problem}. Answer it, or snooze it if you are waiting on a lab or a better photo.",
                     "hi": "{problem}। जवाब दें, या अगर प्रयोगशाला की रिपोर्ट या बेहतर फोटो का इंतज़ार हो तो "
                           "इसे रोककर रखें।",
                     "mr": "{problem}. उत्तर द्या, किंवा प्रयोगशाळेच्या निकालाची किंवा चांगल्या फोटोची वाट "
                           "पाहत असाल तर ते बाजूला ठेवा."},
    "got_worse_title": {
        "en": "Worse now: {crop}, {place}", "hi": "हालत बिगड़ी: {crop}, {place}",
        "mr": "परिस्थिती बिघडली: {crop}, {place}", "bn": "আরও খারাপ হয়েছে: {crop}, {place}",
        "ta": "மோசமாகிவிட்டது: {crop}, {place}", "te": "పరిస్థితి ముదిరింది: {crop}, {place}",
        "kn": "ಸ್ಥಿತಿ ಹದಗೆಟ್ಟಿದೆ: {crop}, {place}", "ml": "സ്ഥിതി മോശമായി: {crop}, {place}",
        "gu": "હાલત બગડી: {crop}, {place}", "pa": "ਹਾਲਤ ਵਿਗੜੀ: {crop}, {place}"},
    "got_worse_body": {
        "en": "The farmer says case #{id} got worse.",
        "hi": "किसान का कहना है कि मामला #{id} में हालत और बिगड़ गई है।",
        "mr": "प्रकरण #{id}: पिकाची स्थिती बिघडल्याचे शेतकऱ्याने कळवले आहे.",
        "bn": "কৃষক জানিয়েছেন, কেস #{id}-এ ফসলের অবস্থা আরও খারাপ হয়েছে।",
        "ta": "கோரிக்கை #{id}: பயிரின் நிலை மோசமாகிவிட்டதாக விவசாயி தெரிவித்துள்ளார்.",
        "te": "కేసు #{id}: పంట పరిస్థితి మరింత పాడైందని రైతు చెప్పారు.",
        "kn": "ಪ್ರಕರಣ #{id}: ಬೆಳೆಯ ಸ್ಥಿತಿ ಹದಗೆಟ್ಟಿದೆ ಎಂದು ರೈತರು ತಿಳಿಸಿದ್ದಾರೆ.",
        "ml": "കേസ് #{id}: വിളയുടെ സ്ഥിതി മോശമായെന്ന് കർഷകൻ അറിയിച്ചു.",
        "gu": "કેસ #{id}: પાકની હાલત વધુ બગડી હોવાનું ખેડૂતે જણાવ્યું છે.",
        "pa": "ਕੇਸ #{id}: ਕਿਸਾਨ ਨੇ ਦੱਸਿਆ ਹੈ ਕਿ ਫਸਲ ਦੀ ਹਾਲਤ ਹੋਰ ਵਿਗੜ ਗਈ ਹੈ।"},
    "no_change_title": {
        "en": "No change: {crop}, {place}", "hi": "कोई सुधार नहीं: {crop}, {place}",
        "mr": "फरक नाही: {crop}, {place}", "bn": "কোনো উন্নতি নেই: {crop}, {place}",
        "ta": "மாற்றம் இல்லை: {crop}, {place}", "te": "మార్పు లేదు: {crop}, {place}",
        "kn": "ಬದಲಾವಣೆ ಇಲ್ಲ: {crop}, {place}", "ml": "മാറ്റമില്ല: {crop}, {place}",
        "gu": "કોઈ ફરક નથી: {crop}, {place}", "pa": "ਕੋਈ ਫ਼ਰਕ ਨਹੀਂ: {crop}, {place}"},
    "no_change_body": {
        "en": "The farmer says case #{id} is no better.",
        "hi": "किसान का कहना है कि मामला #{id} में कोई सुधार नहीं हुआ है।",
        "mr": "प्रकरण #{id}: पिकात सुधारणा नसल्याचे शेतकऱ्याने कळवले आहे.",
        "bn": "কৃষক জানিয়েছেন, কেস #{id}-এ কোনো উন্নতি হয়নি।",
        "ta": "கோரிக்கை #{id}: எந்த முன்னேற்றமும் இல்லை என்று விவசாயி தெரிவித்துள்ளார்.",
        "te": "కేసు #{id}: ఏ మెరుగుదలా లేదని రైతు చెప్పారు.",
        "kn": "ಪ್ರಕರಣ #{id}: ಯಾವುದೇ ಸುಧಾರಣೆ ಇಲ್ಲ ಎಂದು ರೈತರು ತಿಳಿಸಿದ್ದಾರೆ.",
        "ml": "കേസ് #{id}: മെച്ചപ്പെട്ടിട്ടില്ലെന്ന് കർഷകൻ അറിയിച്ചു.",
        "gu": "કેસ #{id}: કોઈ સુધારો થયો નથી એમ ખેડૂતે જણાવ્યું છે.",
        "pa": "ਕੇਸ #{id}: ਕਿਸਾਨ ਨੇ ਦੱਸਿਆ ਹੈ ਕਿ ਕੋਈ ਸੁਧਾਰ ਨਹੀਂ ਹੋਇਆ।"},
    "improved_title": {
        "en": "Better now: {crop}, {place}", "hi": "अब सुधार है: {crop}, {place}",
        "mr": "आता बरे आहे: {crop}, {place}", "bn": "এখন ভালো: {crop}, {place}",
        "ta": "இப்போது நன்றாக உள்ளது: {crop}, {place}", "te": "ఇప్పుడు మెరుగైంది: {crop}, {place}",
        "kn": "ಈಗ ಸುಧಾರಿಸಿದೆ: {crop}, {place}", "ml": "ഇപ്പോൾ മെച്ചപ്പെട്ടു: {crop}, {place}",
        "gu": "હવે સારું છે: {crop}, {place}", "pa": "ਹੁਣ ਠੀਕ ਹੈ: {crop}, {place}"},
    "improved_body": {
        "en": "The farmer says the crop is better. You can close case #{id}.",
        "hi": "किसान का कहना है कि फसल अब बेहतर है। आप मामला #{id} बंद कर सकते हैं।",
        "mr": "पीक आता बरे असल्याचे शेतकऱ्याने कळवले आहे. तुम्ही प्रकरण #{id} बंद करू शकता.",
        "bn": "কৃষক জানিয়েছেন ফসল এখন ভালো আছে। আপনি কেস #{id} বন্ধ করতে পারেন।",
        "ta": "பயிர் இப்போது நன்றாக உள்ளதாக விவசாயி தெரிவித்துள்ளார். கோரிக்கை #{id}-ஐ நீங்கள் முடிக்கலாம்.",
        "te": "పంట ఇప్పుడు మెరుగైందని రైతు చెప్పారు. మీరు కేసు #{id}ను మూసివేయవచ్చు.",
        "kn": "ಬೆಳೆ ಈಗ ಸುಧಾರಿಸಿದೆ ಎಂದು ರೈತರು ತಿಳಿಸಿದ್ದಾರೆ. ನೀವು ಪ್ರಕರಣ #{id} ಮುಚ್ಚಬಹುದು.",
        "ml": "വിള ഇപ്പോൾ മെച്ചപ്പെട്ടെന്ന് കർഷകൻ അറിയിച്ചു. നിങ്ങൾക്ക് കേസ് #{id} അവസാനിപ്പിക്കാം.",
        "gu": "પાક હવે સારો હોવાનું ખેડૂતે જણાવ્યું છે. તમે કેસ #{id} બંધ કરી શકો છો.",
        "pa": "ਕਿਸਾਨ ਨੇ ਦੱਸਿਆ ਹੈ ਕਿ ਫਸਲ ਹੁਣ ਠੀਕ ਹੈ। ਤੁਸੀਂ ਕੇਸ #{id} ਬੰਦ ਕਰ ਸਕਦੇ ਹੋ।"},
    "replied_title": {
        "en": "The farmer has answered: {crop}, {place}", "hi": "किसान का जवाब आया: {crop}, {place}",
        "mr": "शेतकऱ्याचे उत्तर आले: {crop}, {place}", "bn": "কৃষকের উত্তর এসেছে: {crop}, {place}",
        "ta": "விவசாயி பதிலளித்துள்ளார்: {crop}, {place}", "te": "రైతు జవాబు ఇచ్చారు: {crop}, {place}",
        "kn": "ರೈತರು ಉತ್ತರಿಸಿದ್ದಾರೆ: {crop}, {place}", "ml": "കർഷകൻ മറുപടി നൽകി: {crop}, {place}",
        "gu": "ખેડૂતનો જવાબ આવ્યો: {crop}, {place}", "pa": "ਕਿਸਾਨ ਦਾ ਜਵਾਬ ਆਇਆ: {crop}, {place}"},
    "replied_body": {
        "en": "Your question on case #{id} is answered. Open it to decide.",
        "hi": "मामला #{id} पर आपके सवाल का जवाब आ गया है। खोलकर देखें।",
        "mr": "प्रकरण #{id} मधील तुमच्या प्रश्नाचे उत्तर आले आहे. उघडून पाहा.",
        "bn": "কেস #{id} নিয়ে আপনার প্রশ্নের উত্তর এসেছে। কেসটি খুলে দেখুন।",
        "ta": "கோரிக்கை #{id} குறித்த உங்கள் கேள்விக்குப் பதில் வந்துள்ளது. கோரிக்கையைத் திறந்து பாருங்கள்.",
        "te": "కేసు #{id}పై మీ ప్రశ్నకు జవాబు వచ్చింది. కేసు తెరిచి చూడండి.",
        "kn": "ಪ್ರಕರಣ #{id} ಕುರಿತ ನಿಮ್ಮ ಪ್ರಶ್ನೆಗೆ ಉತ್ತರ ಬಂದಿದೆ. ಪ್ರಕರಣವನ್ನು ತೆರೆದು ನೋಡಿ.",
        "ml": "കേസ് #{id} സംബന്ധിച്ച നിങ്ങളുടെ ചോദ്യത്തിന് മറുപടി വന്നു. കേസ് തുറന്നു നോക്കുക.",
        "gu": "કેસ #{id} અંગેના તમારા પ્રશ્નનો જવાબ આવ્યો છે. કેસ ખોલીને જુઓ.",
        "pa": "ਕੇਸ #{id} ਬਾਰੇ ਤੁਹਾਡੇ ਸਵਾਲ ਦਾ ਜਵਾਬ ਆ ਗਿਆ ਹੈ। ਕੇਸ ਖੋਲ੍ਹ ਕੇ ਦੇਖੋ।"},
    "opinion_title": {
        "en": "A colleague asks what you see: {crop}, {place}",
        "hi": "एक साथी अधिकारी आपकी राय चाहते हैं: {crop}, {place}",
        "mr": "एका सहकाऱ्याला तुमचे मत हवे आहे: {crop}, {place}",
        "bn": "একজন সহকর্মী আপনার মতামত চান: {crop}, {place}",
        "ta": "சக அதிகாரி ஒருவர் உங்கள் கருத்தைக் கேட்கிறார்: {crop}, {place}",
        "te": "సహోద్యోగి ఒకరు మీ అభిప్రాయం అడిగారు: {crop}, {place}",
        "kn": "ಸಹೋದ್ಯೋಗಿಯೊಬ್ಬರು ನಿಮ್ಮ ಅಭಿಪ್ರಾಯ ಕೇಳಿದ್ದಾರೆ: {crop}, {place}",
        "ml": "ഒരു സഹപ്രവർത്തകൻ നിങ്ങളുടെ അഭിപ്രായം ചോദിക്കുന്നു: {crop}, {place}",
        "gu": "એક સાથી અધિકારી તમારો અભિપ્રાય માગે છે: {crop}, {place}",
        "pa": "ਇੱਕ ਸਾਥੀ ਅਧਿਕਾਰੀ ਤੁਹਾਡੀ ਰਾਇ ਚਾਹੁੰਦੇ ਹਨ: {crop}, {place}"},
    "opinion_body": {
        "en": "Case #{id} stays with them. Look at it and say what you think.",
        "hi": "मामला #{id} उन्हीं के पास रहेगा। देखकर अपनी राय दें।",
        "mr": "प्रकरण #{id} त्यांच्याकडेच राहील. पाहून तुमचे मत सांगा.",
        "bn": "কেস #{id} তাঁর কাছেই থাকবে। দেখে আপনার মতামত দিন।",
        "ta": "கோரிக்கை #{id} அவரிடமே இருக்கும். பார்த்துவிட்டு உங்கள் கருத்தைச் சொல்லுங்கள்.",
        "te": "కేసు #{id} వారి వద్దే ఉంటుంది. చూసి మీ అభిప్రాయం చెప్పండి.",
        "kn": "ಪ್ರಕರಣ #{id} ಅವರ ಬಳಿಯೇ ಇರುತ್ತದೆ. ನೋಡಿ ನಿಮ್ಮ ಅಭಿಪ್ರಾಯ ತಿಳಿಸಿ.",
        "ml": "കേസ് #{id} അവരുടെ പക്കൽ തന്നെ തുടരും. നോക്കി നിങ്ങളുടെ അഭിപ്രായം പറയുക.",
        "gu": "કેસ #{id} તેમની પાસે જ રહેશે. જોઈને તમારો અભિપ્રાય આપો.",
        "pa": "ਕੇਸ #{id} ਉਨ੍ਹਾਂ ਕੋਲ ਹੀ ਰਹੇਗਾ। ਦੇਖ ਕੇ ਆਪਣੀ ਰਾਇ ਦਿਓ।"},
    "opinion_back_title": {
        "en": "Your colleague has answered: {crop}, {place}", "hi": "साथी अधिकारी की राय आ गई: {crop}, {place}",
        "mr": "सहकाऱ्याचे मत आले: {crop}, {place}", "bn": "সহকর্মীর মতামত এসেছে: {crop}, {place}",
        "ta": "சக அதிகாரியின் கருத்து வந்துள்ளது: {crop}, {place}",
        "te": "సహోద్యోగి అభిప్రాయం వచ్చింది: {crop}, {place}",
        "kn": "ಸಹೋದ್ಯೋಗಿಯ ಅಭಿಪ್ರಾಯ ಬಂದಿದೆ: {crop}, {place}",
        "ml": "സഹപ്രവർത്തകന്റെ അഭിപ്രായം വന്നു: {crop}, {place}",
        "gu": "સાથી અધિકારીનો અભિપ્રાય આવ્યો: {crop}, {place}",
        "pa": "ਸਾਥੀ ਅਧਿਕਾਰੀ ਦੀ ਰਾਇ ਆ ਗਈ: {crop}, {place}"},
    "opinion_back_body": {
        "en": "Open case #{id} to read it. The decision is still yours.",
        "hi": "पढ़ने के लिए मामला #{id} खोलें। फ़ैसला अब भी आपका है।",
        "mr": "वाचण्यासाठी प्रकरण #{id} उघडा. निर्णय अजूनही तुमचाच आहे.",
        "bn": "পড়তে কেস #{id} খুলুন। সিদ্ধান্ত এখনও আপনার।",
        "ta": "படிக்க கோரிக்கை #{id}-ஐத் திறக்கவும். முடிவு இன்னும் உங்களுடையதே.",
        "te": "చదవడానికి కేసు #{id} తెరవండి. నిర్ణయం ఇప్పటికీ మీదే.",
        "kn": "ಓದಲು ಪ್ರಕರಣ #{id} ತೆರೆಯಿರಿ. ನಿರ್ಧಾರ ಇನ್ನೂ ನಿಮ್ಮದೇ.",
        "ml": "വായിക്കാൻ കേസ് #{id} തുറക്കുക. തീരുമാനം ഇപ്പോഴും നിങ്ങളുടേതാണ്.",
        "gu": "વાંચવા માટે કેસ #{id} ખોલો. નિર્ણય હજી તમારો જ છે.",
        "pa": "ਪੜ੍ਹਨ ਲਈ ਕੇਸ #{id} ਖੋਲ੍ਹੋ। ਫ਼ੈਸਲਾ ਹਾਲੇ ਵੀ ਤੁਹਾਡਾ ਹੈ।"},
    "needs_look": {"en": "Needs a look", "hi": "जाँच चाहिए", "mr": "तपासणी हवी"},
    "open_case": {"en": "Open the case", "hi": "मामला खोलें", "mr": "प्रकरण उघडा"},
    "why": {"en": "You get this because the case is on your desk at AnnRakshak.",
            "hi": "यह आपको इसलिए मिला क्योंकि यह मामला AnnRakshak पर आपकी डेस्क पर है।",
            "mr": "हे प्रकरण AnnRakshak वर तुमच्या टेबलवर आहे, म्हणून हा संदेश तुम्हाला आला आहे."},
    "why_colleague": {
        "en": "You get this because a colleague at AnnRakshak asked for a second opinion.",
        "hi": "यह आपको इसलिए मिला क्योंकि AnnRakshak पर दूसरी राय माँगी गई है।",
        "mr": "AnnRakshak वर दुसरे मत मागितले गेले आहे, म्हणून हा संदेश तुम्हाला आला आहे.",
        "bn": "AnnRakshak-এ দ্বিতীয় মতামত চাওয়া হয়েছে, তাই আপনি এই বার্তা পেয়েছেন।",
        "ta": "AnnRakshak-இல் இரண்டாவது கருத்து கேட்கப்பட்டதால் இந்தச் செய்தி உங்களுக்கு வந்துள்ளது.",
        "te": "AnnRakshakలో రెండో అభిప్రాయం అడిగినందున మీకు ఈ సందేశం వచ్చింది.",
        "kn": "AnnRakshak ನಲ್ಲಿ ಎರಡನೇ ಅಭಿಪ್ರಾಯ ಕೇಳಿರುವುದರಿಂದ ನಿಮಗೆ ಈ ಸಂದೇಶ ಬಂದಿದೆ.",
        "ml": "AnnRakshak-ൽ രണ്ടാമതൊരു അഭിപ്രായം ചോദിച്ചതിനാലാണ് നിങ്ങൾക്ക് ഈ സന്ദേശം ലഭിച്ചത്.",
        "gu": "AnnRakshak પર બીજો અભિપ્રાય માગવામાં આવ્યો છે, તેથી તમને આ સંદેશ મળ્યો છે.",
        "pa": "AnnRakshak ਉੱਤੇ ਦੂਜੀ ਰਾਇ ਮੰਗੀ ਗਈ ਹੈ, ਇਸ ਲਈ ਤੁਹਾਨੂੰ ਇਹ ਸੁਨੇਹਾ ਮਿਲਿਆ ਹੈ।"},
}


def _t(key: str, lang: str, **kw) -> str:
    return tr(T[key], lang).format(**kw)


def when_words(due: datetime, now: datetime, lang: str) -> str:
    """'today 16:00' / 'tomorrow 11:00' / '15 Dec, 11:00' in the reader's
    language. Twenty-four-hour time: an office reads it without an am/pm to
    misplace, in any of the three languages."""
    time = f"{due:%H:%M}"
    days = (due.date() - now.date()).days
    if days <= 0:
        return _t("today", lang, time=time)
    if days == 1:
        return _t("tomorrow", lang, time=time)
    return _t("on_day", lang, day=local_date(due.date(), lang, year=False), time=time)


# --------------------------------------------------------------------------
# Owed by a transaction, sent once it commits
# --------------------------------------------------------------------------

def tell(db: Session, case, officer_id: int | None, why: str, now: datetime) -> None:
    """Note that `officer_id` must hear about `case`; sent after commit, and
    worded for `now` (the sweep's time, which is "today" in the message)."""
    if officer_id is None or why not in KINDS:
        return
    db.info.setdefault(PENDING, []).append((case.id, officer_id, why, now))


@event.listens_for(Session, "after_commit")
def _committed(session: Session) -> None:
    items = session.info.pop(PENDING, None)
    if items:
        _spawn(items)


@event.listens_for(Session, "after_rollback")
def _rolled_back(session: Session) -> None:
    session.info.pop(PENDING, None)


def _spawn(items: list[tuple]) -> None:
    """Off the request thread: SMTP can take twenty seconds to fail, and the
    farmer whose escalation caused this is waiting on the answer."""
    threading.Thread(target=deliver, args=(items,), name="desk-news", daemon=True).start()


# --------------------------------------------------------------------------
# Sending
# --------------------------------------------------------------------------

def deliver(items: list[tuple]) -> list[dict]:
    """Send each (case id, officer id, why, when) with a session of its own.
    Never raises."""
    from app.db import SessionLocal  # noqa: PLC0415

    out = []
    try:
        with SessionLocal() as db:
            for case_id, officer_id, why, now in items:
                try:
                    out.append(send(db, case_id, officer_id, why, now))
                    db.commit()
                except Exception:  # noqa: BLE001  one dead inbox must not stop the next
                    db.rollback()
                    log.exception("telling officer %s about case %s failed", officer_id, case_id)
    except Exception:  # noqa: BLE001  a thread nobody joins has nobody to raise to
        log.exception("desk delivery failed")
    return out


def message(db: Session, case, why: str, lang: str, now: datetime) -> dict:
    """Title, body and link for one message to an officer."""
    from app.kb import get_kb  # noqa: PLC0415
    from app.models import Problem  # noqa: PLC0415

    kb = get_kb()
    problem = db.get(Problem, case.problem_id)
    farm = problem.farm if problem else None
    crop = (tr(kb.crops[farm.crop]["names"], lang) if farm and farm.crop in kb.crops
            else (farm.crop if farm else ""))
    place = ", ".join(x for x in (getattr(farm, "village", None), getattr(farm, "district", None)) if x)
    target = kb.targets.get(problem.target) if problem and problem.target else None
    named = tr(target["names"], lang) if target and target.get("names") else _t("needs_look", lang)
    when = when_words(case.response_due_at or now, now, lang)
    title = _t(f"{why}_title", lang, crop=crop, place=place or "—", id=case.id, when=when)
    body = _t(f"{why}_body", lang, id=case.id, problem=named, when=when, hours=CASE_RESPONSE_HOURS)
    return {"title": title, "body": body, "url": f"/officer/queue?case={case.id}"}


def send(db: Session, case_id: int, officer_id: int, why: str, now: datetime) -> dict:
    """Email and push one message to one officer, if the case is still theirs."""
    from app import services  # noqa: PLC0415
    from app.models import Case, User  # noqa: PLC0415

    case = db.get(Case, case_id)
    officer = db.get(User, officer_id)
    sent = {"case": case_id, "officer": officer_id, "why": why, "email": None, "push": 0}
    # Moved on again, or answered, before this went: nothing to tell them.
    if case is None or officer is None or case.status != "open":
        return sent
    if case.assigned_to != officer_id and why not in TO_A_COLLEAGUE:
        return sent
    lang = officer.lang or "en"
    m = message(db, case, why, lang, now)
    # A demo officer's address belongs to nobody; their browser may still be
    # a presenter's, so push still goes.
    if officer.email and not officer.is_demo:
        link = f"{PUBLIC_APP_URL}{m['url']}"
        body = mailer._title(m["title"], m["body"]) + mailer._button(link, _t("open_case", lang))
        foot = _t("why_colleague" if why in TO_A_COLLEAGUE else "why", lang)
        html = mailer._shell(m["title"], body, mailer._e(foot), m["body"], lang)
        text = mailer._plain([m["title"], m["body"], "", f"{_t('open_case', lang)}: {link}", "", foot])
        sent["email"] = mailer.send(officer.email, m["title"], text, html)[0]
    # A phone notification only while the office is open: the clock does not
    # run at night, so neither does the officer's phone. The email is there
    # in the morning, and so is the queue.
    if services.office_open(now):
        sent["push"] = push(db, officer_id, m | {"tag": f"case-{case_id}", "severity": "warning"},
                            urgent=why in ("warning", "got_worse"))["sent"]
    return sent


def push(db: Session, user_id: int, payload: dict, *, urgent: bool = False) -> dict:
    """Send to every browser this officer turned notifications on in.

    Gone endpoints (404/410) are removed; one that keeps failing is dropped
    after a few tries, like the farmers' (notify.push)."""
    from app import notify  # noqa: PLC0415  notify imports services, which reaches this module
    from app.models import OfficerPushSubscription  # noqa: PLC0415

    out = {"sent": 0, "removed": 0, "failed": 0}
    body = json.dumps(payload, ensure_ascii=False)
    headers = {"Urgency": "high" if urgent else "normal"}
    subs = db.scalars(select(OfficerPushSubscription).where(OfficerPushSubscription.user_id == user_id)).all()
    for s in subs:
        try:
            notify.webpush({"endpoint": s.endpoint, "keys": {"p256dh": s.p256dh, "auth": s.auth}},
                           body, vapid_private_key=notify.vapid(), vapid_claims={"sub": VAPID_SUBJECT},
                           ttl=int(timedelta(hours=CASE_RESPONSE_HOURS).total_seconds()), timeout=10,
                           headers=headers)
            s.failures = 0
            out["sent"] += 1
        except notify.WebPushException as e:
            status = e.response.status_code if e.response is not None else None
            if status in (404, 410):
                db.delete(s)
                out["removed"] += 1
            else:
                _failed(db, s, out, notify.PUSH_FAILURES_BEFORE_DROP)
        except Exception:  # noqa: BLE001  a broken push service must not stop the rest
            _failed(db, s, out, notify.PUSH_FAILURES_BEFORE_DROP)
    return out


def _failed(db: Session, s, out: dict, limit: int) -> None:
    s.failures = (s.failures or 0) + 1
    out["failed"] += 1
    if s.failures >= limit:
        db.delete(s)
        out["removed"] += 1
