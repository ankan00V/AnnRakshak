# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Questions about a pest or disease — answered from the advisories, never made up.

Krishi used to explain the app and little else: "how do I control stem borer
organically", "what is blast", "can I use mancozeb on blast" all got a line
about photo diagnosis, and a Marathi question about whitefly got "I didn't
understand". The answers were in the knowledge base the whole time; nothing
read them for a question.

This reads them. Four kinds of question:

  * A named pest or disease, in any of the app's languages or in Latin letters
    ("tana chhedak", "gulabi sundi"): what it is and how to recognise it, or what
    to do — organic first, at all three levels the advice screen shows
    (registered by CIB&RC, recommended by ICAR or a university, natural-farming
    guidance), then the registered chemical, then what not to do.
  * Symptoms with no name ("brown spots with grey centres on rice"): the
    problems on that crop whose signs read like that, each with its signs, and
    a photo to tell them apart. It never names one: many look alike, and
    Krishi has always said it cannot diagnose from words (topic
    `diagnose_problem`). This lists; the photo decides.
  * A product for a problem ("can I use mancozeb on blast", "is monocrotophos
    ok for whitefly"): the spray check's own verdict, from the CIB&RC register
    (engine.labelcheck), for any product named — one with no record included.
  * How to make a home or natural-farming preparation ("how to make neemastra"):
    its recipe, strength and source.

A pest of another crop than the one asked about is never answered with that
crop's chemicals and this field's amounts: Krishi says whose pest it is and
asks for a photo — unless this crop has the same problem under a name of its
own ("रस्ट" is only in soybean's name; maize's common rust is still rust).
A name shared by crops, with no crop known, asks which.

Every sentence is the knowledge base's own words in the farmer's language,
placed in a template; in the seven machine-translated languages a line about a
pesticide, a dose or what not to spray is a reviewed translation or English
(_safety). The language model, when there is one, only ever picks
an id from a closed list — which pest a messy question names, which of a few
candidates a description fits best — and its pick is checked against that
list. It writes nothing the farmer reads.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from difflib import get_close_matches
from functools import lru_cache

from app import llm
from app.engine import advisory as advisory_engine
from app.engine import labelcheck
from app.i18n import AUTHORED, lookup_reviewed
from app.i18n import TEXT_LANGS as LANGS
from app.kb import KB, tr, trl

# The crops, as farmers name them. Marathi in Latin letters too, with its
# endings ("makyavar karpa" is blight on maize, not on rice).
CROP_WORDS = {
    "rice": ["rice", "paddy", "dhan", "dhaan", "chawal", "bhat", "bhaat", "bhatavar", "bhatavaril", "bhatachya",
             "धान", "चावल", "भात", "भाताच्या", "भातावर", "भातावरील", "धान्य"],
    "maize": ["maize", "corn", "makka", "makai", "maka", "makyavar", "makyavaril", "makyachya", "makkyavar",
              "मक्का", "मक्के", "मका", "मक्याच्या", "मक्यावर", "मक्यावरील"],
    "cotton": ["cotton", "kapas", "kapaas", "narma", "kapus", "kapsavar", "kapsavaril", "kapsachya", "kapasavar",
               "कपास", "कापूस", "कापसावर", "कापसावरील", "कापसाच्या", "नरमा"],
    "soybean": ["soybean", "soyabean", "soya", "soy", "soybeanvar", "soyabeanvar", "soybeanchya",
                "सोयाबीन", "सोयाबीनवर", "सोयाबीनवरील", "सोयाबीनच्या"],
}

# Pest and disease names as farmers write them in Latin letters. Only names
# extension workers use and that cannot be confused with an everyday word;
# each maps to the targets it can mean, and the crop decides between them.
ROMAN = {
    "tana chhedak": ["rice_yellow_stem_borer", "rice_white_stem_borer", "maize_stem_borer"],
    "tana chedak": ["rice_yellow_stem_borer", "rice_white_stem_borer", "maize_stem_borer"],
    "tanachhedak": ["rice_yellow_stem_borer", "rice_white_stem_borer", "maize_stem_borer"],
    "khod kida": ["rice_yellow_stem_borer", "rice_white_stem_borer", "maize_stem_borer"],
    "khodkida": ["rice_yellow_stem_borer", "rice_white_stem_borer", "maize_stem_borer"],
    "patti lapetak": ["rice_leaf_folder"],
    "patta lapetak": ["rice_leaf_folder"],
    "bhura fudka": ["rice_brown_planthopper"],
    "bhura phudka": ["rice_brown_planthopper"],
    "safed makhi": ["cotton_whitefly"],
    "safed makkhi": ["cotton_whitefly"],
    "pandhri mashi": ["cotton_whitefly"],
    "mahu": ["cotton_aphid", "maize_aphid"],
    "maahu": ["cotton_aphid", "maize_aphid"],
    "mava": ["cotton_aphid", "maize_aphid"],
    "tudtude": ["cotton_jassid", "rice_brown_planthopper"],
    "hara tela": ["cotton_jassid"],
    "gulabi sundi": ["cotton_pink_bollworm"],
    "gulabi bondali": ["cotton_pink_bollworm"],
    "gulabi bond ali": ["cotton_pink_bollworm"],
    "lashkari ali": ["maize_fall_armyworm"],
    "lashkari aali": ["maize_fall_armyworm"],
    "sainik keet": ["maize_fall_armyworm"],
    "chakri bhrung": ["soybean_girdle_beetle"],
    "chakra bhunga": ["soybean_girdle_beetle"],
    "peela mosaic": ["soybean_yellow_mosaic"],
    "pila mosaic": ["soybean_yellow_mosaic"],
    "pivla mosaic": ["soybean_yellow_mosaic"],
    "jhonka": ["rice_blast"],
    "gerua": ["soybean_rust", "maize_common_rust"],
    "tambera": ["soybean_rust", "maize_common_rust"],
    "patti marod": ["cotton_leaf_curl"],
    "pan gundali": ["cotton_leaf_curl"],
}

# The short names farmers use every day, in English, Hindi and Marathi, that
# the knowledge base writes out in full: "armyworm" for Fall armyworm,
# "bollworm" for either of cotton's, "BPH" for Brown planthopper. Without
# them the everyday name of Maharashtra's headline pests got "Sorry, I didn't
# understand" whenever the language model was off.
COMMON = {
    "armyworm": ["maize_fall_armyworm"],
    "army worm": ["maize_fall_armyworm"],
    "faw": ["maize_fall_armyworm"],
    "bollworm": ["cotton_pink_bollworm", "cotton_american_bollworm"],
    "boll worm": ["cotton_pink_bollworm", "cotton_american_bollworm"],
    "बोंडअळी": ["cotton_pink_bollworm", "cotton_american_bollworm"],
    "planthopper": ["rice_brown_planthopper"],
    "plant hopper": ["rice_brown_planthopper"],
    "bph": ["rice_brown_planthopper"],
    "hopper burn": ["rice_brown_planthopper"],
    "hopperburn": ["rice_brown_planthopper"],
    "aphid": ["cotton_aphid", "maize_aphid"],
    "smut": ["rice_false_smut"],
    "semilooper": ["soybean_tobacco_caterpillar"],
    "semi looper": ["soybean_tobacco_caterpillar"],
    # Two crops' caterpillars: Spodoptera litura on soybean, S. frugiperda
    # (fall armyworm) on maize. The crop decides.
    "spodoptera": ["soybean_tobacco_caterpillar", "maize_fall_armyworm"],
    "leafhopper": ["cotton_jassid"],
    "pink worm": ["cotton_pink_bollworm"],
    # One crop's whole name that is the short name of another crop's problem
    # too: "खोडकिडा" is maize stem borer's name and how a rice farmer says
    # "पिवळा खोडकिडा". Without these a rice farmer asking about stem borer
    # was told it is a maize pest.
    "खोडकिडा": ["rice_yellow_stem_borer", "rice_white_stem_borer", "maize_stem_borer"],
    "तुडतुडे": ["cotton_jassid", "rice_brown_planthopper"],
    "माहू": ["cotton_aphid", "maize_aphid"],
    "sheath blight": ["rice_sheath_blight", "maize_banded_leaf_sheath_blight"],
}

# Words for any caterpillar: Hindi's "सुंडी" and "इल्ली", Marathi's "अळी".
# Which caterpillar is meant is the crop's to say (CATERPILLARS). "सुंडी" was
# cotton's bollworms wherever it was asked, so a maize farmer asking "मक्का में
# सुंडी लगी है" was told the app has no advice for pink bollworm on maize.
CATERPILLAR_WORDS = frozenset("""
सुंडी सुंडियाँ सुंडियां सुंडियों इल्ली इल्लियाँ इल्लियां इल्लियों अळी अळ्या अळ्यांचा अळ्यांनी अळीचा अळीने
sundi sundiyan sundiya sundiyon illi illiyan illiyon iliyan
""".split())
# Each crop's caterpillars, as the knowledge base has them: the ones a farmer
# on that crop means by the word, the commonest first.
CATERPILLARS = {
    "cotton": ["cotton_pink_bollworm", "cotton_american_bollworm"],
    "maize": ["maize_fall_armyworm", "maize_stem_borer"],
    "soybean": ["soybean_tobacco_caterpillar"],
    "rice": ["rice_yellow_stem_borer", "rice_leaf_folder"],
}

# Latin spellings of a Marathi word that is part of many names: "karpa" means
# whatever "करपा" (blight) means — every crop's, and the crop decides.
SPELT_AS = {"karpa": "करपा", "karapa": "करपा"}

# Words that are in many names and name nothing on their own: "leaf spot" is
# a dozen diseases. A match has to include at least one word not in here.
GENERIC = frozenset("""
leaf leaves spot spots blight rot disease pest insect bug worm caterpillar larva damage
virus mosaic yellow brown white green red black grey gray stem shoot root plant crop
rust mildew wilt borer bollworm hopper fly beetle mite deficiency disorder
रोग कीट कीड पत्ती पत्ते पान पाने धब्बे ठिपके झुलसा करपा अळी इल्ली सुंडी
""".split())

# What the farmer wants to know.
CUES = {
    "identify": ["what is", "identify", "recognise", "recognize", "symptom", "symptoms", "look like",
                 "kya hai", "kya hota", "kaisa dikhta", "pehchan", "pahchan", "lakshan", "kay aahe", "olakh",
                 "क्या है", "क्या होता", "पहचान", "लक्षण", "काय आहे", "ओळख", "कसा दिसतो", "कशी दिसते"],
    "organic": ["organic", "organically", "natural", "naturally", "biological", "biologically", "without chemical", "without chemicals",
                "jaivik", "jaivic", "sendriya", "neem", "desi", "gharelu", "home made", "homemade", "bio",
                "जैविक", "प्राकृतिक", "सेंद्रिय", "नैसर्गिक", "देसी", "घरेलू", "नीम", "कडुनिंब", "निंबोळी"],
    # Only words that ask for the chemical itself. "Spray", "दवा" and
    # "फवारणी" are how farmers ask what to do at all: they get the whole
    # ladder (REMEDY), so the cultural and biological steps come first.
    "chemical": ["chemical", "chemicals", "pesticide", "pesticides", "insecticide", "fungicide", "kitnashak",
                 "keetnashak", "rasayan", "rasayanik", "रासायनिक", "रसायन", "कीटनाशक", "कीटकनाशक", "बुरशीनाशक",
                 "फफूंदनाशक", "फफूँदनाशक"],
    "recipe": ["how to make", "how do i make", "how can i make", "recipe", "prepare", "kaise banaye", "kaise banate", "banane ki vidhi",
               "kase banvayche", "kashi banvaychi", "कैसे बनाएँ", "कैसे बनाए", "बनाने की विधि", "कसे बनवायचे",
               "कशी बनवायची", "तयार कसे"],
}
# Words that ask for the remedy: what to spray, the medicine, what to do.
# They outrank "what is" / "kya hai" / "काय आहे": "blast ki dawa kya hai" and
# "करपा वर उपाय काय आहे" ask for the remedy, not for what blast looks like.
REMEDY = ["spray", "spraying", "dawa", "dawai", "dava", "davai", "aushadh", "aushadhi", "medicine", "remedy",
          "cure", "treatment", "control", "manage", "management", "ilaj", "ilaaj", "upay", "upaay", "upchar",
          "favarni", "favarani", "chhidkav", "what to do", "what should i do", "what can i do", "kya kare",
          "kya karen", "kya karu", "kay karave", "kay karu", "kay karava",
          "दवा", "दवाई", "औषध", "औषधे", "उपाय", "इलाज", "उपचार", "फवारणी", "फवारावे", "फवारू", "फवारा",
          "छिड़काव", "छिड़कें", "छिड़कूँ", "नियंत्रण", "काय करावे", "काय करू", "क्या करें", "क्या करूँ", "क्या करूं"]
# A question that is asking about a product: "can I use", "kya daal sakte".
PRODUCT_CUES = ["can i use", "can i spray", "should i use", "is it safe", "safe to use", "kya daal", "kya dal",
                "daal sakte", "dal sakte", "chhidak sakte", "vapru shakto", "favaru shakto",
                "डाल सकते", "छिड़क सकते", "इस्तेमाल कर सकते", "वापरू शकतो", "फवारू शकतो"]
# Words that say a product was already used. "after spraying imidacloprid my
# leaves turned red", "mancozeb spray kiya phir bhi dhabbe", "whitefly is
# still there after spraying imidacloprid": the product is what was done, and
# the question is about what is seen now or what else to do, not a spray
# check of the product (product_asked).
USED_CUES = ["sprayed", "after spraying", "after spray", "already used", "already sprayed", "already applied",
             "already put", "used", "applied", "have tried", "tried", "even after", "still there", "still not",
             "still coming", "still spreading",
             "spray kiya", "spray kar diya", "use kiya", "istemal kiya", "chhidkav kiya", "kiya tha", "kiya hai",
             "dala tha", "daala tha", "dali thi", "daali thi", "dala hai", "daala hai", "daal diya", "dal diya",
             "chhidka", "chidka", "chhidak diya", "phir bhi", "fir bhi", "ke baad bhi",
             "favarle", "favarli", "favarni keli", "vaparle", "takle", "marle", "tari pan", "nantar pan",
             "छिड़का", "छिड़की", "छिड़काव किया", "छिड़क दिया", "स्प्रे किया", "इस्तेमाल किया", "डाला था",
             "डाली थी", "डाला है", "डाल दिया", "किया था", "फिर भी", "के बाद भी",
             "फवारले", "फवारली", "फवारणी केली", "वापरले", "टाकले", "मारले", "तरीही", "तरी पण", "नंतरही"]
# Signs of a description rather than a name.
SYMPTOM_CUES = ["leaf", "leaves", "spot", "spots", "patch", "patches", "yellow", "brown", "white", "black",
                "hole", "holes", "dry", "drying", "wilting", "wilt", "curl", "curling", "stripe", "streak",
                "patta", "patte", "patti", "pila", "peela", "peele", "bhura", "bhure", "sukh", "sukh rahe", "chhed",
                "daag", "dhabba", "dhabbe", "keede", "keeda", "illi", "pane", "panavar", "thipke", "pivle", "pivli",
                "पत्ते", "पत्ती", "पत्तों", "पान", "पाने", "पानांवर", "पीला", "पीले", "पिवळी", "पिवळे", "भूरे", "भुरे",
                "धब्बे", "ठिपके", "सूख", "सुक", "छेद", "छिद्र", "डाग", "मुरड", "गुंडाळ",
                # Wilting, as farmers say it: "पौधे मुरझा रहे हैं", "रोपे कोमेजली".
                "murjha", "murjhana", "murjhaye", "komejle", "malul", "मुरझा", "कोमेज", "मलूल",
                "dead heart", "whorl", "sawdust", "drying", "dries", "wilting", "powder", "sticky", "insects",
                "लाल", "पत्तियाँ", "पत्तियों", "पत्ती", "पत्तों", "कीड़े", "किडे", "सूख", "मुरझा", "सड़", "छेद",
                "ठिपके", "पाने", "पानांवर", "वाळत", "कुजत", "छिद्रे", "lal", "laal"]

# The parts of a plant: a description that names one is about the crop ("my
# plants are wilting"), not about the field or the app ("is my field dry").
PLANT_PARTS = ["plant", "plants", "leaf", "leaves", "stem", "stems", "root", "roots", "boll", "bolls", "cob",
               "cobs", "pod", "pods", "tiller", "tillers", "panicle", "ear", "ears", "flower", "flowers",
               "patta", "patte", "patti", "paudha", "paudhe", "pane", "panavar", "ropa", "rope",
               "पौधा", "पौधे", "पौधों", "पत्ता", "पत्ते", "पत्ती", "पत्तियाँ", "पत्तियों", "तना", "जड़", "टिंडे",
               "बाली", "भुट्टा", "फली", "फलियाँ", "रोप", "रोपे", "पान", "पाने", "पानांवर", "खोड",
               "मूळ", "मुळे", "बोंड", "बोंडे", "कणीस", "शेंग", "शेंगा", "फुले"]

MIN_NAME = 0.6
"""A name match below this share of the name's words is not a name match."""
MIN_SYMPTOM = 0.20
"""Below this, a description matches no sign well enough to list it."""
MIN_SEEN = 0.12
"""The same, for a target whose signs have the very thing seen (SEEN)."""

TEXT = {
    "p_ident": {"en": "{name} ({crop}): {signature}",
                "hi": "{name} ({crop}): {signature}",
                "mr": "{name} ({crop}): {signature}"},
    "p_control": {"en": "What to do about {name} on {crop}, safest first:",
                  "hi": "{crop} में {name} के लिए क्या करें, सबसे सुरक्षित पहले:",
                  "mr": "{name} ({crop}) साठी काय करावे, सर्वात सुरक्षित उपाय आधी:"},
    "p_organic": {"en": "Organic ways to manage {name} on {crop}:",
                  "hi": "{crop} में {name} के जैविक उपाय:",
                  "mr": "{name} ({crop}) चे सेंद्रिय उपाय:"},
    "p_chemical": {"en": "The chemical for {name} on {crop}: only if it keeps spreading after the organic steps.",
                   "hi": "{crop} में {name} की रासायनिक दवा: जैविक उपायों के बाद भी फैलता रहे, तभी।",
                   "mr": "{name} ({crop}) चे रासायनिक औषध: सेंद्रिय उपायांनंतरही पसरत राहिल्यासच."},
    "s_field": {"en": "In the field: {x}", "hi": "खेत में: {x}", "mr": "शेतात: {x}"},
    "s_reg": {"en": "Registered organic product: {product}, {dose}",
              "hi": "पंजीकृत जैविक उत्पाद: {product}, {dose}",
              "mr": "नोंदणीकृत सेंद्रिय उत्पादन: {product}, {dose}"},
    "s_home": {"en": "Made at home (ICAR / university): {name}, {dose}",
               "hi": "घर पर बनाएँ (ICAR / विश्वविद्यालय): {name}, {dose}",
               "mr": "घरी बनवा (ICAR / विद्यापीठ): {name}, {dose}"},
    "s_nf": {"en": "Natural farming (government guidance, not a registered pesticide): {names}. Ask me how to make it.",
             "hi": "प्राकृतिक खेती (सरकारी मार्गदर्शन, पंजीकृत कीटनाशक नहीं): {names}। इसे बनाने का तरीका मुझसे पूछें।",
             "mr": "नैसर्गिक शेती (सरकारी मार्गदर्शन, नोंदणीकृत कीटकनाशक नाही): {names}. ते कसे बनवायचे ते मला विचारा."},
    "s_chem": {"en": "Chemical, last: {product}, {dose}",
               "hi": "रसायन, आखिर में: {product}, {dose}",
               "mr": "रसायन, शेवटी: {product}, {dose}"},
    "s_avoid": {"en": "Do not: {x}", "hi": "यह न करें: {x}", "mr": "काय करू नये: {x}"},
    "s_sure": {"en": "Not sure it is {name}? Photograph the plant and the app will check.",
               "hi": "पक्का नहीं कि यह {name} है? पौधे की फोटो लें, ऐप जाँच करेगा।",
               "mr": "हे {name} आहे याची खात्री नाही? रोपाचा फोटो घ्या, ॲप तपासेल."},
    "s_also": {"en": "It could also be: {names}.", "hi": "यह भी हो सकता है: {names}।",
               "mr": "हे असेही असू शकते: {names}."},
    "s_spray_check": {"en": "Before buying, check the bottle in Spray check.",
                      "hi": "खरीदने से पहले, 'छिड़काव जाँच' में बोतल जाँच लें।",
                      "mr": "खरेदीपूर्वी, 'फवारणी तपासणी' मध्ये बाटली तपासा."},
    "sym_head": {"en": "On {crop}, these show signs like the ones you describe:",
                 "hi": "{crop} में ये समस्याएँ ऐसे ही लक्षण दिखाती हैं:",
                 "mr": "{crop} पिकावर या समस्यांची लक्षणे अशीच दिसतात:"},
    "sym_line": {"en": "{name}: {signature}", "hi": "{name}: {signature}", "mr": "{name}: {signature}"},
    "sym_photo": {"en": "Many look alike. A photo tells them apart, and then the app gives the advice for the one it is.",
                  "hi": "कई एक जैसे दिखते हैं। फोटो से पता चलता है कि कौन-सा है, फिर ऐप उसी की सलाह देता है।",
                  "mr": "अनेक रोग आणि किडी सारख्याच दिसतात. फोटोवरून नेमके काय आहे ते कळते, आणि मग ॲप त्याचाच "
                        "सल्ला देते."},
    "sym_need_photo": {"en": "From a description alone I cannot narrow this down. Photograph the plant and the app will check what it is.",
                       "hi": "सिर्फ़ विवरण से मैं यह तय नहीं कर सकता। पौधे की फोटो लें, ऐप जाँच करेगा कि यह क्या है।",
                       "mr": "फक्त वर्णनावरून मी हे ठरवू शकत नाही. रोपाचा फोटो घ्या, ॲप ते काय आहे ते तपासेल."},
    "other_head": {"en": "{name} is listed for {other}. The app has no advice for it on {crop}.",
                   "hi": "{name} {other} की समस्या के रूप में दर्ज है। {crop} के लिए ऐप के पास इसकी कोई सलाह नहीं है।",
                   "mr": "{name} ही {other} पिकावरील समस्या म्हणून नोंदलेली आहे. {crop} पिकासाठी ॲपकडे याचा "
                         "सल्ला नाही."},
    "other_photo": {"en": "Is it on your {crop}? Photograph the plant and the app will check what it is.",
                    "hi": "क्या यह आपकी {crop} की फसल पर है? पौधे की फोटो लें, ऐप जाँच करेगा कि यह क्या है।",
                    "mr": "हे तुमच्या {crop} पिकावर आहे का? रोपाचा फोटो घ्या, ॲप ते काय आहे ते तपासेल."},
    "chip_other": {"en": "{name} ({crop})", "hi": "{name} ({crop})", "mr": "{name} ({crop})"},
    "s_in_english": {"en": "Lines about pesticides and doses stay in English until someone who speaks your language has checked their translation.",
                     "hi": "कीटनाशक और मात्रा वाली पंक्तियाँ तब तक अंग्रेज़ी में रहती हैं, जब तक आपकी भाषा का कोई जानकार उनका अनुवाद न जाँच ले।",
                     "mr": "कीटकनाशके आणि प्रमाण सांगणाऱ्या ओळी तुमच्या भाषेचा जाणकार त्यांचे भाषांतर तपासेपर्यंत इंग्रजीत राहतात."},
    "sym_crop": {"en": "Which crop is it on? Tell me the crop, or open your field first, and I can narrow it down.",
                 "hi": "यह किस फसल पर है? फसल बताएँ, या पहले अपना खेत खोलें, फिर मैं ठीक से बता पाऊँगा।",
                 "mr": "हे कोणत्या पिकावर आहे? पीक सांगा, किंवा आधी तुमचे शेत उघडा, मग मी नीट सांगू शकेन."},
    "prod_head": {"en": "Spray check: {product} for {name} on {crop}.",
                  "hi": "छिड़काव जाँच: {crop} में {name} के लिए {product}।",
                  "mr": "फवारणी तपासणी: {name} ({crop}) साठी {product}."},
    "prod_need": {"en": "Which pest or disease do you want to use {product} for? Tell me, and I will check it against the register.",
                  "hi": "{product} किस कीट या रोग के लिए इस्तेमाल करना है? बताएँ, मैं रजिस्टर से जाँच दूँगा।",
                  "mr": "{product} कोणत्या किडीसाठी किंवा रोगासाठी वापरायचे आहे? सांगा, मी नोंदणी यादीतून तपासेन."},
    "rec_head": {"en": "How to make {name}:", "hi": "{name} कैसे बनाएँ:", "mr": "{name} कसे बनवायचे:"},
    "rec_dose": {"en": "How much: {dose}", "hi": "कितना: {dose}", "mr": "किती: {dose}"},
    "rec_nf": {"en": "This is natural-farming guidance, not a registered pesticide: use it to prevent, and turn to a registered option if the problem keeps spreading.",
               "hi": "यह प्राकृतिक खेती का मार्गदर्शन है, पंजीकृत कीटनाशक नहीं: इसे बचाव के लिए इस्तेमाल करें, और समस्या फैलती रहे तो पंजीकृत उपाय अपनाएँ।",
               "mr": "हे नैसर्गिक शेतीचे मार्गदर्शन आहे, नोंदणीकृत कीटकनाशक नाही: ते प्रतिबंधासाठी वापरा, आणि समस्या पसरत राहिल्यास नोंदणीकृत उपाय वापरा."},
    "rec_source": {"en": "Source: {source}", "hi": "स्रोत: {source}", "mr": "स्रोत: {source}"},
    "chip_organic": {"en": "Organic options only", "hi": "सिर्फ़ जैविक उपाय", "mr": "फक्त सेंद्रिय उपाय"},
    "chip_ident": {"en": "How do I recognise it?", "hi": "इसे कैसे पहचानें?", "mr": "हे कसे ओळखावे?"},
    "chip_chemical": {"en": "Chemical option", "hi": "रासायनिक उपाय", "mr": "रासायनिक उपाय"},
    "chip_control": {"en": "What should I do?", "hi": "क्या करें?", "mr": "काय करावे?"},
    "go_scan": {"en": "Check with a photo", "hi": "फोटो से जाँचें", "mr": "फोटोने तपासा"},
    "go_spray": {"en": "Open Spray check", "hi": "छिड़काव जाँच खोलें", "mr": "फवारणी तपासणी उघडा"},
}


def _t(key: str, lang: str, **kw) -> str:
    s = tr(TEXT[key], lang)
    return s.format(**kw) if kw else s


def _reviewed_line(english: str, local: str, lang: str) -> tuple[str, bool]:
    """A whole safety line: in an authored language its own words; in a
    machine-translated one the translation only if a native speaker approved
    it, else the English. And whether it is the English for want of review."""
    if lang in AUTHORED:
        return local, False
    reviewed = lookup_reviewed(english, lang)
    return (reviewed, False) if reviewed else (english, lang != "en")


def _safety(key: str, lang: str, *, en: dict | None = None, keep: tuple[str, ...] = (), **local) -> tuple[str, bool]:
    """A line that names a pesticide or a preparation, gives a dose or says
    what not to spray, and whether it is shown in English for want of review.

    The seven machine-translated languages used to get these from the
    unreviewed memory, as Krishi's other lines are: Tamil told farmers to check
    the bottle in a "spray cheque" and called neem seed kernel extract
    "neem-leaf root juice", and a Tamil heading sat over the spray check's
    English verdict. Now the template and every word put into it must have a
    native speaker's approval (app.i18n.lookup_reviewed), or the whole line
    is the English — a farmer reading an English dose can still ask; one
    reading a wrong one cannot. `local` is the line's words in `lang` (used
    as they are in English, Hindi and Marathi, which are written by hand),
    `en` the same words in English, and `keep` the ones that read the same
    in every language (a product's registered name)."""
    if lang in AUTHORED:
        return _t(key, lang, **local), False
    en = local if en is None else en
    template = lookup_reviewed(TEXT[key]["en"], lang)
    words = {k: v if k in keep or not v else lookup_reviewed(v, lang) for k, v in en.items()}
    if template and all(v is not None for v in words.values()):
        return template.format(**words), False
    return TEXT[key]["en"].format(**en), True


def _norm(text: str) -> str:
    from app.krishi import normalise  # noqa: PLC0415  one normaliser for both
    return normalise(text)


def _has(text: str, cues: list[str]) -> bool:
    padded = f" {_norm(text)} "
    return any(f" {_norm(c)} " in padded or (len(c) > 4 and _norm(c) in padded) for c in cues)


def crop_named(text: str) -> str | None:
    """The crop the question names, if exactly one."""
    words = set(_norm(text).split())
    found = {crop for crop, names in CROP_WORDS.items() if any(n in words for n in map(_norm, names))}
    return found.pop() if len(found) == 1 else None


def kind(text: str) -> str:
    """What the farmer wants: a recipe, organic, chemical, what to do, or to
    recognise it. A word asking for the remedy beats a bare "what is": only a
    question with no remedy word in it is asking what the problem looks like."""
    if _has(text, CUES["recipe"]):
        return "recipe"
    if _has(text, CUES["organic"]):
        return "organic"
    if _has(text, CUES["chemical"]):
        return "chemical"
    if not _has(text, REMEDY) and _has(text, CUES["identify"]):
        return "identify"
    return "control"


# --------------------------------------------------------------------------
# Names
# --------------------------------------------------------------------------

def _variants(name: str) -> list[str]:
    """A name and its shorter forms: 'Brown spot (rice)' also as 'brown spot'."""
    out = [name]
    bare = re.sub(r"\s*\(.*?\)", "", name).strip()
    if bare and bare != name:
        out.append(bare)
    return out


def _bracketed(name: str) -> list[str]:
    """What a name's brackets hold, as names of their own: 'Jassid
    (leafhopper)' is also 'leafhopper', 'Leaf-eating caterpillars (tobacco
    caterpillar, semilooper)' is also each of those. A bracket inside a name
    glosses the word before it, not the whole: "पोटाश (पोटैशियम) की कमी" is
    also "पोटैशियम की कमी", never just "पोटैशियम" — which made "पोटैशियम
    कितना डालें", a fertiliser question, read as soybean's shortage."""
    out = []
    for m in re.finditer(r"\((.*?)\)", name):
        inside = [x.strip() for x in m.group(1).split(",") if x.strip()]
        after = re.sub(r"\s*\(.*?\)", "", name[m.end():]).strip()
        if not after:
            out += inside
            continue
        before = name[:m.start()].split()[:-1]  # the glossed word is the last one
        out += [" ".join([*before, x, after]) for x in inside]
    return out


@lru_cache(maxsize=4)
def _aliases(kb_id: int) -> dict[str, list[str]]:
    """target id -> every name it goes by, normalised, in every language."""
    kb = _KB_REF[kb_id]
    crop_words = {_norm(w) for ws in CROP_WORDS.values() for w in ws}
    out: dict[str, set[str]] = {tid: set() for tid in kb.targets}
    for tid, t in kb.targets.items():
        for lang in LANGS:
            name = tr(t["names"], lang) or ""
            out[tid].update(n for n in map(_norm, _variants(name)) if n)
            for n in map(_norm, _bracketed(name)):
                # Not a bracket that only says the crop ("(rice)") or holds
                # one common word: neither names anything.
                if n and n not in crop_words and not (len(n.split()) == 1 and (n in GENERIC or len(n) < 4)):
                    out[tid].add(n)
    for alias, tids in [*ROMAN.items(), *COMMON.items()]:
        for tid in tids:
            if tid in out:
                out[tid].add(_norm(alias))
    for latin, word in SPELT_AS.items():
        for tid in out:
            if word in out[tid]:  # "करपा" is this target's own short name
                out[tid].add(latin)
    # The name without its crop word: officers and farmers say "blast", not
    # "rice blast". Not when what is left is one common word ("rust" is on
    # two crops and says nothing about which).
    for tid in out:
        for a in list(out[tid]):
            core = " ".join(w for w in a.split() if w not in crop_words)
            if core and core != a and not (len(core.split()) == 1 and core in GENERIC):
                out[tid].add(core)
    return {tid: sorted(v, key=len, reverse=True) for tid, v in out.items()}


LOOSE = 0.9
"""The score of a word that is part of a target's Marathi name rather than
its name: "करपा" (blight) is rice blast's own short name, and only part of
"जिवाणूजन्य करपा" (bacterial blight). On rice the first wins; on cotton,
where the only करपा is bacterial blight, that is what it means."""


@lru_cache(maxsize=4)
def _loose(kb_id: int) -> dict[str, set[str]]:
    """target id -> words that name it loosely (SPELT_AS), Latin and Marathi."""
    kb = _KB_REF[kb_id]
    own = _aliases(kb_id)
    out: dict[str, set[str]] = {}
    for latin, word in SPELT_AS.items():
        for tid, t in kb.targets.items():
            if word in (t["names"].get("mr") or "") and word not in own[tid]:
                out.setdefault(tid, set()).update({latin, word})
    return out


_KB_REF: dict[int, KB] = {}


def _register(kb: KB) -> int:
    _KB_REF[id(kb)] = kb
    return id(kb)


# Marathi and Hindi endings, longest first: case endings and postpositions
# joined to the word ("माशीवर", "खोडकिड्यासाठी"), then the oblique form the word
# takes before them ("पांढरी" -> "पांढऱ्या", "खोडकिडा" -> "खोडकिड्या").
ENDINGS = sorted("""साठी वरील वरची वरचा वरचे वर च्या चा ची चे ला ना ने नी ात मध्ये मुळे पासून कडे
ांना ांनी ांवर ांचा ांची ांचे ांच्या ियों ियाँ ियां ों""".split(), key=len, reverse=True)
OBLIQUE = ("्यां", "्या", "्य", "ां", "ं")
VOWEL_SIGNS = "ािीुूेैोौ"


def _stem(word: str) -> tuple[str, bool]:
    """A Devanagari word without its ending and final vowel, and whether it
    had an ending (a case ending or an oblique form, not just its vowel)."""
    w = word.replace("ऱ", "र")  # "पांढऱ्या" is written with either
    inflected = False
    for e in ENDINGS:
        if w.endswith(e) and len(w) - len(e) >= 3:
            w, inflected = w[: -len(e)], True
            break
    for e in OBLIQUE:
        if w.endswith(e) and len(w) - len(e) >= 3:
            w, inflected = w[: -len(e)], True
            break
    if len(w) > 3 and w[-1] in VOWEL_SIGNS:
        w = w[:-1]
    return w, inflected


def _plural(q: str, w: str) -> bool:
    """`q` is the English plural of `w`: aphids, whiteflies, bollworms."""
    return q in (w + "s", w + "es") or (w.endswith("y") and q == w[:-1] + "ies")


def _devanagari(word: str) -> bool:
    return bool(word) and "\u0900" <= word[0] <= "\u097f"


def _same_word(q: str, w: str) -> bool:
    """The question's word is the name's word: the same, its plural, or the
    name's word with an ending ("बोंडअळीचा"). In Marathi and Hindi a word
    also changes before its ending ("पांढरी माशी" -> "पांढऱ्या माशीवर",
    "खोडकिडा" -> "खोडकिड्यासाठी"), so there the stems are compared — only
    when the question's word has an ending, and never for a common word:
    "धब्बे" is a description, not the name "धब्बा". In the southern and
    eastern scripts endings replace the last letters as well as add to them
    ("தண்டு" / "தண்டுத்", "துளைப்பதை" / "துளைப்பான்"), so there a long shared
    start is enough."""
    if q == w or _plural(q, w) or (len(w) >= 4 and q.startswith(w)):
        return True
    if q.isascii() or w.isascii():
        return False
    if _devanagari(q) or _devanagari(w):
        if w in GENERIC or not (_devanagari(q) and _devanagari(w)):
            return False
        qs, inflected = _stem(q)
        return inflected and len(qs) >= 3 and qs == _stem(w)[0]
    n = 0
    for a, b in zip(q, w):
        if a != b:
            break
        n += 1
    return n >= 4 and n >= 0.7 * min(len(q), len(w))


def _name_score(alias: str, q_words: list[str], q_padded: str) -> float:
    if f" {alias} " in q_padded:
        return 1.0
    words = alias.split()
    if len(words) < 2:
        # A one-word name has to be there whole, or as the start of an
        # inflected word ("बोंडअळीचा"): a share of one word is nothing. An
        # English word that is also a description ("wilt", "bollworm") only
        # whole or as its plural: "my plants are wilting" names no disease.
        if alias.isascii() and alias in GENERIC:
            return 1.0 if any(w == alias or _plural(w, alias) for w in q_words) else 0.0
        return 1.0 if len(alias) >= 4 and any(_same_word(w, alias) for w in q_words) else 0.0
    hit = [w for w in words if any(_same_word(q, w) for q in q_words)]
    # Common words alone name nothing ("leaf" is in a dozen names); two of a
    # name's words together ("stem borer") are a name.
    if not hit or (len(hit) < 2 and all(w in GENERIC for w in hit)):
        return 0.0
    return len(hit) / len(words) * 0.9


def distinctive(kb: KB, tid: str, text: str) -> bool:
    """Whether the question names `tid` by a word only its names use, not just
    by common words that also describe ("brown spots" is a description as
    much as it is the disease Brown spot). "white fly" is "whitefly", as in
    `find`: split, it was two words that describe, and on a rice field got
    nothing where "whitefly" got whose pest it is."""
    q_words = _joined(_norm(text).split())
    for alias in _aliases(_register(kb))[tid]:
        if f" {alias} " in f" {' '.join(q_words)} " and len(alias.split()) == 1 and alias not in GENERIC:
            return True
        for w in alias.split():
            if w not in GENERIC and len(w) >= 4 and any(_same_word(q, w) for q in q_words):
                return True
    return False


def without_name(kb: KB, tid: str, text: str) -> str:
    """The question with `tid`'s name taken out: what is left is what the
    farmer says about it ("what to do", or "leaves with grey centres")."""
    name_words = {w for a in _aliases(_register(kb))[tid] for w in a.split()}
    words = _norm(text).split()
    # "white fly": both halves go when together they are the name's word.
    paired = {i + k for i, (a, b) in enumerate(zip(words, words[1:]))
              if a.isascii() and b.isascii() and a + b in name_words for k in (0, 1)}
    return " ".join(q for i, q in enumerate(words) if i not in paired
                    and not any(q == w or (len(w) >= 4 and _same_word(q, w)) for w in name_words))


def _joined(q_words: list[str]) -> list[str]:
    """The words, and each pair of English words as one: "white fly" is
    "whitefly", "stem borer" is "stemborer"."""
    return q_words + [a + b for a, b in zip(q_words, q_words[1:]) if a.isascii() and b.isascii()]


def find(kb: KB, text: str, crop: str | None = None, generic: bool = True) -> list[tuple[str, float]]:
    """Targets the question names, best first. `crop` keeps only that crop's,
    and lets a word that is only part of its names count (_loose: "karpa" on
    cotton is cotton's blight; asked with no crop, it is rice blast, whose own
    short name it is). A word for any caterpillar ("सुंडी") that names nothing
    more is the crop's own caterpillars, or every crop's with no crop, so
    Krishi asks which crop (`generic`: allow that)."""
    q = _norm(text)
    # "white fly" is "whitefly", "stem borer" is "stemborer": each pair of
    # English words is also tried as one.
    q_words = _joined(q.split())
    q_padded = f" {' '.join(q_words)} "
    found: dict[str, tuple[float, str]] = {}
    loose = _loose(_register(kb)) if crop else {}
    for tid, names in _aliases(_register(kb)).items():
        if crop and kb.targets[tid]["crop"] != crop:
            continue
        # The best name, and of equals the longest: it is the one the question says.
        rank = lambda sa: (sa[0], len(sa[1]))  # noqa: E731
        best, said = max(((_name_score(a, q_words, q_padded), a) for a in names), default=(0.0, ""), key=rank)
        if best < LOOSE and tid in loose:
            best, said = max([(best, said), *((LOOSE * _name_score(a, q_words, q_padded), a) for a in loose[tid])],
                             key=rank)
        if best >= MIN_NAME:
            found[tid] = (round(best, 3), said)
    # A name inside a longer name the question also says is that longer name:
    # "American bollworm" is not also "bollworm", which is the pink one too.
    whole = [a for score, a in found.values() if score >= 1.0 and f" {a} " in q_padded]
    scores = [(tid, score) for tid, (score, a) in found.items()
              if not any(a != w and f" {a} " in f" {w} " for w in whole)]
    if not scores and generic and any(w in CATERPILLAR_WORDS for w in q_words) and not (
            crop and find(kb, text, None, generic=False)):
        # Only a word for any caterpillar: not when it is part of a name the
        # question says ("गुलाबी सुंडी" on maize is cotton's, and is said so).
        scores = [(t, LOOSE) for c, ts in CATERPILLARS.items() if crop in (None, c) for t in ts if t in kb.targets]
    return sorted(scores, key=lambda x: -x[1])


# --------------------------------------------------------------------------
# Symptoms
# --------------------------------------------------------------------------

def _features(text: str) -> Counter:
    from app.krishi import features  # noqa: PLC0415
    return features(text)


@lru_cache(maxsize=4)
def _sign_index(kb_id: int):
    """Each target's signs, one document per language: a description is
    scored against the signs in its own language (and English), not against
    all ten run together, which drowned every match."""
    kb = _KB_REF[kb_id]
    docs: dict[tuple[str, str], Counter] = {}
    for tid, t in kb.targets.items():
        if not t.get("signature"):
            continue
        for lang in LANGS:
            text = tr(t["signature"], lang) or ""
            if text:
                docs[(tid, lang)] = _features(text)
    df: Counter = Counter()
    for f in docs.values():
        df.update(f.keys())
    n = len(docs)
    idf = {k: math.log((n + 1) / (v + 1)) + 1 for k, v in df.items()}

    def weigh(f: Counter) -> dict[str, float]:
        v = {k: (1 + math.log(c)) * idf.get(k, 0.0) for k, c in f.items() if k in idf}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {k: x / norm for k, x in v.items()}

    return {key: weigh(f) for key, f in docs.items()}, weigh


# What a description says was seen, and what a target's signs must then say. A
# colour alone matched anything of that colour: "brown spots on rice leaves"
# put a brown butterfly first, "leaves turning red" the whitefly ("leaves
# turning black"), and "tiny white insects" a maggot inside the stem. Read in
# the English signs; `disease_only`: spots on a leaf, not on a moth's wing.
SEEN = {
    "spot": (["spot", "spots", "dhabbe", "dhabba", "daag", "thipke", "thipka", "धब्बे", "धब्बा", "धब्बों", "दाग",
              "ठिपके", "ठिपका", "डाग"], re.compile(r"\b(?:spots?|lesions?)\b", re.I), True),
    "red": (["red", "reddish", "reddening", "lal", "laal", "लाल", "लालसर"],
            re.compile(r"\bred(?:dens|dish)?\b", re.I), False),
    "yellow": (["yellow", "yellowing", "pila", "peela", "peele", "pivle", "pivli", "पीला", "पीले", "पीली", "पिवळी",
                "पिवळे", "पिवळा"], re.compile(r"\byellow", re.I), False),
    "insect": (["insect", "insects", "bugs", "keede", "keeda", "kide", "कीड़े", "कीड़ा", "कीट", "किडे", "किडी"],
               re.compile(r"\b(?:insects?|hoppers?|moth|butterfly|larvae?)\b", re.I), False),
}


def _shows(target: dict, seen: list[str]) -> bool:
    """Whether the target's signs have every kind of thing the farmer saw."""
    signs = tr(target.get("signature"), "en") or ""
    # "No spots, and nothing eaten" is not a spot.
    signs = re.sub(r"\bno (?:\w+ )?spots\b", "", signs, flags=re.I)
    return all(SEEN[k][1].search(signs) and not (SEEN[k][2] and target.get("kind") in ("pest", "insect"))
               for k in seen)


def symptoms(kb: KB, text: str, crop: str | None) -> list[tuple[str, float]]:
    """Targets whose signs read like the description, best first."""
    seen = [k for k, (words, _, _) in SEEN.items() if set(_norm(text).split()) & {_norm(w) for w in words}]
    vecs, weigh = _sign_index(_register(kb))
    q = weigh(_features(text))
    if not q:
        return []
    best: dict[str, float] = {}
    for (tid, _lang), v in vecs.items():
        if (crop and kb.targets[tid]["crop"] != crop) or not _shows(kb.targets[tid], seen):
            continue
        s = sum(x * v.get(k, 0.0) for k, x in q.items())
        best[tid] = max(best.get(tid, 0.0), s)
    return sorted(((t, round(s, 3)) for t, s in best.items()
                   if s >= (MIN_SEEN if seen else MIN_SYMPTOM)), key=lambda x: -x[1])


def _model_pick(text: str, candidates: list[str], kb: KB) -> str | None:
    """Which of these the question means, read by the model; checked against the list."""
    if not llm.enabled() or len(candidates) < 2:
        return None
    listing = [(tid, f"{tr(kb.targets[tid]['names'], 'en')} on {kb.targets[tid]['crop']}: "
                     f"{tr(kb.targets[tid].get('signature'), 'en')}") for tid in candidates]
    picked = llm.route(text, listing)
    return picked if picked in candidates else None


# --------------------------------------------------------------------------
# Preparations
# --------------------------------------------------------------------------

PREP_WORDS = {
    "neemastra": ["neemastra", "neemastr", "nimastra", "नीमास्त्र", "निमास्त्र"],
    "agniastra": ["agniastra", "agniastr", "agnyastra", "अग्निअस्त्र", "अग्न्यस्त्र", "अग्निास्त्र"],
    "brahmastra": ["brahmastra", "bramhastra", "brahmastr", "ब्रह्मास्त्र", "ब्रम्हास्त्र"],
    "dashparni_ark": ["dashparni", "dashaparni", "dasparni", "दशपर्णी"],
    "sonthastra": ["sonthastra", "sonthastr", "सोंठास्त्र", "सुंठास्त्र"],
    "khatti_lassi": ["khatti lassi", "sour buttermilk", "khatti chhach", "आंबट ताक", "खट्टी लस्सी", "खट्टी छाछ"],
    "nske_5": ["nske", "neem seed kernel", "nimboli ark", "निंबोळी अर्क", "नीम बीज", "निंबोळी"],
    "pau_neem_extract": ["pau neem", "homemade neem extract", "neem extract"],
    "neem_oil": ["neem oil", "neem tel", "neem ka tel", "नीम तेल", "नीम का तेल", "निंबोळी तेल", "कडुनिंब तेल",
                 "लिंबोळी तेल"],
}


def prep_named(kb: KB, text: str) -> str | None:
    """The home preparation a question names. The longest word found wins:
    "निंबोळी तेल" (neem oil) contains "निंबोळी" (the seed kernel extract)."""
    padded = f" {_norm(text)} "
    best, best_len = None, 0
    for prep, words in PREP_WORDS.items():
        if prep not in kb.homemade:
            continue
        for w in words:
            nw = _norm(w)
            if (f" {nw} " in padded or (len(w) > 5 and nw in padded)) and len(nw) > best_len:
                best, best_len = prep, len(nw)
    return best


# --------------------------------------------------------------------------
# Answers
# --------------------------------------------------------------------------

def _go(lang: str, spray: bool = False) -> list[dict]:
    out = [{"to": "/app/scan", "label": _t("go_scan", lang)}]
    if spray:
        out.append({"to": "/app/spray", "label": _t("go_spray", lang)})
    return out


def _chips(tid: str, now: str, lang: str) -> list[dict]:
    keys = [k for k in ("control", "organic", "identify", "chemical") if k != now]
    label = {"control": "chip_control", "organic": "chip_organic", "identify": "chip_ident", "chemical": "chip_chemical"}
    return [{"id": f"crop:{tid}:{k}", "text": _t(label[k], lang)} for k in keys][:3]


def _with_field(item: dict) -> str:
    """The standard dose, and the amount for the farmer's own field after it,
    each sentence ended once: Hindi ends with a danda ("छिड़कें।"), and adding
    an English full stop after it printed "छिड़कें।." """
    raw = (item.get("dose") or "").rstrip()
    dose = raw.rstrip(". ।")
    if not item.get("for_field"):
        return dose
    stop = "।" if raw.endswith("।") else "."
    return f"{dose}{stop} {item['for_field']}"


def pest_answer(kb: KB, tid: str, how: str, lang: str, area: float | None, also: list[str] | None = None,
                state: str | None = None) -> dict:
    """What to do about one named target, from its advisory, in `lang`. `area`
    and `state` are the farmer's own field's, for the amounts it needs.

    Every line that names a pesticide or a preparation, gives a dose or says
    what not to spray is a safety line (_safety): in the seven
    machine-translated languages it is shown translated only once a native
    speaker has approved the translation, otherwise in English, with one line
    saying why. The rest (what the problem is, the field step) is the
    ordinary translation."""
    adv = advisory_engine.compose(kb, tid, lang, area, state)
    adv_en = adv if lang in AUTHORED else advisory_engine.compose(kb, tid, "en", area, state)
    t = kb.targets[tid]
    name, crop = adv["name"], tr(kb.crops[t["crop"]]["names"], lang)
    steps: list[str] = []
    english = False

    def safe(key: str, en: dict, local: dict, keep: tuple[str, ...] = ()) -> None:
        nonlocal english
        line, in_english = _safety(key, lang, en=en, keep=keep, **local)
        steps.append(line)
        english = english or in_english

    if how == "identify":
        text = _t("p_ident", lang, name=name, crop=crop, signature=adv["signature"])
        steps.append(adv["what_to_check"])
        steps.append(_t("s_sure", lang, name=name))
    else:
        organic_only = how == "organic"
        chem_only = how == "chemical"
        head = "p_organic" if organic_only else "p_chemical" if chem_only else "p_control"
        text = _t(head, lang, name=name, crop=crop)
        ladder = list(zip(adv["ladder"], adv_en["ladder"]))
        field = [(r, e) for r, e in ladder if r["tier"] != "chemical"]
        chem = [(r, e) for r, e in ladder if r["tier"] == "chemical"]
        homemade = list(zip(adv["homemade"], adv_en["homemade"]))
        recommended = [(h, e) for h, e in homemade if h["backing"] != "natural_farming"]
        natural = [(h, e) for h, e in homemade if h["backing"] == "natural_farming"]
        if not chem_only:
            # The sourced step first, where there is one: it is the one an
            # extension worker would say.
            field.sort(key=lambda re_: 0 if re_[0].get("backing") else 1)
            for r, _e in field[: (2 if organic_only else 1)]:
                steps.append(_t("s_field", lang, x=r["action"]))
            for o, e in list(zip(adv["organic"], adv_en["organic"]))[: (2 if organic_only else 1)]:
                safe("s_reg", {"product": e["product"], "dose": _with_field(e)},
                     {"product": o["product"], "dose": _with_field(o)}, keep=("product",))
            for h, e in recommended[:1]:
                safe("s_home", {"name": e["name"], "dose": _with_field(e)}, {"name": h["name"], "dose": _with_field(h)})
            if natural:
                safe("s_nf", {"names": ", ".join(e["name"] for _h, e in natural)},
                     {"names": ", ".join(h["name"] for h, _e in natural)})
        if not organic_only:
            if chem:
                for r, e in chem[: (2 if chem_only else 1)]:
                    safe("s_chem", {"product": e["product"], "dose": _with_field(e)},
                         {"product": r["product"], "dose": _with_field(r)}, keep=("product",))
                safe("s_spray_check", {}, {})
            elif adv.get("chemical_none"):
                line, in_english = _reviewed_line(adv_en["chemical_none"], adv["chemical_none"], lang)
                steps.append(line)
                english = english or in_english
        if adv["what_to_avoid"]:
            safe("s_avoid", {"x": adv_en["what_to_avoid"][0]}, {"x": adv["what_to_avoid"][0]})
    if also:
        steps.append(_t("s_also", lang, names=", ".join(tr(kb.targets[a]["names"], lang) for a in also)))
    if english:
        steps.append(_t("s_in_english", lang))
    return {"topic": f"crop:{tid}:{how}", "score": 1.0, "text": text, "steps": steps,
            "go": _go(lang, spray=how != "identify"), "suggestions": _chips(tid, how, lang)}


def _symptoms_or_photo(kb: KB, text: str, cands: list[str], lang: str, picked: bool = False) -> dict:
    """The problems a description reads like — always at least two, because
    one name alone reads as a diagnosis from words, which Krishi never gives
    (and a sweep found the lone name was often wrong: "leaves twisted after
    weedicide spray" got only Leaf reddening). With fewer than two, no name:
    a photo decides. `picked`: the model has already ordered them."""
    cands = list(dict.fromkeys(cands))
    if not picked and len(cands) > 1:
        choice = _model_pick(text, cands, kb)
        if choice:
            cands = [choice, *[c for c in cands if c != choice]]
    if len(cands) < 2:
        return {"topic": "crop:need_photo", "score": 1.0, "text": _t("sym_need_photo", lang), "steps": [],
                "go": _go(lang), "suggestions": []}
    return symptom_answer(kb, cands[:2], lang)


def symptom_answer(kb: KB, cands: list[str], lang: str) -> dict:
    crop = tr(kb.crops[kb.targets[cands[0]]["crop"]]["names"], lang)
    steps = [_t("sym_line", lang, name=tr(kb.targets[c]["names"], lang), signature=tr(kb.targets[c].get("signature"), lang))
             for c in cands]
    steps.append(_t("sym_photo", lang))
    chips = [{"id": f"crop:{c}:control", "text": tr(kb.targets[c]["names"], lang)} for c in cands]
    return {"topic": f"crop:{cands[0]}:symptoms", "score": 1.0, "text": _t("sym_head", lang, crop=crop),
            "steps": steps, "go": _go(lang), "suggestions": chips[:3]}


def recipe_answer(kb: KB, prep: str, lang: str, area: float | None = None) -> dict:
    """How to make a preparation. Its quantities, its dose and the label that
    it is not a registered pesticide are safety lines (_safety): reviewed
    translations only in the seven machine-translated languages."""
    p = kb.homemade[prep]
    english = False
    steps: list[str] = []
    if lang in AUTHORED:
        steps += trl(p["recipe"], lang)
    else:
        for en in trl(p["recipe"], "en"):
            line, in_english = _reviewed_line(en, en, lang)
            steps.append(line)
            english = english or in_english

    def dose_in(language: str) -> str:
        field = advisory_engine._homemade(kb, {"prep": prep, "timing": {"en": ""}, "source": ""}, language,
                                          area)["for_field"]
        return tr(p["dose"], language) + (f" {field}" if field else "")

    if p.get("dose"):
        line, in_english = _safety("rec_dose", lang, en={"dose": dose_in("en")}, dose=dose_in(lang))
        steps.append(line)
        english = english or in_english
    if p.get("backing") == "natural_farming":
        line, in_english = _safety("rec_nf", lang)
        steps.append(line)
        english = english or in_english
    if p.get("recipe_source"):
        steps.append(_t("rec_source", lang, source=p["recipe_source"]))
    if english:
        steps.append(_t("s_in_english", lang))
    return {"topic": f"prep:{prep}", "score": 1.0, "text": _t("rec_head", lang, name=tr(p["name"], lang)),
            "steps": steps, "go": _go(lang), "suggestions": []}


def product_answer(kb: KB, product: str, tid: str | None, lang: str) -> dict:
    """The spray check's own verdict on `product` (the name as the farmer
    wrote it) for one target: the same question, asked the same way, as the
    Spray screen. Krishi once resolved the name itself, read "neem oil" as the
    registered neem EC, and told a farmer not to spray on soybean rust the neem
    oil that rust's own card gives."""
    if tid is None:
        return {"topic": "crop:product", "score": 1.0,
                "text": _t("prod_need", lang, product=labelcheck.product_name(kb, product, lang) or product),
                "steps": [], "go": [{"to": "/app/spray", "label": _t("go_spray", lang)}], "suggestions": []}
    t = kb.targets[tid]
    v = labelcheck.check(kb, product, t["crop"], tid, lang)
    # A product we hold no record of (a banned one, a brand, a word we do
    # not know) keeps the name the farmer wrote, and gets the spray check's
    # own "I do not have a record of this product".
    shown = v["product"] or product
    head, head_en = _safety("prod_head", lang, keep=("product",),
                            en={"product": shown, "name": tr(t["names"], "en"), "crop": tr(kb.crops[t["crop"]]["names"], "en")},
                            product=shown, name=tr(t["names"], lang), crop=tr(kb.crops[t["crop"]]["names"], lang))
    chips = _chips(tid, "product", lang)
    if v.get("homemade"):
        chips = [{"id": f"prep:{v['homemade']}", "text": _t("rec_head", lang, name=v["product"]).rstrip(":")},
                 *chips][:3]
    steps = [v["message"]]
    if head_en or v.get("in_english"):
        steps.append(_t("s_in_english", lang))
    return {"topic": f"crop:{tid}:product", "score": 1.0, "text": head, "steps": steps,
            "go": [{"to": "/app/spray", "label": _t("go_spray", lang)}], "suggestions": chips}


def product_named(kb: KB, text: str) -> str | None:
    """The product or home preparation a question names, as whole words, in
    the words we hold for it ('neem' in 'neemastra' is not one). The longest
    name wins, so "neem oil" is the preparation and not the "neem" EC inside
    it; the spray check is then asked about that name exactly as written."""
    padded = f" {_norm(text)} "
    names = [n for p in kb.pesticides.values() for n in (p["name"], *p.get("aliases", []))]
    names += [n for pid, h in kb.homemade.items() if not pid.startswith("_")
              for n in (*(h.get("name") or {}).values(), *h.get("aliases", []))]
    best, best_len = None, 0
    for n in names:
        nn = _norm(n)
        if len(nn) >= 4 and f" {nn} " in padded and len(nn) > best_len:
            best, best_len = n, len(nn)
    return best


def from_topic(kb: KB, topic: str, lang: str, area: float | None, state: str | None = None,
               crop: str | None = None) -> dict | None:
    """A tapped chip: 'crop:<target>:<how>' or 'prep:<prep>'. `crop` is the
    crop of the field the area and state are for: a chip for another crop's
    pest (the answer to "whitefly" on a soybean field offers cotton's) gets
    the advice without the amounts for this field."""
    parts = topic.split(":")
    if parts[0] == "prep" and len(parts) == 2 and parts[1] in kb.homemade:
        return recipe_answer(kb, parts[1], lang, area)
    if parts[0] == "crop" and len(parts) == 3 and parts[1] in kb.targets and parts[2] in (
            "control", "organic", "identify", "chemical"):
        if crop is not None and kb.targets[parts[1]]["crop"] != crop:
            area, state = None, None
        return pest_answer(kb, parts[1], parts[2], lang, area, state=state)
    return None


# Words after "can I use" that are not a product: "can I use it", "can I spray
# anything", "काय फवारू शकतो".
NOT_A_PRODUCT = frozenset("""
it this that these those them anything something what which any some the a an my medicine spray pesticide
chemical insecticide fungicide dawa dawai dava kuch kaunsi konsi kya kay kahi kai
काय कोणते कोणता कोणती काही कुछ कौन कौनसी कौन-सी क्या दवा दवाई औषध यह इसे ये हे
now today tomorrow tonight here there again aaj kal abhi ab आज कल अभी आता उद्या
""".split())
ASKED_PRODUCT = [
    # "can I use X on whitefly", "should we spray X", "is X good for blast"
    re.compile(r"\b(?:can|could|should|may|shall)\s+(?:i|we)\s+(?:use|spray|apply|put|mix|try)\s+(?P<x>.+?)"
               r"(?:\s+(?:on|for|in|against|to|with|at|over|now|today)\b|$)"),
    # "will X work on whitefly", "does X kill aphids"
    re.compile(r"\b(?:will|does|do|would)\s+(?P<x>.+?)\s+(?:work|kill|control|stop|cure|help)\b"),
    re.compile(r"^(?:is|are)\s+(?P<x>.+?)\s+(?:good|ok|okay|safe|right|useful|fine|effective)\b"),
]
# "confidor daal sakte", "confidor वापरू शकतो": the product is the word just
# before the verb, or the one before a postposition ("xyz ko chhidak sakte").
# Of the two words caught, the last that is not filler is the one asked about:
# "sham ko chhidak sakte" asks about the evening, and "ko" is not a product.
ASKED_BEFORE_VERB = [
    re.compile(r"(?P<x>(?:\S+\s+)?\S+)\s+(?:daal|dal|chhidak|chidak|istemal|use)\s+(?:kar\s+)?sakte"),
    re.compile(r"(?P<x>(?:\S+\s+)?\S+)\s+(?:वापरू|फवारू|vapru|favaru)\s+(?:शकतो|शकते|shakto|shakte)"),
    re.compile(r"(?P<x>(?:\S+\s+)?\S+)\s+(?:डाल|छिड़क|इस्तेमाल\s+कर)\s+सकते"),
]

# Words that say when, how often, how or with what, not which product: "can
# I spray in the evening", "sham ko chhidak sakte", "can I use a drone", "can
# I use urea". English, Hindi and Marathi, and the two in Latin letters.
WHEN_OR_HOW = frozenset("""
morning evening night afternoon noon day days daily week weeks weekly time times once twice thrice again
after before during while until rain rains rainy raining wind windy sun sunny hot cold heat dew fog flowering
sowing harvest early late soon later first second third every each both together mixed mixture
trap traps sprayer sprayers drone drones pump pumps machine tractor nozzle knapsack hand app phone light
fertiliser fertilizer urea dap potash npk manure compost water
hum ham subah sham shaam raat dopahar din roz baar do teen baad pehle pahle baarish barish mausam phool khad
pani sakal sakali sandhyakali ratri dupari divas roj vela paus pausat nantar aadhi adhi phulora khat paani
सुबह शाम रात दोपहर दिन रोज़ रोज बार दो तीन बाद पहले बारिश मौसम फूल खाद पानी यूरिया ड्रोन पंप हम
सकाळी संध्याकाळी रात्री दुपारी दिवस वेळा पाऊस पावसात पावसानंतर पावसापूर्वी नंतर आधी फुलोऱ्यात फुलोरा खत
पाणी युरिया सापळा सापळे आम्ही
""".split())
# Formulation marks: "xyz gold 25 ec" is read off a product's label. A mark,
# or a strength, is never a product on its own.
FORMULATION = frozenset("ec wp sc sl wg wdg gr cs od fs dp ew zc df ws sp".split())


def _strings(o):
    """Every string inside a knowledge-base record, at any depth."""
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from _strings(v)
    elif isinstance(o, (list, tuple)):
        for v in o:
            yield from _strings(v)


@lru_cache(maxsize=4)
def _words_we_use(kb_id: int) -> tuple[frozenset[str], frozenset[str]]:
    """Every word the cards, advisories, preparations and technologies use,
    in every language they are written in, with the question filler Krishi
    skips, and the stems of the Devanagari ones. A word the app's own advice
    uses ("pheromone trap", "Trichogramma", "water") is not a product nobody
    has a record of: the farmer is asking about a step the ladder gives."""
    from app.krishi import STOP  # noqa: PLC0415  krishi imports this module
    kb = _KB_REF[kb_id]
    words = set(STOP) | WHEN_OR_HOW | NOT_A_PRODUCT
    for records in (kb.targets, kb.advisories, kb.homemade, kb.crops, kb.technologies):
        for s in _strings(records):
            words.update(_norm(s).split())
    return frozenset(words), frozenset(_stem(w)[0] for w in words if _devanagari(w))


def _ordinary(kb: KB, word: str) -> bool:
    """`word` is one the app itself uses: as it is, as a plural, or (in
    Hindi and Marathi) with an ending ("पावसानंतर")."""
    words, stems = _words_we_use(_register(kb))
    if word in words:
        return True
    if word.isascii():
        return any(_plural(word, w) for w in (word[:-1], word[:-2], word[:-3]) if w in words)
    return _devanagari(word) and _stem(word)[0] in stems


def _looks_like_product(kb: KB, x: str) -> bool:
    """Whether the words asked about could be a product nobody has a record
    of: one word the app never uses ("xyzgold"), or words with a formulation
    mark or a strength ("xyz gold 25 ec", "2 4 d"). Not "in the evening",
    "after rain", "twice", "ko" or "pheromone trap": a time, a method or a
    step of the ladder once got "I do not have a record of this product, ask
    an expert", against the app's own advice for that pest."""
    tokens = x.split()
    def mark(t: str) -> bool:
        return t in FORMULATION or any(c.isdigit() for c in t)
    core = [t for t in tokens if not mark(t)]
    if not core:
        return False
    if len(core) < len(tokens):
        return any(not _ordinary(kb, t) for t in core)
    return len(core) == 1 and len(core[0]) >= 3 and not _ordinary(kb, core[0])


def _unknown_asked(kb: KB, q: str) -> str | None:
    """The words after "can I use" (or before "daal sakte") when they could
    be a product the spray check has no record of; None for anything else."""
    from app.krishi import STOP  # noqa: PLC0415  krishi imports this module
    filler = NOT_A_PRODUCT | STOP
    caught = [m.group("x").split() for p in ASKED_PRODUCT if (m := p.search(q))]
    for p in ASKED_BEFORE_VERB:
        if m := p.search(q):
            caught.append([w for w in m.group("x").split() if w not in filler][-1:])
    for words in caught:
        x = " ".join(w for w in words if w not in filler)
        if x and _looks_like_product(kb, x) and not (
                find(kb, x) or crop_named(x) or prep_named(kb, x) or _has(x, REMEDY)
                or any(_has(x, c) for c in CUES.values())):
            return x
    return None


# "Zorbex for whitefly", and nothing else: a word nobody has a record of,
# straight before the pest. Not a misspelt "tretment for whitefly".
JUST_NAMED = re.compile(r"^(?P<x>[a-z]\S+)\s+(?:for|on|against)\s+\S+")


def _just_named(kb: KB, q: str) -> str | None:
    m = JUST_NAMED.match(q)
    if not m or not _looks_like_product(kb, x := m.group("x")) or find(kb, x) or crop_named(x) or prep_named(kb, x):
        return None
    ours = {w for c in (REMEDY, SYMPTOM_CUES, *CUES.values()) for phrase in c for w in _norm(phrase).split()}
    return None if get_close_matches(x, ours, n=1, cutoff=0.75) else x


# "can imidacloprid be used on whitefly", "can it be sprayed with neem oil".
BE_USED = re.compile(r"\b(?:can|could|should|may|shall)\b.*\bbe\s+(?:used|sprayed|applied|mixed|given)\b")


def asks_about_product(text: str) -> bool:
    """Whether the question asks about using a product: "can I use", "is X
    good for", "X daal sakte", "can X be used"."""
    q = _norm(text)
    return _has(text, PRODUCT_CUES) or bool(BE_USED.search(q)) or any(
        p.search(q) for p in (*ASKED_PRODUCT, *ASKED_BEFORE_VERB))


def product_asked(kb: KB, text: str, names_target: bool = True, describes: bool = False) -> str | None:
    """The product a question asks about, whether or not it says "can I use":
    one the spray check knows (product_named), any pesticide India has a
    record of — a banned one or a trade name (app.grounding's lexicon) — or,
    after "can I use", a word that looks like a product and that nobody has a
    record of (_unknown_asked). The spray check then answers about exactly
    that, as it would on the Spray screen: "can I use monocrotophos on
    whitefly" once got the whitefly ladder with a different chemical in it,
    read as a yes. None for a question naming no product, for one asking
    when or how to spray, and for "neem" or "bio" asked without "can I use" —
    those ask for the organic options. `names_target`: the question names a
    pest or disease; only then is an unknown word after "can I use" a product
    ("can I spray now" is not).

    A product named with no "can I use" is the question only when nothing
    else is asked (`describes`: the question describes what is seen and names
    no pest; or it says the product was already used, USED_CUES): "after
    spraying imidacloprid my cotton leaves turned red" got "which pest do you
    want to use imidacloprid for?" instead of what the red leaves could be."""
    cued = asks_about_product(text)
    if not cued and (describes or _has(text, USED_CUES)):
        return None
    known = product_named(kb, text)
    if known and (cued or not _has(known, CUES["organic"])):
        return known
    from app import grounding  # noqa: PLC0415  grounding reads this module's names
    listed = sorted(grounding.pesticides_named(kb, text, near=False), key=len, reverse=True)
    if listed:
        return _as_written(text, listed[0])
    if everyday := grounding.everyday_asked(text):
        return _as_written(text, everyday)
    if not names_target:
        return None
    x = _unknown_asked(kb, _norm(text)) or _just_named(kb, _norm(text))
    return _as_written(text, x) if x else None


def _what_is_seen(kb: KB, text: str) -> str:
    """A description without the product already used and the words saying
    so: "after spraying imidacloprid my cotton leaves turned red" is read for
    its signs as "my cotton leaves turned red". The product's name and
    "sprayed" are no sign, and matched against the signs they pushed every
    candidate but one below the bar, and one alone is never named."""
    if not _has(text, USED_CUES):
        return text
    from app import grounding  # noqa: PLC0415  grounding reads this module's names
    q = f" {_norm(text)} "
    used = [product_named(kb, text), *grounding.pesticides_named(kb, text, near=False), *USED_CUES]
    for phrase in sorted((_norm(x) for x in used if x), key=len, reverse=True):
        while f" {phrase} " in q:
            q = q.replace(f" {phrase} ", " ")
    return " ".join(q.split())


def _as_written(text: str, phrase: str) -> str:
    """`phrase` (normalised: "2 4 d") as the farmer wrote it ("2,4-D"), so the
    answer names what they asked about in their own spelling."""
    pattern = r"[\W_]+".join(re.escape(w) for w in phrase.split())
    m = re.search(rf"(?<!\w){pattern}(?!\w)", text or "", flags=re.I)
    return m.group(0) if m else phrase


def _core(kb: KB, tid: str) -> list[str]:
    """A target's English name without its brackets and crop words: what the
    problem is, whichever crop has it ("Soybean rust" -> "rust")."""
    crop_words = {_norm(w) for ws in CROP_WORDS.values() for w in ws}
    bare = re.sub(r"\s*\(.*?\)", "", tr(kb.targets[tid]["names"], "en") or "")
    return [w for w in _norm(bare).split() if w not in crop_words]


def same_problem_here(kb: KB, hits: list[tuple[str, float]], crop: str) -> list[tuple[str, float]]:
    """This crop's own targets for the problem another crop's name was used
    for. A loan word is in one crop's Hindi or Marathi name only ("डाउनी
    मिल्ड्यू" is in soybean's, "रस्ट" too), so on a maize field it found
    soybean's, and Krishi said it had no advice for it on maize — which has
    downy mildew and common rust of its own. A target here whose name holds
    every word of the other's core name is the same problem ("rust" in
    "common rust")."""
    top = hits[0][1]
    out: list[tuple[str, float]] = []
    for tid, score in hits:
        if score < top - 1e-9 or not (core := _core(kb, tid)):
            continue
        for here, t in kb.targets.items():
            if t["crop"] != crop or any(here == h for h, _ in out):
                continue
            words = _core(kb, here)
            if all(any(a == b or _plural(a, b) or _plural(b, a) for b in words) for a in core):
                out.append((here, score))
    return out


def other_crop_answer(kb: KB, hits: list[tuple[str, float]], crop: str, lang: str) -> dict:
    """The name the farmer used belongs to another crop's problem. Not that
    crop's chemicals with amounts worked out for this farmer's field (which
    the Spray check would then veto on this crop): what it is listed for, a
    photo to see what is really on this crop, and that crop's advice a tap
    away, without this field's amounts."""
    tids = [t for t, _ in hits if kb.targets[t]["crop"] != crop][:3]
    first = kb.targets[tids[0]]
    here = tr(kb.crops[crop]["names"], lang)
    return {"topic": f"crop:{tids[0]}:other_crop", "score": 1.0,
            "text": _t("other_head", lang, name=tr(first["names"], lang),
                       other=tr(kb.crops[first["crop"]]["names"], lang), crop=here),
            "steps": [_t("other_photo", lang, crop=here)], "go": _go(lang),
            "suggestions": [{"id": f"crop:{t}:control",
                             "text": _t("chip_other", lang, name=tr(kb.targets[t]["names"], lang),
                                        crop=tr(kb.crops[kb.targets[t]["crop"]]["names"], lang))} for t in tids]}


def _need_crop(lang: str) -> dict:
    return {"topic": "crop:need_crop", "score": 1.0, "text": _t("sym_crop", lang), "steps": [],
            "go": _go(lang), "suggestions": []}


def answer(kb: KB, text: str, lang: str, farm=None, app_score: float = 0.0) -> dict | None:
    """An answer about a pest, disease, product or preparation, or None when the
    question is about none of them (and the app's own topics should answer).

    `app_score` is how well Krishi's own topics matched: a question that is
    plainly about the app ("how do I scan") stays with them."""
    if not (text or "").strip():
        return None
    farm_crop = getattr(farm, "crop", None)
    named_crop = crop_named(text)
    crop = named_crop or farm_crop
    own = farm is not None and (not named_crop or named_crop == farm_crop)  # the question is about this field
    area = getattr(farm, "area_acres", None) if own else None
    state = getattr(farm, "state", None) if own else None
    how = kind(text)

    # A preparation by name: its recipe.
    prep = prep_named(kb, text)
    if prep and (how == "recipe" or not find(kb, text)):
        return recipe_answer(kb, prep, lang, area)

    hits = find(kb, text, crop)
    describing = app_score < 0.30 and _has(text, SYMPTOM_CUES)

    def read_as_description(tid: str) -> bool:
        # Named only by words that also describe ("brown spots"): a description.
        return describing and not distinctive(kb, tid, text) and _has(without_name(kb, tid, text), SYMPTOM_CUES)

    if crop is not None and not hits:
        # Another crop's pest, on this crop: say whose it is, never answer
        # with that crop's chemicals. "whitefly on soybean" names soybean and
        # a cotton pest; "whitefly" on a soybean field names the cotton pest.
        elsewhere = [h for h in find(kb, text) if kb.targets[h[0]]["crop"] != crop]
        if elsewhere and not read_as_description(elsewhere[0][0]):
            # Only when this crop has no problem of that name: then say so.
            hits = same_problem_here(kb, elsewhere, crop)
            if not hits:
                return other_crop_answer(kb, elsewhere, crop, lang)

    product = product_asked(kb, text, names_target=bool(hits), describes=not hits and _has(text, SYMPTOM_CUES))
    seen = _what_is_seen(kb, text)  # the signs, without a product already used

    if hits and read_as_description(hits[0][0]):
        # ...and keep the name's own target among the candidates.
        if crop is None:
            return _need_crop(lang)
        cands = [tid for tid, _ in symptoms(kb, seen, crop)[:4]]
        cands += [t for t, _ in hits if t not in cands and kb.targets[t]["crop"] == crop]
        return _symptoms_or_photo(kb, text, cands, lang)

    if hits:
        top = hits[0][1]
        best = [tid for tid, s in hits if s >= top - 1e-9]
        if crop is None and (len({kb.targets[t]["crop"] for t in best}) > 1 or (
                len({kb.targets[t]["crop"] for t, _ in hits}) > 1 and not distinctive(kb, best[0], text))):
            # "downy mildew" and "bacterial blight" are on more than one crop,
            # and so is "stem borer" in part; the advice differs: ask which,
            # never pick one.
            return _need_crop(lang)
        if len(best) > 1:
            picked = _model_pick(text, best, kb)
            if picked:
                best = [picked, *[b for b in best if b != picked]]
        tid = best[0]
        if top < 1.0 and app_score >= 0.45:
            return None  # a partial name inside a plain app question
        if len(best) > 1 and crop is not None and not find(kb, text, crop, generic=False):
            # Only a word for any caterpillar ("मक्का में सुंडी"): it says a
            # caterpillar, not which. Both of this crop's, and a photo; a
            # product asked about is checked once the pest is said.
            if product:
                return product_answer(kb, product, None, lang)
            return _symptoms_or_photo(kb, text, best, lang)
        if product:
            return product_answer(kb, product, tid, lang)
        also = [b for b in best[1:3] if kb.targets[b]["crop"] == kb.targets[tid]["crop"]]
        return pest_answer(kb, tid, how, lang, area, also, state)

    if product:
        return product_answer(kb, product, None, lang)

    # No name: a description of what the farmer sees.
    if describing:
        if crop is None:
            cands = symptoms(kb, seen, None)
            return _need_crop(lang) if cands else None
        cands = [tid for tid, _ in symptoms(kb, seen, crop)[:4]]
        if not cands:
            # Nothing in the signs matched the words — Hindi or Marathi in Latin
            # letters, say. The model reads it against this crop's own list.
            own_list = [tid for tid, t in kb.targets.items() if t["crop"] == crop and t.get("signature")]
            picked = _model_pick(text, own_list, kb)
            if not picked:
                # With no model, a plant described ("my plants are wilting",
                # "leaves twisted after weedicide spray") got "Sorry, I didn't
                # understand". It was understood: there is no telling which
                # problem from those words, and a photo can. With a model that
                # found nothing, the assistant may still read it.
                if not llm.enabled() and _has(text, PLANT_PARTS):
                    return _symptoms_or_photo(kb, text, [], lang)
                return None
            # A second reading, so the farmer sees what else it could be.
            second = _model_pick(text, [t for t in own_list if t != picked], kb)
            return _symptoms_or_photo(kb, text, [picked, *([second] if second else [])], lang, picked=True)
        return _symptoms_or_photo(kb, text, cands, lang)
    return None
