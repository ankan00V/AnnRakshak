# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Check every chemical rung in backend/kb/advisories.json against the CIB&RC
'Major Uses of Pesticides' lists (Registered under the Insecticides Act, 1968),
and record the registration each one rests on.

The lists (ppqs.gov.in/divisions/cib-rc/major-uses-of-pesticides, as on
30.09.2026) are read into data/raw/cibrc/ by `--fetch`. Each rung was matched by
hand to its row — crop, pest, formulation dose per hectare, water per hectare,
waiting period — because the PDFs' tables do not survive text extraction
cleanly enough to trust a parser with a dose. The decisions are the table
below; this script applies them and is the record of why.

A rung whose product is not registered for that crop and that pest is removed,
or replaced by a product that is. Nothing here is advice the list does not
carry. Doses are converted to the app's form: product per litre of water at
the registered water volume, rounded to a measurable amount.

    .venv/bin/python data/verify_doses.py [--fetch]
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KB = ROOT / "backend" / "kb"
RAW = ROOT / "data" / "raw" / "cibrc"
LISTS = {
    "I": ("MUP (insecticide)  30.09.2026.pdf", "MUP%20%28insecticide%29%20%2030.09.2026.pdf"),
    "F": ("Fungicide MUP  as on 30.09.2026.pdf", "Fungicide%20MUP%20%20as%20on%2030.09.2026.pdf"),
}
SOURCE = {"I": "CIB&RC Major Uses of Pesticides — Insecticides, as on 30.09.2026",
          "F": "CIB&RC Major Uses of Pesticides — Fungicides, as on 30.09.2026"}

# New products, each registered for the use it is added for.
NEW_PESTICIDES = {
    "flutriafol_23sc": {"name": "Flutriafol 23% SC", "class": "fungicide",
                        "aliases": ["flutriafol", "फ्लूट्रियाफोल", "फ्लुट्रियाफॉल"]},
    "mancozeb_hexaconazole_wg": {"name": "Mancozeb 68% + Hexaconazole 4% WG", "class": "fungicide",
                                 "aliases": ["mancozeb hexaconazole", "mancozeb + hexaconazole",
                                             "hexaconazole mancozeb", "hexaconazole + mancozeb"]},
    "copper_hydroxide_53_8df": {"name": "Copper hydroxide 53.8% DF", "class": "fungicide",
                                "aliases": ["copper hydroxide 53.8", "copper hydroxide 53.8% df"]},
    "buprofezin_70df": {"name": "Buprofezin 70% DF", "class": "insecticide",
                        "aliases": ["buprofezin 70", "buprofezin 70% df"]},
    "kresoxim_methyl_44_3sc": {"name": "Kresoxim-methyl 44.3% SC", "class": "fungicide",
                               "aliases": ["kresoxim-methyl", "kresoxim methyl", "क्रेसोक्सिम मिथाइल",
                                           "क्रेसॉक्सिम मिथाइल"]},
    "pyriproxyfen_bifenthrin_ec": {"name": "Pyriproxyfen 10% + Bifenthrin 10% EC", "class": "insecticide",
                                   "aliases": ["pyriproxyfen bifenthrin", "pyriproxyfen + bifenthrin"]},
    "thiamethoxam_lambda_zc": {"name": "Thiamethoxam 12.6% + Lambda-cyhalothrin 9.5% ZC", "class": "insecticide",
                               "aliases": ["thiamethoxam lambda", "thiamethoxam + lambda-cyhalothrin",
                                           "thiamethoxam lambda cyhalothrin", "thiamethoxam + lambda cyhalothrin"]},
    "pyraclostrobin_20wg": {"name": "Pyraclostrobin 20% WG", "class": "fungicide",
                            "aliases": ["pyraclostrobin", "पायराक्लोस्ट्रोबिन"]},
    "sedaxane_fludioxonil_thiamethoxam_fs": {
        "name": "Sedaxane 2.5% + Fludioxonil 2.5% + Thiamethoxam 26.25% FS", "class": "fungicide",
        "aliases": ["sedaxane fludioxonil thiamethoxam", "sedaxane + fludioxonil + thiamethoxam"]},
    "carboxin_75wp": {"name": "Carboxin 75% WP", "class": "fungicide",
                      "aliases": ["carboxin", "कार्बोक्सिन", "कार्बॉक्सिन"]},
    "mefentrifluconazole_pyraclostrobin_sc": {
        "name": "Mefentrifluconazole 200 g/l + Pyraclostrobin 200 g/l SC", "class": "fungicide",
        "aliases": ["mefentrifluconazole pyraclostrobin", "mefentrifluconazole + pyraclostrobin"]},
    "ipconazole_metalaxyl_me": {"name": "Ipconazole 2.35% + Metalaxyl 1.88% ME", "class": "fungicide",
                                "aliases": ["ipconazole metalaxyl", "ipconazole + metalaxyl"]},
    "azoxystrobin_mancozeb_wg": {"name": "Azoxystrobin 8.3% + Mancozeb 66.7% WG", "class": "fungicide",
                                 "aliases": ["azoxystrobin mancozeb", "azoxystrobin + mancozeb"]},
    "hexaconazole_zineb_wp": {"name": "Hexaconazole 4% + Zineb 68% WP", "class": "fungicide",
                              "aliases": ["hexaconazole zineb", "hexaconazole + zineb", "zineb hexaconazole",
                                          "zineb + hexaconazole"]},
    "thiamethoxam_30fs": {"name": "Thiamethoxam 30% FS (seed treatment)", "class": "insecticide",
                          "aliases": ["thiamethoxam 30 fs", "thiamethoxam 30% fs", "thiamethoxam fs"]},
    "sulfoxaflor_21_8sc": {"name": "Sulfoxaflor 21.8% SC", "class": "insecticide",
                           "aliases": ["sulfoxaflor", "सल्फोक्साफ्लोर", "सल्फॉक्साफ्लोर"]},
    "tebuconazole_25_9ec": {"name": "Tebuconazole 25.9% EC", "class": "fungicide",
                            "aliases": ["tebuconazole", "टेबुकोनाज़ोल", "टेब्युकोनाझोल"]},
}


def reg(lst, crop, pest, per_ha, water, wait):
    return {"source": SOURCE[lst], "crop": crop, "pest": pest, "formulation_per_ha": per_ha,
            "water_l_per_ha": water, "waiting_days": wait}


SPINETORAM_FAW = (reg("I", "Maize", "Fall armyworm (Spodoptera frugiperda)", "250 ml", "500", 32),
                  {"dose_per_litre": 0.5, "dose_unit": "ml", "water_l_per_acre": 200, "timing": {
                      "en": "Only after the threshold is crossed; into the whorl, early morning or evening. If a second spray is needed, use the other product here, not the same one again.",
                      "hi": "केवल सीमा पार होने पर; सुबह जल्दी या शाम को, गोभ में। अगर दूसरा छिड़काव ज़रूरी हो, तो यहाँ दिया दूसरा उत्पाद लें, वही दोबारा नहीं।",
                      "mr": "फक्त मर्यादा ओलांडल्यावर; पहाटे किंवा संध्याकाळी, पोंग्यात. दुसरी फवारणी लागल्यास इथले दुसरे उत्पादन वापरा, तेच पुन्हा नाही.",
                  }})


# (target, ingredient as it stands) -> decision.
#   ("keep", registration, {changes})          registered: verified, dose put right
#   ("swap", new ingredient, registration, {changes})
#   ("drop", reason)                           not registered for this crop and pest
D = {
    ("rice_blast", "tricyclazole_75wp"): ("keep", reg("F", "Paddy (Rice)", "Blast", "300–400 g", "500", 30), {}),
    ("rice_blast", "isoprothiolane_40ec"): ("keep", reg("F", "Rice (Paddy)", "Blast", "750 ml", "500–1000", 60), {}),
    ("rice_brown_spot", "mancozeb_75wp"): ("swap", "flutriafol_23sc",
        reg("F", "Rice", "Sheath blight & brown spot", "600 ml", "500", 24),
        {"dose_per_litre": 1.2, "dose_unit": "ml", "water_l_per_acre": 200}),
    ("rice_brown_spot", "propiconazole_25ec"): ("swap", "mancozeb_hexaconazole_wg",
        reg("F", "Rice", "Blast, sheath blight, brown spot, grain discolouration", "1250 g", "500", 30),
        {"dose_per_litre": 2.5, "dose_unit": "g", "water_l_per_acre": 200}),
    ("rice_brown_spot", "mancozeb_hexaconazole_wg"): ("keep",
        reg("F", "Rice", "Blast, sheath blight, brown spot, grain discolouration", "1250 g", "500", 30), {"timing": {
            "en": "At heading, where grain discolouration threatens; use one of the two products here, not both in the same round.",
            "hi": "बाली निकलते समय, जहाँ दानों के बदरंग होने का खतरा हो; यहाँ दिए दो उत्पादों में से एक इस्तेमाल करें, एक ही बार में दोनों नहीं।",
            "mr": "लोंबी बाहेर पडताना, दाणे बदरंग होण्याचा धोका असल्यास; इथल्या दोनपैकी एकच उत्पादन वापरा, एकाच फेरीत दोन्ही नाही.",
        }}),
    ("rice_bacterial_leaf_blight", "copper_oxychloride_50wp"): ("swap", "copper_hydroxide_53_8df",
        reg("F", "Rice (Paddy)", "False smut, bacterial leaf blight", "1500 g", "500", 10),
        {"dose_per_litre": 3.0, "dose_unit": "g", "water_l_per_acre": 200}),
    ("rice_sheath_blight", "hexaconazole_5ec"): ("keep", reg("F", "Rice (Paddy)", "Blast, sheath blight", "1000 ml", "500", 40), {}),
    ("rice_sheath_blight", "validamycin_3l"): ("keep", reg("F", "Rice (Paddy)", "Sheath blight", "2000 ml", "750", 14),
        {"dose_per_litre": 2.7, "water_l_per_acre": 300}),
    ("rice_false_smut", "propiconazole_25ec"): ("drop", "Propiconazole 25% EC is registered on rice for sheath blight only."),
    ("rice_false_smut", "copper_hydroxide_77wp"): ("keep", reg("F", "Rice (Paddy)", "False smut", "2000 g", "750", None),
        {"dose_per_litre": 2.7, "water_l_per_acre": 300, "timing_from": ("rice_false_smut", "propiconazole_25ec")}),
    ("rice_tungro", "imidacloprid_17_8sl"): ("keep", reg("I", "Paddy (Rice)", "Green leaf hopper (the tungro vector), plant hoppers", "100–125 ml", "500–700", 40), {}),
    ("rice_leaf_folder", "chlorantraniliprole_18_5sc"): ("keep", reg("I", "Rice", "Stem borer, leaf folder", "150 ml", "500", 47), {}),
    ("rice_yellow_stem_borer", "chlorantraniliprole_0_4gr"): ("keep", reg("I", "Rice (Paddy)", "Yellow stem borer, leaf folder", "10 kg", "broadcast", 53), {}),
    ("rice_brown_planthopper", "pymetrozine_50wg"): ("keep", reg("I", "Paddy (Rice)", "Brown plant hopper", "300 g", "500", 19), {}),
    ("rice_brown_planthopper", "buprofezin_25sc"): ("swap", "buprofezin_70df",
        reg("I", "Rice", "Brown plant hopper", "250 g", "500", 24),
        {"dose_per_litre": 0.5, "dose_unit": "g", "water_l_per_acre": 200}),
    # Mancozeb's maize row says a bare "Leaf blight", which covers no disease it
    # does not name (registrations.json); products that name turcicum and
    # maydis leaf blight take their place (ADD).
    ("maize_turcicum_leaf_blight", "mancozeb_75wp"): ("drop", "Mancozeb 75% WP's maize row says only 'Leaf blight'; it does not name turcicum leaf blight."),
    ("maize_turcicum_leaf_blight", "propiconazole_25ec"): ("swap", "kresoxim_methyl_44_3sc",
        reg("F", "Maize", "Turcicum leaf blight, rust", "500 ml", "500", 25),
        {"dose_per_litre": 1.0, "dose_unit": "ml", "water_l_per_acre": 200}),
    ("maize_maydis_leaf_blight", "mancozeb_75wp"): ("drop", "Mancozeb 75% WP's maize row says only 'Leaf blight'; it does not name maydis leaf blight."),
    ("maize_common_rust", "mancozeb_75wp"): ("swap", "kresoxim_methyl_44_3sc",
        reg("F", "Maize", "Turcicum leaf blight, rust", "500 ml", "500", 25),
        {"dose_per_litre": 1.0, "dose_unit": "ml", "water_l_per_acre": 200}),
    ("maize_common_rust", "propiconazole_25ec"): ("drop", "Propiconazole 25% EC is not registered on maize."),
    ("maize_banded_leaf_sheath_blight", "validamycin_3l"): ("drop", "Validamycin 3% L is registered on rice only; no foliar spray is registered on maize for banded leaf and sheath blight."),
    ("maize_downy_mildew", "metalaxyl_mancozeb_72wp"): ("swap", "mancozeb_75wp",
        reg("F", "Maize", "Leaf blight, downy mildew", "1.5–2 kg", "750", None),
        {"dose_per_litre": 2.5, "dose_unit": "g", "water_l_per_acre": 300}),
    ("maize_fall_armyworm", "emamectin_benzoate_5sg"): ("drop", "Emamectin benzoate 5% SG is not registered on maize."),
    ("maize_fall_armyworm", "chlorantraniliprole_18_5sc"): ("keep", reg("I", "Maize", "Stem borers, fall armyworm", "200 ml", "500", 10),
        {"timing_from": ("maize_fall_armyworm", "emamectin_benzoate_5sg")}),
    # Dropped on 16 Nov as "not registered on maize". It is: the register's
    # Spinetoram 11.70% SC block has Maize, Fall Armyworm, 250 ml/ha, 32 days.
    # Without it fall armyworm had one chemical and a card that says never to
    # repeat it. The rung was gone by then, so ADD writes it back.
    ("maize_fall_armyworm", "spinetoram_11_7sc"): ("keep", *SPINETORAM_FAW),
    ("maize_stem_borer", "chlorantraniliprole_18_5sc"): ("keep", reg("I", "Maize", "Stem borers, fall armyworm", "200 ml", "500", 10),
        {"dose_per_litre": 0.4}),
    # The register's cotton rows for these two say only "Bollworm(s)", which
    # registrations.json reads as the American bollworm: pink bollworm counts
    # only where a row names it. Spinetoram and cypermethrin name it (ADD).
    ("cotton_pink_bollworm", "profenofos_50ec"): ("drop", "Profenofos 50% EC's cotton row says only 'Bollworm', which is the American bollworm; it does not name pink bollworm."),
    ("cotton_pink_bollworm", "thiodicarb_75wp"): ("drop", "Thiodicarb 75% WP's cotton row says only 'Bollworms', which is the American bollworm; it does not name pink bollworm."),
    ("cotton_american_bollworm", "emamectin_benzoate_5sg"): ("keep", reg("I", "Cotton", "Boll worms", "190–220 g", "500", 10), {}),
    ("cotton_american_bollworm", "indoxacarb_14_5sc"): ("keep", reg("I", "Cotton", "Bollworm", "500 ml", "600–1000", 16),
        {"dose_per_litre": 0.8, "water_l_per_acre": 250}),
    ("cotton_whitefly", "pyriproxyfen_10ec"): ("keep", reg("I", "Cotton", "Whitefly", "500–700 ml", "500", 50), {"timing": {
        # Whiteflies have nymphs, not hoppers: the word was copied from the planthopper card.
        "en": "Only after the threshold is crossed; acts on eggs and young nymphs.",
        "hi": "केवल आर्थिक सीमा पार होने के बाद ही; यह अंडों और छोटे शिशु कीटों (निम्फ) पर असर करता है।",
        "mr": "फक्त आर्थिक नुकसान पातळी ओलांडल्यानंतरच; हे अंडी व लहान पिल्लांवर (निम्फ) काम करते.",
    }}),
    ("cotton_whitefly", "diafenthiuron_50wp"): ("keep", reg("I", "Cotton", "Whiteflies, aphids, thrips, jassids", "600 g", "500–1000", 21), {}),
    ("cotton_jassid", "flonicamid_50wg"): ("keep", reg("I", "Cotton", "Aphids, jassids, thrips, whiteflies", "150 g", "500", 25), {}),
    ("soybean_yellow_mosaic", "thiamethoxam_25wg"): ("drop", "Thiamethoxam 25% WG is not registered on soybean."),
    # The rung once swapped in for it was Pyriproxyfen + Bifenthrin EC. Half of that mix is bifenthrin, a pyrethroid, and the KB's own cotton
    # cards say whitefly resurges after pyrethroids. Flonicamid is registered on
    # soybean whitefly and is neither a pyrethroid nor a neonicotinoid (ADD).
    ("soybean_yellow_mosaic", "pyriproxyfen_bifenthrin_ec"): ("drop", "Half of it is bifenthrin, a pyrethroid; whitefly resurges after pyrethroids. Flonicamid 50% WG is registered on soybean whitefly instead."),
    ("soybean_girdle_beetle", "thiacloprid_21_7sc"): ("keep", reg("I", "Soybean", "Girdle beetle", "750 ml", "500", 17), {}),
    ("soybean_girdle_beetle", "chlorantraniliprole_18_5sc"): ("keep", reg("I", "Soybean", "Girdle beetle, tobacco caterpillar, green semilooper, stem fly", "150 ml", "500–750", 22), {"timing": {
        "en": "At first girdling, before flowering; it also controls the leaf-eating caterpillars. Use one of the two products here, not both in the same round.",
        "hi": "पहली बार चक्र (गर्डलिंग) दिखते ही, फूल आने से पहले; यह पत्ते खाने वाली इल्लियों को भी नियंत्रित करता है। यहाँ दिए दो उत्पादों में से एक इस्तेमाल करें, एक ही बार में दोनों नहीं।",
        "mr": "पहिले चक्र (गर्डलिंग) दिसताच, फुलोऱ्यापूर्वी; हे पाने खाणाऱ्या अळ्यांचेही नियंत्रण करते. इथल्या दोनपैकी एकच उत्पादन वापरा, एकाच फेरीत दोन्ही नाही.",
    }}),
    ("soybean_tobacco_caterpillar", "chlorantraniliprole_18_5sc"): ("keep", reg("I", "Soybean", "Girdle beetle, tobacco caterpillar, green semilooper, stem fly", "150 ml", "500–750", 22), {}),
    ("soybean_rust", "propiconazole_25ec"): ("keep", reg("F", "Soybean", "Rust (Phakopsora pachyrhizi)", "500 ml", "500", 26), {}),
    ("soybean_rust", "hexaconazole_5ec"): ("keep", reg("F", "Soybean", "Rust", "0.1% (100 ml / 100 L)", "as required", 30),
        {"dose_per_litre": 1.0, "timing": {
            "en": "At first pustules; use one of the two products here, not both in the same round.",
            "hi": "पहले फफोले दिखते ही; यहाँ दिए दो उत्पादों में से एक इस्तेमाल करें, एक ही बार में दोनों नहीं।",
            "mr": "पहिले फोड दिसताच; इथल्या दोनपैकी एकच उत्पादन वापरा, एकाच फेरीत दोन्ही नाही.",
        }}),
    ("rice_white_stem_borer", "chlorantraniliprole_0_4gr"): ("swap", "chlorantraniliprole_18_5sc",
        reg("I", "Rice", "Stem borer, leaf folder", "150 ml", "500", 47),
        {"dose_per_litre": 0.3, "dose_unit": "ml", "water_l_per_acre": 200, "dose_basis": None}),
    ("maize_curvularia_leaf_spot", "mancozeb_75wp"): ("drop", "No product is registered on maize for Curvularia leaf spot."),
    ("maize_aphid", "thiamethoxam_25wg"): ("swap", "thiamethoxam_lambda_zc",
        reg("I", "Maize", "Aphid, shoot fly, stem borer", "125 ml", "500", 42),
        {"dose_per_litre": 0.25, "dose_unit": "ml", "water_l_per_acre": 200}),
    ("cotton_bacterial_blight", "copper_oxychloride_50wp"): ("drop", "Copper oxychloride 50% WP is not registered on cotton; for bacterial blight only seed treatments are registered."),
    ("cotton_leaf_curl", "pyriproxyfen_10ec"): ("keep", reg("I", "Cotton", "Whitefly (the leaf curl vector)", "500–700 ml", "500", 50), {}),
    ("cotton_leaf_curl", "diafenthiuron_50wp"): ("keep", reg("I", "Cotton", "Whiteflies (the leaf curl vector), aphids, thrips, jassids", "600 g", "500–1000", 21), {}),
    ("cotton_wilt", "carbendazim_50wp"): ("drop", "Carbendazim 50% WP is registered on cotton for leaf spot only; for wilt only seed treatments are registered."),
    ("cotton_alternaria_leaf_spot", "mancozeb_75wp"): ("drop", "Mancozeb 75% WP is not registered on cotton."),
    ("cotton_alternaria_leaf_spot", "propiconazole_25ec"): ("keep", reg("F", "Cotton", "Alternaria leaf spot", "500 ml", "500", 23),
        {"timing_from": ("cotton_alternaria_leaf_spot", "mancozeb_75wp")}),
    ("cotton_aphid", "flonicamid_50wg"): ("keep", reg("I", "Cotton", "Aphids, jassids, thrips, whiteflies", "150 g", "500", 25), {}),
    ("soybean_frogeye_leaf_spot", "hexaconazole_5ec"): ("swap", "pyraclostrobin_20wg",
        reg("F", "Soybean", "Frog eye leaf spot (Cercospora)", "375–500 g", "500", 26),
        {"dose_per_litre": 0.8, "dose_unit": "g", "water_l_per_acre": 200}),
    ("soybean_septoria_brown_spot", "carbendazim_50wp"): ("drop", "Carbendazim 50% WP is not registered on soybean."),
    ("maize_gray_leaf_spot", "propiconazole_25ec"): ("drop", "Propiconazole 25% EC is not registered on maize."),
    ("maize_gray_leaf_spot", "mancozeb_75wp"): ("drop", "Mancozeb 75% WP is registered on maize for leaf blight and downy mildew, not gray leaf spot."),
    ("rice_hispa", "chlorpyrifos_20ec"): ("keep", reg("I", "Paddy (Rice)", "Hispa", "1250 ml", "500–1000", None), {}),
    ("rice_bacterial_leaf_streak", "copper_oxychloride_50wp"): ("drop", "Copper oxychloride 50% WP is not registered on rice; no spray is registered for bacterial leaf streak."),
    ("rice_downy_mildew", "metalaxyl_mancozeb_72wp"): ("drop", "Metalaxyl 8% + Mancozeb 64% WP is not registered on rice."),
    ("soybean_target_spot", "propiconazole_25ec"): ("drop", "Propiconazole 25% EC is registered on soybean for rust only."),
    ("soybean_cercospora_leaf_blight", "hexaconazole_5ec"): ("swap", "azoxystrobin_mancozeb_wg",
        reg("F", "Soybean", "Cercospora leaf spot, Myrothecium leaf spot", "1500 g", "500", 30),
        {"dose_per_litre": 3.0, "dose_unit": "g", "water_l_per_acre": 200}),
    ("soybean_downy_mildew", "metalaxyl_mancozeb_72wp"): ("drop", "Metalaxyl 8% + Mancozeb 64% WP is not registered on soybean."),
    ("soybean_bacterial_blight", "copper_oxychloride_50wp"): ("drop", "Copper oxychloride 50% WP is not registered on soybean."),
}


# Registered uses added as rungs, each the last of its ladder: target ->
# [(ingredient, registration, rung fields)]. Found on 18 Nov 2026 by reading
# the seed-treatment rows as well as the sprays, for problems that had no
# chemical rung; and on 3 Dec 2026, for the rungs a generic register row could
# not carry (pink bollworm, maize leaf blights) and the pests that had one
# chemical and a card saying never to repeat it.
SEED_TIMING = {
    "en": "Treat next season's seed just before sowing, and dry it in the shade.",
    "hi": "अगले मौसम के बीज का बुवाई से ठीक पहले उपचार करें, और छाया में सुखाएँ।",
    "mr": "पुढील हंगामातील बियाण्यावर पेरणीपूर्वी लगेच प्रक्रिया करा, आणि सावलीत वाळवा.",
}
# Said so it reads the same whichever of the two comes first: the card lists
# the less hazardous product first (app.engine.advisory), not the older one.
SECOND_SPRAY = {
    "en": "Only after the threshold is crossed. If a second spray is needed, use the other product here, not the same one again.",
    "hi": "केवल सीमा पार होने के बाद। अगर दूसरा छिड़काव ज़रूरी हो, तो यहाँ दिया दूसरा उत्पाद लें, वही दोबारा नहीं।",
    "mr": "फक्त मर्यादा ओलांडल्यानंतर. दुसरी फवारणी लागल्यास इथले दुसरे उत्पादन वापरा, तेच पुन्हा नाही.",
}

LEAF_BLIGHT_MEFENTRI = ("mefentrifluconazole_pyraclostrobin_sc",
    reg("F", "Corn", "Northern leaf blight (turcicum), southern leaf blight (maydis)", "400–500 ml", "500", 48),
    {"dose_per_litre": 1.0, "dose_unit": "ml", "water_l_per_acre": 200, "timing": {
        "en": "At the first spots; repeat once after 10 to 14 days if the weather stays wet.",
        "hi": "पहले धब्बे दिखते ही; मौसम नम रहे तो 10 से 14 दिन बाद एक बार दोहराएँ।",
        "mr": "पहिले ठिपके दिसताच; हवामान ओलसर राहिल्यास 10 ते 14 दिवसांनी एकदा पुन्हा फवारा.",
    }})
ADD = {
    "cotton_wilt": [("sedaxane_fludioxonil_thiamethoxam_fs",
        reg("F", "Cotton", "Fungal wilt, root rot", "4.0 ml per kg seed (seed treatment)", "10 ml per kg seed", None),
        {"use": "seed", "per_kg_seed": {"amount": 4.0, "unit": "ml", "water_ml": 10}, "timing": SEED_TIMING})],
    "cotton_bacterial_blight": [("carboxin_75wp",
        reg("F", "Cotton", "Angular leaf spot (bacterial blight)", "2–2.5 g per kg seed (seed treatment)", "N/A", None),
        {"use": "seed", "per_kg_seed": {"amount": 2.5, "unit": "g"}, "timing": {
            "en": "A one-time treatment of next season's seed before sowing.",
            "hi": "अगले मौसम के बीज का बुवाई से पहले एक बार उपचार।",
            "mr": "पुढील हंगामातील बियाण्यावर पेरणीपूर्वी एकदाच प्रक्रिया.",
        }})],
    "soybean_target_spot": [("mefentrifluconazole_pyraclostrobin_sc",
        reg("F", "Soybean", "Frog eye leaf spot and target leaf spot", "400–500 ml", "500", 24),
        {"dose_per_litre": 1.0, "dose_unit": "ml", "water_l_per_acre": 200, "timing": {
            "en": "Spray when the first spots with rings appear on the lower leaves.",
            "hi": "निचली पत्तियों पर छल्लेदार धब्बे पहली बार दिखें तब छिड़कें।",
            "mr": "खालच्या पानांवर वर्तुळाकार ठिपके पहिल्यांदा दिसताच फवारा.",
        }})],
    # The list gives 0.5 + 0.4 g a.i. and 20.0 of formulation without saying per
    # how much seed, so no dose is written here: the label carries it.
    "maize_banded_leaf_sheath_blight": [("ipconazole_metalaxyl_me",
        reg("F", "Maize", "Maydis leaf blight, Fusarium stalk rot, banded leaf & sheath blight, downy mildew",
            "seed treatment; the list does not state the seed quantity, see the label", "NA", None),
        {"use": "seed", "dose_basis": {
            "en": "Seed treatment: use the dose printed on the product label.",
            "hi": "बीज उपचार: उत्पाद के लेबल पर छपी मात्रा का इस्तेमाल करें।",
            "mr": "बीजप्रक्रिया: उत्पादनाच्या लेबलवर छापलेले प्रमाण वापरा.",
        }, "timing": SEED_TIMING})],
    "maize_fall_armyworm": [("spinetoram_11_7sc", *SPINETORAM_FAW)],
    # Spinetoram 11.70% SC: Cotton, "Thrips, tobacco caterpillar, spotted boll
    # worm, pink boll worm", pink boll worm 450 ml/ha, 30 days. Cypermethrin 10%
    # EC: Cotton, "Spotted bollworm, American bollworm, Pink bollworm",
    # 550–760 ml/ha, 7 days. Cypermethrin is a pyrethroid, so the card's own
    # rule (none before 90 days) is its timing.
    "cotton_pink_bollworm": [
        ("spinetoram_11_7sc",
         reg("I", "Cotton", "Thrips, tobacco caterpillar, spotted boll worm, pink boll worm", "450 ml", "500–1000", 30),
         {"dose_per_litre": 0.9, "dose_unit": "ml", "water_l_per_acre": 200, "timing": {
             "en": "Only after the threshold is crossed (10% of green bolls with larvae, or 8 moths a trap a night for 3 nights).",
             "hi": "केवल सीमा पार होने के बाद (10% हरे टिंडों में सुंडी, या लगातार 3 रात प्रति ट्रैप प्रति रात 8 पतंगे)।",
             "mr": "फक्त मर्यादा ओलांडल्यानंतर (10% हिरव्या बोंडांत अळी, किंवा सलग 3 रात्री प्रति सापळा प्रति रात्र 8 पतंग).",
         }}),
        ("cypermethrin_10ec",
         reg("I", "Cotton", "Spotted bollworm, American bollworm, Pink bollworm", "550–760 ml", "150–1000", 7),
         {"dose_per_litre": 1.3, "dose_unit": "ml", "water_l_per_acre": 200, "timing": {
             "en": "Only after 90 days from sowing, and only if the threshold is crossed again: a pyrethroid any earlier brings the whitefly back.",
             "hi": "केवल बुवाई के 90 दिन बाद, और तभी जब सीमा फिर पार हो: इससे पहले पायरेथ्रॉइड डालने से सफेद मक्खी फिर बढ़ती है।",
             "mr": "फक्त पेरणीनंतर 90 दिवसांनी, आणि मर्यादा पुन्हा ओलांडली तरच: त्याआधी पायरेथ्रॉइड फवारल्यास पांढरी माशी पुन्हा वाढते.",
         }}),
    ],
    "maize_turcicum_leaf_blight": [LEAF_BLIGHT_MEFENTRI],
    # Hexaconazole 4% + Zineb 68% WP: Maize, "Maydis leaf blight and Turcicum
    # blight", 1250 g/ha in 500 L, 43 days.
    "maize_maydis_leaf_blight": [
        LEAF_BLIGHT_MEFENTRI,
        ("hexaconazole_zineb_wp",
         reg("F", "Maize", "Maydis leaf blight and turcicum blight", "1250 g", "500", 43),
         {"dose_per_litre": 2.5, "dose_unit": "g", "water_l_per_acre": 200, "timing": {
             "en": "At the first spots. If a second spray is needed, use the other product here, not the same fungicide again.",
             "hi": "पहले धब्बे दिखते ही। अगर दूसरा छिड़काव ज़रूरी हो, तो यहाँ दिया दूसरा उत्पाद लें, वही फफूँदनाशक दोबारा नहीं।",
             "mr": "पहिले ठिपके दिसताच. दुसरी फवारणी लागल्यास इथले दुसरे उत्पादन वापरा, तेच बुरशीनाशक पुन्हा नाही.",
         }}),
    ],
    # Flonicamid 50% WG: Soybean, "Aphids, Jassids, White fly (Bemisia
    # tabaci)", 200 g/ha in 500 L, 35 days: neither a pyrethroid nor a
    # neonicotinoid. Thiamethoxam 30% FS: Soybean, "Stem fly, girdle beetle,
    # whitefly", 6 ml per kg of seed: it keeps whitefly off the young crop,
    # when the virus does most harm.
    "soybean_yellow_mosaic": [
        ("flonicamid_50wg",
         reg("I", "Soybean", "Aphids, jassids, whitefly (the yellow mosaic vector)", "200 g", "500", 35),
         {"dose_per_litre": 0.4, "dose_unit": "g", "water_l_per_acre": 200, "timing": {
             "en": "Against the whiteflies that spread it only, when whiteflies are seen on the leaf undersides.",
             "hi": "केवल इसे फैलाने वाली सफेद मक्खी के विरुद्ध, जब पत्तियों के नीचे सफेद मक्खियाँ दिखें।",
             "mr": "फक्त हा रोग पसरवणाऱ्या पांढऱ्या माशीविरुद्ध, पानांच्या खालच्या बाजूला पांढऱ्या माश्या दिसल्यावर.",
         }}),
        ("thiamethoxam_30fs",
         reg("I", "Soybean", "Stem fly, girdle beetle, whitefly (seed treatment)", "6 ml per kg seed (seed treatment)",
             "6–8 ml per kg seed", None),
         {"use": "seed", "per_kg_seed": {"amount": 6, "unit": "ml"}, "timing": SEED_TIMING}),
    ],
    # Spinetoram 11.70% SC on rice: yellow stem borer 350–375 ml/ha, leaf
    # folder 250 ml/ha, both in 500 L, 20 days; on soybean, tobacco caterpillar
    # 450 ml/ha in 500–625 L, 30 days. Diafenthiuron 50% WP on cotton:
    # "Whiteflies, aphids, thrips, jassids", 600 g/ha, 21 days.
    "rice_leaf_folder": [("spinetoram_11_7sc",
        reg("I", "Rice", "Yellow stem borer, leaf folder", "250 ml", "500", 20),
        {"dose_per_litre": 0.5, "dose_unit": "ml", "water_l_per_acre": 200, "timing": SECOND_SPRAY})],
    "rice_yellow_stem_borer": [("spinetoram_11_7sc",
        reg("I", "Rice", "Yellow stem borer, leaf folder", "350–375 ml", "500", 20),
        {"dose_per_litre": 0.75, "dose_unit": "ml", "water_l_per_acre": 200, "timing": SECOND_SPRAY})],
    "soybean_tobacco_caterpillar": [("spinetoram_11_7sc",
        reg("I", "Soybean", "Tobacco caterpillar", "450 ml", "500–625", 30),
        {"dose_per_litre": 0.9, "dose_unit": "ml", "water_l_per_acre": 200, "timing": SECOND_SPRAY})],
    "cotton_jassid": [("diafenthiuron_50wp",
        reg("I", "Cotton", "Whiteflies, aphids, thrips, jassids", "600 g", "500–1000", 21),
        {"dose_per_litre": 1.2, "dose_unit": "g", "water_l_per_acre": 200, "timing": SECOND_SPRAY})],
    # Thiamethoxam 25% WG: Rice (Paddy), "Stem borer, gall midge, leaf folder,
    # ...", 100 g/ha in 500–750 L, 14 days. Spinetoram is registered on rice
    # for the yellow stem borer only.
    "rice_white_stem_borer": [("thiamethoxam_25wg",
        reg("I", "Rice (Paddy)", "Stem borer, gall midge, leaf folder, planthoppers, green leaf hopper, thrips", "100 g", "500–750", 14),
        {"dose_per_litre": 0.2, "dose_unit": "g", "water_l_per_acre": 200, "timing": SECOND_SPRAY})],
    # The seven inspection-tier problems added on 3 Dec 2026 (F26): each on
    # the register row that names it.
    "rice_gall_midge": [
        ("thiamethoxam_25wg",
         reg("I", "Rice (Paddy)", "Stem borer, gall midge, leaf folder, planthoppers, green leaf hopper, thrips", "100 g", "500–750", 14),
         {"dose_per_litre": 0.2, "dose_unit": "g", "water_l_per_acre": 200, "timing": {
             "en": "Only when silver shoots reach 1 gall per square metre or 10% of tillers. If a second spray is needed, use the other product here, not the same one again.",
             "hi": "केवल तब, जब सिल्वर शूट प्रति वर्ग मीटर 1 गॉल या 10% कल्लों तक पहुँचें। अगर दूसरा छिड़काव ज़रूरी हो, तो यहाँ दिया दूसरा उत्पाद लें, वही दोबारा नहीं।",
             "mr": "फक्त सिल्व्हर शूट प्रति चौरस मीटर 1 गाठ किंवा 10% फुटव्यांपर्यंत पोहोचल्यावर. दुसरी फवारणी लागल्यास इथले दुसरे उत्पादन वापरा, तेच पुन्हा नाही.",
         }}),
        ("chlorpyrifos_20ec",
         reg("I", "Paddy (Rice)", "Gall midge, stem borer, whorl maggot", "1250 ml", "500–1000", None),
         {"dose_per_litre": 2.5, "dose_unit": "ml", "water_l_per_acre": 200, "timing": SECOND_SPRAY}),
    ],
    "cotton_thrips": [
        ("flonicamid_50wg",
         reg("I", "Cotton", "Aphids, jassids, thrips & whiteflies", "150 g", "500", 25),
         {"dose_per_litre": 0.3, "dose_unit": "g", "water_l_per_acre": 200, "timing": SECOND_SPRAY}),
        ("spinetoram_11_7sc",
         reg("I", "Cotton", "Thrips", "420 ml", "500–1000", 30),
         {"dose_per_litre": 0.85, "dose_unit": "ml", "water_l_per_acre": 200, "timing": SECOND_SPRAY}),
    ],
    # Sulfoxaflor 21.8% SC: Cotton, "Cotton mealy bug (Phenococcus spp.)",
    # 375 ml/ha in 500 L; the cotton rows give no waiting period.
    "cotton_mealybug": [("sulfoxaflor_21_8sc",
        reg("I", "Cotton", "Jassids, aphid, whitefly, cotton mealy bug (Phenacoccus)", "375 ml", "500", None),
        {"dose_per_litre": 0.75, "dose_unit": "ml", "water_l_per_acre": 200, "timing": {
            "en": "Only when more than 40 plants an acre have a stem fully covered; spray the colonies on the stems and branches, and the border weeds next to them.",
            "hi": "केवल तब, जब प्रति एकड़ 40 से ज़्यादा पौधों का एक तना पूरा ढका हो; तनों और शाखाओं पर झुंडों पर, और उनके पास मेड़ के खरपतवारों पर छिड़कें।",
            "mr": "फक्त एकरी 40 पेक्षा जास्त झाडांचे एक खोड पूर्ण झाकलेले असल्यास; खोड व फांद्यांवरील वसाहतींवर, आणि शेजारच्या बांधावरील तणांवर फवारा.",
        }})],
    "cotton_grey_mildew": [("mefentrifluconazole_pyraclostrobin_sc",
        reg("F", "Cotton", "Grey mildew", "400–500 ml", "500", 38),
        {"dose_per_litre": 1.0, "dose_unit": "ml", "water_l_per_acre": 200, "timing": {
            "en": "At the first spots on the lower leaves; cover the undersides of the leaves.",
            "hi": "निचली पत्तियों पर पहले धब्बे दिखते ही; पत्तियों की निचली सतह अच्छी तरह भिगोएँ।",
            "mr": "खालच्या पानांवर पहिले ठिपके दिसताच; पानांची खालची बाजू नीट भिजवा.",
        }})],
    # Chlorantraniliprole 18.5% SC: Soybean, "Girdle beetle, tobacco
    # caterpillar, green semilooper, stem fly", 150 ml/ha, 22 days.
    # Thiamethoxam 30% FS: Soybean, "Stem fly, girdle beetle, whitefly", 6 ml
    # per kg of seed.
    "soybean_stem_fly": [
        ("chlorantraniliprole_18_5sc",
         reg("I", "Soybean", "Girdle beetle, tobacco caterpillar, green semilooper, stem fly", "150 ml", "500–750", 22),
         {"dose_per_litre": 0.3, "dose_unit": "ml", "water_l_per_acre": 200, "timing": {
             "en": "10 to 15 days after the seed comes up, where stem fly killed seedlings last year.",
             "hi": "बीज उगने के 10 से 15 दिन बाद, जहाँ पिछले साल तना मक्खी ने पौधे मारे थे।",
             "mr": "बी उगवल्यानंतर 10 ते 15 दिवसांनी, जिथे मागील वर्षी खोडमाशीने रोपे मेली होती.",
         }}),
        ("thiamethoxam_30fs",
         reg("I", "Soybean", "Stem fly, girdle beetle, whitefly (seed treatment)", "6 ml per kg seed (seed treatment)",
             "6–8 ml per kg seed", None),
         {"use": "seed", "per_kg_seed": {"amount": 6, "unit": "ml"}, "timing": SEED_TIMING}),
    ],
    # Tebuconazole 25.9% EC: Soybean, "Anthracnose (pod blight)", 625 ml/ha in
    # 500 L, 14 days.
    "soybean_anthracnose": [("tebuconazole_25_9ec",
        reg("F", "Soybean", "Anthracnose (pod blight)", "625 ml", "500", 14),
        {"dose_per_litre": 1.25, "dose_unit": "ml", "water_l_per_acre": 200, "timing": {
            "en": "At the first spots on the stems or pods, from pod formation.",
            "hi": "फली बनने के समय से, तनों या फलियों पर पहले धब्बे दिखते ही।",
            "mr": "शेंगा लागल्यापासून, खोडांवर किंवा शेंगांवर पहिले ठिपके दिसताच.",
        }})],
    "soybean_charcoal_rot": [("ipconazole_metalaxyl_me",
        reg("F", "Soybean", "Root rot, collar rot & charcoal rot (seed treatment)",
            "seed treatment; the list does not state the seed quantity, see the label", "NA", None),
        {"use": "seed", "dose_basis": {
            "en": "Seed treatment: use the dose printed on the product label.",
            "hi": "बीज उपचार: उत्पाद के लेबल पर छपी मात्रा का इस्तेमाल करें।",
            "mr": "बीजप्रक्रिया: उत्पादनाच्या लेबलवर छापलेले प्रमाण वापरा.",
        }, "timing": SEED_TIMING})],
    "cotton_aphid": [("diafenthiuron_50wp",
        reg("I", "Cotton", "Whiteflies, aphids, thrips, jassids", "600 g", "500–1000", 21),
        {"dose_per_litre": 1.2, "dose_unit": "g", "water_l_per_acre": 200, "timing": SECOND_SPRAY})],
}


# A pest left with one chemical spray when the register carries others, and
# why. Its card says never to repeat the same insecticide back to back, so one
# product is a gap unless there is a reason (backend/tests/test_kb_generators.py).
ONE_CHEMICAL_WHY = {
    "maize_stem_borer": "The register's other products for maize stem borer are chlorantraniliprole again, as granules "
                        "(the same insecticide), and thiamethoxam + lambda-cyhalothrin, whose pyrethroid also kills the "
                        "Trichogramma this card releases against the borer.",
    "soybean_stem_fly": "The register's other spray for soybean stem fly among our products is thiamethoxam + "
                        "lambda-cyhalothrin, half of it a pyrethroid, after which soybean whitefly (the yellow mosaic "
                        "vector) resurges; the thiamethoxam seed treatment is the card's second line.",
}


def fetch() -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    for local, remote in LISTS.values():
        subprocess.run(["curl", "-sfL", "--max-time", "120", "-A", "Mozilla/5.0", "-o", str(RAW / local),
                        "https://ppqs.gov.in/sites/default/files/" + remote], check=True, timeout=180)


def main() -> None:
    if "--fetch" in sys.argv:
        fetch()
    adv = json.loads((KB / "advisories.json").read_text())
    pest = json.loads((KB / "pesticides.json").read_text())
    for pid, entry in NEW_PESTICIDES.items():
        pest.setdefault(pid, entry)

    # Timing sentences other rungs borrow, read before anything changes.
    timings = {(t, r["ingredient"]): r.get("timing") for t, a in adv.items() if not t.startswith("_")
               for r in a.get("ladder", []) if r.get("tier") == "chemical"}
    seen, counts = set(), {"verified": 0, "swapped": 0, "dropped": 0}
    for t, a in adv.items():
        if t.startswith("_"):
            continue
        ladder = []
        for r in a["ladder"]:
            if r.get("tier") != "chemical":
                ladder.append(r)
                continue
            key = (t, r["ingredient"])
            if key not in D:
                if r.get("verified") and r.get("registration"):
                    ladder.append(r)   # already checked on an earlier run
                    continue
                raise SystemExit(f"no decision for {key}")
            seen.add(key)
            d = D[key]
            if d[0] == "drop":
                counts["dropped"] += 1
                continue
            if d[0] == "swap":
                _, new, registration, changes = d
                r = {**r, "ingredient": new}
                counts["swapped"] += 1
            else:
                _, registration, changes = d
            changes = dict(changes)
            borrow = changes.pop("timing_from", None)
            if borrow and borrow in timings:  # on a re-run the rung lent from is gone; its timing already moved
                r["timing"] = timings[borrow]
            for k, v in changes.items():
                if v is None:
                    r.pop(k, None)
                else:
                    r[k] = v
            r["verified"] = True
            r["registration"] = registration
            counts["verified"] += 1
            ladder.append(r)
        a["ladder"] = ladder
    for t, rungs in ADD.items():
        ladder = adv[t]["ladder"]
        for ingredient, registration, fields in rungs:
            if any(r.get("ingredient") == ingredient for r in ladder):
                continue
            ladder.append({"tier": "chemical", "ingredient": ingredient, **fields,
                           "verified": True, "registration": registration})
            counts["added"] = counts.get("added", 0) + 1
    for t, a in adv.items():
        if not t.startswith("_"):
            a.pop("one_chemical_why", None)
    for t, why in ONE_CHEMICAL_WHY.items():
        adv[t]["one_chemical_why"] = why
    missing = set(D) - seen
    if missing and not all(adv.get(t) for t, _ in missing):
        raise SystemExit(f"decisions for rungs that no longer exist: {sorted(missing)}")
    # Each generator writes its own paragraph under its own key. They once all
    # rewrote one shared _note by splitting it on each other's wording, and a
    # second run appended this paragraph twice.
    adv.setdefault("_provenance", {})["verify_doses"] = (
        "Every chemical rung is checked against the CIB&RC Major Uses of Pesticides lists "
        "(data/verify_doses.py): 'registration' records the row it rests on — crop, pest, formulation "
        "per hectare, water per hectare, waiting period — and a rung whose product is not registered for "
        "that crop and pest is not here. Doses are per litre of water at the registered water volume; the "
        "printed label stays the authority on dose.")
    (KB / "advisories.json").write_text(json.dumps(adv, indent=1, ensure_ascii=False) + "\n")
    # pesticides.json keeps one product to a line, as it is written by hand.
    (KB / "pesticides.json").write_text(
        "{\n" + ",\n".join(f"  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}" for k, v in pest.items()) + "\n}\n")
    print(counts)


if __name__ == "__main__":
    main()
