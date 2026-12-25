# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The README and docs/INTEGRATIONS.md say what the code says.

They are the first thing read by somebody deciding whether to believe the
rest, and every number in them had gone stale at least once: 620 tests, 15
kinds of question, 43 of 48 codes, a model two retrains old. The numbers are
counted by scripts/docs_stats.py; these tests hold the documents to them.
"""

import importlib.util
import json
import re

import pytest

from app.config import BACKEND_DIR, PROJECT_URL

ROOT = BACKEND_DIR.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
LANDING = ROOT / "frontend" / "landing" / "src" / "lib"


def _module(path: str):
    spec = importlib.util.spec_from_file_location(path.rpartition("/")[2].removesuffix(".py"), ROOT / path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


stats = _module("scripts/docs_stats.py")


@pytest.fixture(scope="module")
def known():
    return stats.facts()


@pytest.mark.parametrize("doc", stats.PUBLISHED)
def test_the_published_documents_say_the_numbers_the_code_has(doc, known):
    assert stats.wrong((ROOT / doc).read_text(encoding="utf-8"), known) == []


@pytest.mark.parametrize("pattern, names", stats.CLAIMS)
def test_every_number_that_is_checked_is_still_said_somewhere(pattern, names):
    """A sentence reworded past its pattern would be checked by nothing."""
    flat = " ".join(re.sub(r"\s+", " ", (ROOT / doc).read_text(encoding="utf-8")) for doc in stats.PUBLISHED)
    assert re.search(pattern, flat, re.I), f"no document says {names} the way docs_stats.py looks for it"


def test_a_wrong_number_is_caught_in_figures_and_in_words(known):
    assert stats.wrong("answers 15 kinds of question", known) == [f"“15 kinds of question” — darpan_questions is {known['darpan_questions']}"]
    assert stats.wrong("**eleven** or eleven languages in the menu", known)
    assert stats.wrong("43 of 48 knowledge-base\ntargets", known) and not stats.wrong("nothing counted here", known)


def test_the_readmes_model_section_is_the_published_record(monkeypatch):
    """Rebuilt here from ml/measured.json: neither can be edited alone."""
    pytest.importorskip("numpy")
    monkeypatch.syspath_prepend(str(ROOT / "ml"))
    evaluate = _module("ml/evaluate.py")
    record = json.loads(evaluate.RECORD.read_text(encoding="utf-8"))
    said = README.split(evaluate.START, 1)[1].split(evaluate.END, 1)[0].strip()
    assert said == evaluate.readme_block(record)


def test_the_published_record_is_of_the_model_that_is_released():
    record = json.loads((ROOT / "ml" / "measured.json").read_text(encoding="utf-8"))
    released = json.loads((ROOT / "ml" / "model_release.json").read_text(encoding="utf-8"))
    assert record["model_version"] == released["model_version"]
    assert record["measured"]["model_version"] == record["measured_live"]["model_version"] == record["model_version"]


def test_the_landing_page_quotes_the_measured_figures(known):
    """The browser bundle cannot reach these files, so it has its own copy."""
    said = {k: float(v) for k, v in re.findall(r"^  (\w+): ([\d.]+),", (LANDING / "measured.ts").read_text(encoding="utf-8"), re.M)}
    assert said == {"photos": known["photos_posted"], "rightPct": known["photos_right_pct"], "walks": known["walks"],
                    "walksRight": known["walks_right"], "kccCalls": known["kcc_calls"]}


def test_the_landing_page_links_to_the_project_the_server_names():
    assert f"REPO_URL = '{PROJECT_URL}'" in (LANDING / "project.ts").read_text(encoding="utf-8")


@pytest.mark.parametrize("doc", ["README.md", "docs/INTEGRATIONS.md", "frontend/landing/README.md"])
def test_every_file_a_document_links_to_or_runs_exists(doc):
    """Relative links, and every script named with its path."""
    text = (ROOT / doc).read_text(encoding="utf-8")
    links = [m for m in re.findall(r"\]\((?!https?:|#|mailto:)([^)#]+)", text)]
    scripts = re.findall(r"(?<![\w./*-])((?:backend|ml|data|scripts|deploy|docs|frontend)/[\w./-]+\.(?:py|sh|json|md|ts|tsx|mjs))\b", text)
    # Beside the trained weights, which travel as a release and not in the repository.
    absent = {f"ml/artifacts/{n}.json" for n in ("meta", "split", "sample_outcomes")}
    here = (ROOT / doc).parent
    missing = [x for x in links if not (here / x).exists()] + [x for x in scripts if x not in absent and not (ROOT / x).exists()]
    assert missing == []
