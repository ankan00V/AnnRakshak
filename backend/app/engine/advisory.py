# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Compose a farmer-facing advisory from the knowledge base.

Deterministic: every sentence comes from the KB entry for the target, so there
is nothing to hallucinate and every advisory carries its citations. The ladder
order is re-checked here even though the KB loader already enforces it — a
structural promise should hold at the last step, not just the first.

Chemical rungs also carry a quantity worked out for the farm's own area, which
replaces a separate "dosage calculator": the dose, the water volume and the
product amount come from one place.

A line that names a pesticide or a preparation, gives a dose or says what not
to spray is a safety line. In the seven machine-translated languages it is
shown translated only once a native speaker has approved every part of it
(app.i18n.lookup_reviewed), otherwise whole in English, and the card says so
(`in_english`). Krishi's own pest answers kept to this rule; the advice card
its "open advice" button leads to still showed the machine translation of
"Do not spray ..." and every dose.
"""

from __future__ import annotations

from typing import Callable, TypeVar

from app.engine import labelcheck
from app.i18n import AUTHORED, lookup_reviewed
from app.kb import KB, TIER_ORDER, tr, trl

T = TypeVar("T")

UNIT_WORDS = {
    "g": {"en": "g per litre of water", "hi": "ग्राम प्रति लीटर पानी", "mr": "ग्रॅम प्रति लिटर पाणी"},
    "ml": {"en": "ml per litre of water", "hi": "मिली प्रति लीटर पानी", "mr": "मिली प्रति लिटर पाणी"},
}
FOR_AREA = {
    "en": "For your {area} acre field: about {qty} {unit} in {water} litres of water.",
    "hi": "आपके {area} एकड़ खेत के लिए: लगभग {qty} {unit}, {water} लीटर पानी में।",
    "mr": "तुमच्या {area} एकर शेतासाठी: सुमारे {qty} {unit}, {water} लिटर पाण्यात.",
}
LABEL_RULE = {
    "en": "Follow the printed label. Wear gloves and a mask; keep children and animals away.",
    "hi": "छपे लेबल का पालन करें। दस्ताने और मास्क पहनें; बच्चों और पशुओं को दूर रखें।",
    "mr": "छापील लेबलचे पालन करा. हातमोजे व मास्क वापरा; मुले व जनावरे दूर ठेवा.",
}
# For a product WHO classes as moderately hazardous or worse (data/who_hazard.py):
# the kind of organophosphate and pyrethroid behind the 2017 Yavatmal spraying
# poisonings. It used to get the same line as neem.
LABEL_RULE_HAZARD = {
    "en": "Follow the printed label. This is a poison: cover your whole body while mixing and spraying — long sleeves, full trousers, shoes, gloves and a mask. Do not eat, drink or smoke; spray with the wind behind you; bathe and change your clothes after. Keep children and animals away.",
    "hi": "छपे लेबल का पालन करें। यह ज़हर है: घोल बनाते और छिड़कते समय पूरा शरीर ढकें — पूरी बाँह के कपड़े, "
          "पूरी पतलून, जूते, दस्ताने और मास्क। इस दौरान न कुछ खाएँ-पिएँ, न धूम्रपान करें; ऐसे खड़े होकर "
          "छिड़कें कि हवा पीठ की ओर से आए; बाद में नहाएँ और कपड़े बदलें। बच्चों और पशुओं को दूर रखें।",
    "mr": "छापील लेबलचे पालन करा. हे विष आहे: द्रावण बनवताना व फवारताना संपूर्ण अंग झाका — पूर्ण बाह्यांचे "
          "कपडे, पूर्ण पँट, बूट, हातमोजे व मास्क. काहीही खाऊ-पिऊ नका, धूम्रपान करू नका; वारा तुमच्या पाठीकडून "
          "येईल असे उभे राहून फवारा; नंतर आंघोळ करून कपडे बदला. मुले व जनावरे दूर ठेवा.",
}
# For a product none of whose actives WHO's 2019 list classes (pyraclostrobin,
# mefentrifluconazole): nothing is known either way, so the farmer is sent to
# the colour triangle the Insecticides Rules put on every Indian pack, which is
# the formulation's own class. It used to get neem's line, and sort first.
LABEL_RULE_UNCLASSED = {
    "en": "Follow the printed label. WHO has not classed this chemical: look at the coloured triangle on the pack — if it is red or yellow, cover your whole body while mixing and spraying. Wear gloves and a mask; keep children and animals away.",
    "hi": "छपे लेबल का पालन करें। WHO ने इस रसायन की श्रेणी तय नहीं की है: डिब्बे पर बना रंगीन त्रिकोण देखें — लाल या पीला हो तो घोल बनाते और छिड़कते समय पूरा शरीर ढकें। दस्ताने और मास्क पहनें; बच्चों और पशुओं को दूर रखें।",
    "mr": "छापील लेबलचे पालन करा. WHO ने या रसायनाचा वर्ग ठरवलेला नाही: डब्यावरचा रंगीत त्रिकोण पाहा — लाल किंवा पिवळा असेल तर द्रावण बनवताना व फवारताना संपूर्ण अंग झाका. हातमोजे व मास्क वापरा; मुले व जनावरे दूर ठेवा.",
}
HAZARD = {
    "Ia": {"en": "Extremely hazardous (WHO class Ia)", "hi": "अत्यंत खतरनाक (WHO श्रेणी Ia)", "mr": "अत्यंत धोकादायक (WHO वर्ग Ia)"},
    "Ib": {"en": "Highly hazardous (WHO class Ib)", "hi": "बहुत खतरनाक (WHO श्रेणी Ib)", "mr": "अतिशय धोकादायक (WHO वर्ग Ib)"},
    "II": {"en": "Moderately hazardous (WHO class II)", "hi": "मध्यम खतरनाक (WHO श्रेणी II)", "mr": "मध्यम धोकादायक (WHO वर्ग II)"},
}
"""Shown only for the classes that call for more than the usual care. Nothing
is said for the rest: "unlikely to present acute hazard" would read as
"safe", which the app never says about a pesticide."""
# The registered waiting period: the days between the last spray and harvest.
WAIT = {
    "en": "Last spray at least {days} days before harvest.",
    "hi": "आखिरी छिड़काव कटाई से कम से कम {days} दिन पहले करें।",
    "mr": "शेवटची फवारणी काढणीच्या किमान {days} दिवस आधी करा.",
}
# A spray whose register row gives no waiting period ("-"). Saying nothing
# read as "no restriction", and chlorpyrifos on rice near harvest is not that.
WAIT_LABEL = {
    "en": "Waiting period before harvest: the register gives none for this use. Read the printed label before spraying near harvest.",
    "hi": "कटाई से पहले की प्रतीक्षा अवधि: रजिस्टर में इस उपयोग के लिए नहीं दी गई। कटाई के पास छिड़कने से पहले छपा लेबल पढ़ें।",
    "mr": "काढणीपूर्वीचा प्रतीक्षा कालावधी: कीटकनाशकांच्या नोंदणी यादीत या वापरासाठी तो दिलेला नाही. काढणीजवळ "
          "फवारण्यापूर्वी छापील लेबल वाचा.",
}
# Organic options: a spray per acre with no registered water volume, a seed
# treatment, and a seedling root dip.
PER_ACRE = {
    "en": "About {n} {unit} per acre, mixed in water and sprayed evenly.",
    "hi": "प्रति एकड़ लगभग {n} {unit}, पानी में मिलाकर समान रूप से छिड़कें।",
    "mr": "एकरी सुमारे {n} {unit}, पाण्यात मिसळून सगळीकडे समान फवारा.",
}
DISPENSER = {
    "en": "About {n} dispensers per acre, tied on the plants evenly across the whole field.",
    "hi": "प्रति एकड़ लगभग {n} डिस्पेंसर, पूरे खेत में पौधों पर समान रूप से बाँधें।",
    "mr": "एकरी सुमारे {n} डिस्पेन्सर, संपूर्ण शेतात सारख्या अंतरावर झाडांना बांधा.",
}
FOR_AREA_DRY = {
    "en": "For your {area} acre field: about {qty} {unit}.",
    "hi": "आपके {area} एकड़ खेत के लिए: लगभग {qty} {unit}।",
    "mr": "तुमच्या {area} एकर शेतासाठी: सुमारे {qty} {unit}.",
}
FIELD_SEED = {
    "en": "For your {area} acre field: about {seed} kg of seed, so {qty} (at {rate} kg of seed an acre).",
    "hi": "आपके {area} एकड़ खेत के लिए: लगभग {seed} किलो बीज, यानी {qty} ({rate} किलो बीज प्रति एकड़ के हिसाब से)।",
    "mr": "तुमच्या {area} एकर शेतासाठी: सुमारे {seed} किलो बियाणे, म्हणजे {qty} (एकरी {rate} किलो बियाण्याच्या हिशोबाने).",
}
FIELD_HOME = {
    "en": "For your {area} acre field: {qty}{water}.",
    "hi": "आपके {area} एकड़ खेत के लिए: {qty}{water}।",
    "mr": "तुमच्या {area} एकर शेतासाठी: {qty}{water}.",
}
FIELD_WATER = {"en": " in {w} litres of water", "hi": ", {w} लीटर पानी में", "mr": ", {w} लिटर पाण्यात"}
FIELD_BATCH = {
    "en": "For your {area} acre field: make it {n} times over, or multiply every amount by {n}.",
    "hi": "आपके {area} एकड़ खेत के लिए: इसे {n} बार बनाएँ, या हर मात्रा को {n} से गुणा करें।",
    "mr": "तुमच्या {area} एकर शेतासाठी: हे {n} वेळा बनवा, किंवा प्रत्येक प्रमाण {n} ने गुणा.",
}
FIELD_LITRE = {
    "en": "For your {area} acre field, at about {wa} litres of water an acre: {qty} in {w} litres.",
    "hi": "आपके {area} एकड़ खेत के लिए, प्रति एकड़ लगभग {wa} लीटर पानी के हिसाब से: {w} लीटर में {qty}।",
    "mr": "तुमच्या {area} एकर शेतासाठी, एकरी सुमारे {wa} लिटर पाण्याच्या हिशोबाने: {w} लिटरमध्ये {qty}.",
}
HOME_KERNEL = {
    "en": "{n} g of kernel per litre of water: {tank} g for a 10-litre tank.",
    "hi": "प्रति लीटर पानी {n} ग्राम गिरी: 10 लीटर की टंकी के लिए {tank} ग्राम।",
    "mr": "प्रति लिटर पाण्यात {n} ग्रॅम गर: 10 लिटरच्या टाकीसाठी {tank} ग्रॅम.",
}
HOME_OIL = {
    "en": "{n} ml of neem oil and {d} ml of liquid detergent per litre of water: {tank} ml of oil for a 10-litre tank.",
    "hi": "प्रति लीटर पानी {n} मिली नीम तेल और {d} मिली तरल डिटर्जेंट: 10 लीटर की टंकी के लिए {tank} मिली तेल।",
    "mr": "प्रति लिटर पाण्यात {n} मिली निंबोळी तेल आणि {d} मिली द्रव डिटर्जंट: 10 लिटरच्या टाकीसाठी {tank} मिली तेल.",
}
PER_KG_SEED = {
    "en": "{n} {unit} per kg of seed.",
    "hi": "प्रति किलो बीज {n} {unit}।",
    "mr": "प्रति किलो बियाण्यास {n} {unit}.",
}
ROOT_DIP = {
    "en": "{n} {unit} per litre of water; dip the seedling roots for {minutes} minutes before transplanting.",
    "hi": "{n} {unit} प्रति लीटर पानी; रोपाई से पहले पौध की जड़ें {minutes} मिनट डुबोकर रखें।",
    "mr": "{n} {unit} प्रति लिटर पाणी; पुनर्लागवडीपूर्वी रोपांची मुळे {minutes} मिनिटे बुडवून ठेवा.",
}
HEALTHY = {
    "en": "No disease or pest found in this photo. Keep checking your crop every week.",
    "hi": "इस फोटो में कोई रोग या कीट नहीं मिला। हर हफ़्ते फसल देखते रहें।",
    "mr": "या फोटोत कोणताही रोग किंवा कीड आढळली नाही. दर आठवड्याला पीक तपासत राहा.",
}


UNIT_SHORT = {
    "g": {"en": "g", "hi": "ग्राम", "mr": "ग्रॅम"},
    "ml": {"en": "ml", "hi": "मिली", "mr": "मिली"},
    "kg": {"en": "kg", "hi": "किलो", "mr": "किलो"},
    "L": {"en": "litres", "hi": "लीटर", "mr": "लिटर"},
    "dispensers": {"en": "dispensers", "hi": "डिस्पेंसर", "mr": "डिस्पेन्सर"},
}
SEED_TREATMENT = {
    "en": "Seed treatment: {n} {unit} per kg of seed{water}.",
    "hi": "बीज उपचार: प्रति किलो बीज {n} {unit}{water}।",
    "mr": "बीजप्रक्रिया: प्रति किलो बियाण्यास {n} {unit}{water}.",
}
SEED_WATER = {
    "en": ", mixed in {ml} ml of water",
    "hi": ", {ml} मिली पानी में मिलाकर",
    "mr": ", {ml} मिली पाण्यात मिसळून",
}
CHEM_NONE = {
    "en": "No pesticide is registered in India for this problem on this crop (CIB&RC list, 30.09.2026). Do not spray one: a product not registered for it has no tested dose and is not legal to use for it.",
    "hi": "भारत में इस फसल पर इस समस्या के लिए कोई कीटनाशक पंजीकृत नहीं है (CIB&RC सूची, 30.09.2026)। कोई दवा न छिड़कें: जो दवा इसके लिए पंजीकृत नहीं, उसकी कोई जाँची हुई मात्रा नहीं है और उसका इस्तेमाल कानूनी नहीं है।",
    "mr": "भारतात या पिकावर या समस्येसाठी कोणतेही कीटकनाशक नोंदणीकृत नाही (CIB&RC यादी, 30.09.2026). कोणतेही औषध फवारू नका: जे यासाठी नोंदणीकृत नाही, त्याचे तपासलेले प्रमाण नाही आणि ते वापरणे कायदेशीर नाही.",
}


class Say:
    """tr() for one language. With `reviewed`, for a safety line: in a
    machine-translated language only what a native speaker approved, and
    `short` is set when any part had no approved translation."""

    def __init__(self, lang: str, reviewed: bool = False):
        self.lang = lang
        self.reviewed = reviewed and lang not in AUTHORED
        self.short = False

    def __call__(self, text: dict | str | None) -> str:
        if not self.reviewed:
            return tr(text, self.lang)
        if text is None:
            return ""
        if isinstance(text, str):
            return text  # a name or a number: the same in every language
        if text.get(self.lang):
            return text[self.lang]
        en = text.get("en", "")
        got = lookup_reviewed(en, self.lang) if en else ""
        if got is None:
            self.short = True
            return en
        return got

    def lines(self, texts: dict | None) -> list[str]:
        if not self.reviewed:
            return trl(texts, self.lang)
        if not texts:
            return []
        if texts.get(self.lang):
            return list(texts[self.lang])
        return [self({"en": x}) for x in texts.get("en", [])]


def _safe(lang: str, english: list[bool], build: Callable[[Say], T]) -> T:
    """A safety line (or one option's lines), built with `build`: in `lang`
    when every part of it is in a hand-written language or approved by a
    native speaker, else all of it in English, and `english` says so. Never
    half of each: an English unit inside a Tamil sentence reads as neither."""
    say = Say(lang, reviewed=True)
    out = build(say)
    if say.short:
        english[0] = True
        return build(Say("en"))
    return out


def _qty(amount, unit: str, area: float, lang: str | Say) -> str:
    """An amount (or a range) for `area` acres, in the unit a farmer buys it in."""
    lo, hi = (amount if isinstance(amount, list) else [amount, amount])
    a, u = _big(lo * area, unit)
    b, _ = _big(hi * area, unit) if hi != lo else (a, u)
    if _big(hi * area, unit)[1] != u:  # a range that crosses a unit boundary stays in the small unit
        a, b, u = lo * area, hi * area, unit
    n = _num(a) if a == b else f"{_num(a)}–{_num(b)}"
    say = lang if isinstance(lang, Say) else Say(lang)
    return f"{n} {say(UNIT_SHORT[u])}"


def _num(x: float) -> str:
    """12.5 stays 12.5 (a farmer measures it); 312.5 becomes 313."""
    return f"{x:.0f}" if x >= 100 or float(x).is_integer() else f"{x:.1f}".rstrip("0").rstrip(".")


def _seed_field(kb: KB, crop: str, per_kg: dict, say: Say, area: float | None,
                state: str | None = None) -> dict:
    """A seed treatment for the farmer's whole sowing, at the seed rate of the
    farmer's own state where we hold one (kb.seed_rate). Cotton has no single
    rate (a hybrid pouch to 4 kg), so it stays per kg."""
    rate = kb.seed_rate(crop, state)
    if not area or not rate:
        return {}
    r = rate["amount"]
    lo, hi = (r if isinstance(r, list) else [r, r])
    seed = _num(lo * area) if lo == hi else f"{_num(lo * area)}–{_num(hi * area)}"
    qty = _qty([per_kg["amount"] * lo, per_kg["amount"] * hi], per_kg["unit"], area, say)
    rate_s = _fmt(lo) if lo == hi else f"{_fmt(lo)}–{_fmt(hi)}"
    return {"for_field": say(FIELD_SEED).format(area=_fmt(area), seed=seed, qty=qty, rate=rate_s)}


class LadderOrderError(ValueError):
    pass


def _fmt(n: float) -> str:
    return f"{n:.0f}" if n >= 10 else f"{n:.1f}".rstrip("0").rstrip(".")


def _big(qty: float, unit: str) -> tuple[float, str]:
    """A field's worth in the unit a farmer buys it in: 24.3 kg, not 24300 g."""
    if unit == "g" and qty >= 1000:
        return qty / 1000, "kg"
    if unit == "ml" and qty >= 1000:
        return qty / 1000, "L"
    return qty, unit


def compose(kb: KB, target: str, lang: str, area_acres: float | None = None,
            state: str | None = None) -> dict:
    """The farmer's card for `target`. `area_acres` turns every dose into the
    amount for their field; `state` picks that state's own seed rate for a
    seed treatment."""
    adv = kb.advisories[target]
    english = [False]  # a safety line had no approved translation: shown in English
    ladder_out = []
    for rung in adv["ladder"]:
        item: dict = {"tier": rung["tier"]}
        if rung["tier"] != "chemical":
            item["action"] = tr(rung["action"], lang)
            if rung.get("source"):
                item["source"] = rung["source"]
            if rung.get("backing"):
                item["backing"] = rung["backing"]  # "recommended": ICAR, a university or the government IPM packages
        else:
            item |= _safe(lang, english, lambda say, rung=rung: _chemical(kb, target, rung, say, area_acres, state))
        ladder_out.append(item)
    ladder_out = _less_hazardous_first(kb, ladder_out)

    order = [TIER_ORDER[r["tier"]] for r in ladder_out]
    organic = [_safe(lang, english, lambda say, o=o: _organic(kb, o, say, area_acres, kb.targets[target]["crop"], state))
               for o in adv.get("organic", [])]
    # A per-litre home spray is scaled at the water this advisory's own
    # registered sprays use for an acre, and says so.
    water = next((r.get("water_l_per_acre") for r in [*adv.get("organic", []), *adv["ladder"]]
                  if r.get("water_l_per_acre")), None)
    homemade = [_safe(lang, english, lambda say, h=h: _homemade(kb, h, say, area_acres, water))
                for h in adv.get("homemade", [])]
    if order != sorted(order):
        raise LadderOrderError(f"{target}: ladder not chemical-last at composition")

    t = kb.targets[target]
    pest_or_disease = t.get("kind") in ("pest", "disease", "virus")
    return {
        "target": target,
        # deficiency and disorder are not pests: no organic or chemical pesticide applies
        "kind": t.get("kind"),
        "name": tr(t["names"], lang),
        "signature": tr(t["signature"], lang),
        "what_to_check": tr(adv["what_to_check"], lang),
        "what_to_avoid": [_safe(lang, english, lambda say, x=x: say(x)) for x in adv["what_to_avoid"]],
        "ladder": ladder_out,
        # Registered bio-pesticides and neem products, before any chemical.
        "organic": organic,
        # Neem preparations made at home, where a government IPM source names them.
        "homemade": homemade,
        # A pest or disease no pesticide is registered for: said, not left blank.
        "chemical_none": _safe(lang, english, lambda say: say(CHEM_NONE))
        if pest_or_disease and not any(r["tier"] == "chemical" for r in ladder_out) else None,
        "expert_trigger": tr(adv["expert_trigger"], lang),
        "citations": adv["citations"],
        # ICAR-released products and tools for this problem, with who to call.
        # A biocontrol the register does not carry for this crop and problem
        # is left out: the farmer's spray check would veto it (labelcheck.split_by_register).
        "icar_options": [kb.tech_view(x, lang) for x in
                         labelcheck.split_by_register(kb, kb.technologies_for(target=target, audience="farmer"),
                                                      target)[0]],
        # Some pesticide, dose or what-not-to-spray line is the English: no
        # native speaker has approved its translation into `lang` yet.
        "in_english": english[0],
    }


def _chemical(kb: KB, target: str, rung: dict, say: Say, area_acres: float | None, state: str | None) -> dict:
    """A chemical rung: the product, its care line, waiting period and dose,
    and the amount for the farm's own area."""
    pest = kb.pesticides[rung["ingredient"]]
    hazard = pest.get("who_class") if pest.get("who_class") in HAZARD else None
    item: dict = {
        "ingredient": rung["ingredient"],
        "product": pest["name"],
        "class": pest["class"],
        "timing": say(rung.get("timing")),
        "verified": bool(rung.get("verified")),
        "label_rule": say(LABEL_RULE_HAZARD if hazard
                          else LABEL_RULE_UNCLASSED if pest.get("who_class") is None else LABEL_RULE),
    }
    if hazard:
        item["hazard"] = {"who_class": hazard, "label": say(HAZARD[hazard])}
    days = (rung.get("registration") or {}).get("waiting_days")
    item["use"] = rung.get("use", "spray")
    if days:
        item["waiting"] = say(WAIT).format(days=days)
    elif item["use"] == "spray":
        item["waiting"] = say(WAIT_LABEL)
    if rung.get("per_kg_seed"):
        sd = rung["per_kg_seed"]
        water = say(SEED_WATER).format(ml=_fmt(sd["water_ml"])) if sd.get("water_ml") else ""
        item["dose"] = say(SEED_TREATMENT).format(n=_fmt(sd["amount"]), unit=say(UNIT_SHORT[sd["unit"]]), water=water)
        item |= _seed_field(kb, kb.targets[target]["crop"], sd, say, area_acres, state)
    elif rung.get("dose_per_litre") is not None and rung.get("dose_unit"):
        item |= _spray_dose(rung, say, area_acres)
    else:
        item["dose"] = say(rung.get("dose_basis"))
        if rung.get("per_acre") and area_acres:
            a = rung["per_acre"]
            item["for_field"] = say(FIELD_HOME).format(
                area=_fmt(area_acres), qty=_qty(a["amount"], a["unit"], area_acres, say), water="")
    return item


def _less_hazardous_first(kb: KB, ladder: list[dict]) -> list[dict]:
    """Among the chemical rungs, a product WHO classes as moderately hazardous
    or worse goes after the ones it does not: a farmer reads the first product
    as the one to buy. One WHO has not classed goes between: not known to be
    hazardous, and not known not to be either. Otherwise the order is the
    card's own."""
    def rank(r: dict) -> int:
        if "hazard" in r:
            return 2
        return 1 if kb.pesticides[r["ingredient"]].get("who_class") is None else 0

    chem = sorted((r for r in ladder if r["tier"] == "chemical"), key=rank)
    return [r for r in ladder if r["tier"] != "chemical"] + chem


def _spray_dose(rung: dict, say: Say, area_acres: float | None) -> dict:
    """Dose per litre, and the amount and water for the farm's own area."""
    dose, unit = rung["dose_per_litre"], rung["dose_unit"]
    out = {"dose": f"{_fmt(dose)} {say(UNIT_WORDS[unit])}"}
    water = rung.get("water_l_per_acre")
    if area_acres and water:
        litres = water * area_acres
        qty = dose * litres
        shown, shown_unit = _big(qty, unit)
        out["for_field"] = say(FOR_AREA).format(
            area=_fmt(area_acres), qty=_fmt(shown), unit=say(UNIT_SHORT[shown_unit]), water=_fmt(litres)
        )
        out["quantity"] = {"amount": round(qty, 1), "unit": unit, "water_l": round(litres)}
    return out


def _organic(kb: KB, o: dict, say: Say, area_acres: float | None, crop: str | None = None,
             state: str | None = None) -> dict:
    prod = kb.pesticides[o["ingredient"]]
    reg = o.get("registration") or {}
    item: dict = {
        "ingredient": o["ingredient"],
        "product": prod["name"],
        "kind": prod.get("kind", "bio-agent"),
        "use": o["use"],
        "timing": say(o.get("timing")),
        "source": reg.get("source"),
        "backing": "registered",  # every organic product rests on its CIB&RC row
    }
    if reg.get("waiting_days"):
        item["waiting"] = say(WAIT).format(days=reg["waiting_days"])
    if o["use"] == "root_dip":
        unit = o["dose_unit"]
        item["dose"] = say(ROOT_DIP).format(
            n=_fmt(o["dose_per_litre"]), unit=say(UNIT_SHORT[unit]), minutes=o["minutes"])
    elif o["use"] == "seed":
        s = o["per_kg_seed"]
        item["dose"] = say(PER_KG_SEED).format(n=_fmt(s["amount"]), unit=say(UNIT_SHORT[s["unit"]]))
        if crop:
            item |= _seed_field(kb, crop, s, say, area_acres, state)
    elif o.get("per_acre"):
        a = o["per_acre"]
        unit = say(UNIT_SHORT[a["unit"]])
        if o["use"] == "dispenser":
            item["dose"] = say(DISPENSER).format(n=_fmt(a["amount"]))
        else:
            item["dose"] = say(PER_ACRE).format(n=_fmt(a["amount"]), unit=unit)
        if area_acres:
            qty = a["amount"] * area_acres
            shown, shown_unit = _big(qty, a["unit"])
            item["for_field"] = say(FOR_AREA_DRY).format(
                area=_fmt(area_acres), qty=_fmt(shown), unit=say(UNIT_SHORT[shown_unit]))
            item["quantity"] = {"amount": round(qty, 1), "unit": a["unit"], "water_l": None}
    else:
        item |= _spray_dose(o, say, area_acres)
    return item


def _homemade(kb: KB, h: dict, lang: str | Say, area: float | None = None, water: float | None = None) -> dict:
    say = lang if isinstance(lang, Say) else Say(lang)
    prep = kb.homemade[h["prep"]]
    for_field = None
    per_acre = h.get("per_acre") or prep.get("per_acre")
    if area and per_acre:
        if per_acre.get("batches"):
            for_field = say(FIELD_BATCH).format(area=_fmt(area), n=_fmt(area * per_acre["batches"]))
        else:
            w = per_acre.get("water_l")
            for_field = say(FIELD_HOME).format(
                area=_fmt(area), qty=_qty(per_acre["amount"], per_acre["unit"], area, say),
                water=say(FIELD_WATER).format(w=_num(w * area)) if w else "")
    elif area and water and h.get("per_litre"):
        pl = h["per_litre"]
        for_field = say(FIELD_LITRE).format(
            area=_fmt(area), wa=_fmt(water), w=_num(water * area),
            qty=_qty(pl["amount"] * water, pl["unit"], area, say))
    if h.get("dose") or prep.get("dose"):
        # Written out where the source gives it per acre rather than per litre:
        # the natural-farming preparations, and PAU's neem extract.
        dose = say(h.get("dose") or prep["dose"])
    else:
        n = h["per_litre"]["amount"]
        if h["per_litre"]["unit"] == "g":
            dose = say(HOME_KERNEL).format(n=_fmt(n), tank=_fmt(n * 10))
        else:
            dose = say(HOME_OIL).format(n=_fmt(n), d=_fmt(h.get("detergent_ml_per_litre", 2)), tank=_fmt(n * 10))
    return {
        "prep": h["prep"],
        "name": say(prep["name"]),
        "dose": dose,
        "timing": say(h["timing"]),
        "recipe": say.lines(prep["recipe"]),
        "source": h["source"],
        "recipe_source": prep.get("recipe_source"),
        "for_field": for_field,
        # "recommended" (ICAR, a university, government IPM) or "natural_farming"
        # (the ICAR natural farming protocol): not a registered product either way.
        "backing": prep.get("backing", "recommended"),
    }


def healthy_note(lang: str) -> str:
    return tr(HEALTHY, lang)
