"""The spray check and the knowledge base behind it: it must answer every
problem the app knows, in every language, and never contradict the advice the
app itself gives."""

from __future__ import annotations

import pytest

from app.engine import labelcheck
from app.kb import TARGET_KINDS, get_kb

kb = get_kb()
LANGS = ("en", "hi", "mr", "ta", "bn")


def test_every_kind_of_problem_has_an_answer():
    """A kind the check did not know was a KeyError and a 500 — on leaf
    reddening, herbicide damage and potassium shortage, the problems a farmer
    is most tempted to spray for."""
    assert set(labelcheck.CLASS_FITS) == set(TARGET_KINDS) == set(labelcheck.PROBLEM_KIND)
    assert {t["kind"] for t in kb.targets.values()} <= set(TARGET_KINDS)


@pytest.mark.parametrize("target", sorted(kb.targets))
def test_the_spray_check_answers_every_target_for_every_product(target):
    crop = kb.targets[target]["crop"]
    products = [p for p in kb.pesticides if not p.startswith("_")] + ["unobtainium 9000"]
    for product in products:
        for lang in LANGS:
            v = labelcheck.check(kb, product, crop, target, lang)
            assert v["code"] in labelcheck.VERDICTS and v["title"] and v["message"], (target, product, lang)
            assert "{" not in v["message"], (target, product, lang, v["message"])


@pytest.mark.parametrize("target", ["cotton_leaf_reddening", "cotton_herbicide_damage",
                                    "soybean_potassium_deficiency"])
def test_no_pesticide_is_waved_through_for_a_shortage_or_a_disorder(target):
    crop = kb.targets[target]["crop"]
    for product in ("mancozeb", "imidacloprid", "neem", "Trichoderma viride"):
        v = labelcheck.check(kb, product, crop, target, "en")
        assert v["code"] == "WRONG_CLASS" and v["is_veto"] and v["tone"] == "stop", (target, product)
        assert "no pesticide treats" in v["message"]
    mr = labelcheck.check(kb, "mancozeb", crop, target, "mr")["message"]
    assert "कीटकनाशक" in mr and "{" not in mr


# --- the warnings in the machine-translated languages -----------------------

def test_every_reviewed_line_has_its_translation():
    """A line listed as reviewed with no translation behind it shows English
    while the file claims otherwise: that is how "Do not spray this" reached
    Tamil and Punjabi farmers in English for a month."""
    import json

    from app.i18n import MACHINE, MEMORY_DIR
    from translate_i18n import UI_OUT, ui_strings

    ui_src = ui_strings()
    for lang in MACHINE:
        path = MEMORY_DIR / f"{lang}.json"
        if not path.exists():
            continue
        memory = json.loads(path.read_text(encoding="utf-8"))
        ui = json.loads((UI_OUT / f"{lang}.json").read_text(encoding="utf-8"))
        ui_lines = {ui_src[k] for k in ui if k in ui_src}
        for line in memory.get("reviewed") or []:
            assert memory["strings"].get(line) or line in ui_lines, (lang, line)


def test_a_pesticide_verdict_stays_english_until_a_native_speaker_reviews_it():
    """The spray verdicts were once shown in Tamil, Telugu and five more on an
    AI's word alone. No native speaker has approved them yet, so every one of
    them reads in English in the seven languages, and says so."""
    for lang in ("ta", "pa", "bn", "te", "kn", "ml", "gu"):
        v = labelcheck.check(kb, "glyphosate", "rice", None, lang)
        assert v["title"] == "Do not spray this" and v["message"].startswith("This is a weed killer"), lang
        assert v["in_english"] is True
        w = labelcheck.check(kb, "mancozeb", "rice", "rice_yellow_stem_borer", lang)
        assert w["code"] == "WRONG_CLASS" and w["message"].startswith("This is a fungicide"), lang
    for lang in ("en", "hi", "mr"):
        assert labelcheck.check(kb, "glyphosate", "rice", None, lang)["in_english"] is False


def test_no_memory_file_marks_a_line_reviewed_without_a_person_behind_it():
    import json

    from app.i18n import AI_REVIEWER, MACHINE, MEMORY_DIR

    for lang in (*MACHINE, "od"):
        path = MEMORY_DIR / f"{lang}.json"
        if not path.exists():
            continue
        memory = json.loads(path.read_text(encoding="utf-8"))
        by = memory.get("reviewed_by") or {}
        for line in memory.get("reviewed") or []:
            assert by.get(line) and not AI_REVIEWER.search(by[line]), (lang, line, by.get(line))


def test_an_ai_review_never_unlocks_a_translated_warning(tmp_path, monkeypatch):
    """Even if a file says so: a line approved by a model shows in English."""
    import json

    from app import i18n

    line = labelcheck.TITLES["stop"]["en"]
    memory = {"strings": {line: "இதை தெளிக்க வேண்டாம்"}, "reviewed": [line]}
    monkeypatch.setattr(i18n, "MEMORY_DIR", tmp_path)
    for by, shown in (({line: "Claude (AI review with back-translation)"}, None),
                      ({}, None),
                      ({line: "S. Murugan, native Tamil speaker, KVK Madurai"}, "இதை தெளிக்க வேண்டாம்")):
        (tmp_path / "ta.json").write_text(json.dumps(memory | {"reviewed_by": by}), encoding="utf-8")
        i18n.reviewed.cache_clear()
        i18n.memory.cache_clear()
        assert i18n.lookup_reviewed(line, "ta") == shown, by
    i18n.reviewed.cache_clear()
    i18n.memory.cache_clear()


def test_importing_an_ai_filled_sheet_marks_nothing_reviewed(tmp_path, monkeypatch):
    import csv
    import json

    import review_translations as rt

    line = labelcheck.TITLES["stop"]["en"]
    (tmp_path / "ta.json").write_text(json.dumps({"strings": {}}), encoding="utf-8")
    (tmp_path / "ui").mkdir()
    monkeypatch.setattr(rt, "MEMORY_DIR", tmp_path)
    monkeypatch.setattr(rt, "UI_DIR", tmp_path / "ui")
    sheet = tmp_path / "ta.csv"
    with sheet.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["where", "english", "machine", "correction", "already_reviewed"])
        w.writerow(["kb", line, "", "இதை தெளிக்க வேண்டாம்", ""])
    rt.apply(sheet, "Claude, AI review")
    out = json.loads((tmp_path / "ta.json").read_text(encoding="utf-8"))
    assert out["strings"][line] == "இதை தெளிக்க வேண்டாம்" and not out.get("reviewed")
    rt.apply(sheet, "S. Murugan")
    out = json.loads((tmp_path / "ta.json").read_text(encoding="utf-8"))
    assert out["reviewed"] == [line] and out["reviewed_by"] == {line: "S. Murugan"}


def test_the_translation_job_writes_no_review_marks(tmp_path, monkeypatch):
    import json

    import translate_i18n as job

    monkeypatch.setattr(job, "api_model", lambda: "test-engine")
    kb_path, ui_path = tmp_path / "ta.json", tmp_path / "ui.json"
    job.write("ta", kb_path, ui_path, {"Do not spray this": "இதை தெளிக்க வேண்டாம்"}, {}, None)
    assert "reviewed" not in json.loads(kb_path.read_text(encoding="utf-8"))
    native = {"reviewed": ["Do not spray this"], "reviewed_by": {"Do not spray this": "S. Murugan"}}
    kb_path.write_text(json.dumps({"strings": {}, **native}), encoding="utf-8")
    job.write("ta", kb_path, ui_path, {"Do not spray this": "x", "New line": "y"}, {}, None)
    out = json.loads(kb_path.read_text(encoding="utf-8"))
    assert {k: out[k] for k in native} == native  # carried over exactly, nothing added


def test_a_prune_keeps_the_spray_verdicts():
    from translate_i18n import backend_strings, stale

    have = {d["en"]: "x" for d in labelcheck.VERDICTS.values()} | {"A sentence the app no longer says.": "x"}
    assert stale(have, backend_strings()) == ["A sentence the app no longer says."]


def test_the_translation_job_keeps_the_spray_verdicts_but_never_sends_them():
    from translate_i18n import backend_strings, review_only_strings, to_translate

    collected = set(backend_strings())
    warnings = {d["en"] for group in (labelcheck.TITLES, labelcheck.VERDICTS, labelcheck.CLASS_WORDS,
                                      labelcheck.PROBLEM_KIND) for d in group.values()}
    assert warnings <= collected and warnings <= review_only_strings()
    assert not warnings & set(to_translate(sorted(collected), {}))
