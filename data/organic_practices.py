# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Organic steps for the problems whose advisories had too few: sourced field
practices and natural control, written into the advisories' ladders.

Every disease and pest the app advises on has to give the farmer an organic
route as well as a chemical one. Where the advice was one field step and
nothing else (false smut was one: gather the smut balls and bury them), these
add what the government IPM packages and IRRI recommend for that problem —
seed treatments, named resistant varieties, water and nitrogen management,
natural enemies, trap crops. Nothing is added that a source does not name for
that problem, and each step carries its source.

  NCIPM & DPPQS, Integrated Pest Management Packages for Rice, Maize and Soybean
      (niphm.gov.in/IPMPackages/; raw copies in data/raw/ipm/): resistant and
      tolerant varieties by disease, seed treatment with Trichoderma or
      Pseudomonas for seed-borne disease, Trichoderma harzianum seed treatment
      for banded leaf and sheath blight, dhaincha as a trap crop for girdle
      beetle, conservation of natural enemies.
  IRRI Rice Knowledge Bank, False smut: alternate wetting and drying, moderate
      nitrogen, field sanitation, hot-water seed treatment at 52 °C for 10 min.
  PAU Ludhiana, Package of Practices for Crops of Punjab, Kharif 2026 (raw copy
      in data/raw/organic/pp_kharif.pdf): Trichogramma cards for rice stem
      borers and leaf folder (organic farming chapter) and for maize borer, the
      rope for leaf folder, tapping the plants to count planthoppers, clipping
      hispa-infested seedling tips, borer-stubble destruction in maize, timely
      and even sowing against fall armyworm, and the pheromone traps for pink
      and American bollworm.

Each step says who stands behind it (`backing`): "recommended" when the source
is ICAR, an agricultural university or the government IPM packages ICAR's NCIPM
writes with DPPQS. IRRI is none of these, so its steps carry no level.

Where a PAU step gives numbers for something a hand-written step already said
without a source (a Trichogramma release, a pheromone trap), the hand-written
step is taken out (SUPERSEDED) so the farmer does not read two doses for one
thing.

Re-runnable: the steps it added before are taken out and written again.

    .venv/bin/python data/organic_practices.py   -> backend/kb/advisories.json
"""

from __future__ import annotations

import json
from pathlib import Path

KB = Path(__file__).resolve().parents[1] / "backend" / "kb"
TAG = "organic_practices"

RICE = "NCIPM & DPPQS, Integrated Pest Management Package for Rice"
MAIZE = "NCIPM & DPPQS, Integrated Pest Management Package for Maize"
SOY = "NCIPM & DPPQS, Integrated Pest Management Package for Soybean"
COTTON = "NCIPM & DPPQS, Integrated Pest Management Package for Cotton"
IRRI = "IRRI Rice Knowledge Bank, False smut"
PAU = "PAU Ludhiana, Package of Practices for Crops of Punjab, Kharif 2026"
PAU_ORGANIC = f"{PAU} (organic farming chapter)"

TRICHO_RICE = {
    "en": "From 30 days after transplanting, staple Trichogramma egg cards: two cards each of T. japonicum and T. chilonis per acre, 5 to 6 times, a week apart. Cut each card into 20 strips and staple them under the leaves at 40 spots across the acre, in the evening.",
    "hi": "रोपाई के 30 दिन बाद से ट्राइकोग्रामा अंडा कार्ड लगाएँ: प्रति एकड़ टी. जैपोनिकम और टी. चिलोनिस के दो-दो कार्ड, एक-एक हफ़्ते के अंतर पर 5 से 6 बार। हर कार्ड को 20 पट्टियों में काटें और शाम को एकड़ भर में 40 जगह पत्तियों के नीचे स्टेपल करें।",
    "mr": "पुनर्लागवडीनंतर 30 दिवसांपासून ट्रायकोग्रामाच्या अंड्यांची कार्डे लावा: एकरी टी. जॅपोनिकम आणि टी. चिलोनिसची प्रत्येकी दोन कार्डे, आठवड्याच्या अंतराने 5 ते 6 वेळा. प्रत्येक कार्डाच्या 20 पट्ट्या कापा आणि संध्याकाळी एकरभर 40 ठिकाणी पानांच्या खाली स्टेपल करा.",
}

# Hand-written steps a sourced step below replaces, by their English text.
SUPERSEDED = {
    "rice_yellow_stem_borer": ["Release Trichogramma japonicum at 50,000 per hectare when moths are seen in traps."],
    "rice_white_stem_borer": ["Release Trichogramma japonicum at 50,000 per hectare when moths are seen in traps."],
    "rice_leaf_folder": [
        "Release the egg parasitoid Trichogramma chilonis (cards at 50,000 per hectare), weekly for 4–6 weeks.",
        "Avoid excess nitrogen; drag a rope across the crop to shake the larvae out of the folds.",
    ],
    "maize_stem_borer": ["Release Trichogramma chilonis cards (about 1 lakh per hectare) from 10 days after sowing."],
    "cotton_pink_bollworm": [
        "Install pheromone traps at 5 per hectare from 45 days after sowing to watch moth numbers.",
        "Release Trichogramma bactrae egg parasitoids at 1.5 lakh per hectare; use pheromone-based mating disruption where available.",
    ],
    # The hand-written biological steps (3 Dec 2026). 31 of 38 had no source,
    # several named a product and dose the same card's registered organic
    # option contradicted (Pseudomonas 1% WP at 10 g a litre for blast, where
    # the registered product is 0.5% WP), and several named a use the register
    # does not carry, so the spray check said "do not spray" to the card's own
    # advice (Metarhizium on maize fall armyworm, Trichoderma on maize leaf
    # blight). Each is taken out: where a registered organic product covers it,
    # that product's row is what the farmer reads; where an IPM package names a
    # step, the sourced step below replaces it; where neither does, nothing.
    "rice_blast": ["Spray Pseudomonas fluorescens 1% WP at 10 g per litre at first symptoms."],
    "rice_brown_spot": ["Next season, coat the seed with Trichoderma viride at 4 g per kg or Pseudomonas fluorescens at 10 g per kg."],
    "rice_bacterial_leaf_blight": ["Spray Pseudomonas fluorescens 1% WP at 10 g per litre to slow the spread."],
    "rice_sheath_blight": ["Mix Pseudomonas fluorescens or Trichoderma into the soil, and spray at 10 g per litre."],
    "rice_brown_planthopper": ["Protect spiders, mirid bugs and water striders — avoid broad-spectrum sprays early in the season."],
    "rice_skipper": ["Protect natural enemies: avoid broad-spectrum sprays early in the season."],
    "rice_hispa": ["Leave the natural enemies alone — small wasps parasitise the eggs and grubs, and a reduviid bug eats the adults."],
    "rice_bacterial_leaf_streak": ["Next season, coat the seed with Pseudomonas fluorescens at 10 g per kg and soak-dry before sowing."],
    "rice_bacterial_panicle_blight": ["Next season, coat the seed with Pseudomonas fluorescens at 10 g per kg; there is no proven spray once panicles are hit."],
    "rice_downy_mildew": ["Next season, coat the seed with Trichoderma viride at 4 g per kg and raise the nursery on a well-drained bed."],
    "maize_turcicum_leaf_blight": ["Spray Trichoderma harzianum at 5 g per litre at first lesions."],
    "maize_gray_leaf_spot": ["Spray Trichoderma harzianum at 5 g per litre at the first spots."],
    "maize_banded_leaf_sheath_blight": ["Mix Pseudomonas fluorescens or Trichoderma into the soil at sowing next season."],
    "maize_fall_armyworm": ["Spray Metarhizium anisopliae at 5 g per litre, or neem (azadirachtin 1500 ppm) at 5 ml per litre, into the whorl."],
    "maize_aphid": ["Spray neem oil at 5 ml per litre on heavy colonies; conserve ladybird beetles."],
    "cotton_american_bollworm": ["Spray HaNPV at 250 larval equivalents per hectare in the evening, or neem seed kernel extract 5%."],
    "cotton_whitefly": ["Spray neem oil at 5 ml per litre, or Lecanicillium lecanii at 5 g per litre in humid weather."],
    "cotton_jassid": ["Spray neem oil at 5 ml per litre; conserve lacewings and ladybird beetles."],
    "cotton_aphid": ["Spray neem seed kernel extract 5% or Lecanicillium lecanii at 5 g per litre."],
    "cotton_leaf_curl": ["Spray neem oil 1500 ppm at 5 ml per litre against whitefly."],
    "cotton_bacterial_blight": ["Spray Pseudomonas fluorescens at 5 g per litre at the first spots."],
    "cotton_wilt": ["Drench the soil around nearby plants with Trichoderma viride at 5 g per litre; treat next season's seed with 4 g per kg."],
    "cotton_alternaria_leaf_spot": ["Spray Pseudomonas fluorescens at 5 g per litre when the first spots appear."],
    "soybean_tobacco_caterpillar": ["Spray SlNPV at 250 larval equivalents per hectare or Bacillus thuringiensis in the evening."],
    "soybean_frogeye_leaf_spot": ["Treat next season's seed with Trichoderma viride at 5 g per kg."],
    "soybean_septoria_brown_spot": ["Coat the seed with Trichoderma viride at 5 g per kg before sowing."],
    "soybean_target_spot": ["Treat next season's seed with Trichoderma viride at 5 g per kg."],
    "soybean_cercospora_leaf_blight": ["Treat next season's seed with Trichoderma viride at 5 g per kg."],
    "soybean_downy_mildew": ["Treat next season's seed with Trichoderma viride at 5 g per kg."],
    "soybean_bacterial_blight": ["Treat next season's seed with Pseudomonas fluorescens at 10 g per kg."],
}

# A biological step that names a bio-pesticide says which product (its
# pesticides.json id) and how it is used, so the spray check can answer about
# it: a seed treatment is not a spray on the standing crop.
SEED_TRICHO_PSEUDO = {"use": "seed", "ingredients": ["trichoderma_viride_1wp", "pseudomonas_0_5wp"]}
SEED_PSEUDO = {"use": "seed", "ingredients": ["pseudomonas_0_5wp"]}

RICE_SEED = {
    "en": "Next season, coat the seed with Trichoderma or Pseudomonas fluorescens at 10 g per kg of seed.",
    "hi": "अगले मौसम में बीज पर प्रति किलो बीज 10 ग्राम ट्राइकोडर्मा या स्यूडोमोनास फ्लोरेसेंस लगाएँ।",
    "mr": "पुढील हंगामात प्रति किलो बियाण्यास 10 ग्रॅम ट्रायकोडर्मा किंवा स्युडोमोनास फ्लुरोसन्स चोळा.",
}
SOY_SEED = {
    "en": "Next season, treat the seed with Trichoderma viride at 5 g per kg of seed before sowing. If you buy it, check that the label names soybean.",
    "hi": "अगले मौसम में बुवाई से पहले प्रति किलो बीज 5 ग्राम ट्राइकोडर्मा विरिडी से बीज उपचार करें। खरीदें तो देखें कि लेबल पर सोयाबीन लिखा हो।",
    "mr": "पुढील हंगामात पेरणीपूर्वी प्रति किलो बियाण्यास 5 ग्रॅम ट्रायकोडर्मा व्हिरिडी लावून बीजप्रक्रिया करा. विकत घेतल्यास लेबलवर सोयाबीन लिहिले आहे का ते पाहा.",
}
RICE_ENEMIES = f"{RICE} (conservation of natural enemies)"
COTTON_BORDER = ("biological", {
    "en": "Grow two rows of maize, sorghum or cowpea along the field border: they shelter the lacewings, ladybird beetles, spiders and predatory bugs that eat the pest.",
    "hi": "खेत की मेड़ पर मक्का, ज्वार या लोबिया की दो कतारें लगाएँ: इनमें वे क्राइसोपा, लेडीबर्ड भृंग, मकड़ियाँ और शिकारी बग पलते हैं जो इस कीट को खाते हैं।",
    "mr": "शेताच्या बांधावर मका, ज्वारी किंवा चवळीच्या दोन ओळी लावा: त्यात या किडीला खाणारे क्रायसोपा, लेडीबर्ड भुंगे, कोळी आणि भक्षक ढेकूण आसरा घेतात.",
}, f"{COTTON} (conservation of predators)")
SOY_SEED_STEP = ("biological", SOY_SEED, f"{SOY} (seed treatment for seed-borne disease)",
                 {"use": "seed", "ingredients": ["trichoderma_viride_1wp"]})

STEPS: dict[str, list[tuple]] = {
    "rice_false_smut": [
        ("cultural", {
            "en": "Alternate wetting and drying instead of keeping the field flooded, keep nitrogen moderate, and after harvest clear the infected panicles and stubble from the field.",
            "hi": "खेत में लगातार पानी भरा रखने के बजाय बारी-बारी से गीला-सूखा करें, नाइट्रोजन सीमित रखें, और कटाई के बाद संक्रमित बालियाँ और ठूँठ खेत से हटा दें।",
            "mr": "शेतात सतत पाणी साचवण्याऐवजी आलटून-पालटून ओले-कोरडे करा, नत्र मर्यादित ठेवा, आणि कापणीनंतर बाधित लोंब्या व खुंट शेतातून काढून टाका.",
        }, IRRI),
        ("biological", {
            "en": "Next season, soak the seed in hot water at 52 °C for 10 minutes, or coat it with Pseudomonas fluorescens at 10 g per kg of seed.",
            "hi": "अगले मौसम में बीज को 52 °C गर्म पानी में 10 मिनट भिगोएँ, या प्रति किलो बीज 10 ग्राम स्यूडोमोनास फ्लोरेसेंस से उपचारित करें।",
            "mr": "पुढील हंगामात बियाणे 52 °C गरम पाण्यात 10 मिनिटे भिजवा, किंवा प्रति किलो बियाण्यास 10 ग्रॅम स्युडोमोनास फ्लुरोसन्स लावा.",
        }, f"{IRRI}; {RICE} (seed treatment for seed-borne disease)", SEED_PSEUDO),
    ],
    "rice_tungro": [
        ("cultural", {
            "en": "Tolerant varieties named in the national IPM package: Vikramarya, Nidhi, Amulya, Dinesh, Lakshmi and Nalini. Transplant seedlings older than 3 weeks, at the same time as your neighbours.",
            "hi": "राष्ट्रीय IPM पैकेज में बताई गई सहनशील किस्में: विक्रमार्य, निधि, अमूल्य, दिनेश, लक्ष्मी और नलिनी। 3 सप्ताह से पुरानी पौध रोपें, पड़ोसियों के साथ एक ही समय पर।",
            "mr": "राष्ट्रीय IPM पॅकेजमधील सहनशील वाण: विक्रमार्य, निधी, अमूल्य, दिनेश, लक्ष्मी आणि नलिनी. 3 आठवड्यांपेक्षा जुनी रोपे लावा, शेजाऱ्यांसोबत एकाच वेळी.",
        }, RICE),
        ("biological", {
            "en": "Protect the spiders, mirid bugs and other predators that eat the green leafhopper which spreads tungro: no broad-spectrum sprays early in the season.",
            "hi": "टुंग्रो फैलाने वाले हरे फुदके को खाने वाली मकड़ियों, मिरिड बग और दूसरे शिकारी कीटों को बचाएँ: मौसम की शुरुआत में व्यापक असर वाले छिड़काव न करें।",
            "mr": "टुंग्रो पसरवणाऱ्या हिरव्या तुडतुड्याला खाणारे कोळी, मिरिड ढेकूण आणि इतर भक्षक वाचवा: हंगामाच्या सुरुवातीला अनेक प्रकारचे कीटक मारणारी (ब्रॉड-स्पेक्ट्रम) कीटकनाशके फवारू नका.",
        }, RICE),
    ],
    "maize_common_rust": [
        ("cultural", {
            "en": "Resistant hybrids named in the national IPM package: Buland, Sheetal, HHM 1, HHM 2, HQPM 1 and Nithyashree.",
            "hi": "राष्ट्रीय IPM पैकेज में बताए गए प्रतिरोधी संकर: बुलंद, शीतल, HHM 1, HHM 2, HQPM 1 और नित्यश्री।",
            "mr": "राष्ट्रीय IPM पॅकेजमधील प्रतिकारक संकरित वाण: बुलंद, शीतल, HHM 1, HHM 2, HQPM 1 आणि नित्यश्री.",
        }, MAIZE),
    ],
    "maize_maydis_leaf_blight": [
        ("cultural", {
            "en": "Resistant varieties named in the national IPM package: HM 10, PAU 352, Malviya Hybrid Makka 2, PEMH 1, PEMH 5, HQPM 1, HQPM 4, HQPM 5, HQPM 7, Shaktiman 3, Shaktiman 4 and HSC 1.",
            "hi": "राष्ट्रीय IPM पैकेज में बताई गई प्रतिरोधी किस्में: HM 10, PAU 352, मालवीय हाइब्रिड मक्का 2, PEMH 1, PEMH 5, HQPM 1, HQPM 4, HQPM 5, HQPM 7, शक्तिमान 3, शक्तिमान 4 और HSC 1।",
            "mr": "राष्ट्रीय IPM पॅकेजमधील प्रतिकारक वाण: HM 10, PAU 352, मालवीय हायब्रिड मका 2, PEMH 1, PEMH 5, HQPM 1, HQPM 4, HQPM 5, HQPM 7, शक्तिमान 3, शक्तिमान 4 आणि HSC 1.",
        }, MAIZE),
    ],
    "maize_downy_mildew": [
        ("cultural", {
            "en": "Sow before the rains set in, and do not sow maize next to sorghum or after it. Resistant varieties in the national IPM package: PEMH 5, Bio 9636, DMH 1, COH(M) 4, COH(M) 5 and Nithyashree.",
            "hi": "बारिश शुरू होने से पहले बुवाई करें, और मक्का को ज्वार के पास या ज्वार के बाद न बोएँ। राष्ट्रीय IPM पैकेज की प्रतिरोधी किस्में: PEMH 5, बायो 9636, DMH 1, COH(M) 4, COH(M) 5 और नित्यश्री।",
            "mr": "पाऊस सुरू होण्यापूर्वी पेरणी करा, आणि मका ज्वारीच्या शेजारी किंवा ज्वारीनंतर पेरू नका. राष्ट्रीय IPM पॅकेजमधील प्रतिकारक वाण: PEMH 5, बायो 9636, DMH 1, COH(M) 4, COH(M) 5 आणि नित्यश्री.",
        }, MAIZE),
    ],
    "maize_banded_leaf_sheath_blight": [
        ("cultural", {
            "en": "Resistant varieties named in the national IPM package: Pratap Kanchan 2, Pratap Makka 3, Pratap Makka 5, Shaktiman 1 and Shaktiman 3.",
            "hi": "राष्ट्रीय IPM पैकेज में बताई गई प्रतिरोधी किस्में: प्रताप कंचन 2, प्रताप मक्का 3, प्रताप मक्का 5, शक्तिमान 1 और शक्तिमान 3।",
            "mr": "राष्ट्रीय IPM पॅकेजमधील प्रतिकारक वाण: प्रताप कांचन 2, प्रताप मका 3, प्रताप मका 5, शक्तिमान 1 आणि शक्तिमान 3.",
        }, MAIZE),
        ("biological", {
            "en": "Next season, coat the seed with Trichoderma harzianum 2% WP at 20 g per kg of seed.",
            "hi": "अगले मौसम में प्रति किलो बीज 20 ग्राम ट्राइकोडर्मा हार्जियानम 2% WP से बीज उपचार करें।",
            "mr": "पुढील हंगामात प्रति किलो बियाण्यास 20 ग्रॅम ट्रायकोडर्मा हर्जियानम 2% WP लावा.",
        }, MAIZE, {"use": "seed", "ingredients": ["trichoderma_harzianum_2wp"]}),
    ],
    "maize_turcicum_leaf_blight": [
        ("cultural", {
            "en": "Resistant varieties named in the national IPM package: PEMH 5, Vivek 21, Vivek 23, Vivek 25 and Pratap Kanchan 2; Nithyashree for Karnataka and Andhra Pradesh.",
            "hi": "राष्ट्रीय IPM पैकेज में बताई गई प्रतिरोधी किस्में: PEMH 5, विवेक 21, विवेक 23, विवेक 25 और प्रताप कंचन 2; कर्नाटक और आंध्र प्रदेश के लिए नित्यश्री।",
            "mr": "राष्ट्रीय IPM पॅकेजमधील प्रतिकारक वाण: PEMH 5, विवेक 21, विवेक 23, विवेक 25 आणि प्रताप कांचन 2; कर्नाटक व आंध्र प्रदेशासाठी नित्यश्री.",
        }, MAIZE),
    ],
    "maize_curvularia_leaf_spot": [
        ("cultural", {
            "en": "Before sowing, plough deep two or three times, 10 to 15 days apart, to bury the old crop debris and weeds; sow certified seed and throw out light, chaffy or damaged seed.",
            "hi": "बुवाई से पहले 10 से 15 दिन के अंतर पर दो-तीन बार गहरी जुताई करें, ताकि पुरानी फसल के अवशेष और खरपतवार दब जाएँ; प्रमाणित बीज बोएँ और हल्के, खोखले या टूटे बीज निकाल दें।",
            "mr": "पेरणीपूर्वी 10 ते 15 दिवसांच्या अंतराने दोन-तीन वेळा खोल नांगरट करा, म्हणजे जुन्या पिकाचे अवशेष व तण गाडले जातील; प्रमाणित बियाणे पेरा आणि हलके, पोचट किंवा तुटलेले बी काढून टाका.",
        }, f"{MAIZE} (cultural practices for diseases)"),
    ],
    "maize_ear_rot": [
        ("cultural", {
            "en": "Do not let the crop go short of water from flowering to grain filling, and do not give high nitrogen with too little potash.",
            "hi": "फूल आने से दाना भरने तक फसल में पानी की कमी न होने दें, और कम पोटाश के साथ ज़्यादा नाइट्रोजन न दें।",
            "mr": "फुलोऱ्यापासून दाणे भरेपर्यंत पिकाला पाण्याचा ताण पडू देऊ नका, आणि कमी पालाशसोबत जास्त नत्र देऊ नका.",
        }, f"{MAIZE} (cultural practices for diseases)"),
    ],
    "rice_yellow_stem_borer": [("biological", TRICHO_RICE, PAU_ORGANIC)],
    "rice_white_stem_borer": [("biological", TRICHO_RICE, PAU_ORGANIC)],
    "rice_leaf_folder": [
        ("cultural", {
            "en": "Do not over-fertilise with nitrogen: heavily fertilised plots draw the moths to lay their eggs.",
            "hi": "नाइट्रोजन खाद ज़्यादा न डालें: ज़्यादा खाद वाले खेत पतंगों को अंडे देने के लिए खींचते हैं।",
            "mr": "नत्र खत जास्त देऊ नका: जास्त खत दिलेली शेते पतंगांना अंडी घालण्यासाठी आकर्षित करतात.",
        }, RICE),
        ("cultural", {
            "en": "Before flowering, with water standing in the field, pass a 20–30 metre coir or jute rope across the top of the crop, forwards and then back, to shake the larvae out of the folds.",
            "hi": "फूल आने से पहले, खेत में पानी भरा रहते हुए, 20–30 मीटर लंबी नारियल या जूट की रस्सी फसल के ऊपर से आगे और फिर पीछे खींचें, ताकि मुड़ी पत्तियों से सुंडियाँ गिर जाएँ।",
            "mr": "फुलोऱ्यापूर्वी, शेतात पाणी साचलेले असताना, 20–30 मीटर लांब काथ्याचा किंवा तागाचा दोर पिकाच्या वरून पुढे आणि मग मागे ओढा, म्हणजे गुंडाळलेल्या पानांतून अळ्या खाली पडतील.",
        }, PAU),
        ("biological", TRICHO_RICE, PAU_ORGANIC),
    ],
    "rice_brown_planthopper": [
        ("cultural", {
            "en": "From a month after transplanting, tilt a few plants every week and tap their base 2 or 3 times. Act when 5 or more hoppers per hill fall onto the water.",
            "hi": "रोपाई के एक महीने बाद से, हर हफ़्ते कुछ पौधों को थोड़ा झुकाकर उनके निचले हिस्से पर 2-3 बार थपथपाएँ। जब प्रति पौधा 5 या ज़्यादा फुदके पानी पर गिरें, तब उपाय करें।",
            "mr": "पुनर्लागवडीनंतर एका महिन्यापासून, दर आठवड्याला काही चुडे थोडे झुकवून त्यांच्या बुडख्यावर 2-3 वेळा हलकेच थाप मारा. प्रति चूड 5 किंवा जास्त तुडतुडे पाण्यावर पडल्यास उपाय करा.",
        }, PAU),
    ],
    "rice_hispa": [
        ("cultural", {
            "en": "If the attack starts in the nursery, clip off and destroy the leaf tips of the affected seedlings before transplanting.",
            "hi": "अगर हमला नर्सरी में शुरू हो, तो रोपाई से पहले प्रभावित पौध की पत्तियों के सिरे काटकर नष्ट करें।",
            "mr": "प्रादुर्भाव रोपवाटिकेतच सुरू झाल्यास, पुनर्लागवडीपूर्वी बाधित रोपांच्या पानांची टोके कापून नष्ट करा.",
        }, PAU),
    ],
    "maize_stem_borer": [
        ("cultural", {
            "en": "After harvest, plough the field and destroy the stubble, stalks and cobs where the borer larvae spend the winter. While hoeing, pull out and destroy badly bored plants.",
            "hi": "कटाई के बाद खेत जोतें और ठूँठ, डंठल और भुट्टे नष्ट करें, जिनमें तना छेदक की सुंडियाँ सर्दी बिताती हैं। निराई-गुड़ाई के समय बुरी तरह छेदे गए पौधे उखाड़कर नष्ट करें।",
            "mr": "काढणीनंतर शेत नांगरा आणि खोडकिडीच्या अळ्या ज्यांत हिवाळा काढतात ते खुंट, धाटे आणि कणसे नष्ट करा. खुरपणी करताना जास्त पोखरलेली झाडे उपटून नष्ट करा.",
        }, PAU),
        ("biological", {
            "en": "Staple Trichogramma chilonis egg cards twice: 40,000 parasitised eggs per acre on the 10-day-old crop, and again 7 days later. Cut the cards into 40 strips and staple them under the central whorl leaves in the evening. Not on rainy days.",
            "hi": "ट्राइकोग्रामा चिलोनिस अंडा कार्ड दो बार लगाएँ: 10 दिन की फसल पर प्रति एकड़ 40,000 परजीवित अंडे, और फिर 7 दिन बाद। कार्डों को 40 पट्टियों में काटें और शाम को बीच की गोभ की पत्तियों के नीचे स्टेपल करें। बारिश वाले दिन नहीं।",
            "mr": "ट्रायकोग्रामा चिलोनिसच्या अंड्यांची कार्डे दोनदा लावा: 10 दिवसांच्या पिकावर एकरी 40,000 परोपजीवीग्रस्त अंडी, आणि पुन्हा 7 दिवसांनी. कार्डांच्या 40 पट्ट्या कापा आणि संध्याकाळी मधल्या पोंग्याच्या पानांखाली स्टेपल करा. पावसाच्या दिवशी लावू नका.",
        }, PAU),
    ],
    "maize_fall_armyworm": [
        ("cultural", {
            "en": "Sow at the recommended time, and do not sow maize at different times in neighbouring fields: it lets the pest move from field to field. Look for the egg masses, covered in hairs and easy to see on the leaves, and destroy them.",
            "hi": "सिफ़ारिश किए गए समय पर बोएँ, और पास के खेतों में अलग-अलग समय पर मक्का न बोएँ: ऐसा करने से कीट एक खेत से दूसरे खेत में चला जाता है। पत्तियों पर बालों से ढके, आसानी से दिखने वाले अंडों के गुच्छे ढूँढकर नष्ट करें।",
            "mr": "शिफारस केलेल्या वेळी पेरा, आणि शेजारच्या शेतांत वेगवेगळ्या वेळी मका पेरू नका: त्यामुळे कीड एका शेतातून दुसऱ्यात जाते. पानांवर केसांनी झाकलेले, सहज दिसणारे अंड्यांचे पुंजके शोधून नष्ट करा.",
        }, PAU),
    ],
    "cotton_pink_bollworm": [
        ("cultural", {
            "en": "From the start of flowering, watch moth numbers with a Sticka or Delta trap baited with gossyplure: one trap per hectare, 15 cm above the crop, lure changed every 15 days.",
            "hi": "फूल आने की शुरुआत से, गॉसिप्ल्योर वाले स्टिका या डेल्टा ट्रैप से पतंगों की संख्या देखें: प्रति हेक्टेयर एक ट्रैप, फसल से 15 सेमी ऊपर, हर 15 दिन में ल्योर बदलें।",
            "mr": "फुलोऱ्याच्या सुरुवातीपासून, गॉसिप्लूर असलेल्या स्टिका किंवा डेल्टा सापळ्याने पतंगांची संख्या पाहा: हेक्टरी एक सापळा, पिकाच्या 15 सेमी वर, दर 15 दिवसांनी कामगंध गोळी (ल्यूर) बदला.",
        }, PAU),
    ],
    "cotton_american_bollworm": [
        ("cultural", {
            "en": "From the start of flowering, watch moth numbers with Sleeve or Moth-catch pheromone traps holding at least 2 mg of pheromone: two traps per hectare, 15 cm above the crop, lure changed every 15 days.",
            "hi": "फूल आने की शुरुआत से, कम से कम 2 मिग्रा फेरोमोन वाले स्लीव या मॉथ-कैच ट्रैप से पतंगों की संख्या देखें: प्रति हेक्टेयर दो ट्रैप, फसल से 15 सेमी ऊपर, हर 15 दिन में ल्योर बदलें।",
            "mr": "फुलोऱ्याच्या सुरुवातीपासून, किमान 2 मिग्रॅ कामगंध (फेरोमोन) असलेल्या स्लीव्ह किंवा मॉथ-कॅच सापळ्यांनी पतंगांची संख्या पाहा: हेक्टरी दोन सापळे, पिकाच्या 15 सेमी वर, दर 15 दिवसांनी कामगंध गोळी (ल्यूर) बदला.",
        }, PAU),
    ],
    "soybean_girdle_beetle": [
        ("cultural", {
            "en": "Grow dhaincha as a trap crop around the field: the beetles gather on it, away from the soybean.",
            "hi": "खेत के चारों ओर ढैंचा को फँसाऊ फसल के रूप में उगाएँ: भृंग सोयाबीन से हटकर उस पर जमा होते हैं।",
            "mr": "शेताभोवती धैंचा सापळा पीक म्हणून लावा: भुंगे सोयाबीनपासून दूर त्यावर जमतात.",
        }, SOY),
    ],
}


# Sourced steps in place of the unsourced ones (SUPERSEDED): the natural
# enemies, seed treatments and field practice the IPM packages name for each
# problem, so no pest or disease is left with fewer than two organic steps.
SOURCED_STEPS: dict[str, list[tuple]] = {
    # The seven inspection-tier problems added on 3 Dec 2026, each from the
    # national IPM package for its crop.
    "rice_gall_midge": [
        ("cultural", {
            "en": "Plough in the stubble and ratoon of the last crop, and clear grassy weeds and wild rice from the bunds: the midge breeds on them.",
            "hi": "पिछली फसल के ठूँठ और फुटाव जोतकर मिला दें, और मेड़ों से घास वाले खरपतवार और जंगली धान साफ़ करें: मिज उन्हीं पर पलती है।",
            "mr": "मागील पिकाचे खुंट व फुटवे नांगरून गाडा, आणि बांधावरील गवताळ तण व रानटी भात काढा: गादमाशी त्यावरच वाढते.",
        }, RICE),
        ("cultural", {
            "en": "Gall-midge-resistant varieties named in the national IPM package include Ratnagiri 3, Phalguna, Vikram, Shakti, Suraksha, Abhaya and Kavya. Plant early, within the same 3 weeks as your neighbours, and drain the field for 5 to 7 days if the midge appears.",
            "hi": "राष्ट्रीय IPM पैकेज में बताई गई गॉल मिज-प्रतिरोधी किस्मों में रत्नागिरी 3, फाल्गुना, विक्रम, शक्ति, सुरक्षा, अभया और काव्या शामिल हैं। रोपाई जल्दी करें और पड़ोसियों के साथ 3 हफ़्तों के अंदर ही निपटा लें; मिज दिखे तो खेत का पानी 5 से 7 दिन के लिए निकाल दें।",
            "mr": "राष्ट्रीय IPM पॅकेजमधील गादमाशी-प्रतिकारक वाणांमध्ये रत्नागिरी 3, फाल्गुना, विक्रम, शक्ती, सुरक्षा, अभया आणि काव्या आहेत. लवकर, शेजाऱ्यांसोबत त्याच 3 आठवड्यांत लावा, आणि गादमाशी दिसल्यास शेतातील पाणी 5 ते 7 दिवस काढून टाका.",
        }, f"{RICE} (cultural practices and resistant varieties)"),
        ("biological", {
            "en": "Protect the spiders and the small parasitic wasps the IPM package lists, Platygaster among them: no broad-spectrum sprays early in the season.",
            "hi": "मकड़ियों और IPM पैकेज में बताए छोटे परजीवी ततैयों (इनमें प्लैटिगैस्टर भी) को बचाएँ: मौसम की शुरुआत में व्यापक असर वाले छिड़काव न करें।",
            "mr": "कोळी आणि IPM पॅकेजमध्ये दिलेल्या लहान परोपजीवी गांधीलमाश्या (त्यात प्लॅटिगॅस्टरही) वाचवा: हंगामाच्या सुरुवातीला अनेक प्रकारचे कीटक मारणारी (ब्रॉड-स्पेक्ट्रम) कीटकनाशके फवारू नका.",
        }, RICE_ENEMIES),
    ],
    "cotton_thrips": [
        ("cultural", {
            "en": "Keep the field and its borders free of weeds from before sowing, and keep it weeded for the first 8 to 9 weeks: thrips live on weeds in the off-season and move onto the seedlings.",
            "hi": "बुवाई से पहले से खेत और मेड़ों को खरपतवार-मुक्त रखें, और पहले 8 से 9 हफ़्ते निराई करते रहें: जब फसल नहीं होती, थ्रिप्स खरपतवारों पर रहते हैं और फिर छोटे पौधों पर आ जाते हैं।",
            "mr": "पेरणीपूर्वीपासून शेत व बांध तणमुक्त ठेवा, आणि पहिले 8 ते 9 आठवडे खुरपणी करत राहा: फुलकिडे बिगरहंगामात तणांवर राहतात आणि रोपांवर येतात.",
        }, f"{COTTON} (cultural practices)"),
        ("biological", {
            "en": "Protect the predatory mites, predatory thrips and minute pirate bugs that eat thrips; a few rows of French bean on the border draw the predatory thrips in.",
            "hi": "थ्रिप्स खाने वाले शिकारी माइट, शिकारी थ्रिप्स और छोटे पाइरेट बग को बचाएँ; मेड़ पर फ्रेंच बीन की कुछ कतारें शिकारी थ्रिप्स को खींचती हैं।",
            "mr": "फुलकिडे खाणारे भक्षक कोळी (माइट), भक्षक फुलकिडे आणि लहान पायरेट ढेकूण वाचवा; बांधावर घेवड्याच्या (फ्रेंच बीन) काही ओळी भक्षक फुलकिड्यांना आकर्षित करतात.",
        }, f"{COTTON} (natural enemies)"),
    ],
    "cotton_mealybug": [
        ("cultural", {
            "en": "Before and through the season, uproot and bury the weeds and host plants on the field borders and roadsides where the mealybug lives: Congress grass (Parthenium), Indian mallow (Abutilon), Datura, Sida and coat buttons (Tridax).",
            "hi": "मौसम से पहले और पूरे मौसम में, मेड़ों और सड़क किनारे के वे खरपतवार और पौधे उखाड़कर गाड़ दें जिन पर मिलीबग रहता है: गाजर घास (पार्थेनियम), कंघी (अबूटिलॉन), धतूरा, बला (सिडा) और कोट बटन (ट्राइडैक्स)।",
            "mr": "हंगामापूर्वी व संपूर्ण हंगामात, ज्यांवर पिठ्या ढेकूण राहतो ती बांधावरील व रस्त्याकडेची तणे व झाडे उपटून गाडा: गाजर गवत (पार्थेनियम), पेटारी (अबुटिलॉन), धोतरा, चिकणा (सिडा) आणि एकदांडी (ट्रायडॅक्स).",
        }, f"{COTTON} (Annexure VIII, management of Phenacoccus solenopsis)"),
        ("biological", {
            "en": "Protect the Aenasius wasp that parasitises mealybugs, and the ladybird beetles (the mealybug destroyer) and hover flies that eat them.",
            "hi": "मिलीबग पर पलने वाले एनेसियस ततैये को, और मिलीबग खाने वाले लेडीबर्ड भृंगों (मिलीबग डिस्ट्रॉयर) व होवर मक्खियों को बचाएँ।",
            "mr": "पिठ्या ढेकणावर जगणारी परोपजीवी एनासियस गांधीलमाशी, आणि त्यांना खाणारे लेडीबर्ड भुंगे (मिलीबग डिस्ट्रॉयर) व होवर माश्या वाचवा.",
        }, f"{COTTON} (natural enemies)"),
    ],
    "cotton_grey_mildew": [
        ("cultural", {
            "en": "After the last picking, remove the crop residue and plough deep to bury what is left; rotate with a cereal next season.",
            "hi": "आखिरी चुनाई के बाद फसल के अवशेष हटाएँ और बचे हिस्से दबाने के लिए गहरी जुताई करें; अगले मौसम में अनाज की फसल लें।",
            "mr": "शेवटच्या वेचणीनंतर पिकाचे अवशेष काढा आणि उरलेले गाडण्यासाठी खोल नांगरट करा; पुढील हंगामात तृणधान्य घ्या.",
        }, f"{COTTON} (grey mildew management)"),
        ("cultural", {
            "en": "Where it comes every year, grow a tolerant variety named in the national IPM package: Suvin, Sujata, Laxmi, Sangam or Varalaxmi.",
            "hi": "जहाँ यह हर साल आता है, वहाँ राष्ट्रीय IPM पैकेज में बताई सहनशील किस्म लगाएँ: सुविन, सुजाता, लक्ष्मी, संगम या वरलक्ष्मी।",
            "mr": "जिथे हा रोग दरवर्षी येतो तिथे राष्ट्रीय IPM पॅकेजमधील सहनशील वाण घ्या: सुविन, सुजाता, लक्ष्मी, संगम किंवा वरलक्ष्मी.",
        }, f"{COTTON} (grey mildew management)"),
    ],
    "soybean_stem_fly": [
        ("cultural", {
            "en": "Stem-fly-tolerant varieties named in the national IPM package: JS 335, NRC 12, NRC 37, MACS 124, MAUS 2 and MAUS 47.",
            "hi": "राष्ट्रीय IPM पैकेज में बताई तना मक्खी-सहनशील किस्में: JS 335, NRC 12, NRC 37, MACS 124, MAUS 2 और MAUS 47।",
            "mr": "राष्ट्रीय IPM पॅकेजमधील खोडमाशी-सहनशील वाण: JS 335, NRC 12, NRC 37, MACS 124, MAUS 2 आणि MAUS 47.",
        }, f"{SOY} (resistant and tolerant varieties)"),
        ("cultural", {
            "en": "Sow on time at the recommended seed rate (65 to 75 kg a hectare), and after harvest clear the stubble and plough deep in summer.",
            "hi": "समय पर, सिफ़ारिश की गई बीज दर (65 से 75 किलो प्रति हेक्टेयर) से बोएँ, और कटाई के बाद ठूँठ हटाकर गर्मी में गहरी जुताई करें।",
            "mr": "वेळेवर, शिफारस केलेल्या बियाणे दराने (हेक्टरी 65 ते 75 किलो) पेरा, आणि काढणीनंतर खुंट काढून उन्हाळ्यात खोल नांगरट करा.",
        }, f"{SOY} (cultural practices)"),
    ],
    "soybean_anthracnose": [
        ("cultural", {
            "en": "Varieties named in the national IPM package for anthracnose and pod blight: JS 80-21, NRC 12, PK 472, Pusa 37 and Bragg.",
            "hi": "राष्ट्रीय IPM पैकेज में एन्थ्रेक्नोज़ और फली झुलसा के लिए बताई किस्में: JS 80-21, NRC 12, PK 472, पूसा 37 और ब्रैग।",
            "mr": "राष्ट्रीय IPM पॅकेजमधील अँथ्रॅक्नोज व शेंगा करपासाठीचे वाण: JS 80-21, NRC 12, PK 472, पुसा 37 आणि ब्रॅग.",
        }, f"{SOY} (resistant and tolerant varieties)"),
        ("cultural", {
            "en": "After harvest, clear the infected stubble and plough deep in summer; pull out and destroy badly infected plants during the season.",
            "hi": "कटाई के बाद संक्रमित ठूँठ हटाएँ और गर्मी में गहरी जुताई करें; मौसम में बुरी तरह संक्रमित पौधे उखाड़कर नष्ट करें।",
            "mr": "काढणीनंतर बाधित खुंट काढा आणि उन्हाळ्यात खोल नांगरट करा; हंगामात जास्त बाधित झाडे उपटून नष्ट करा.",
        }, f"{SOY} (cultural practices)"),
        SOY_SEED_STEP,
    ],
    "soybean_charcoal_rot": [
        ("cultural", {
            "en": "Charcoal-rot-resistant varieties named in the national IPM package: MACS 13, JS 97-52, JS 71-05, NRC 2 and NRC 37.",
            "hi": "राष्ट्रीय IPM पैकेज में बताई चारकोल सड़न-प्रतिरोधी किस्में: MACS 13, JS 97-52, JS 71-05, NRC 2 और NRC 37।",
            "mr": "राष्ट्रीय IPM पॅकेजमधील खोडकूज-प्रतिकारक वाण: MACS 13, JS 97-52, JS 71-05, NRC 2 आणि NRC 37.",
        }, f"{SOY} (resistant and tolerant varieties)"),
        ("cultural", {
            "en": "After harvest, clear the infected stubble and plough deep in summer.",
            "hi": "कटाई के बाद संक्रमित ठूँठ हटाएँ और गर्मी में गहरी जुताई करें।",
            "mr": "काढणीनंतर बाधित खुंट काढा आणि उन्हाळ्यात खोल नांगरट करा.",
        }, f"{SOY} (cultural practices)"),
        SOY_SEED_STEP,
    ],
    "cotton_wilt": [("cultural", {
        "en": "Plough deep in summer and leave the field open to the sun. For nitrogen use calcium ammonium nitrate rather than urea or ammonium sulphate, and give potash.",
        "hi": "गर्मी में गहरी जुताई करके खेत को धूप में खुला छोड़ें। नाइट्रोजन के लिए यूरिया या अमोनियम सल्फेट के बजाय कैल्शियम अमोनियम नाइट्रेट दें, और पोटाश दें।",
        "mr": "उन्हाळ्यात खोल नांगरट करून शेत उन्हात उघडे ठेवा. नत्रासाठी युरिया किंवा अमोनियम सल्फेटऐवजी कॅल्शियम अमोनियम नायट्रेट वापरा, आणि पालाश द्या.",
    }, f"{COTTON} (Fusarium wilt management)")],
    "soybean_bacterial_blight": [("cultural", {
        "en": "After harvest, clear the infected stubble and plough deep in summer; through the season, pull out and destroy badly infected plants.",
        "hi": "कटाई के बाद संक्रमित ठूँठ हटाएँ और गर्मी में गहरी जुताई करें; मौसम भर बुरी तरह संक्रमित पौधे उखाड़कर नष्ट करें।",
        "mr": "काढणीनंतर बाधित खुंट काढून टाका आणि उन्हाळ्यात खोल नांगरट करा; हंगामभर जास्त बाधित झाडे उपटून नष्ट करा.",
    }, f"{SOY} (cultural practices)")],
    "rice_brown_planthopper": [
        ("biological", {
            "en": "Protect the spiders, mirid bugs and water bugs that eat the hoppers: no broad-spectrum sprays early in the season.",
            "hi": "फुदकों को खाने वाली मकड़ियों, मिरिड बग और पानी के बग को बचाएँ: मौसम की शुरुआत में व्यापक असर वाले छिड़काव न करें।",
            "mr": "तुडतुड्यांना खाणारे कोळी, मिरिड ढेकूण आणि पाण्यातील ढेकूण वाचवा: हंगामाच्या सुरुवातीला अनेक प्रकारचे कीटक मारणारी (ब्रॉड-स्पेक्ट्रम) कीटकनाशके फवारू नका.",
        }, RICE_ENEMIES),
    ],
    "rice_skipper": [("biological", {
        "en": "Protect the spiders, dragonflies, damselflies and small wasps that eat the caterpillars: no broad-spectrum sprays early in the season.",
        "hi": "इल्लियों को खाने वाली मकड़ियों, ड्रैगनफ्लाई, डैमसेलफ्लाई और छोटे ततैयों को बचाएँ: मौसम की शुरुआत में व्यापक असर वाले छिड़काव न करें।",
        "mr": "अळ्यांना खाणारे कोळी, चतुर, टाचणी आणि लहान गांधीलमाश्या वाचवा: हंगामाच्या सुरुवातीला अनेक प्रकारचे कीटक मारणारी (ब्रॉड-स्पेक्ट्रम) कीटकनाशके फवारू नका.",
    }, RICE_ENEMIES)],
    "rice_hispa": [("biological", {
        "en": "Protect the Bracon wasps that parasitise the hispa grubs, and the spiders: no broad-spectrum sprays early in the season.",
        "hi": "हिस्पा की सुंडियों पर पलने वाले ब्रेकॉन ततैयों और मकड़ियों को बचाएँ: मौसम की शुरुआत में व्यापक असर वाले छिड़काव न करें।",
        "mr": "हिस्पाच्या अळ्यांवर जगणाऱ्या परोपजीवी ब्रॅकॉन गांधीलमाश्या आणि कोळी वाचवा: हंगामाच्या सुरुवातीला अनेक प्रकारचे कीटक मारणारी (ब्रॉड-स्पेक्ट्रम) कीटकनाशके फवारू नका.",
    }, RICE_ENEMIES)],
    "rice_bacterial_leaf_streak": [("biological", RICE_SEED, f"{RICE} (seed treatment for seed-borne disease)", SEED_TRICHO_PSEUDO)],
    "rice_bacterial_panicle_blight": [("biological", RICE_SEED, f"{RICE} (seed treatment for seed-borne disease)", SEED_TRICHO_PSEUDO)],
    "rice_downy_mildew": [("biological", RICE_SEED, f"{RICE} (seed treatment for seed-borne disease)", SEED_TRICHO_PSEUDO)],
    "maize_aphid": [("biological", {
        "en": "Leave the ladybird beetles, lacewings and hover flies on the plants: one adult ladybird eats about 50 aphids a day.",
        "hi": "पौधों पर लेडीबर्ड भृंग, क्राइसोपा और होवर मक्खियों को रहने दें: एक वयस्क लेडीबर्ड दिन में लगभग 50 माहू खाता है।",
        "mr": "झाडांवरील लेडीबर्ड भुंगे, क्रायसोपा आणि होवर माश्यांना राहू द्या: एक प्रौढ लेडीबर्ड दिवसाला सुमारे 50 मावा खातो.",
    }, f"{MAIZE} (natural enemies)")],
    "cotton_pink_bollworm": [COTTON_BORDER],
    "cotton_american_bollworm": [COTTON_BORDER],
    "cotton_whitefly": [COTTON_BORDER],
    "cotton_jassid": [COTTON_BORDER],
    "cotton_aphid": [COTTON_BORDER],
    "cotton_leaf_curl": [COTTON_BORDER],
    "soybean_tobacco_caterpillar": [("biological", {
        "en": "Protect the spiders, ladybird beetles, lacewings, praying mantids and dragonflies that eat the caterpillars: use broad-spectrum insecticides as little as possible.",
        "hi": "इल्लियों को खाने वाली मकड़ियों, लेडीबर्ड भृंग, क्राइसोपा, प्रेइंग मैंटिस और ड्रैगनफ्लाई को बचाएँ: व्यापक असर वाले कीटनाशक कम से कम डालें।",
        "mr": "अळ्यांना खाणारे कोळी, लेडीबर्ड भुंगे, क्रायसोपा, प्रार्थना कीटक (मँटिस) आणि चतुर वाचवा: अनेक प्रकारचे कीटक मारणारी (ब्रॉड-स्पेक्ट्रम) कीटकनाशके शक्य तितकी कमी वापरा.",
    }, f"{SOY} (biological control)")],
    "soybean_frogeye_leaf_spot": [SOY_SEED_STEP],
    "soybean_septoria_brown_spot": [SOY_SEED_STEP],
    "soybean_target_spot": [SOY_SEED_STEP],
    "soybean_cercospora_leaf_blight": [SOY_SEED_STEP],
    "soybean_downy_mildew": [SOY_SEED_STEP],
}
for _tid, _steps in SOURCED_STEPS.items():
    STEPS.setdefault(_tid, []).extend(_steps)


def backing(source: str) -> str | None:
    """Recommended when ICAR, an agricultural university or the ICAR-NCIPM and
    DPPQS packages stand behind it; IRRI alone is none of those."""
    return "recommended" if any(k in source for k in ("NCIPM", "ICAR", "PAU", "TNAU", "DPPQS")) else None


def main() -> None:
    adv = json.loads((KB / "advisories.json").read_text())
    added = 0
    for tid, entry in adv.items():
        if tid.startswith("_"):
            continue
        gone = set(SUPERSEDED.get(tid, []))
        entry["ladder"] = [r for r in entry["ladder"] if r.get("added_by") != TAG
                           and (r.get("action") or {}).get("en") not in gone]
    for tid, steps in STEPS.items():
        ladder = adv[tid]["ladder"]
        for tier, action, source, *extra in steps:
            rung = {"tier": tier, "action": action, "source": source, "added_by": TAG, **(extra[0] if extra else {})}
            # A seed treatment for the next sowing is not something to stock
            # for this season's outbreak; the office's indent reads this.
            if tier == "biological" and action["en"].startswith("Next season"):
                rung["when"] = "next_season"
            if backing(source):
                rung["backing"] = backing(source)
            # keep the ladder in order: after the last rung of the same or an earlier tier
            rank = {"cultural": 0, "biological": 1, "chemical": 2}
            at = max((i + 1 for i, r in enumerate(ladder) if rank[r["tier"]] <= rank[tier]), default=0)
            ladder.insert(at, rung)
            added += 1
    (KB / "advisories.json").write_text(json.dumps(adv, indent=1, ensure_ascii=False) + "\n")
    print(f"{added} organic steps on {len(STEPS)} problems")


if __name__ == "__main__":
    main()
