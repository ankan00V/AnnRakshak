# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Diff backend/kb/registrations.json against the CIB&RC register it was read from.

registrations.json was read by hand from the 'Major Uses of Pesticides' lists
(data/raw/cibrc/, as on 30.09.2026). Reading by hand misses things: chlorpyrifos
20% EC carries two cotton rows in the middle of its block, and they were not
written down, so the spray check told a farmer a registered cotton use was
"not listed for Cotton". This script finds each product's block in the
register text and lists which of our four crops the block names, then says
where the register and registrations.json disagree:

  - a crop the register lists the product on that registrations.json does not;
  - a crop registrations.json lists that the product's block does not name;
  - a `line` that is not where the product's block starts.

It reads; it does not decide which pests a row covers — that stays a human
reading (the rules are in registrations.json's _note). With --fix-lines it
rewrites each entry's `line` to the block's first line, which is what the note
says `line` is.

    python data/check_registrations.py [--fix-lines]

Exits non-zero when anything disagrees. backend/tests runs it whenever the
register text is present (data/raw is not committed).
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KB = ROOT / "backend" / "kb"
RAW = Path(os.environ.get("CIBRC_DIR") or ROOT / "data" / "raw" / "cibrc")
FILES = {
    "Insecticides": "MUP (insecticide)  30.09.2026.txt",
    "Fungicides": "Fungicide MUP  as on 30.09.2026.txt",
    "Bio-insecticides": "MUP (bio insecticide) 30.09.2026.txt",
    "Bio-fungicides": "3. bio fungicides MUP as on 30.09.2026.txt",
}

# Each product's heading in the register, as a pattern over the heading line
# with its spaces squeezed out. A bio-agent is registered once per strain, so
# one of our products can own several blocks; every block counts.
HEADINGS: dict[str, str] = {
    "tricyclazole_75wp": r"^Tricyclazole75%WP$",
    "isoprothiolane_40ec": r"^Isoprothiolane40%EC$",
    "mancozeb_75wp": r"^Mancozeb75%WP$",
    "propiconazole_25ec": r"^Propiconazole25%EC$",
    "hexaconazole_5ec": r"^Hexaconazole5%EC$",
    "validamycin_3l": r"^Validamycin3%L$",
    "copper_hydroxide_77wp": r"^CopperHydroxide77%WP$",
    "copper_hydroxide_53_8df": r"^CopperHydroxide53\.8%DF$",
    "carbendazim_50wp": r"^Carbendazim50%WP$",
    "flutriafol_23sc": r"^Flutriafol23%w/wSC$",
    "mancozeb_hexaconazole_wg": r"^Mancozeb68%\+Hexaconazole4%w/wWG$",
    "kresoxim_methyl_44_3sc": r"^Kresoxim-methyl44\.3%SC$",
    "pyraclostrobin_20wg": r"^Pyraclostrobin20%WG$",
    "azoxystrobin_mancozeb_wg": r"^Azoxystrobin8\.3%\+Mancozeb66\.7%WG$",
    "mefentrifluconazole_pyraclostrobin_sc": r"^Mefentrifluconazole200g/l\+Pyraclostrobin200g/lSC$",
    "hexaconazole_validamycin_sc": r"^Hexaconazole5\.0%\+Validamycin2\.50%SC$",
    "hexaconazole_zineb_wp": r"^Hexaconazole4%\+Zineb68%WP$",
    "tebuconazole_25_9ec": r"^Tebuconazole25\.9%EC$",
    "ipconazole_metalaxyl_me": r"^Ipconazole2\.35%\+Metalaxyl1\.88%w/wME$",
    "sedaxane_fludioxonil_thiamethoxam_fs": r"^Sedaxane2\.5%w/v\+Fludioxonil2\.5%w/v\+Thiamethoxam26\.25%w/vFS$",
    "carboxin_75wp": r"^Carboxin75%WP$",
    "chlorantraniliprole_18_5sc": r"^Chlorantraniliprole18\.50%SC$",
    "chlorantraniliprole_0_4gr": r"^Chlorantraniliprole00\.40%GR$",
    "emamectin_benzoate_5sg": r"^Emamectinbenzoate05%SG$",
    "spinetoram_11_7sc": r"^Spinetoram11\.70%SC$",
    "pymetrozine_50wg": r"^Pymetrozine50%WG$",
    "buprofezin_25sc": r"^Buprofezin25%SC$",
    "buprofezin_70df": r"^Buprofezin70%DF$",
    "imidacloprid_17_8sl": r"^Imidacloprid17\.80%SL$",
    "thiamethoxam_25wg": r"^Thiamethoxam25%WG$",
    "thiamethoxam_30fs": r"^Thiamethoxam30%FS$",
    "flonicamid_50wg": r"^Flonicamid50%WG$",
    "pyriproxyfen_10ec": r"^Pyriproxyfen10%EC$",
    "pyriproxyfen_bifenthrin_ec": r"^Pyriproxyfen10%\+Bifenthrin10%w/wEC$",
    "diafenthiuron_50wp": r"^Diafenthiuron50%WP$",
    "profenofos_50ec": r"^Profenofos50%EC$",
    "thiodicarb_75wp": r"^Thiodicarb75%WP$",
    "indoxacarb_14_5sc": r"^Indoxacarb14\.50%SC$",
    "thiacloprid_21_7sc": r"^Thiacloprid21\.70%SC$",
    "chlorpyrifos_20ec": r"^Chlorpyrifos20%EC$",
    "acephate_75sp": r"^Acephate75%SP$",
    "cypermethrin_10ec": r"^Cypermethrin10%EC$",
    "sulfoxaflor_21_8sc": r"^Sulfoxaflor21\.8%w/wSC$",
    "thiamethoxam_lambda_zc": r"^Thiamethoxam12\.60%\+Lambda-cyhalothrin09\.50%ZC$",
    "fipronil_5sc": r"^Fipronil05%SC$",
    "azadirachtin_0_15ec": r"^Azadirachtin0\.15%ECw/wMin\.NeemSeedKernelBased$",
    "azadirachtin_5": r"^Azadirachtin05\.00%w/wMin\.NeemExtractConcentrates$",
    "bt_kurstaki_wp": r"^Bacillusthuringiensis(var\.|serovar)kurstaki(,serotypeH-39|\(3a|\d|$)",
    "beauveria_1_15wp": r"^Beauveriabassiana0?1\.15%WP",
    "beauveria_1_5as": r"^Beauveriabassiana1\.5%A\.S\.",
    "metarhizium_1_15wp": r"^Metarhiziumanisopliae1\.15%WP",
    "lecanicillium_1_15wp": r"^Verticilliumlecanii1\.15%WP",
    "hanpv_0_43as": r"^NuclearPolyhedrosisVirusofHelicoverpaarmigera0\.43%AS",
    "trichoderma_viride_1wp": r"^Trichodermaviride1\.0%WP",
    "bacillus_subtilis_2as": r"^Bacillussubtilis2\.0%AS",
    "pseudomonas_0_5wp": r"^Pseudomonasfluorescens0\.5%WP",
    "pseudomonas_1_5wp": r"^Pseudomonasfluorescens1\.5%WP",
    "pb_rope_l": r"^PBRopeL$",
}

CROPS = {
    "rice": re.compile(r"^\s*\(?(Rice|Paddy)\b", re.I),
    "maize": re.compile(r"^\s*(Maize|Corn)\b", re.I),
    "cotton": re.compile(r"^\s*Cotton\b", re.I),
    "soybean": re.compile(r"^\s*Soy\s*a?\s*bean\b", re.I),
}

# A line that starts a product's block: a name at the left margin carrying a
# strength (a percentage, g/l, ppm), and no table columns after it. Crop rows
# carry their numbers in columns three or more spaces apart. The name may hold
# digits of its own before the strength: "Bacillus thuringiensis var. galleriae
# 1593 M serotype H 59 5b, 1.3%" is a heading, and reading it as a crop row ran
# the neem concentrate's block on into the Bt's soybean rows.
NEXT_HEADING = re.compile(r"^\s{0,4}[A-Za-z][^\n]*?\d[\d\.]*\s*(%|g/l|g/ l|ppm)", re.I)
COLUMNS = re.compile(r"\S\s{3,}\d")

# Register rows that registrations.json leaves out on purpose, by (ingredient,
# crop), with the reason. Anything else the script finds is a reading mistake.
LEFT_OUT: dict[tuple[str, str], str] = {}


def squeeze(line: str) -> str:
    return re.sub(r"\s+", "", line)


def blocks(lines: list[str], pattern: str) -> list[tuple[int, int]]:
    """(first, last) line numbers, 1-based, of every block whose heading matches."""
    rx = re.compile(pattern, re.I)
    out = []
    for i, line in enumerate(lines):
        if not rx.search(squeeze(line)):
            continue
        end = len(lines)
        for j in range(i + 1, len(lines)):
            nxt = lines[j]
            if nxt.strip() and not COLUMNS.search(nxt) and NEXT_HEADING.match(nxt) \
                    and not any(c.match(nxt) for c in CROPS.values()):
                end = j
                break
            if nxt.strip() and rx.search(squeeze(nxt)):  # the next strain of the same product
                end = j
                break
        out.append((i + 1, end))
    return out


def crops_in(lines: list[str], spans: list[tuple[int, int]]) -> set[str]:
    found = set()
    for first, last in spans:
        for line in lines[first:last]:
            for crop, rx in CROPS.items():
                if rx.match(line):
                    found.add(crop)
    return found


def source_file(entry: dict) -> str:
    kind = entry["source"].split("— ")[1].split(",")[0]
    return FILES[kind]


def check(fix_lines: bool = False) -> list[str]:
    reg = json.loads((KB / "registrations.json").read_text(encoding="utf-8"))
    problems: list[str] = []
    texts: dict[str, list[str]] = {}
    for ing, entries in reg["products"].items():
        if ing not in HEADINGS:
            problems.append(f"{ing}: no heading pattern in data/check_registrations.py")
            continue
        name = source_file(entries[0])
        lines = texts.setdefault(name, (RAW / name).read_text(encoding="utf-8").split("\n"))
        spans = blocks(lines, HEADINGS[ing])
        if not spans:
            problems.append(f"{ing}: heading not found in {name}")
            continue
        on_register = crops_in(lines, spans)
        ours = {e["crop"] for e in entries}
        for crop in sorted(on_register - ours):
            if (ing, crop) not in LEFT_OUT:
                problems.append(f"{ing}: the register lists it on {crop}; registrations.json does not")
        for crop in sorted(ours - on_register):
            problems.append(f"{ing}: registrations.json lists {crop}; its register block does not")
        for e in entries:
            # A bio-agent has a block per strain; `line` is the first block
            # that names this crop.
            starts = [first for first, last in spans if e["crop"] in crops_in(lines, [(first, last)])]
            want = starts[0] if starts else spans[0][0]
            if e.get("line") != want:
                if fix_lines:
                    e["line"] = want
                else:
                    problems.append(f"{ing} on {e['crop']}: line {e.get('line')}, its block starts at {want}")
    if fix_lines:
        (KB / "registrations.json").write_text(json.dumps(reg, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return problems


def main() -> None:
    if not RAW.exists():
        raise SystemExit(f"no register text at {RAW}; run data/verify_doses.py --fetch and pdftotext -layout")
    problems = check(fix_lines="--fix-lines" in sys.argv)
    for p in problems:
        print(p)
    if problems:
        raise SystemExit(1)
    print("registrations.json agrees with the register")


if __name__ == "__main__":
    main()
