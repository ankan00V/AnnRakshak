# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Pesticide label check — veto, never endorse.

The farmer names (or photographs) the product they are about to spray. The
answer is a table lookup against our ingredient registry and the advisories'
chemical rungs; no model is consulted. The verdict vocabulary cannot endorse:
there is no string here containing "safe", "approved" or "you can use". The
best outcome is "no objection found — follow the printed label".
"""

from __future__ import annotations

import re

from app.kb import KB, tr, tr_reviewed

VERDICTS = {
    "NO_OBJECTION_FOUND": {
        "en": "No objection found in our records for this crop and problem. Follow the printed label for dose.",
        "hi": "इस फसल और समस्या के लिए हमारे रिकॉर्ड में कोई आपत्ति नहीं मिली। मात्रा के लिए छपे लेबल का पालन करें।",
        "mr": "या पिकासाठी व समस्येसाठी आमच्या नोंदीत कोणताही आक्षेप आढळला नाही. प्रमाणासाठी छापील लेबलचे पालन करा.",
    },
    "WRONG_CLASS": {
        "en": "This is {cls}. Your problem is {problem_kind}. Do not spray it for this.",
        "hi": "यह {cls} है। आपकी समस्या {problem_kind} है। इसके लिए इसका छिड़काव न करें।",
        "mr": "हे {cls} आहे. तुमची समस्या {problem_kind} आहे. यासाठी याची फवारणी करू नका.",
    },
    "WRONG_CROP": {
        "en": "Our records do not list this product for {crop}. Do not use it here without an officer's advice.",
        "hi": "हमारे रिकॉर्ड में यह उत्पाद {crop} के लिए नहीं है। अधिकारी की सलाह के बिना इसका उपयोग न करें।",
        "mr": "आमच्या नोंदीत हे उत्पादन {crop} पिकासाठी दिलेले नाही. अधिकाऱ्याच्या सल्ल्याशिवाय वापरू नका.",
    },
    "NOT_FOR_TARGET": {
        "en": "Our records do not list this product against {target}. It may not work and wastes money.",
        "hi": "हमारे रिकॉर्ड में यह उत्पाद {target} के लिए नहीं है। हो सकता है यह असर न करे और पैसा बर्बाद हो।",
        "mr": "आमच्या नोंदीत हे उत्पादन {target} साठी दिलेले नाही. ते कदाचित काम करणार नाही आणि पैसा वाया जाईल.",
    },
    "NOT_IN_RECORDS": {
        "en": "I do not have a record of this product. Ask an expert before using it.",
        "hi": "मेरे पास इस उत्पाद का रिकॉर्ड नहीं है। उपयोग से पहले विशेषज्ञ से पूछें।",
        "mr": "माझ्याकडे या उत्पादनाची नोंद नाही. वापरण्यापूर्वी तज्ज्ञांना विचारा.",
    },
    "HERBICIDE": {
        "en": "This is a weed killer (herbicide). It does nothing against pests or diseases and can damage your crop.",
        "hi": "यह खरपतवारनाशक है। यह कीट या रोग पर असर नहीं करता और फसल को नुकसान पहुँचा सकता है।",
        "mr": "हे तणनाशक आहे. ते किडीवर किंवा रोगावर काम करत नाही आणि पिकाचे नुकसान करू शकते.",
    },
    "SEED_ONLY": {
        "en": "Our records list this product for this problem only to treat the seed or seedlings before sowing or transplanting, not to spray on the standing crop.",
        "hi": "हमारे रिकॉर्ड में यह उत्पाद इस समस्या के लिए केवल बुवाई या रोपाई से पहले बीज या पौध के उपचार के लिए है, खड़ी फसल पर छिड़कने के लिए नहीं।",
        "mr": "आमच्या नोंदीत हे उत्पादन या समस्येसाठी फक्त पेरणीपूर्वी किंवा पुनर्लागवडीपूर्वी बियाण्यावर "
              "किंवा रोपांवर प्रक्रिया करण्यासाठी आहे, उभ्या पिकावर फवारण्यासाठी नाही.",
    },
    "CAUTION": {
        "en": "Our records list this product for this crop and problem, but our advice for it warns: {warning}",
        "hi": "हमारे रिकॉर्ड में यह उत्पाद इस फसल और समस्या के लिए है, लेकिन हमारी सलाह में इसके बारे में यह "
              "चेतावनी है: {warning}",
        "mr": "आमच्या नोंदीत हे उत्पादन या पिकासाठी व समस्येसाठी आहे, पण त्याबाबत आमच्या सल्ल्यात हा इशारा "
              "आहे: {warning}",
    },
    "HOMEMADE_LISTED": {
        "en": "This is made at home, not a registered product. Our advice for this problem lists it: use the recipe and strength on the advice card.",
        "hi": "यह घर पर बनता है, पंजीकृत उत्पाद नहीं है। इस समस्या की हमारी सलाह में यह है: सलाह कार्ड पर दी गई विधि और मात्रा अपनाएँ।",
        "mr": "हे घरी बनवले जाते, नोंदणीकृत उत्पादन नाही. या समस्येसाठी आमच्या सल्ल्यात हे आहे: सल्ला कार्डवरील कृती व प्रमाण वापरा.",
    },
    "HOMEMADE_NOT_LISTED": {
        "en": "This is made at home, not a registered product, and our advice for this problem does not list it. It may not work; ask an expert before you rely on it.",
        "hi": "यह घर पर बनता है, पंजीकृत उत्पाद नहीं है, और इस समस्या की हमारी सलाह में यह नहीं है। हो सकता है यह काम न करे; इस पर भरोसा करने से पहले विशेषज्ञ से पूछें।",
        "mr": "हे घरी बनवले जाते, नोंदणीकृत उत्पादन नाही, आणि या समस्येसाठी आमच्या सल्ल्यात हे नाही. ते कदाचित काम करणार नाही; त्यावर विसंबण्यापूर्वी तज्ज्ञांना विचारा.",
    },
    "NO_DIAGNOSIS": {
        "en": "There is no confirmed problem on this field yet, so there is nothing to spray for. Get a diagnosis first.",
        "hi": "इस खेत पर अभी कोई पुष्ट समस्या नहीं है, इसलिए छिड़काव का कोई कारण नहीं है। पहले जाँच कराएँ कि "
              "समस्या क्या है।",
        "mr": "या शेतावर अद्याप कोणतीही निश्चित समस्या नाही, म्हणून फवारणीचे कारण नाही. आधी निदान करा.",
    },
}

TITLES = {
    "stop": {"en": "Do not spray this", "hi": "इसका छिड़काव न करें", "mr": "याची फवारणी करू नका"},
    # Was "I don't recognise this": Bengali and Tamil translated "recognise" as
    # "accept" / "approve" — the opposite of what a farmer needs to hear.
    "unknown": {"en": "I don't know this product", "hi": "यह उत्पाद मेरी पहचान में नहीं आया", "mr": "हे मला ओळखता आले नाही"},
    "ok": {"en": "No objection found", "hi": "कोई आपत्ति नहीं मिली", "mr": "कोणताही आक्षेप नाही"},
    "caution": {"en": "Read this warning first", "hi": "पहले यह चेतावनी पढ़ें", "mr": "आधी हा इशारा वाचा"},
    # A home preparation the card does not list looks like "unknown" (neither
    # refused nor waved through), but "I don't know this product" sat over a
    # message naming it, and the product name under it.
    "homemade": {"en": "Made at home, not on this card", "hi": "घर पर बना, इस सलाह में नहीं",
                 "mr": "घरी बनवलेले, या सल्ल्यात नाही"},
}
TITLE_OF = {"HOMEMADE_NOT_LISTED": "homemade"}
"""A verdict whose heading is not its tone's."""
"""The verdict's heading. Served from here rather than the app's own strings so
it follows the same rule as the warning under it: a machine translation only
after a native speaker approved it."""

CLASS_WORDS = {
    "fungicide": {"en": "a fungicide (for fungal disease)", "hi": "फफूँदनाशक", "mr": "बुरशीनाशक"},
    "insecticide": {"en": "an insecticide (for insects)", "hi": "कीटनाशक", "mr": "कीटकनाशक"},
    "herbicide": {"en": "a weed killer (herbicide)", "hi": "खरपतवारनाशक", "mr": "तणनाशक"},
}
PROBLEM_KIND = {
    "disease": {"en": "a fungal or bacterial disease", "hi": "फफूँद या जीवाणु रोग", "mr": "बुरशीजन्य किंवा "
                                                                                          "जिवाणूजन्य रोग"},
    "virus": {"en": "a virus spread by insects", "hi": "कीटों से फैलने वाला वायरस", "mr": "कीटकांमुळे पसरणारा विषाणू"},
    "pest": {"en": "an insect pest", "hi": "कीट", "mr": "कीड"},
    "deficiency": {"en": "a nutrient shortage, which no pesticide treats",
                   "hi": "पोषक तत्व की कमी, जिसे कोई कीटनाशक ठीक नहीं करता",
                   "mr": "कोणत्याही कीटकनाशकाने दूर न होणारी अन्नद्रव्यांची कमतरता"},
    "disorder": {"en": "a crop disorder, not a pest or disease, which no pesticide treats",
                 "hi": "फसल का विकार, कीट या रोग नहीं, जिसे कोई कीटनाशक ठीक नहीं करता",
                 "mr": "कीड किंवा रोग नसलेला, कोणत्याही कीटकनाशकाने बरा न होणारा पिकाचा विकार"},
}
# Which pesticide classes can plausibly act on each problem kind. A virus has no
# chemical cure, but its insect vector does, so insecticides are not a class
# mismatch for a virus. A nutrient shortage or a disorder (leaf reddening,
# herbicide drift) is not something any pesticide acts on, so every class is
# the wrong class there — and these are exactly the problems a farmer is most
# tempted to spray for.
CLASS_FITS = {
    "disease": {"fungicide"},
    "virus": {"insecticide"},
    "pest": {"insecticide"},
    "deficiency": set(),
    "disorder": set(),
}


DOSE = re.compile(r"\d+\s*(?:%|ml|l|litre|liter|g|gm|gram|kg|mg|ppm|acre|hectare|ha)\b", re.I)


def safe_suggestion(kb: KB, text: str | None) -> str | None:
    """A model's explanation of an unrecognised input, or None if it strayed.

    The model is told to explain and never to recommend. Being told is not a
    guarantee, so two things are checked in code before a farmer sees it:

      - no dose, quantity or concentration anywhere in it;
      - no pesticide name from our own list — the moment it names a chemical,
        a farmer will read it as a suggestion to buy that chemical, whatever
        the sentence around it says.

    Either way it fails closed: the farmer keeps the verified refusal and loses
    only the extra sentence.
    """
    if not text:
        return None
    if DOSE.search(text):
        return None
    low = text.lower()
    for pid, p in kb.pesticides.items():
        if pid.startswith("_"):
            continue
        for name in (p["name"], *p.get("aliases", [])):
            token = name.lower().split()[0]
            if len(token) > 4 and token in low:
                return None
    return text


TONES = {
    "NO_OBJECTION_FOUND": "ok", "HOMEMADE_LISTED": "ok",
    "CAUTION": "caution",
    "NOT_IN_RECORDS": "unknown", "HOMEMADE_NOT_LISTED": "unknown",
}
"""Every other code is "stop". "caution" is a registered use the same card
warns about (whitefly resurges after a repeated neonicotinoid): not a veto
of the product, and not an all-clear either."""
NOT_VETO = ("NO_OBJECTION_FOUND", "HOMEMADE_LISTED", "CAUTION")


def caution_for(kb: KB, ingredient: str, target: str) -> dict | None:
    """The card's own warning that covers this product's family, if any.

    The check tests class, crop and registration. Whitefly's card also says
    "do not spray pyrethroids or repeat neonicotinoids — whitefly resurges
    after both", and the spray check said "No objection found" to
    imidacloprid on whitefly a few seconds after Krishi had printed that
    warning. A family the card warns against now turns no-objection into the
    card's own words."""
    families = set(kb.pesticides[ingredient].get("families") or [])
    adv = kb.advisories.get(target) or {}
    for c in adv.get("spray_cautions") or []:
        if families & set(c["families"]):
            return next(w for w in adv["what_to_avoid"] if w["en"] == c["avoid"])
    return None


SUPPORT = ("CAUTION", "NO_OBJECTION_FOUND", "SEED_ONLY", "NOT_FOR_TARGET", "WRONG_CROP")
"""How well the register supports a product here, best first. When the
farmer's words could mean several products ("Trichoderma"), the check answers
for the best supported one and names it. A use the card warns about comes
before a plain "no objection", so that a warning is never hidden behind a
sibling formulation."""


def named(kb: KB, query: str) -> tuple[list[str], str | None]:
    """The registered products the farmer's words could mean, or the home
    preparation they name. "neem oil" is a preparation made at home; "neem oil
    1500 ppm" is the registered EC. Whichever names more of what was typed
    wins, and every screen that checks a product asks this one question."""
    candidates, matched = kb.pesticide_candidates(query)
    prep, home_matched = kb.homemade_match(query)
    if prep and home_matched > matched:
        return [], prep
    return candidates, None


def product_name(kb: KB, query: str, lang: str) -> str | None:
    """What the farmer's words name, for a question that has no problem yet
    to check it against ("which pest is it for?")."""
    candidates, prep = named(kb, query)
    if candidates:
        return kb.pesticides[candidates[0]]["name"]
    return tr(kb.homemade[prep]["name"], lang) if prep else None


def _judge(kb: KB, ingredient: str, crop: str, target: str | None) -> tuple[str, dict]:
    """One product's verdict code, and the words its message is filled with
    (each a function of the language, so the choice between candidates is
    made once, before anything is translated)."""
    cls = kb.pesticides[ingredient]["class"]
    if cls == "herbicide":
        return "HERBICIDE", {}
    if target is None:
        return "NO_DIAGNOSIS", {}
    kind = kb.targets[target]["kind"]
    if cls not in CLASS_FITS[kind]:
        return "WRONG_CLASS", {"cls": lambda lang: tr_reviewed(CLASS_WORDS[cls], lang),
                               "problem_kind": lambda lang: tr_reviewed(PROBLEM_KIND[kind], lang)}
    if (crop, target) in kb.registered_uses(ingredient):
        warning = caution_for(kb, ingredient, target)
        if warning:
            return "CAUTION", {"warning": lambda lang: tr_reviewed(warning, lang)}
        return "NO_OBJECTION_FOUND", {}
    if (crop, target) in kb.seed_uses(ingredient):
        return "SEED_ONLY", {}
    if crop not in kb.registered_crops(ingredient):
        return "WRONG_CROP", {"crop": lambda lang: tr(kb.crops[crop]["names"], lang)}
    return "NOT_FOR_TARGET", {"target": lambda lang: tr(kb.targets[target]["names"], lang)}


def _support(code: str) -> int:
    return SUPPORT.index(code) if code in SUPPORT else len(SUPPORT)


def check(kb: KB, query: str, crop: str, target: str | None, lang: str) -> dict:
    candidates, prep = named(kb, query)
    ingredient, code, fmt = None, "NOT_IN_RECORDS", {}
    if prep is not None:
        if target is None:
            code = "NO_DIAGNOSIS"
        else:
            listed = any(h["prep"] == prep for h in kb.advisories[target].get("homemade", []))
            code = "HOMEMADE_LISTED" if listed else "HOMEMADE_NOT_LISTED"
    elif candidates:
        # min() keeps the first of equals: file order, then the best match.
        ingredient, (code, fmt) = min(((c, _judge(kb, c, crop, target)) for c in candidates),
                                      key=lambda cj: _support(cj[1][0]))

    # Reviewed translations only: an unchecked machine translation of a
    # pesticide warning is worse than the English (app.i18n.lookup_reviewed).
    raw = tr_reviewed(VERDICTS[code], lang)
    parts = {k: f(lang) for k, f in fmt.items()}
    # A frame a native speaker approved can still be filled with a part that
    # is not: the card's own warning, or a crop name with no translation.
    # Half a sentence in Tamil and half in English is neither, so the whole
    # message goes back to English and says so.
    if lang != "en" and any(v == fmt[k]("en") for k, v in parts.items()):
        raw, parts = VERDICTS[code]["en"], {k: f("en") for k, f in fmt.items()}
    text = raw.format(**parts) if fmt else raw
    tone = TONES.get(code, "stop")
    return {
        "code": code,
        "title": tr_reviewed(TITLES[TITLE_OF.get(code, tone)], lang),
        "message": text,
        "ingredient": ingredient,
        "product": kb.pesticides[ingredient]["name"] if ingredient
        else tr(kb.homemade[prep]["name"], lang) if prep else None,
        "homemade": prep,
        "is_veto": code not in NOT_VETO,
        # Three different things, and a farmer should be able to tell them
        # apart at a glance. "stop" is a product we know is wrong here — a
        # herbicide on a disease, a fungicide on an insect. "unknown" is a
        # word we simply do not hold a record for, which is not the same
        # accusation: typing "water" and being told "DO NOT SPRAY THIS" in
        # red reads as if water were dangerous. Both still refuse to endorse,
        # and is_veto stays true for both so nothing downstream treats an
        # unrecognised input as approved.
        "tone": tone,
        # The warning is still the English, in a language a native speaker
        # has not yet checked it in. Said, so the screen can tell the
        # farmer why, rather than look like a missed translation.
        "in_english": lang != "en" and raw == VERDICTS[code]["en"],
    }


def unrecognised(verdict: dict) -> bool:
    """Nothing we hold a record of: the only answer a model's note may add to.
    A home preparation the card does not list shares the neutral look, but we
    know what it is, so it gets the verified answer only."""
    return verdict["code"] == "NOT_IN_RECORDS"


def tech_verdict(kb: KB, tech: dict, target: str) -> dict | None:
    """The spray check's answer for an ICAR biocontrol that is a pesticide
    (Bt, Metarhizium, an NPV) on one problem; None for anything else — a
    parasitoid card, a predator, a variety, an app — which no register covers.

    The office stocked Bt NBAIR-BT25 and Metarhizium Ma-35 for maize fall
    armyworm from the ICAR catalogue, and the farmer's own spray check vetoed
    both: neither is registered on maize. Both screens now ask the same
    question of the same register."""
    if tech.get("type") != "biocontrol" or not (tech.get("ingredient") or tech.get("pesticide")):
        return None
    ing = tech.get("ingredient")
    query = kb.pesticides[ing]["name"] if ing in kb.pesticides else tech["short"]
    return check(kb, query, kb.targets[target]["crop"], target, "en")



def split_by_register(kb: KB, techs: list[dict], target: str) -> tuple[list[dict], list[dict]]:
    """ICAR technologies for one problem, split into what the farmer's spray
    check lets through and what it refuses, in catalogue order.

    Four screens list ICAR products for a problem: the farmer's card, the
    office indent, the officer's outlook and the expert's referral. When only
    two of them asked the register, the outlook still said "order Bt NBAIR-BT25
    for fall armyworm" while the indent withheld it and the farmer's spray
    check refused it. One helper, so a fifth screen cannot forget."""
    kept, refused = [], []
    for x in techs:
        (refused if (tech_verdict(kb, x, target) or {}).get("is_veto") else kept).append(x)
    return kept, refused
