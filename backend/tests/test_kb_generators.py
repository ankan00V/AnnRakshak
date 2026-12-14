"""The generators in data/ are how the knowledge base is made, so running them
must reproduce the committed KB exactly, and running them again must change
nothing.

verify_doses.py once split the shared provenance note on another generator's
wording; a second run appended its paragraph twice, and nothing noticed. A
hand edit to a generated part of the KB is the same failure the other way
round: the next regeneration would silently undo it."""

from __future__ import annotations

import importlib
import shutil
import sys
from pathlib import Path

import pytest

from app import config
from app.kb import load_kb

DATA = config.BACKEND_DIR.parent / "data"
GENERATED = ("advisories.json", "pesticides.json", "homemade.json")


def _module(name: str):
    if str(DATA) not in sys.path:
        sys.path.insert(0, str(DATA))
    return importlib.import_module(name)


def _copy_kb(tmp_path: Path) -> Path:
    kb_dir = tmp_path / "kb"
    shutil.copytree(config.KB_DIR, kb_dir)
    return kb_dir


def _restore_module_kb(monkeypatch, names):
    for name in names:
        mod = _module(name)
        monkeypatch.setattr(mod, "KB", mod.KB)


def test_the_generators_reproduce_the_committed_kb_and_change_nothing_on_a_second_run(tmp_path, monkeypatch):
    build_kb = _module("build_kb")
    _restore_module_kb(monkeypatch, build_kb.ORDER)
    kb_dir = _copy_kb(tmp_path)
    for run in (1, 2):
        build_kb.build(kb_dir, quiet=True)
        for name in GENERATED:
            ours = (kb_dir / name).read_text(encoding="utf-8")
            committed = (config.KB_DIR / name).read_text(encoding="utf-8")
            assert ours == committed, f"run {run}: data/build_kb.py changes backend/kb/{name}"
    load_kb(kb_dir)  # and what they write is a KB the loader accepts


def test_verify_doses_on_its_own_twice_keeps_one_provenance_paragraph(tmp_path, monkeypatch):
    mod = _module("verify_doses")
    monkeypatch.setattr(mod, "KB", _copy_kb(tmp_path))
    monkeypatch.setattr(sys, "argv", ["verify_doses.py"])
    import contextlib
    import io
    import json
    for _ in range(2):
        with contextlib.redirect_stdout(io.StringIO()):
            mod.main()
    adv = json.loads((mod.KB / "advisories.json").read_text(encoding="utf-8"))
    text = json.dumps(adv["_note"]) + json.dumps(adv["_provenance"])
    assert text.count("Every chemical rung is checked against the CIB&RC") == 1


def test_the_who_hazard_table_agrees_with_the_who_text():
    mod = _module("who_hazard")
    if not mod.RAW.exists():
        pytest.skip("the WHO 2019 classification text (data/raw/who) is not on this machine")
    assert mod.check() == []
