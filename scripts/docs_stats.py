# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The numbers the documents quote, counted from the code, the knowledge base
and the model's own record (ml/measured.json).

    .venv/bin/python scripts/docs_stats.py           # print them
    .venv/bin/python scripts/docs_stats.py --check   # and name every document that says otherwise
    .venv/bin/python scripts/docs_stats.py --tests   # and run both test suites, for the counts in the README

README, the demo script and the semester report each kept their own copy of
"48 targets", "15 intents", "1901-2017", and each went stale on its own. The
documents still say the numbers in words a person can read; this knows which
sentence each number lives in (CLAIMS), and backend/tests/test_docs.py fails
when the README or docs/INTEGRATIONS.md is wrong. The two documents that stay
out of the repository are checked here too, when they are on this machine.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KB = ROOT / "backend" / "kb"
RECORD = ROOT / "ml" / "measured.json"
PUBLISHED = ("README.md", "docs/INTEGRATIONS.md", "data/DATASETS.md")
LOCAL = ("docs/DEMO_SCRIPT.md", "docs/SEMESTER_REPORT.md")
"""Git-ignored: checked where they exist, never required."""

WORDS = {w: n for n, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen twenty".split())}


def _json(name: str):
    return json.loads((KB / name).read_text(encoding="utf-8"))


def _entries(name: str) -> int:
    """Entries in a knowledge-base object, without its _notes."""
    return sum(not k.startswith("_") for k in _json(name))


def facts() -> dict[str, float]:
    """Every number, by name. Reads files and imports pure modules: no
    database, no model and no network."""
    sys.path.insert(0, str(ROOT / "backend"))
    from app import darpan, i18n, krishi  # noqa: PLC0415

    targets, kcc, icar = _json("targets.json"), _json("kcc_signals.json"), _json("icar_technologies.json")
    clinics, crops = _json("plant_clinics.json"), kcc["coverage"]
    record = json.loads(RECORD.read_text(encoding="utf-8"))
    live, icar_photos = record["measured_live"], record["measured"]["icar_field"]
    pooled = record["measured"]["overall"]
    return {
        "targets": len(targets),
        "targets_with_eppo": sum(bool(t.get("eppo")) for t in targets),
        "targets_without_eppo": sum(not t.get("eppo") for t in targets),
        "advisories": _entries("advisories.json"),
        "cues": len(_json("cues.json")),
        "pesticides": _entries("pesticides.json"),
        "registered_products": len(_json("registrations.json")["products"]),
        "risk_rules": len(_json("risk_rules.json")["rules"]),
        "weather_rules": sum(r["id"] != "greenness_drop" for r in _json("agromet.json")["rules"]),
        "krishi_topics": len(_json("krishi.json")["topics"]),
        "krishi_field_answers": len(krishi.FARM_TOPICS),
        "darpan_questions": len(darpan.INTENTS) - 1,  # "help" is how it says what the others are
        "languages": len(i18n.LANGS),
        "languages_machine": len(i18n.MACHINE),
        "languages_in_writing": len(i18n.TEXT_LANGS),
        "plant_clinics": len(clinics["labs"]),
        "icar_technologies": len(icar["technologies"]),
        "icar_institutes": len(icar["institutes"]),
        "kcc_calls": sum(c["calls"] for c in crops.values()),
        "kcc_matched": sum(c["matched"] for c in crops.values()),
        **{f"kcc_{name}": c["calls"] for name, c in crops.items()},
        "model_classes": len(record["classes"]),
        "model_problems": sum(not t.endswith("_healthy") for t in set(record["model_targets"])),
        "photos_right_pct": round(100 * live["photos"]["precision"], 1),
        "photos_posted": live["photos"]["n"],
        "photos_answered": live["photos"]["advise"],
        "walks": live["walks"]["n"],
        "walks_right": live["walks"]["right"],
        "walks_wrong": live["walks"]["wrong"],
        "test_photos": pooled["n"],
        "test_right_pct": round(100 * pooled["precision"], 1),
        "icar_top1_pct": round(100 * icar_photos["top1"] / icar_photos["n"], 1),
        "icar_right_pct": round(100 * icar_photos["precision"], 1),
        "icar_macro_f1": round(record["test"]["f1"], 2),
    }


N = r"(\d[\d,]*(?:\.\d+)?|" + "|".join(WORDS) + r")"
"""A number as the documents write it: 262,778, 96.5 or ten."""

CLAIMS: list[tuple[str, tuple[str, ...]]] = [
    (rf"{N} of (?:the )?{N} knowledge-base targets", ("targets_with_eppo", "targets")),
    (rf"\b{N} targets \({N} with EPPO codes\)", ("targets", "targets_with_eppo")),
    (rf"\b{N} advisories\b", ("advisories",)),
    (rf"\b{N} cues\b", ("cues",)),
    (rf"\b{N} pesticides\b", ("pesticides",)),
    (rf"\b{N} registered products\b", ("registered_products",)),
    (rf"\b{N} (?:help|authored) topics\b", ("krishi_topics",)),
    (rf"\b{N} answers read from their own field", ("krishi_field_answers",)),
    (rf"\b{N} kinds of question\b", ("darpan_questions",)),
    (rf"\b{N} weather→action rules", ("weather_rules",)),
    (rf"\b{N} languages (?:in|on) the menu", ("languages",)),
    (rf"\breads and answers {N} languages", ("languages_in_writing",)),
    (rf"\b{N}-entry directory", ("plant_clinics",)),
    (rf"\b{N} technologies, {N} institutes", ("icar_technologies", "icar_institutes")),
    (rf"\b{N} Kisan Call Centre", ("kcc_calls",)),
    (rf"\b{N} of them matched", ("kcc_matched",)),
    (rf"cotton {N} · soybean {N} · maize {N} · rice {N}", ("kcc_cotton", "kcc_soybean", "kcc_maize", "kcc_rice")),
    (rf"\b{N} classes: {N} diseases", ("model_classes", "model_problems")),
    (rf"\b{N} test photos posted to the real", ("photos_posted",)),
    (rf"right \*\*{N}%\*\* \([\d.–]+\) of those", ("photos_right_pct",)),
    (rf"\b{N} walks: \*\*{N} right\*\*", ("walks", "walks_right")),
]
"""Where each number is said. A pattern with two numbers names two facts; a
group that did not take part in a match says nothing."""


def _number(said: str) -> float:
    return WORDS[said.lower()] if said.lower() in WORDS else float(said.replace(",", ""))


def wrong(text: str, known: dict[str, float]) -> list[str]:
    """Every sentence in a document that says another number than the code."""
    flat = re.sub(r"\s+", " ", text)
    return [f"“{m.group(0)}” — {name} is {known[name]:,}"
            for pattern, names in CLAIMS for m in re.finditer(pattern, flat, re.I)
            for said, name in zip(m.groups(), names, strict=True)
            if said is not None and _number(said) != known[name]]


def check(known: dict[str, float]) -> list[str]:
    return [f"{doc}: {w}" for doc in (*PUBLISHED, *LOCAL) if (ROOT / doc).exists()
            for w in wrong((ROOT / doc).read_text(encoding="utf-8"), known)]


def run_tests() -> None:
    """The last line of each suite: what the README quotes, with the date."""
    for where, cmd in (("backend", [sys.executable, "-m", "pytest", "-q"]),
                       ("frontend/landing", ["npx", "vitest", "run"])):
        out = subprocess.run(cmd, cwd=ROOT / where, capture_output=True, text=True, check=False,
                             env=os.environ | {"NO_COLOR": "1"}).stdout
        said = [line.strip() for line in out.splitlines() if re.search(r"\d+ (?:passed|failed)", line)]
        print(f"{where}: {' | '.join(said) or 'no result: run it by hand'}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="compare the documents with these numbers")
    ap.add_argument("--tests", action="store_true", help="also run both test suites and print their counts")
    args = ap.parse_args()
    known = facts()
    for name, value in known.items():
        print(f"{name:24s} {value:,}")
    if args.tests:
        run_tests()
    if not args.check:
        return 0
    found = check(known)
    print("\n" + ("\n".join(found) or "every document agrees"))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
