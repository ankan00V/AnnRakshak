# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Every pesticide India has a record of, by ingredient and by the trade names
farmers ask for, into backend/kb/pesticide_names.json.

Krishi's assistant may name a pesticide only when one of the app's own lookups
returned it (app.grounding). Checking that against the 56 products in
pesticides.json let everything else through: monocrotophos, carbofuran,
fipronil, phorate — names a farmer may well have heard, some of them banned or
restricted — passed as "not a pesticide" because the app had never heard of
them, and so did "Coragen" and "Confidor". This list is what the check knows a
pesticide by.

Ingredients, from three official sources already on disk for the knowledge base:

  * CIB&RC Major Uses of Pesticides (as on 30.09.2026), data/raw/cibrc/*.txt:
    every registered product's heading ("Fipronil 05 % SC",
    "Pymetrozine 25.0% + Thiamethoxam 17.5% + Hexaconazole 12.5% WG"), read
    down to its ingredient names.
  * DPPQS pesticide-wise consumption (backend/kb/ppqs_pesticides.json): the
    ingredients States report using, registered or not, under the spellings
    they report ("Monocrotophos", "Chlorpyriphos", "Imidachloprid").
  * The DPPQS / NCIPM IPM packages for rice, maize, cotton and soybean
    (data/raw/ipm/*.txt): their annexures of pesticides banned in India and
    restricted in use (CIB&RC's lists: "Aldicarb", "Endrin", "Methyl
    Parathion"), and the formulations their chemical steps name ("Phorate 10%
    CG", "Endosulfan 35% EC"). Banned names matter most here: they are no
    longer registered, so the register alone does not know them.

Trade names are in none of these: CIB&RC registers ingredients, not brands. They
come from the Kisan Call Centre's own answers to Maharashtra farmers
(data/raw/kcc, data.gov.in), where agents wrote the brand the farmer would ask
for at the shop ("spray Actara 40 g per acre"). BRANDS below is the list read
out of those answers by hand: the words that stood where a pesticide stands and
are not an ingredient. Words that are also everyday English or Hindi ("Saaf" is
"clean"; "Admire", "Fame", "Score", "Kavach") are kept apart (EVERYDAY),
because most answers saying them are not naming a product; fertilisers and
growth tonics are left out. Each brand is kept only while the KCC answers still
mention it at least MIN_KCC_ANSWERS times (once, for the few in FEW, read one
by one), and its count goes into the file as the evidence for it.

Run from the repository root: python data/pesticide_names.py
"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw" / "cibrc"
IPM = ROOT / "data" / "raw" / "ipm"
KCC = ROOT / "data" / "raw" / "kcc"
KB = ROOT / "backend" / "kb"

# A heading is a product name and its strength on one line, not a table row:
# table rows are laid out in columns ("Potato         Late Blight  0.025%").
# Product names are capitalised; a line that starts in lower case is the
# wrapped tail of a sentence ("diluted in 10% litres water", "viride 1.0% WP").
HEADING = re.compile(r"^[A-Z][^\n]*?\d[\d.]*\s*%")
# Headings that are instructions or footnotes, not products: "Apply 2 Kg ...",
# "Treat the seeds with ...", "Count- 4.8 x 108", "One bait of 0.005%".
NOT_HEADINGS = frozenset("apply spray treat count forestry one application diluted coatingwith".split())
# What ends an ingredient's name inside a heading.
CUT = re.compile(r"\s(?:var\.?|serovar|strain|serotype|min\.|isolate|\()", re.I)
# Words a heading carries that are not part of any name.
NOT_NAMES = frozenset("""
others other chemical pesticides insecticides bio-pesticides growth promoters mixture based dust granules
import only technical surfactant formulation formulations ec containing impregnated long lasting nets
""".split())
# Names too general to mean one pesticide: a class ("carbamate"), a plant that
# is also a home remedy ("neem"), a salt or ester part on its own.
TOO_GENERAL = frozenset({"neem", "carbamate", "amine salt", "ethyl ester", "sodium salt", "methyl", "ethyl",
                         "sodium", "aluminium", "dichloro", "benzoate", "piperonyl", "bacillus spp",
                         "trichogramma sp", "pseudomonas sp", "tricoderma spp", "glyphosate ammonium"})
# A formulation named in running text: "Phorate 10% CG", "Endosulfan 35 % EC".
FORMULATION = re.compile(
    r"\b([A-Z][a-z]{3,}(?:[ -][A-Za-z]{2,}){0,2}?)\s+\d+(?:\.\d+)?\s*%\s*"
    r"(?:EC|SC|WP|WG|WDG|SL|CG|GR|DP|DS|FS|CS|ZC|OD|SP|EW|ME|SG|AS|G|D)\b")
# Words that lead into a formulation in the IPM text ("spray of Carbaryl 50%
# WP") and words that are only the salt or ester part of a name.
LEAD_IN = frozenset("apply application spray of with immediately granular soil foliar seed treatment".split())
NOT_ALONE = frozenset("ethyl methyl dimethyl ester amine salt sodium hydrochloride hydrocloride formulation "
                      "commercial howmuch".split())
# The IPM annexures' own headings, "Pesticides / formulations banned in India
# (As on 1st Jan, 2014)", each list running to its "Source: www.cibrc.nic.in"
# line. Not their line in the table of contents, which ends in a row of dots
# and a page number: that started the list pages early, and every numbered
# line of the package ("1. Deep ploughing in summer...") went in as a name.
ANNEXURE = re.compile(r"(?:banned in India|Restricted for Use in the Country)(?!.*\.{4}).*\(As on", re.I)
LISTED = re.compile(r"^\s*(?:[A-D]\.)?\s*\d+(?:\.\d+)?\.?\s+([A-Z][A-Za-z][A-Za-z ,\-]*)")
# Where a listed name runs on into the restriction's wording ("Monocrotophos
# Monocrotophos is banned for use on vegetables").
RUN_ON = re.compile(r"\s(?:is|the|for|banned|use|except)\s.*$", re.I)
MAX_WORDS = 4
"""A pesticide's name is at most four words ("sodium para nitrophenolate"); a
longer one is a sentence the reader ran into."""

MIN_KCC_ANSWERS = 20
"""A trade name the Kisan Call Centre's answers mention fewer times than this
is not one farmers ask for by name."""

# Trade names as the KCC agents spelt them (every Latin spelling below occurs
# in their answers), and as they are written in Devanagari.
BRANDS: dict[str, list[str]] = {
    "Actara": ["actara", "actra", "actera", "atara", "ॲक्टारा", "एक्टारा", "अ‍ॅक्टारा"],
    "Proclaim": ["proclaim", "proclem", "proklem", "प्रोक्लेम"],
    "Confidor": ["confidor", "confider", "confidar", "कॉन्फिडोर", "कॉन्फीडोर", "कान्फिडोर"],
    "Ulala": ["ulala", "ullala", "olala", "ulhala", "उलाला"],
    "Bavistin": ["bavistin", "bavistine", "bavistane", "bavisteen", "bavistim", "bavistan", "bavstin",
                 "बाविस्टीन", "बावीस्टीन", "बाविस्टिन"],
    "Pegasus": ["pegasus", "pegasas", "pegassas", "पेगासस"],
    "Regent": ["regent", "rijent", "rejent", "rigent", "rejint", "रीजेंट", "रिजेंट"],
    "Profex": ["profex", "प्रोफेक्स"],
    "Alika": ["alika", "alica", "अलिका"],
    "Karate": ["karate", "कराटे"],
    "Oberon": ["oberon", "ओबेरॉन"],
    "Nuvan": ["nuvan", "nuwan", "नुवान"],
    "Rogor": ["rogor", "rogar", "रोगोर", "रोगर"],
    "Planofix": ["planofix", "planofiks", "प्लानोफिक्स"],
    "Coragen": ["coragen", "corajan", "korazan", "corogen", "कोराजन", "कोरोजन"],
    "Tracer": ["tracer", "ट्रेसर"],
    "Ridomil": ["ridomil", "redomil", "रिडोमिल"],
    "Avaunt": ["avaunt", "auvant", "awant", "अवांट"],
    "Omite": ["omite", "omait", "ओमाइट"],
    "Takumi": ["takumi", "टाकुमी"],
    "Antracol": ["antracol", "एंट्राकोल"],
    "Tata Manik": ["tata manik", "tatamanik", "टाटा माणिक", "टाटा मानिक"],
    "Tata Mida": ["tata mida", "tatamida", "टाटा मिडा"],
    "Fertera": ["fertera", "ferterra", "fartera", "फर्टेरा"],
    "Asataf": ["asataf", "asatap", "असाटाफ"],
    "Larvin": ["larvin", "लार्विन"],
    "Thimet": ["thimet", "thimate", "थिमेट", "थायमेट"],
    "Lancer Gold": ["lancer gold", "lancergold", "lansargold", "lancargold", "लांसर गोल्ड"],
    "Curacron": ["curacron", "क्युराक्रॉन"],
    "Amistar": ["amistar", "अमिस्टार"],
    "Spintor": ["spintor", "स्पिंटॉर"],
    "Decis": ["decis", "desis", "डेसिस"],
    "Ampligo": ["ampligo", "एम्प्लिगो"],
    "Monocil": ["monocil", "monosil", "monicil", "मोनोसिल"],
    "Kocide": ["kocide", "कोसाइड"],
    "Curzate": ["curzate", "कर्जेट"],
    "Lannate": ["lannate", "lanate", "लॅनेट"],
    "Contaf": ["contaf", "कॉन्टाफ"],
    "Folicur": ["folicur", "folicure", "फोलिक्युर"],
    "Benevia": ["benevia", "बेनेविया"],
    "Metasystox": ["metasystox", "metasistox", "मेटासिस्टॉक्स"],
    "Matador": ["matador", "metador", "metadore", "मेटाडोर"],
    "Polytrin": ["polytrin", "polytrin c", "पॉलीट्रिन"],
    "Nuvacron": ["nuvacron", "नुवाक्रॉन"],
    "Ekalux": ["ekalux", "एकालक्स"],
    "Targa Super": ["targa super", "targasuper", "tergasuper", "टर्गा सुपर"],
    "Hitweed": ["hitweed", "हिटवीड"],
    "Alanto": ["alanto", "अलांटो"],
    "Cabrio Top": ["cabrio top", "cabriotop", "कॅब्रिओ टॉप"],
    "Abacin": ["abacin", "abasin", "अबासिन"],
    "Lihocin": ["lihocin", "lihosin", "लिहोसिन"],
    "Missile": ["missile", "messile", "misile", "मिसाइल"],
    "Solomon": ["solomon", "soloman", "सोलोमन"],
    "Magister": ["magister", "मॅजिस्टर"],
    # Named less often, and no everyday word: kept however few answers name
    # them (FEW). Furadan is carbofuran and Folidol methyl parathion, both
    # among the most poisonous a farmer may still be told to ask for.
    "Furadan": ["furadan", "फ्यूराडान", "फुराडान", "फ्युराडान"],
    "Folidol": ["folidol", "फॉलिडॉल", "फोलिडोल"],
    "Nativo": ["nativo", "नॅटिवो", "नेटिवो"],
    "Virtako": ["virtako", "विरटाको", "व्हर्टाको"],
    "Custodia": ["custodia", "कस्टोडिया"],
    "Priaxor": ["priaxor", "प्रायक्सर", "प्रियाक्सर"],
    "Lesenta": ["lesenta", "लेसेंटा"],
    "Barazide": ["barazide", "बाराझाइड", "बाराजाइड"],
    "Sefina": ["sefina", "सेफिना"],
    "Rimon": ["rimon", "रिमॉन", "रीमॉन"],
    "Phoskill": ["phoskill", "फॉसकिल", "फोसकिल"],
    "Cosavet": ["cosavet", "कोसावेट"],
    "Sulfex": ["sulfex", "सल्फेक्स"],
    "Applaud": ["applaud", "अप्लॉड"],
    "Osheen": ["osheen", "ओशीन"],
    "Sencor": ["sencor", "सेंकॉर", "सेंकोर"],
    "Caldan": ["caldan", "कॅल्डान", "काल्डान"],
    "Taqat": ["taqat"],
    "Dunet": ["dunet"],
    "Tricel": ["tricel", "ट्रायसेल", "ट्राइसेल"],
    "Glycel": ["glycel", "ग्लायसेल", "ग्लाइसेल"],
    "Roundup": ["roundup", "राउंडअप"],
}
FEW = frozenset({"Furadan", "Folidol", "Nativo", "Virtako", "Custodia", "Priaxor", "Lesenta", "Barazide", "Sefina",
                 "Rimon", "Phoskill", "Cosavet", "Sulfex", "Applaud", "Osheen", "Sencor", "Caldan", "Taqat", "Dunet",
                 "Tricel", "Glycel", "Roundup"})
"""Trade names kept on a single KCC answer. The threshold keeps out words that
may not be a product at all; these were read one by one, with the ingredient
or the maker beside them."""

# Trade names that are also everyday words: "saaf" is "clean", "tilt" a lean.
# app.grounding takes one for a product only where a product stands: straight
# after "spray", "use" or "apply", or straight before an amount, "ka spray" or
# "powder". "Pump saaf karein" is about a clean pump.
EVERYDAY: dict[str, list[str]] = {
    "Admire": ["admire", "एडमायर", "अॅडमायर"],
    "Polo": ["polo", "पोलो"],
    "Fame": ["fame", "फेम"],
    "Pride": ["pride", "प्राइड"],
    "Saaf": ["saaf", "saf", "साफ"],
    "Tilt": ["tilt", "टिल्ट"],
    "Jump": ["jump", "जंप", "जम्प"],
    "Kavach": ["kavach", "कवच"],
    "Hamla": ["hamla", "हमला"],
    "Score": ["score", "स्कोर"],
    "Delegate": ["delegate", "डेलिगेट", "डेलीगेट"],
    "Avtar": ["avtar", "अवतार"],
    "Marshal": ["marshal", "मार्शल"],
    "Token": ["token", "टोकन"],
    "Beam": ["beam", "बीम"],
    "Belt": ["belt", "बेल्ट"],
    "Opera": ["opera", "ओपेरा"],
    "Rocket": ["rocket", "रॉकेट"],
}

# Ingredients whose sound is too short to be told by it (grounding.MIN_SOUND):
# written out, as farmers and agents write them.
DEVANAGARI: dict[str, list[str]] = {
    "phorate": ["फोरेट", "फोरट", "फॉरेट"],
    "captan": ["कैप्टान", "कॅप्टान"],
    "thiram": ["थायरम", "थीरम", "थिरम", "थाइरम"],
    "zineb": ["झिनेब", "जिनेब", "ज़िनेब"],
    "maneb": ["मॅनेब", "मैनेब"],
    "fipronil": ["फिप्रोनिल", "फिप्रोनील"],
    "dicofol": ["डायकोफॉल", "डाइकोफोल"],
    "atrazine": ["अ‍ॅट्राझिन", "एट्राजिन", "अट्राझिन"],
    "acephate": ["अ‍ॅसिफेट", "एसीफेट", "एसिफेट", "असिफेट"],
    "diuron": ["डाययुरॉन", "डाइयूरॉन"],
    "ethion": ["इथिऑन", "इथियान", "इथियोन"],
    "phosalone": ["फोसॅलोन", "फोसालोन"],
}


# Banned and restricted pesticides that farmers, and the sources, call by their
# short names: three letters, too short for the name check's usual rule that a
# name has at least five, so they are listed with the long name each stands
# for and their Devanagari spellings. Each is kept only while the IPM
# packages' annexures or the KCC answers still use the short name ("(DDT)",
# "Lindane (Gamma-HCH)", "BHC dust").
SHORT_NAMES: dict[str, tuple[str, list[str]]] = {
    "ddt": ("dichloro diphenyl trichloroethane", ["डीडीटी", "डी डी टी"]),
    "bhc": ("benzene hexachloride", ["बीएचसी", "बी एच सी"]),
    "hch": ("lindane", ["एचसीएच", "एच सी एच"]),
}


# One pesticide under several spellings, as the sources misspell or part them
# ("Chlorpyriphos" in the DPPQS returns, "Oxyflourfen" in a CIB&RC heading):
# spelling -> the name it means. Read by hand, one line at a time, and never
# worked out from how alike two names are: permethrin and cypermethrin,
# allethrin and prallethrin, metsulfuron and mesosulfuron look as alike as any
# misspelling here and are different products. A name whose only difference is
# a hyphen needs no line (norm() reads both alike). "Nembicidine" is Nimbecidine,
# the trade name pesticides.json already gives azadirachtin.
SAME_AS: dict[str, str] = {
    "alpha napthyl acetic acid": "alpha naphthyl acetic acid",
    "aluminum phosphide": "aluminium phosphide",
    "anilophos": "anilofos",
    "azadirachin": "azadirachtin",
    "neem oil azadirachtin": "azadirachtin",
    "nembicidine": "azadirachtin",
    "carbofuron": "carbofuran",
    "chlodinafop propargyl": "clodinafop propargyl",
    "chlorofenvinphos": "chlorfenvinphos",
    "chlorimuron ethyle": "chlorimuron ethyl",
    "chlorimuronethyl": "chlorimuron ethyl",
    "chlorrophalonil": "chlorothalonil",
    "chlorpyriphos": "chlorpyrifos",
    "cyhalofop vutyle": "cyhalofop butyl",
    "diclorvos": "dichlorvos",
    "difenconazole": "difenoconazole",
    "difenthiuron": "diafenthiuron",
    "ediphenphos": "edifenphos",
    "emamection benzoate": "emamectin benzoate",
    "emazithaper": "imazethapyr",
    "epoxyconazole": "epoxiconazole",
    "ethepon": "ethephon",
    "ethofenoprox": "ethofenprox",
    "fenopropathrin": "fenpropathrin",
    "flubendamide": "flubendiamide",
    "fosetylaluminium": "fosetyl aluminium",
    "giberrilic acid": "gibberellic acid",
    "idosulfuron": "iodosulfuron",
    "idosulfuron methyl sodium": "iodosulfuron methyl sodium",
    "imazethatyr": "imazethapyr",
    "imidachloprid": "imidacloprid",
    "imidaclopride": "imidacloprid",
    "isoprothiolan": "isoprothiolane",
    "kitazine": "kitazin",
    "lambdacyhalothrin": "lambda cyhalothrin",
    "lamda-cyhalothrin": "lambda cyhalothrin",
    "mepiquate chloride": "mepiquat chloride",
    "metalaxy": "metalaxyl",
    "metalaxylm": "metalaxyl-m",
    "metsufluran methyl": "metsulfuron methyl",
    "oxyflourfen": "oxyfluorfen",
    "paclobutrazole": "paclobutrazol",
    "pascilomysis lilacinus": "paecilomyces lilacinus",
    "primiphos methyl": "pirimiphos methyl",
    "profenophos": "profenofos",
    "propatamphos": "propetamphos",
    "propergite": "propargite",
    "pyrachlostrobin": "pyraclostrobin",
    "pyroclostrobin": "pyraclostrobin",
    "pyrifluinazon": "pyrifluquinazon",
    "pyriproxifen": "pyriproxyfen",
    "pyrithioback sodium": "pyrithiobac sodium",
    "quinalophos": "quinalphos",
    "quizalafop ethyl": "quizalofop ethyl",
    "simazin": "simazine",
    "sodium paranitro phinolate": "sodium para nitrophenolate",
    "sufosulfuron": "sulfosulfuron",
    "sulfosulfuran": "sulfosulfuron",
    "sulphur": "sulfur",
    "tetracyclin hydrocloride": "tetracycline hydrochloride",
    "thaimethoxam": "thiamethoxam",
    "thiaocloprid": "thiacloprid",
    "thiophanatemethyl": "thiophanate methyl",
    "tricoderma harzianum": "trichoderma harzianum",
    "tricoderma viride": "trichoderma viride",
    "tryfloxystrobin": "trifloxystrobin",
}


def norm(text: str) -> str:
    """As app.krishi.normalise: lower case, NFC, punctuation to spaces."""
    text = unicodedata.normalize("NFC", text or "").lower()
    out = "".join(" " if unicodedata.category(ch)[0] in "PSZC" else ch for ch in text)
    return " ".join(out.split())


def _clean(name: str) -> str | None:
    name = CUT.split(name)[0]
    name = re.sub(r"[^A-Za-z\- ,']", " ", name)
    # A lone letter is a misread digit ("Ethoxysulfuron l0% WG") or what is
    # left of "2,4-D" once its digits are cut: not a name either way. Nor is a
    # word cut at the end of a line ("trichlo-").
    words = [w for w in name.replace(",", " ").split()
             if w.lower() not in NOT_NAMES and len(w.strip("-'")) > 1 and not w.endswith("-")]
    # A name printed twice in a row ("Cypermethrin Cypermethrin") is one name.
    words = [w for i, w in enumerate(words) if i == 0 or w.lower() != words[i - 1].lower()]
    name = " ".join(words).strip(" -").lower()
    if len(name) < 4 or len(name.split()) > MAX_WORDS or name in TOO_GENERAL:
        return None
    return name


def cibrc_names() -> set[str]:
    out: set[str] = set()
    for f in sorted(RAW.glob("*.txt")):
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            m = HEADING.match(line)
            if not m or "  " in line[: m.end()] or line.split()[0].strip("-:,").lower() in NOT_HEADINGS \
                    or re.match(r"[A-Za-z]+\d", line):  # "Spray0.5% WP @": a fragment run together
                continue
            for part in line.split("+"):
                lead = re.split(r"\d", part.strip(), maxsplit=1)[0]
                name = _clean(lead)
                if name:
                    out.add(name)
    return out


def ppqs_names() -> set[str]:
    data = json.loads((KB / "ppqs_pesticides.json").read_text(encoding="utf-8"))
    out: set[str] = set()
    for p in data.get("pesticides", []):
        for part in re.split(r"\+|/", p["name"]):
            name = _clean(re.sub(r"\(.*?\)", " ", part))
            if name:
                out.add(name)
    return out


def _ipm_name(raw: str) -> str | None:
    words = raw.lower().replace("-", " ").split()
    while words and words[0] in LEAD_IN:
        words = words[1:]
    if not words or all(w in NOT_ALONE for w in words) or any(len(w) < 4 for w in words):
        return None
    return _clean(" ".join(words))


def ipm_names() -> set[str]:
    out: set[str] = set()
    for f in sorted(IPM.glob("*.txt")):
        text = f.read_text(encoding="utf-8", errors="replace")
        for m in FORMULATION.finditer(text):
            name = _ipm_name(m.group(1))
            if name:
                out.add(name)
        listing = False
        for line in text.splitlines():
            if ANNEXURE.search(line):
                listing = True
                continue
            if listing and line.strip().startswith("Source:"):
                listing = False
            m = LISTED.match(line) if listing else None
            if m:
                # "Lindane (Gamma-HCH)", "Carbofuron 50% SP": the name before
                # any bracket or strength; the restricted list's details column
                # starts after a run of spaces, or runs straight on.
                name = _clean(RUN_ON.sub("", re.split(r"\(|\d|\s{3,}", m.group(1))[0]))
                if name:
                    out.add(name)
    return out


def kcc_answers() -> list[str]:
    """Every KCC answer on disk, normalised and padded for whole-word search."""
    out: list[str] = []
    for f in sorted(KCC.glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                ans = json.loads(line).get("KccAns") or ""
            except ValueError:
                continue
            if ans:
                out.append(f" {norm(ans)} ")
    return out


def brands(answers: list[str], names: dict[str, list[str]], few: frozenset[str] = frozenset()) -> list[dict]:
    """The trade names farmers still ask for, each with how many KCC answers name it."""
    out = []
    for name, spellings in names.items():
        latin = [norm(s) for s in spellings if s.isascii()]
        n = sum(1 for a in answers if any(f" {s} " in a for s in latin))
        if n >= (1 if name in few else MIN_KCC_ANSWERS):
            out.append({"name": name, "spellings": sorted({norm(s) for s in spellings}), "kcc_answers": n})
    return out


def short_names(answers: list[str]) -> list[dict]:
    """The short names still in use, each with where it was found."""
    ipm = " ".join(f" {norm(f.read_text(encoding='utf-8', errors='replace'))} " for f in sorted(IPM.glob("*.txt")))
    out = []
    for short, (stands_for, devanagari) in SHORT_NAMES.items():
        in_ipm = ipm.count(f" {short} ")
        in_kcc = sum(1 for a in answers if f" {short} " in a)
        if in_ipm or in_kcc:
            out.append({"name": short, "stands_for": stands_for, "spellings": [short, *devanagari],
                        "ipm_mentions": in_ipm, "kcc_answers": in_kcc})
    return out


def main() -> None:
    cibrc, ppqs, ipm = cibrc_names(), ppqs_names(), ipm_names()
    answers = kcc_answers()
    if not cibrc or not ipm or not answers:
        print("pesticide names: no CIB&RC, IPM or KCC text in data/raw; backend/kb/pesticide_names.json left as it was")
        return
    trade = brands(answers, BRANDS, FEW)
    everyday = brands(answers, EVERYDAY, frozenset(EVERYDAY))
    ingredients = cibrc | ppqs | ipm
    out = {
        "_source": "Ingredients: CIB&RC Major Uses of Pesticides, as on 30.09.2026 (registered products' headings, "
                   "data/raw/cibrc); DPPQS pesticide-wise consumption (backend/kb/ppqs_pesticides.json); "
                   "DPPQS/NCIPM IPM packages for rice, maize, cotton and soybean (data/raw/ipm): their lists of "
                   "pesticides banned and restricted in India (from CIB&RC) and the formulations they name. "
                   "Trade names: Kisan Call Centre answers to Maharashtra farmers on plant protection in rice, "
                   "maize, cotton and soybean (data.gov.in, data/raw/kcc), with how many answers name each.",
        "_note": "Lower case, as the sources spell them. Used by app.grounding: a model-written answer may name "
                 "one only when a lookup returned it. Not a register: registration for a crop and pest is "
                 "registrations.json. short_names: banned or restricted pesticides called by three letters "
                 "(DDT), with the long name each stands for. same_as: the spellings that are one pesticide, read by "
                 "hand; two names not listed there are two pesticides, however alike they look or sound. "
                 "everyday_brands: trade names that are also ordinary words, taken for a product only where one "
                 "stands (after \"spray\", before an amount). devanagari: ingredients too short to know by sound.",
        "_built": date.today().isoformat(),
        "ingredients": sorted(ingredients),
        "brands": trade,
        "everyday_brands": everyday,
        "devanagari": {n: sorted({norm(s) for s in ss}) for n, ss in DEVANAGARI.items() if n in ingredients},
        "short_names": short_names(answers),
        "same_as": {spelling: name for spelling, name in SAME_AS.items()
                    if spelling in ingredients and name in ingredients},
    }
    (KB / "pesticide_names.json").write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"pesticide names: {len(out['ingredients'])} ingredients ({len(cibrc)} from CIB&RC, {len(ppqs)} from "
          f"DPPQS, {len(ipm)} from the IPM packages), {len(trade)} trade names and {len(everyday)} that are also "
          f"everyday words, from {len(answers)} KCC answers")


if __name__ == "__main__":
    main()
