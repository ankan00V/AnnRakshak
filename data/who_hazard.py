"""The WHO hazard class of every chemical product in backend/kb/pesticides.json.

Source: WHO, *The WHO Recommended Classification of Pesticides by Hazard and
Guidelines to Classification, 2019 edition* (ISBN 978-92-4-000566-2), its
index "Classification of pesticide active ingredients" (raw copy, gitignored,
in data/raw/who/who2019.txt). The classes, by acute oral toxicity of the
technical grade:

  Ia extremely hazardous, Ib highly hazardous, II moderately hazardous,
  III slightly hazardous, U unlikely to present acute hazard in normal use.

A product is as hazardous as its most hazardous active ingredient. An
ingredient the 2019 list does not carry (it postdates it, or WHO has not
classed it) is recorded as unlisted, never guessed; a product none of whose
ingredients are listed gets no class, and the app sends the farmer to the
colour triangle printed on the pack. The WHO class is of the technical
ingredient, not the formulation in the bottle: the label's triangle is the
formulation's own class and stays the authority.

Why it matters: profenofos, chlorpyrifos, cypermethrin and the other class II
insecticides are the kind behind the 2017 Yavatmal spraying poisonings, and
they reached the farmer with the same "wear gloves and a mask" as neem.

    .venv/bin/python data/who_hazard.py            writes who_class into pesticides.json
    .venv/bin/python data/who_hazard.py --check    checks the table below against the WHO text
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KB = ROOT / "backend" / "kb"
RAW = ROOT / "data" / "raw" / "who" / "who2019.txt"

# Active ingredient -> class, as the WHO 2019 index gives it. Read by hand and
# checked by --check against the index text.
WHO_2019 = {
    "acephate": "II", "atrazine": "III", "azoxystrobin": "U", "bifenthrin": "II", "buprofezin": "III",
    "carbendazim": "U", "carboxin": "III", "chlorantraniliprole": "U", "chlorpyrifos": "II",
    "copper hydroxide": "II", "copper oxychloride": "II", "cypermethrin": "II", "diafenthiuron": "III",
    "emamectin benzoate": "II", "flonicamid": "II", "fludioxonil": "U", "flutriafol": "II",
    "glyphosate": "III", "hexaconazole": "III", "imidacloprid": "II", "indoxacarb": "II",
    "isoprothiolane": "II", "kresoxim-methyl": "III", "lambda-cyhalothrin": "II", "mancozeb": "U",
    "metalaxyl": "II", "profenofos": "II", "propiconazole": "II", "pymetrozine": "III",
    "pyriproxyfen": "U", "sedaxane": "U", "spinetoram": "U", "sulfoxaflor": "II", "tebuconazole": "II", "thiacloprid": "II", "thiamethoxam": "II",
    "thiodicarb": "II", "tricyclazole": "II", "validamycin": "U", "zineb": "U",
}
# Not in the 2019 list: classed by nobody here, and said so.
UNLISTED = {"ipconazole", "mefentrifluconazole", "pyraclostrobin"}

ACTIVES = {
    "tricyclazole_75wp": ["tricyclazole"],
    "isoprothiolane_40ec": ["isoprothiolane"],
    "mancozeb_75wp": ["mancozeb"],
    "propiconazole_25ec": ["propiconazole"],
    "hexaconazole_5ec": ["hexaconazole"],
    "validamycin_3l": ["validamycin"],
    "copper_oxychloride_50wp": ["copper oxychloride"],
    "copper_hydroxide_77wp": ["copper hydroxide"],
    "copper_hydroxide_53_8df": ["copper hydroxide"],
    "metalaxyl_mancozeb_72wp": ["metalaxyl", "mancozeb"],
    "carbendazim_50wp": ["carbendazim"],
    "chlorantraniliprole_18_5sc": ["chlorantraniliprole"],
    "chlorantraniliprole_0_4gr": ["chlorantraniliprole"],
    "emamectin_benzoate_5sg": ["emamectin benzoate"],
    "spinetoram_11_7sc": ["spinetoram"],
    "pymetrozine_50wg": ["pymetrozine"],
    "buprofezin_25sc": ["buprofezin"],
    "buprofezin_70df": ["buprofezin"],
    "imidacloprid_17_8sl": ["imidacloprid"],
    "thiamethoxam_25wg": ["thiamethoxam"],
    "thiamethoxam_30fs": ["thiamethoxam"],
    "flonicamid_50wg": ["flonicamid"],
    "pyriproxyfen_10ec": ["pyriproxyfen"],
    "diafenthiuron_50wp": ["diafenthiuron"],
    "profenofos_50ec": ["profenofos"],
    "thiodicarb_75wp": ["thiodicarb"],
    "indoxacarb_14_5sc": ["indoxacarb"],
    "thiacloprid_21_7sc": ["thiacloprid"],
    "chlorpyrifos_20ec": ["chlorpyrifos"],
    "acephate_75sp": ["acephate"],
    "cypermethrin_10ec": ["cypermethrin"],
    "glyphosate_41sl": ["glyphosate"],
    "atrazine_50wp": ["atrazine"],
    "flutriafol_23sc": ["flutriafol"],
    "mancozeb_hexaconazole_wg": ["mancozeb", "hexaconazole"],
    "kresoxim_methyl_44_3sc": ["kresoxim-methyl"],
    "pyriproxyfen_bifenthrin_ec": ["pyriproxyfen", "bifenthrin"],
    "thiamethoxam_lambda_zc": ["thiamethoxam", "lambda-cyhalothrin"],
    "pyraclostrobin_20wg": ["pyraclostrobin"],
    "azoxystrobin_mancozeb_wg": ["azoxystrobin", "mancozeb"],
    "sedaxane_fludioxonil_thiamethoxam_fs": ["sedaxane", "fludioxonil", "thiamethoxam"],
    "carboxin_75wp": ["carboxin"],
    "mefentrifluconazole_pyraclostrobin_sc": ["mefentrifluconazole", "pyraclostrobin"],
    "ipconazole_metalaxyl_me": ["ipconazole", "metalaxyl"],
    "hexaconazole_zineb_wp": ["hexaconazole", "zineb"],
    "sulfoxaflor_21_8sc": ["sulfoxaflor"],
    "tebuconazole_25_9ec": ["tebuconazole"],
}

# The two chemical families an advice card warns against by name: whitefly
# resurges after pyrethroids and after repeated neonicotinoids (cotton
# whitefly, leaf curl, soybean yellow mosaic), and pyrethroids before 90 days
# bring it back on cotton. IRAC Mode of Action Classification: group 3A
# (pyrethroids), group 4A (neonicotinoids). The spray check turns a
# no-objection into the card's warning for these (app.engine.labelcheck).
FAMILY = {
    "bifenthrin": "pyrethroid", "cypermethrin": "pyrethroid", "lambda-cyhalothrin": "pyrethroid",
    "imidacloprid": "neonicotinoid", "thiacloprid": "neonicotinoid", "thiamethoxam": "neonicotinoid",
}

RANK = {"U": 0, "III": 1, "II": 2, "Ib": 3, "Ia": 4}


def product_class(actives: list[str]) -> str | None:
    """The most hazardous listed ingredient's class; None if none is listed."""
    listed = [WHO_2019[a] for a in actives if a in WHO_2019]
    unknown = [a for a in actives if a not in WHO_2019 and a not in UNLISTED]
    if unknown:
        raise SystemExit(f"no WHO class decided for {unknown}")
    return max(listed, key=RANK.__getitem__) if listed else None


def read_index(text: str) -> dict[str, str]:
    """The 2019 index, two columns to a line: name, class, page."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("COMMON NAME") and "CLASS" in line)
    row = re.compile(r"([A-Za-z][A-Za-z0-9 ,\-'().]*?)\s{2,}(Ia|la|Ib|lb|II|III|U|O|FM)\s+\d")
    out = {}
    for line in lines[start + 1:]:
        for m in row.finditer(line):
            out[m.group(1).strip().lower()] = m.group(2).replace("l", "I")
    return out


def check() -> list[str]:
    index = read_index(RAW.read_text(encoding="utf-8"))
    problems = [f"{a}: we say {c}, WHO 2019 says {index.get(a)}" for a, c in WHO_2019.items() if index.get(a) != c]
    problems += [f"{a}: we say unlisted, WHO 2019 says {index[a]}" for a in UNLISTED if a in index]
    return problems


def main() -> None:
    if "--check" in sys.argv:
        problems = check()
        print("\n".join(problems) or "the table agrees with the WHO 2019 index")
        raise SystemExit(1 if problems else 0)
    pest = json.loads((KB / "pesticides.json").read_text())
    missing = [pid for pid, p in pest.items() if not pid.startswith("_") and not p.get("organic") and pid not in ACTIVES]
    if missing:
        raise SystemExit(f"no active ingredients recorded for {missing}")
    for pid, actives in ACTIVES.items():
        if pid in pest:
            pest[pid]["who_class"] = product_class(actives)
            families = sorted({FAMILY[a] for a in actives if a in FAMILY})
            if families:
                pest[pid]["families"] = families
            else:
                pest[pid].pop("families", None)
    (KB / "pesticides.json").write_text(
        "{\n" + ",\n".join(f"  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}" for k, v in pest.items()) + "\n}\n")
    print(f"WHO class on {sum(1 for p in ACTIVES if p in pest)} chemical products")


if __name__ == "__main__":
    main()
