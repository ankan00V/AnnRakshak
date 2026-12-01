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
