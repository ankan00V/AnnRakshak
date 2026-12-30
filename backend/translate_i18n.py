# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Build the machine-translated languages (Bengali, Tamil, Telugu, Kannada,
Malayalam, Gujarati, Punjabi, Odia) from the approved English.

    ../.venv/bin/python translate_i18n.py --count            # what would be sent, nothing sent
    ../.venv/bin/python translate_i18n.py --lang ta,bn       # translate what is missing
    ../.venv/bin/python translate_i18n.py                    # all eight

Two outputs per language, both committed and reviewable:
  backend/kb/i18n/<lang>.json              English source -> translation (KB + backend messages)
  frontend/landing/src/locales/<lang>.json UI key -> translation

Only missing strings are sent, so a re-run after a KB edit costs only the new
text. Placeholders ({crop}, {mm} ...) are protected and checked; a string whose
placeholders don't survive is left out (it shows in English). Pesticide verdicts
(app.engine.labelcheck) are never machine translated.

Two checks, both learned the hard way (app/i18n.py):

  * the marker is XX0XX, not <0>. Angle brackets read as punctuation and the
    models delete them or flatten them to a bare 0 — "near <0>°C, frost can
    form" came back as "near 0°C", which is a frost warning with the wrong
    number in it.
  * a sentence that stands a placeholder next to a unit must come back with
    the markers in the order they went out. Reordering is usually the
    translator doing its job, but here it strands the pairing: "{crop}
    kilometres away", "{water} litres" where the dose should be. A
    sentence that shuffles in both engines is left out and shows in English
    here: a farmer reading an English dose can still ask, one reading the wrong
    dose cannot. The few that always shuffle were translated with stand-in
    numbers in place of the placeholders, and kept only where every number
    came back beside its own unit; they are in the memory now.
"""

from __future__ import annotations

import argparse
import importlib
import json
import re
import sys
import time
from datetime import date
from pathlib import Path

from app.config import KB_DIR, SARVAM_TRANSLATE_MODEL
from app.i18n import (BRAND, glossary_name, join_endings, runaway, MACHINE, TEXT_LANGS, MEMORY_DIR, NUM, UNIT_BOUND, kept_order, protect, restore, tidy,
                      translate_many)

INDICTRANS2 = "ai4bharat/indictrans2-en-indic-dist-200M"
IT2_CODES = {"bn": "ben_Beng", "ta": "tam_Taml", "te": "tel_Telu", "kn": "kan_Knda", "ml": "mal_Mlym",
             "gu": "guj_Gujr", "pa": "pan_Guru", "od": "ory_Orya"}


class IndicTrans2:
    """AI4Bharat's open English->Indic model (MIT), run locally: no per-string cost.
    Needs HF_TOKEN in .env and the model's terms accepted on huggingface.co."""

    def __init__(self) -> None:
        import os  # noqa: PLC0415

        import torch  # noqa: PLC0415
        from IndicTransToolkit.processor import IndicProcessor  # noqa: PLC0415
        from transformers import AutoModelForSeq2SeqLM, AutoTokenizer  # noqa: PLC0415

        token = os.environ.get("HF_TOKEN")
        self.torch = torch
        self.device = os.environ.get("IT2_DEVICE") or ("mps" if torch.backends.mps.is_available() else "cpu")
        self.tok = AutoTokenizer.from_pretrained(INDICTRANS2, trust_remote_code=True, token=token)
        self.model = AutoModelForSeq2SeqLM.from_pretrained(INDICTRANS2, trust_remote_code=True, token=token)
        self.model = self.model.to(self.device).eval()
        self.ip = IndicProcessor(inference=True)

    def translate(self, strings: list[str], lang: str, batch: int = 8, progress=None, save=None,
                  beams: int = 4) -> dict[str, str]:
        tgt = IT2_CODES[lang]
        done: dict[str, str] = {}
        order = sorted(strings, key=len)  # similar lengths per batch: less padding
        for i in range(0, len(order), batch):
            chunk = order[i:i + batch]
            safe = [protect(x, lang) for x in chunk]
            pre = self.ip.preprocess_batch([t for t, _ in safe], src_lang="eng_Latn", tgt_lang=tgt)
            x = self.tok(pre, truncation=True, padding="longest", return_tensors="pt",
                         return_attention_mask=True).to(self.device)
            with self.torch.no_grad():
                # use_cache=False: the model's remote code predates transformers' new cache objects
                out = self.model.generate(**x, use_cache=False, min_length=0, max_length=384, num_beams=beams)
            dec = self.tok.batch_decode(out.detach().cpu().tolist(), skip_special_tokens=True,
                                        clean_up_tokenization_spaces=True)
            for src, (_, names), text in zip(chunk, safe, self.ip.postprocess_batch(dec, lang=tgt)):
                if not re.search(r"[A-Za-z]", src):
                    done[src] = src
                    continue
                # Same bar as the API path: a sentence that pins a placeholder
                # to a unit must come back with them still paired.
                holes = sum(1 for n in names if n != BRAND and not n.startswith(NUM))
                if holes > 1 and UNIT_BOUND.search(src) and not kept_order(text, holes):
                    continue
                text = tidy(src, text)
                if runaway(src, text):
                    continue
                text = join_endings(restore(text, names), lang) if names else text
                if text:
                    done[src] = text
            if progress:
                progress(min(i + batch, len(order)), len(order))
            if save and (i // batch) % 10 == 9:
                save(done)  # a crash loses at most ten batches
            if self.device == "mps":
                self.torch.mps.empty_cache()
        return done

ROOT = Path(__file__).resolve().parents[1]
UI_SOURCE = ROOT / "frontend" / "landing" / "src" / "lib" / "i18n.ts"
UI_OUT = ROOT / "frontend" / "landing" / "src" / "locales"
KB_FILES = ["crops.json", "targets.json", "advisories.json", "homemade.json", "cues.json", "risk_rules.json",
            "agromet.json", "icar_technologies.json", "krishi.json"]
MODULES = ["app.services", "app.notify", "app.mailer", "app.live", "app.office", "app.engine.advisory", "app.engine.risk",
           "app.engine.fieldnow", "app.engine.livescan", "app.routers.weather", "app.auth", "app.routers.auth",
           "app.krishi", "app.cropqa", "app.live", "app.sms", "app.report"]
REVIEW_ONLY = ["app.engine.labelcheck"]
"""Modules whose lines are collected but never sent to a machine: the spray
check's pesticide warnings. They are kept in each memory file so the job knows
them (a memory file once lost every reviewed warning because nothing here named
the module), and they reach a farmer only once a reviewer has approved them
(review_translations.py --safety, app.i18n.lookup_reviewed)."""
NOTE = ("Machine translated from the approved English (engines under 'models'); placeholders checked. "
        "Pending review by a native speaker — correct any line in place, the job never overwrites an existing entry.")


def _walk(o, out: set[str]) -> None:
    if isinstance(o, dict):
        if "en" in o and ("hi" in o or "mr" in o):
            en = o["en"]
            if isinstance(en, str):
                out.add(en.strip())
            elif isinstance(en, list):
                out.update(x.strip() for x in en if isinstance(x, str))
        for k, v in o.items():
            if not str(k).startswith("_"):
                _walk(v, out)
    elif isinstance(o, (list, tuple)):
        for v in o:
            _walk(v, out)


def _module_strings(modules: list[str], out: set[str]) -> None:
    for m in modules:
        mod = importlib.import_module(m)
        for name, val in vars(mod).items():
            if name.isupper():
                _walk(val, out)


def backend_strings() -> list[str]:
    """Every English line the backend shows, the review-only ones included."""
    out: set[str] = set()
    for f in KB_FILES:
        _walk(json.loads((KB_DIR / f).read_text(encoding="utf-8")), out)
    _module_strings(MODULES + REVIEW_ONLY, out)
    return sorted(s for s in out if s)


def review_only_strings() -> set[str]:
    """The lines that are never machine translated (REVIEW_ONLY)."""
    out: set[str] = set()
    _module_strings(REVIEW_ONLY, out)
    return {s for s in out if s}


def stale(have: dict, kb_src: list[str]) -> list[str]:
    """Memory lines whose English the app no longer shows, for --prune.

    Measured against everything the backend shows, the spray check's warnings
    included. A clean-up once measured against the machine-translated modules
    only, and deleted every Tamil, Telugu and Punjabi spray verdict as
    "no longer used" — the lines a native speaker is asked to approve."""
    live = set(kb_src)
    return sorted(s for s in have if s not in live)


def to_translate(kb_src: list[str], have: dict) -> list[str]:
    """What the machine is asked for: what is missing, never a pesticide warning."""
    held = review_only_strings()
    return [s for s in kb_src if s not in have and s not in held]


UI_LINE = re.compile(r"""^\s{2}(['"]?)([\w+.\-]+)\1:\s*(['"])((?:\\.|(?!\3).)*)\3,?\s*$""")


def ui_strings() -> dict[str, str]:
    src = UI_SOURCE.read_text(encoding="utf-8")
    start = src.index("const en = {")
    body = src[start:src.index("\n}\n", start)]
    out = {}
    for line in body.splitlines()[1:]:
        m = UI_LINE.match(line)
        if m:
            out[m.group(2)] = bytes(m.group(4), "utf-8").decode("unicode_escape").encode("latin-1").decode("utf-8") \
                if "\\" in m.group(4) else m.group(4)
    return out


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _save(path: Path, text: str) -> None:
    """Write only on change: the frontend dev server reloads the page on every write."""
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")


def api_models() -> set[str]:
    """The models the voice layer's translate() may have used: Bhashini when
    its key is set, and Sarvam, which is asked for the lines Bhashini fails or
    breaks (app/voice.py). Both are recorded, since either may have written a line."""
    from app import voice  # noqa: PLC0415
    from app.config import BHASHINI_TRANSLATE_SERVICE  # noqa: PLC0415
    names = {"bhashini": f"bhashini:{BHASHINI_TRANSLATE_SERVICE}", "sarvam": SARVAM_TRANSLATE_MODEL}
    return {names[p] for p in voice._providers()}


def write(lang: str, kb_path: Path, ui_path: Path, kb: dict, ui: dict, engine, translated: bool = True,
          forget: frozenset[str] = frozenset()) -> None:
    """Save one language. `forget` is lines a prune removed: their review
    marks go with them, or the file would claim a reviewed line it no longer
    holds (and the "every reviewed line has its translation" test fails)."""
    old = load(kb_path)
    models = set(old.get("models") or ([old["model"]] if old.get("model") else []))
    if translated:  # a prune translates nothing, so it names no engine
        models |= {INDICTRANS2} if engine else api_models()
    strings = dict(sorted(kb.items()))
    updated = old.get("updated") if old.get("strings") == strings else date.today().isoformat()
    out = {"_note": NOTE, "models": sorted(models), "source": "en", "updated": updated, "strings": strings}
    # A native speaker's marks are carried over as review_translations.py wrote
    # them, for the lines that still read as they were approved. This job never
    # adds one: what it writes is a machine's line, and a machine line is never
    # "reviewed" (app.i18n.reviewed). So a marked line that had gone missing and
    # was translated again here loses its mark: nobody has read the new wording.
    before = old.get("strings") or {}
    kept = {x for x in old.get("reviewed") or [] if x not in forget and before.get(x) == strings.get(x)}
    reviewed = [x for x in old.get("reviewed") or [] if x in kept]
    by = {x: who for x, who in (old.get("reviewed_by") or {}).items() if x in kept}
    if reviewed:
        out["reviewed"] = reviewed
    if by:
        out["reviewed_by"] = by
    _save(kb_path, json.dumps(out, ensure_ascii=False, indent=1) + "\n")
    _save(ui_path, json.dumps(dict(sorted(ui.items())), ensure_ascii=False, indent=1) + "\n")


def prune(lang: str, kb_path: Path, ui_path: Path, kb_src: list[str]) -> int:
    """Drop the memory lines the app no longer shows, and their review marks."""
    have = load(kb_path).get("strings", {})
    gone = stale(have, kb_src)
    write(lang, kb_path, ui_path, {k: v for k, v in have.items() if k not in gone}, load(ui_path), None,
          translated=False, forget=frozenset(gone))
    return len(gone)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lang", default=",".join(MACHINE))
    ap.add_argument("--count", action="store_true", help="only count what would be sent")
    ap.add_argument("--prune", action="store_true",
                    help="drop memory lines whose English the backend no longer shows (spray verdicts kept)")
    ap.add_argument("--beams", type=int, default=4,
                    help="indictrans2 beam search width; 2 is about twice as fast, slightly rougher")
    ap.add_argument("--engine", choices=("api", "sarvam", "indictrans2"), default="api",
                    help="api: the app's voice layer (Bhashini, then Sarvam if its keys are set; "
                         "'sarvam' is the old name for it); indictrans2: AI4Bharat model run locally")
    args = ap.parse_args()
    langs = [x for x in args.lang.split(",") if x]
    written = tuple(x for x in TEXT_LANGS if x not in ("en", "hi", "mr"))  # Odia too: Krishi answers in it
    bad = [x for x in langs if x not in written]
    if bad:
        sys.exit(f"not a machine-translated language: {bad} (choose from {written})")

    engine = IndicTrans2() if args.engine == "indictrans2" and not args.count else None
    kb_src = backend_strings()
    ui_src = ui_strings()
    print(f"sources: {len(kb_src)} backend strings, {len(ui_src)} UI strings")
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    UI_OUT.mkdir(parents=True, exist_ok=True)
    for lang in langs:
        kb_path, ui_path = MEMORY_DIR / f"{lang}.json", UI_OUT / f"{lang}.json"
        kb_have = load(kb_path).get("strings", {})
        ui_have = load(ui_path)
        if args.prune:
            print(f"{lang}: {prune(lang, kb_path, ui_path, kb_src)} lines the app no longer shows, removed")
            continue
        kb_todo = to_translate(kb_src, kb_have)
        ui_todo = {k: v for k, v in ui_src.items() if k not in ui_have}
        chars = sum(map(len, kb_todo)) + sum(map(len, ui_todo.values()))
        print(f"{lang}: {len(kb_todo)} backend + {len(ui_todo)} UI strings to translate ({chars} chars)")
        if args.count or (not kb_todo and not ui_todo):
            continue
        t0 = time.time()
        texts = sorted(set(kb_todo) | set(ui_todo.values()))
        named = {x: glossary_name(x, lang) for x in texts if glossary_name(x, lang)}  # a bare term: its word
        texts = [x for x in texts if x not in named]
        report = lambda i, n, lang=lang: print(f"  {lang}: {i}/{n}", flush=True)  # noqa: E731

        def save(partial: dict[str, str], *, lang=lang, kb_path=kb_path, ui_path=ui_path,
                 kb_have=kb_have, kb_todo=kb_todo, ui_have=ui_have, ui_todo=ui_todo) -> None:
            write(lang, kb_path, ui_path, kb_have | {s: partial[s] for s in kb_todo if s in partial},
                  ui_have | {k: partial[v] for k, v in ui_todo.items() if v in partial}, engine)

        done = engine.translate(texts, lang, progress=report, save=save, beams=args.beams) if engine \
            else translate_many(texts, lang, progress=report)
        done.update(named)
        texts += list(named)
        kb_have.update({s: done[s] for s in kb_todo if s in done})
        ui_have.update({k: done[v] for k, v in ui_todo.items() if v in done})
        write(lang, kb_path, ui_path, kb_have, ui_have, engine)
        missing = len(texts) - len(done)
        print(f"  {lang}: {len(done)}/{len(texts)} translated in {time.time() - t0:.0f}s"
              f"{f'; {missing} left in English (failed or lost a placeholder)' if missing else ''}")


if __name__ == "__main__":
    main()
