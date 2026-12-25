# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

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
    products = [p for p in kb.pesticides if not p.startswith("_")] + ["unobtainium 9000"] \
        + [h["name"]["en"] for h in kb.homemade.values()]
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
    them reads in English in the eight languages, and says so."""
    from app.i18n import MACHINE, lookup_reviewed

    for lang in (*MACHINE, "od"):
        for line in (d["en"] for group in (labelcheck.TITLES, labelcheck.VERDICTS) for d in group.values()):
            assert lookup_reviewed(line, lang) is None, (lang, line)
        v = labelcheck.check(kb, "glyphosate", "rice", None, lang)
        assert v["title"] == "Do not spray this" and v["message"].startswith("This is a weed killer"), lang
        assert v["in_english"] is True
        w = labelcheck.check(kb, "mancozeb", "rice", "rice_yellow_stem_borer", lang)
        assert w["code"] == "WRONG_CLASS" and w["message"].startswith("This is a fungicide"), lang
    for lang in ("en", "hi", "mr"):
        assert labelcheck.check(kb, "glyphosate", "rice", None, lang)["in_english"] is False


def test_no_memory_file_marks_a_line_reviewed_without_a_person_behind_it():
    import json

    from app.i18n import MACHINE, MEMORY_DIR, is_native_review

    for lang in (*MACHINE, "od"):
        path = MEMORY_DIR / f"{lang}.json"
        if not path.exists():
            continue
        memory = json.loads(path.read_text(encoding="utf-8"))
        by = memory.get("reviewed_by") or {}
        for line in memory.get("reviewed") or []:
            assert is_native_review(by.get(line)), (lang, line, by.get(line))
        # A mark for a line the file no longer holds is a claim about nothing.
        assert set(by) <= set(memory.get("reviewed") or []), lang


@pytest.mark.parametrize("by, counts", [
    ("native speaker", False), ("Native Bengali speaker", False), ("reviewer", False), ("  ", False),
    ("Claude (AI review with back-translation)", False), ("GPT-4 machine check", False),
    ("S. Murugan, native Tamil speaker, KVK Madurai", True), ("ਹਰਪ੍ਰੀਤ ਕੌਰ", True), ("Meena Patil", True),
    # The engines this project translates with, and other machines: an
    # engine's name in --reviewer is the likeliest way a machine pass gets in.
    ("Sarvam-Translate", False), ("IndicTrans2", False), ("bhashini", False), ("Groq llama-3", False),
    ("OpenAI o3", False), ("Google Translate", False), ("DeepL", False), ("Mistral", False),
    ("translation model", False), ("review bot", False), ("auto-translated", False),
    # A language code says which language, not who.
    ("native speaker (ta)", False), ("pa reviewer", False),
    # Whole words only: a surname that starts like a machine word is a person.
    ("Ramesh Botre", True), ("Anil Automkar", True),
])
def test_a_review_counts_only_when_it_names_a_person(by, counts):
    """"native speaker" was the old default written on every import, whoever
    filled the sheet in; three Bengali and Punjabi marks carried it from an AI
    reading pass. A role is not a name."""
    from app.i18n import is_native_review

    assert is_native_review(by) is counts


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
    rt.apply(sheet, "Claude, AI review", attested=True)
    out = json.loads((tmp_path / "ta.json").read_text(encoding="utf-8"))
    assert out["strings"][line] == "இதை தெளிக்க வேண்டாம்" and not out.get("reviewed")
    for machine in ("native speaker", "IndicTrans2", "Sarvam-Translate"):
        rt.apply(sheet, machine, attested=True)
        out = json.loads((tmp_path / "ta.json").read_text(encoding="utf-8"))
        assert not out.get("reviewed"), machine
    # A person's name, but nobody said that person read the lines.
    rt.apply(sheet, "S. Murugan")
    out = json.loads((tmp_path / "ta.json").read_text(encoding="utf-8"))
    assert not out.get("reviewed")
    rt.apply(sheet, "S. Murugan", attested=True)
    out = json.loads((tmp_path / "ta.json").read_text(encoding="utf-8"))
    assert out["reviewed"] == [line] and out["reviewed_by"] == {line: "S. Murugan"}


def test_the_translation_job_writes_no_review_marks(tmp_path, monkeypatch):
    import json

    import translate_i18n as job

    monkeypatch.setattr(job, "api_models", lambda: {"test-engine"})
    kb_path, ui_path = tmp_path / "ta.json", tmp_path / "ui.json"
    job.write("ta", kb_path, ui_path, {"Do not spray this": "இதை தெளிக்க வேண்டாம்"}, {}, None)
    assert "reviewed" not in json.loads(kb_path.read_text(encoding="utf-8"))
    native = {"reviewed": ["Do not spray this"], "reviewed_by": {"Do not spray this": "S. Murugan"}}
    kb_path.write_text(json.dumps({"strings": {"Do not spray this": "x"}, **native}), encoding="utf-8")
    job.write("ta", kb_path, ui_path, {"Do not spray this": "x", "New line": "y"}, {}, None)
    out = json.loads(kb_path.read_text(encoding="utf-8"))
    assert {k: out[k] for k in native} == native  # carried over exactly, nothing added


def test_a_marked_line_the_machine_writes_again_loses_its_mark(tmp_path, monkeypatch):
    """The spray warnings once went missing from the memory while their marks
    stayed. The next run would have put a machine's line under them."""
    import json

    import translate_i18n as job

    line = labelcheck.TITLES["stop"]["en"]
    monkeypatch.setattr(job, "api_models", lambda: {"test-engine"})
    kb_path, ui_path = tmp_path / "ta.json", tmp_path / "ui.json"
    kb_path.write_text(json.dumps({"strings": {}, "reviewed": [line], "reviewed_by": {line: "S. Murugan"}}),
                       encoding="utf-8")
    job.write("ta", kb_path, ui_path, {line: "a machine's line"}, {}, None)
    out = json.loads(kb_path.read_text(encoding="utf-8"))
    assert out["strings"] == {line: "a machine's line"} and not out.get("reviewed") and not out.get("reviewed_by")


def _review_files(tmp_path, monkeypatch, memory: dict, ui: dict):
    """review_translations.py on files of its own, and a way to import a sheet."""
    import csv
    import json

    import review_translations as rt

    (tmp_path / "ui").mkdir()
    (tmp_path / "ta.json").write_text(json.dumps(memory), encoding="utf-8")
    (tmp_path / "ui" / "ta.json").write_text(json.dumps(ui), encoding="utf-8")
    monkeypatch.setattr(rt, "MEMORY_DIR", tmp_path)
    monkeypatch.setattr(rt, "UI_DIR", tmp_path / "ui")

    def sign(rows: list[list[str]], reviewer: str, attested: bool) -> dict:
        sheet = tmp_path / "ta.csv"
        with sheet.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["where", "english", "machine", "correction", "already_reviewed"])
            w.writerows(rows)
        rt.apply(sheet, reviewer, attested=attested)
        return json.loads((tmp_path / "ta.json").read_text(encoding="utf-8"))

    return sign


def test_an_unsigned_sheet_does_not_change_a_line_a_native_speaker_approved(tmp_path, monkeypatch):
    """An AI's corrections land unmarked, but on an approved line they stood
    under the reviewer's name: the mark was there already."""
    line = labelcheck.TITLES["stop"]["en"]
    sign = _review_files(tmp_path, monkeypatch, {"strings": {line: "approved"}, "reviewed": [line],
                                                 "reviewed_by": {line: "S. Murugan"}}, {})
    for reviewer, attested in (("Claude, AI review", True), ("S. Murugan", False)):
        out = sign([["kb", line, "approved", "an AI's wording", ""]], reviewer, attested)
        assert out["strings"][line] == "approved", reviewer
    out = sign([["kb", line, "approved", "corrected", ""]], "Meena Patil", True)
    assert out["strings"][line] == "corrected" and out["reviewed_by"] == {line: "Meena Patil"}


def test_approving_a_screens_line_does_not_approve_the_machines_wording_of_it(tmp_path, monkeypatch):
    """The screens and the server share some sentences, each with its own
    translation, and one mark on the English covers both."""
    from translate_i18n import ui_strings

    key, english = next((k, en) for k, en in sorted(ui_strings().items()) if "{" not in en)
    sign = _review_files(tmp_path, monkeypatch, {"strings": {english: "a machine's line"}}, {key: "on the screen"})
    out = sign([[f"ui:{key}", english, "on the screen", "ok", ""]], "S. Murugan", True)
    assert out["reviewed"] == [english] and out["strings"][english] == "on the screen"


def test_a_prune_takes_the_review_marks_of_the_lines_it_removes(tmp_path):
    """A prune once dropped a line and carried its "reviewed" mark forward, so
    the file claimed a review of a line it no longer held."""
    import json

    import translate_i18n as job

    kept, gone = labelcheck.TITLES["stop"]["en"], "A sentence the app no longer says."
    kb_path, ui_path = tmp_path / "ta.json", tmp_path / "ui.json"
    kb_path.write_text(json.dumps({"strings": {kept: "இதை தெளிக்க வேண்டாம்", gone: "x"},
                                   "reviewed": [kept, gone],
                                   "reviewed_by": {kept: "S. Murugan", gone: "S. Murugan"}}), encoding="utf-8")
    assert job.prune("ta", kb_path, ui_path, [kept]) == 1
    out = json.loads(kb_path.read_text(encoding="utf-8"))
    assert out["strings"] == {kept: "இதை தெளிக்க வேண்டாம்"}
    assert out["reviewed"] == [kept] and out["reviewed_by"] == {kept: "S. Murugan"}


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


# --- the spray check agrees with the card ---------------------------------------

NOT_VETOED = ("NO_OBJECTION_FOUND", "CAUTION", "HOMEMADE_LISTED")


@pytest.mark.parametrize("target", sorted(kb.advisories))
def test_the_spray_check_never_refuses_what_the_card_itself_advises(target):
    """A farmer reads a product on the advice card and types it into the spray
    check. It said "Do not spray this" to the card's own Metarhizium for fall
    armyworm, Trichoderma for maize leaf blight and neem oil for maize aphid.
    Every spray the card gives is not vetoed; every seed treatment is called
    one; every home preparation it lists is recognised as listed."""
    crop = kb.targets[target]["crop"]
    adv = kb.advisories[target]

    def code(q):
        return labelcheck.check(kb, q, crop, target, "en")["code"]

    for r in adv["ladder"]:
        if r["tier"] == "chemical":
            name = kb.pesticides[r["ingredient"]]["name"]
            want = ("SEED_ONLY", "NO_OBJECTION_FOUND", "CAUTION") if r.get("use") == "seed" else NOT_VETOED
            assert code(name) in want, (target, name, code(name))
        for ing in r.get("ingredients") or []:
            for name in as_typed(ing):
                assert code(name) in ("SEED_ONLY", *NOT_VETOED), (target, name, code(name))
    for o in adv.get("organic") or []:
        want = ("SEED_ONLY", *NOT_VETOED) if o["use"] in ("seed", "root_dip") else NOT_VETOED
        for name in as_typed(o["ingredient"]):
            assert code(name) in want, (target, name, code(name))
    for h in adv.get("homemade") or []:
        prep = kb.homemade[h["prep"]]
        for name in (*prep["name"].values(), *prep["aliases"]):
            assert code(name) == "HOMEMADE_LISTED", (target, h["prep"], name)


def as_typed(ing: str) -> list[str]:
    """A product as the card prints it, and as a farmer types a bio-agent:
    its genus alone ("Trichoderma", "ट्राइकोडर्मा"), when that is a name we
    hold. "Bacillus" is not: it is Bt, an insecticide, and B. subtilis, a
    fungicide, and the check does not pick one for the farmer."""
    p = kb.pesticides[ing]
    out = [p["name"]]
    if p.get("kind") == "bio-agent":
        for n in (p["name"], *p.get("aliases", [])):
            genus = n.split()[0]
            if genus not in out and kb.pesticide_match(genus)[1] == len(genus):
                out.append(genus)
    return out


@pytest.mark.parametrize("genus", ["Trichoderma", "Pseudomonas", "Beauveria", "Metarhizium", "ट्राइकोडर्मा"])
def test_a_genus_alone_is_checked_as_the_product_the_register_supports_here(genus):
    """'Trichoderma' was the viride 1% WP's alias, so on maize banded leaf and
    sheath blight, whose card says to coat the seed with T. harzianum, the
    check said "not listed for Maize, do not use it". The answer is now for
    the product of that name the register supports best, and names it."""
    v = labelcheck.check(kb, genus, "maize", "maize_banded_leaf_sheath_blight", "en")
    if genus in ("Trichoderma", "ट्राइकोडर्मा"):
        assert v["code"] == "SEED_ONLY" and v["ingredient"] == "trichoderma_harzianum_2wp", v
        assert v["product"] == "Trichoderma harzianum 2% WP"
    for target in sorted(kb.advisories):
        crop = kb.targets[target]["crop"]
        candidates = kb.pesticide_candidates(genus)[0]
        best = labelcheck.check(kb, genus, crop, target, "en")
        each = {c: labelcheck.check(kb, kb.pesticides[c]["name"], crop, target, "en")["code"] for c in candidates}
        # Never a worse answer than the best of the products it could mean.
        assert best["ingredient"] in candidates and each[best["ingredient"]] == best["code"], (genus, target)
        assert labelcheck._support(best["code"]) == min(labelcheck._support(c) for c in each.values()), (genus, target)


def test_a_word_that_names_no_product_does_not_pick_one():
    """'Copper' begins copper oxychloride and copper hydroxide, two different
    chemicals; a mixture is never a stand-in for one of its actives."""
    assert kb.pesticide_candidates("copper")[0] == ["copper_oxychloride_50wp"]
    assert kb.pesticide_candidates("bacillus")[0] == [kb.match_pesticide("bacillus")]
    assert kb.pesticide_candidates("pyriproxyfen")[0] == ["pyriproxyfen_10ec"]
    assert kb.pesticide_candidates("trichoderma harzianum")[0] == ["trichoderma_harzianum_2wp"]


def test_kitchen_neem_oil_is_not_checked_as_the_registered_neem_ec():
    """'Neem oil' was an alias of Azadirachtin 0.15% EC, which is not
    registered on maize, so the check vetoed the neem oil spray the card
    gives. Neem oil is a preparation made at home; the EC keeps its own names."""
    v = labelcheck.check(kb, "neem oil", "rice", "rice_brown_planthopper", "en")
    assert v["code"] == "HOMEMADE_LISTED" and v["homemade"] == "neem_oil" and not v["is_veto"]
    assert v["ingredient"] is None and "not a registered product" in v["message"]
    hi = labelcheck.check(kb, "नीम तेल", "rice", "rice_brown_planthopper", "hi")
    assert hi["code"] == "HOMEMADE_LISTED" and "पंजीकृत" in hi["message"]
    # Not on the card for this problem: not refused as poison, but not waved through.
    other = labelcheck.check(kb, "neem oil", "maize", "maize_aphid", "en")
    assert other["code"] == "HOMEMADE_NOT_LISTED" and other["tone"] == "unknown" and other["is_veto"]
    # The bottled 1500 ppm product is still the registered EC.
    for q in ("neem oil 1500 ppm", "azadirachtin", "nimbecidine"):
        assert kb.match_pesticide(q) == "azadirachtin_0_15ec", q
    assert labelcheck.check(kb, "neem oil 1500 ppm", "cotton", "cotton_whitefly", "en")["code"] == "NO_OBJECTION_FOUND"


def test_a_neonicotinoid_on_whitefly_quotes_the_cards_own_warning():
    """'No objection found' to imidacloprid on whitefly, seconds after Krishi
    had printed 'whitefly resurges after both'. A family the card warns
    against turns the answer into that warning — registered, so not a veto,
    and not an all-clear either."""
    for q, crop, target in (("imidacloprid", "cotton", "cotton_whitefly"),
                            ("thiamethoxam", "cotton", "cotton_leaf_curl"),
                            ("cypermethrin", "cotton", "cotton_pink_bollworm"),
                            ("pyriproxyfen bifenthrin", "soybean", "soybean_yellow_mosaic")):
        v = labelcheck.check(kb, q, crop, target, "en")
        assert v["code"] == "CAUTION" and v["tone"] == "caution" and not v["is_veto"], (q, target, v["code"])
        assert v["title"] == "Read this warning first"
        warning = next(c["avoid"] for c in kb.advisories[target]["spray_cautions"])
        assert v["message"].endswith(warning), v["message"]
        mr = labelcheck.check(kb, q, crop, target, "mr")["message"]
        assert "पांढरी माशी" in mr and "{" not in mr
    # A product of neither family on the same pest is not cautioned.
    assert labelcheck.check(kb, "pyriproxyfen", "cotton", "cotton_whitefly", "en")["code"] == "NO_OBJECTION_FOUND"
    # The warning reads in English in a language no native speaker has checked.
    ta = labelcheck.check(kb, "imidacloprid", "cotton", "cotton_whitefly", "ta")
    assert ta["in_english"] and ta["message"].startswith("Our records list")


def test_a_reviewed_warning_frame_around_an_unreviewed_warning_reads_whole_in_english(tmp_path, monkeypatch):
    """A native speaker approved the CAUTION frame in Tamil, but not the card's
    warning it quotes. The message was half Tamil and half English and said
    it was not in English. Now it is all English and says so, until the
    warning is approved too; the sheet a reviewer gets carries that warning."""
    import json

    import review_translations as rt
    from app import i18n

    warning = next(c["avoid"] for c in kb.advisories["cotton_whitefly"]["spray_cautions"])
    assert warning in rt.safety_strings()
    frame = labelcheck.VERDICTS["CAUTION"]["en"]
    tamil_frame = "எங்கள் பதிவுகளில் இது உள்ளது, ஆனால் எச்சரிக்கை: {warning}"
    memory = {"strings": {frame: tamil_frame, warning: "வெள்ளை ஈ மீண்டும் பெருகும்"},
              "reviewed": [frame], "reviewed_by": {frame: "S. Murugan"}}
    monkeypatch.setattr(i18n, "MEMORY_DIR", tmp_path)
    try:
        (tmp_path / "ta.json").write_text(json.dumps(memory), encoding="utf-8")
        i18n.reviewed.cache_clear()
        i18n.memory.cache_clear()
        v = labelcheck.check(kb, "imidacloprid", "cotton", "cotton_whitefly", "ta")
        assert v["message"].startswith("Our records list") and v["message"].endswith(warning)
        assert v["in_english"] is True
        # Both approved: the whole message is in Tamil.
        memory["reviewed"].append(warning)
        memory["reviewed_by"][warning] = "S. Murugan"
        (tmp_path / "ta.json").write_text(json.dumps(memory), encoding="utf-8")
        i18n.reviewed.cache_clear()
        i18n.memory.cache_clear()
        v = labelcheck.check(kb, "imidacloprid", "cotton", "cotton_whitefly", "ta")
        assert v["message"] == tamil_frame.format(warning="வெள்ளை ஈ மீண்டும் பெருகும்")
        assert v["in_english"] is False
    finally:
        i18n.reviewed.cache_clear()
        i18n.memory.cache_clear()


def test_a_seed_treatment_is_called_one_not_a_spray():
    """Trichoderma on soybean leaf spot was "not listed for Soybean" while the
    same card said to coat the seed with it; carboxin on cotton bacterial
    blight was "no objection" though the register has it only on the seed."""
    for q, crop, target in (("trichoderma viride", "soybean", "soybean_frogeye_leaf_spot"),
                            ("carboxin", "cotton", "cotton_bacterial_blight"),
                            ("thiamethoxam 30 fs", "soybean", "soybean_yellow_mosaic"),
                            ("trichoderma harzianum", "maize", "maize_banded_leaf_sheath_blight")):
        v = labelcheck.check(kb, q, crop, target, "en")
        assert v["code"] == "SEED_ONLY" and v["is_veto"] and v["tone"] == "stop", (q, target, v["code"])
        assert "seed" in v["message"]


def test_every_verdict_and_heading_is_written_in_hindi_and_marathi():
    """Hindi and Marathi are written by hand, never left to the English."""
    import string

    def fields(text):
        return {f for _, f, _, _ in string.Formatter().parse(text) if f}

    for code, text in labelcheck.VERDICTS.items():
        for lang in ("hi", "mr"):
            assert text.get(lang) and fields(text[lang]) == fields(text["en"]), (code, lang)
    for tone, text in labelcheck.TITLES.items():
        assert text.get("hi") and text.get("mr"), tone
