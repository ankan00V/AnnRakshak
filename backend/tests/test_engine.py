# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The guarantees the product rests on, tested at the function level."""

import contextlib
import copy
import io
from datetime import date, datetime, timedelta

import pytest

from app import clock
from app import config
from app.config import FLOOR, GATE, MARGIN, PRIOR_MAX_BIAS
from app.engine import advisory, assign, doubt, gate, labelcheck, prior, risk, vision
from app.engine.gate import Prediction, TopK, decide
from app.engine.weather import Day, Window
from app.kb import get_kb, validate

kb = get_kb()
_REAL_MODEL = vision._real_model


def topk(*pairs, **kw):
    return TopK([Prediction(t, c) for t, c in pairs], "test", is_stub=False, **kw)


def run_gate(tk, crop="rice"):
    return decide(
        tk, farm_crop=crop,
        tier_of=lambda t: kb.targets.get(t, {}).get("tier"),
        has_advisory=lambda t: t in kb.advisories,
        cue_for=kb.cue_for,
    )


# --- gate ------------------------------------------------------------------

def test_gate_advises_when_confident_and_clear():
    d = run_gate(topk(("rice_bacterial_leaf_blight", 0.85), ("rice_brown_spot", 0.1)))
    assert (d.outcome, d.reason) == ("advise", "ABOVE_GATE")
    assert len(d.alternatives) == 2  # alternatives shown even when advising


def test_gate_asks_when_torn_and_a_cue_exists():
    d = run_gate(topk(("rice_brown_spot", 0.51), ("rice_bacterial_leaf_blight", 0.42)))
    assert d.outcome == "clarify" and d.cue_id == "blb_vs_brown_spot_tip"


def test_gate_escalates_when_torn_without_a_cue():
    d = run_gate(topk(("rice_false_smut", 0.5), ("rice_sheath_blight", 0.45)))
    assert (d.outcome, d.reason) == ("escalate", "AMBIGUOUS_NO_CUE")


def test_gate_escalates_below_floor():
    d = run_gate(topk(("rice_brown_spot", FLOOR - 0.01), ("rice_false_smut", 0.1)))
    assert (d.outcome, d.reason) == ("escalate", "BELOW_FLOOR")


def test_gate_escalates_clear_but_under_gate():
    d = run_gate(topk(("rice_brown_spot", GATE - 0.02), ("rice_false_smut", 0.1)))
    assert (d.outcome, d.reason) == ("escalate", "BELOW_GATE")


def test_gate_escalates_crop_mismatch():
    d = run_gate(topk(("maize_aphid", 0.95), ("rice_brown_spot", 0.02)), crop="rice")
    assert d.reason == "CROP_MISMATCH"


def test_gate_escalates_inspection_tier_even_when_confident():
    d = run_gate(topk(("rice_brown_planthopper", 0.95), ("rice_brown_spot", 0.02)))
    assert (d.outcome, d.reason) == ("escalate", "NOT_PHOTO_DIAGNOSABLE")


def test_gate_asks_for_retake_on_non_crop_photo():
    d = run_gate(topk(("rice_brown_spot", 0.99), ("rice_false_smut", 0.0),
                      out_of_scope=True, oos_reason="NOT_A_CROP_PHOTO"))
    assert d.outcome == "retake"


def test_gate_sends_an_unfamiliar_crop_photo_to_an_expert_not_back_to_the_farmer():
    # A real maize whorl chewed by fall armyworm scored below the familiarity bar
    # and was told "this is not a crop photo". A photo that is mostly plant is a
    # crop photo whatever the bank says, so it goes to a human.
    d = run_gate(topk(("maize_fall_armyworm", 0.25), ("maize_aphid", 0.23),
                      out_of_scope=True, oos_reason="UNFAMILIAR_PHOTO"), crop="maize")
    assert (d.outcome, d.reason) == ("escalate", "UNFAMILIAR_PHOTO")


class FakeModel:
    """A Classifier with no weights: says what it is told, with both photo
    screens loaded unless a test takes one away. Each test sets what the
    photo reads as."""

    version, temperature = "test-0", 1.0
    preds = [("maize_fall_armyworm", 0.25), ("maize_aphid", 0.23)]
    fam = 0.1
    familiar_min = 0.5
    other = False
    bank = other_bank = object()

    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)

    @property
    def screens_ready(self):
        return self.bank is not None and self.other_bank is not None

    def look(self, img, k=3, with_heatmap=True):
        from app.engine.model import Reading
        return Reading(self.preds, self.fam, None, {"grid": [[0.0]]} if with_heatmap else None)

    def survey(self, imgs, k=3):  # no part of it is familiar either
        return [(self.preds, self.fam) for _ in imgs]

    def is_familiar(self, fam):
        return fam is not None and fam >= self.familiar_min

    def other_plant(self, feat, fam):
        return self.other


@contextlib.contextmanager
def serving(model):
    vision._loaded.cache_clear()
    try:
        vision._real_model = lambda: model  # type: ignore[assignment]
        yield
    finally:
        vision._real_model = _REAL_MODEL
        vision._loaded.cache_clear()


def _jpeg(im) -> bytes:
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def test_vegetation_decides_retake_versus_expert_for_an_unfamiliar_photo():
    from app.config import CLEARLY_VEGETATION
    from tests.photos import leaf

    with serving(FakeModel(fam=0.35)):  # unfamiliar, but as familiar as a plant photo gets
        leafy = leaf(size=(64, 64))
        assert vision.vegetation_fraction(leafy) >= CLEARLY_VEGETATION
        assert vision.classify(_jpeg(leafy), "maize").oos_reason == "UNFAMILIAR_PHOTO"
        assert vision.classify(_jpeg(leaf(size=(64, 64), grey=True)), "maize").oos_reason == "NOT_A_CROP_PHOTO"


def test_green_that_is_not_a_plant_is_sent_back_not_to_an_expert():
    """Green cloth, a painted wall, a phone screen showing green: plenty of
    plant colour and unfamiliar to the model, so they used to land in the
    district's expert queue as 'unfamiliar crop photos'. One flat hue is not a
    plant; a leaf photo the model finds unfamiliar still goes to an expert."""
    import numpy as np
    from PIL import Image

    from app.config import MIN_HUE_SPREAD
    from tests.photos import leaf

    weave = np.sign(np.sin(np.arange(160) / 2))
    cloth = np.clip(np.array([40, 150, 60]) + 45 * weave[None, :, None] * weave[:, None, None], 0, 255)
    gradient = np.zeros((120, 120, 3), dtype="uint8")
    gradient[..., 1] = np.linspace(90, 220, 120, dtype="uint8")[None, :]
    cloth_im = Image.fromarray(cloth.astype("uint8"))
    assert vision.hue_spread(cloth_im) < MIN_HUE_SPREAD <= vision.hue_spread(leaf())
    with serving(FakeModel(fam=0.35)):  # unfamiliar
        assert vision.classify(_jpeg(cloth_im), "rice").oos_reason == "NOT_A_CROP_PHOTO"
        # No detail at all: what a phone sees when it never focused.
        assert vision.classify(_jpeg(Image.new("RGB", (120, 120), (40, 160, 60))), "rice").oos_reason == "BLURRY"
        assert vision.classify(_jpeg(Image.fromarray(gradient)), "rice").oos_reason == "BLURRY"
    for reason in ("NOT_A_CROP_PHOTO", "BLURRY"):
        assert run_gate(topk(("rice_brown_spot", 0.9), out_of_scope=True, oos_reason=reason)).outcome == "retake"


def test_hue_spread_tells_one_flat_green_from_a_leaf():
    from PIL import Image

    from tests.photos import leaf

    assert vision.hue_spread(Image.new("RGB", (64, 64), (40, 160, 60))) < 0.1
    assert vision.hue_spread(Image.new("RGB", (64, 64), (128, 128, 128))) == 0.0  # no colour to measure
    assert vision.hue_spread(leaf()) > 5


def test_cloth_of_exactly_one_hue_is_sent_back_not_queued_for_an_expert():
    """Every pixel on one hue makes the mean direction's length come out a hair
    over 1 in floating point, and the spread came out NaN. NaN is never below
    the bar, so a sharp green cloth of one dye reached the district's expert
    queue as an 'unfamiliar crop photo' instead of going back for a retake."""
    import numpy as np
    from PIL import Image

    from app.config import MIN_HUE_SPREAD

    weave = np.sign(np.sin(np.arange(160) / 2))
    shade = 1 + 0.3 * weave[None, :, None] * weave[:, None, None]   # light and dark, one hue
    cloth = Image.fromarray(np.clip(np.array([58, 130, 40]) * shade, 0, 255).astype("uint8"))
    assert len(np.unique(np.asarray(cloth.convert("HSV"))[..., 0])) == 1
    for im in (cloth, Image.new("RGB", (64, 64), (58, 130, 40))):
        spread = vision.hue_spread(im)
        assert spread == spread and 0.0 <= spread < MIN_HUE_SPREAD   # a number, and a small one
    png = io.BytesIO()
    cloth.save(png, format="PNG")   # lossless: a JPEG would add hues of its own
    with serving(FakeModel(fam=0.35)):  # unfamiliar
        assert vision.classify(png.getvalue(), "rice").oos_reason == "NOT_A_CROP_PHOTO"


def test_a_blurred_photo_is_retaken_not_read():
    """Out of focus, the model's mistakes pile onto a few classes at high
    confidence. The same leaf, sharp, is read; blurred, the farmer is asked to
    hold steady and take it again — even though the model would have answered."""
    from tests.photos import leaf

    with serving(FakeModel(preds=[("rice_brown_spot", 0.97), ("rice_blast", 0.01)], fam=0.9)):
        sharp = vision.classify(_jpeg(leaf(size=(640, 480))), "rice")
        assert not sharp.out_of_scope
        blurred = vision.classify(_jpeg(leaf(size=(640, 480), blur=12)), "rice")
        assert (blurred.out_of_scope, blurred.oos_reason) == (True, "BLURRY")
    d = run_gate(blurred)
    assert (d.outcome, d.reason) == ("retake", "BLURRY")


def test_the_stub_refuses_a_blurred_photo_too():
    """The image checks are real in both modes: the labelled stub never turns
    a smear into a canned scenario."""
    from tests.photos import leaf

    blurred = vision.classify(_jpeg(leaf(size=(640, 480), blur=12)), "rice")
    assert blurred.is_stub and blurred.oos_reason == "BLURRY"


def test_another_plant_is_sent_back_before_it_can_be_advised():
    """A weed, a bean or a tomato leaf the model finds perfectly familiar still
    gets no disease name: it is nearer the photos of other plants than our
    crops, and the farmer is asked for a leaf of their own crop."""
    from tests.photos import leaf

    cotton_wilt = [("cotton_wilt", 0.97), ("cotton_healthy", 0.01)]
    with serving(FakeModel(preds=cotton_wilt, fam=0.9, other=True)):
        t = vision.classify(_jpeg(leaf()), "cotton")
    assert (t.out_of_scope, t.oos_reason) == (True, "OTHER_PLANT")
    assert run_gate(t, crop="cotton").outcome == "retake"
    with serving(FakeModel(preds=cotton_wilt, fam=0.9)):
        assert not vision.classify(_jpeg(leaf()), "cotton").out_of_scope


@pytest.mark.parametrize("missing", ["bank", "other_bank"])
def test_a_missing_photo_screen_sends_every_photo_to_an_expert(missing):
    """Without a screen nothing tells a weed or a face from a crop photo. The
    model used to answer anyway (familiarity said yes to everything); now no
    photo is answered by the model alone, and it is not a retake either — the
    farmer's photo may be fine."""
    from tests.photos import leaf

    with serving(FakeModel(preds=[("rice_brown_spot", 0.97), ("rice_blast", 0.01)], fam=0.9, **{missing: None})):
        t = vision.classify(_jpeg(leaf()), "rice")
    assert t.oos_reason == "PHOTO_CHECKS_MISSING"
    assert (run_gate(t).outcome, run_gate(t).reason) == ("escalate", "PHOTO_CHECKS_MISSING")


def test_an_unfamiliar_wide_photo_marks_the_part_to_photograph_up_close():
    # A wide shot of a field can be unfamiliar as a whole while one part of it
    # looks like the close-ups the model learnt from: the false smut panicle in
    # a green canopy. That part is marked for a close-up. It does not answer for
    # the photo, which still goes to an expert: read from a part, held-out
    # photos were advised wrongly more often than rightly.
    from tests.photos import leaf

    familiar_part = 4  # the middle of the 3x3 grid of half-size squares

    class WideShot(FakeModel):
        preds = [("rice_bacterial_leaf_blight", 0.5), ("rice_false_smut", 0.3)]
        fam = 0.4

        def survey(self, imgs, k=3):
            return [([("rice_false_smut", 0.9)], 0.8 if i == familiar_part else 0.3) for i in range(len(imgs))]

    with serving(WideShot()):
        topk = vision.classify(_jpeg(leaf(size=(200, 200))), "rice")
        assert (topk.out_of_scope, topk.oos_reason) == (True, "UNFAMILIAR_PHOTO")
        assert topk.predictions[0].target == "rice_bacterial_leaf_blight"  # the whole photo's, not the part's
        assert topk.heatmap["closer_region"] == [0.25, 0.25, 0.75, 0.75]


def test_gate_healthy_is_advise_without_treatment():
    d = run_gate(topk(("rice_healthy", 0.95), ("rice_brown_spot", 0.03)))
    assert (d.outcome, d.reason) == ("advise", "HEALTHY")
    # Sure enough for most answers is not sure enough to say nothing is wrong.
    d = run_gate(topk(("rice_healthy", 0.9), ("rice_brown_spot", 0.05)))
    assert (d.outcome, d.reason) == ("escalate", "HEALTHY_BELOW_GATE")


@pytest.mark.parametrize("c1", [i / 20 for i in range(21)])
@pytest.mark.parametrize("gap", [0.0, 0.05, 0.14, 0.16, 0.5])
def test_gate_always_exactly_one_outcome(c1, gap):
    c2 = max(0.0, c1 - gap)
    d = run_gate(topk(("rice_brown_spot", c1), ("rice_bacterial_leaf_blight", c2)))
    assert d.outcome in {"advise", "clarify", "escalate"}
    if d.outcome == "advise":
        assert c1 >= GATE and c1 - c2 >= MARGIN


# --- Doubt Doctor ----------------------------------------------------------

def test_doubt_yes_and_no_resolve_to_each_side():
    cue = kb.cue_for("rice_brown_spot", "rice_bacterial_leaf_blight")
    assert doubt.resolve(cue, "yes") == "rice_bacterial_leaf_blight"
    assert doubt.resolve(cue, "no") == "rice_brown_spot"


def test_doubt_cant_tell_escalates_never_tiebreaks():
    cue = kb.cue_for("rice_brown_spot", "rice_bacterial_leaf_blight")
    assert doubt.resolve(cue, "unknown") is None
    assert doubt.resolve(cue, "maybe") is None


# --- prior -----------------------------------------------------------------

def test_prior_cap_cannot_cross_a_band():
    # Maximum history in favour of the runner-up of an ambiguous pair.
    tk = topk(("rice_brown_spot", 0.5), ("rice_bacterial_leaf_blight", 0.49))
    biased = prior.apply_prior(tk, {"rice_brown_spot": (999, 0)})
    top = biased.predictions[0]
    assert top.confidence - tk.predictions[0].confidence <= PRIOR_MAX_BIAS + 1e-9
    assert run_gate(biased).outcome != "advise"
    # A below-floor prediction stays out of advise however much history.
    low = prior.apply_prior(topk(("rice_brown_spot", FLOOR - 0.01), ("rice_false_smut", 0.0)),
                            {"rice_brown_spot": (999, 0)})
    assert run_gate(low).outcome == "escalate"


@pytest.mark.parametrize(("crop", "pair", "was"), [
    # Below its own 0.95 bar: an expert's, or the look-alike question.
    ("soybean", (("soybean_yellow_mosaic", 0.91), ("soybean_healthy", 0.03)), {"escalate", "clarify"}),
    # Below the global gate: an expert's.
    ("maize", (("maize_common_rust", 0.67), ("maize_healthy", 0.05)), {"escalate"}),
    # Two guesses 0.12 apart: a question, not a clear call.
    ("rice", (("rice_brown_spot", 0.80), ("rice_bacterial_leaf_blight", 0.68)), {"clarify", "escalate"}),
])
def test_history_never_carries_a_photo_across_a_bar(crop, pair, was):
    """Ten net confirmations in the district add the full nudge (+0.05). That
    used to lift 0.91 over a 0.95 bar and 0.67 over the 0.70 gate, turning an
    expert's case into direct advice; the gate now judges the model's own
    confidence, so history changes nothing about how sure the app is."""
    tk = topk(*pair)
    before = run_gate(tk, crop=crop)
    after = run_gate(prior.apply_prior(tk, {pair[0][0]: (10, 0)}), crop=crop)
    assert before.outcome in was
    assert (after.outcome, after.reason) == (before.outcome, before.reason)
    assert after.confidence == pytest.approx(pair[0][1])  # what the photo showed, not the nudge


def test_history_against_a_label_still_makes_the_gate_careful():
    """A label experts keep correcting is pushed down, and that is kept: it
    can only send a photo to a person, never towards a confident answer."""
    tk = topk(("rice_brown_spot", 0.72), ("rice_false_smut", 0.05))
    assert run_gate(tk).outcome == "advise"
    corrected = run_gate(prior.apply_prior(tk, {"rice_brown_spot": (0, 10)}))
    assert (corrected.outcome, corrected.reason) == ("escalate", "BELOW_GATE")


def test_history_may_reorder_two_close_guesses_but_not_settle_them():
    """The nudge decides which of two close guesses is asked about first; the
    question is still asked."""
    tk = topk(("rice_bacterial_leaf_blight", 0.47), ("rice_brown_spot", 0.45))
    biased = prior.apply_prior(tk, {"rice_brown_spot": (10, 0)})
    assert biased.predictions[0].target == "rice_brown_spot"
    assert run_gate(biased).reason in ("AMBIGUOUS", "AMBIGUOUS_NO_CUE")


def test_prior_is_reported():
    biased = prior.apply_prior(topk(("rice_brown_spot", 0.6), ("rice_false_smut", 0.1)),
                               {"rice_brown_spot": (5, 0)})
    assert biased.prior_bias == {"rice_brown_spot": pytest.approx(PRIOR_MAX_BIAS / 2)}


# --- knowledge base & advisories -------------------------------------------

def test_every_advisory_is_chemical_last_and_cited():
    for target in kb.advisories:
        a = advisory.compose(kb, target, "en", area_acres=2)
        tiers = [r["tier"] for r in a["ladder"]]
        assert tiers == sorted(tiers, key=["cultural", "biological", "chemical"].index)
        assert tiers[0] != "chemical"
        assert a["citations"] and a["what_to_avoid"]


def test_kb_refuses_chemical_first_ladder():
    bad = copy.deepcopy(kb)
    lad = bad.advisories["rice_brown_spot"]["ladder"]
    lad.insert(0, lad.pop())
    assert any("chemical" in e for e in validate(bad))


def test_icar_technologies_link_to_real_targets_and_institutes():
    assert kb.technologies and not validate(kb)
    faw = {t["id"] for t in kb.technologies_for(target="maize_fall_armyworm", audience="farmer")}
    assert {"nbair_bt25_faw", "nbair_ma35_faw", "nbair_spfrnpv_faw"} <= faw
    assert "nbair_faw_lure" not in faw  # official-only item stays out of farmer advice


def test_kb_refuses_technology_on_unknown_target_or_missing_language():
    bad = copy.deepcopy(kb)
    bad.technologies[0]["targets"] = ["rice_ghost_pest"]
    assert any("unknown target" in e for e in validate(bad))
    bad = copy.deepcopy(kb)
    farmer = next(t for t in bad.technologies if t["audience"] == "farmer")
    del farmer["summary"]["mr"]
    assert any("summary missing mr" in e for e in validate(bad))


def test_advisory_carries_icar_options_with_contact():
    a = advisory.compose(kb, "rice_leaf_folder", "hi", area_acres=2)
    ids = [o["id"] for o in a["icar_options"]]
    assert "nrri_tricho_tc" in ids
    card = next(o for o in a["icar_options"] if o["id"] == "nrri_tricho_tc")
    assert card["institute"]["phone"] and card["lead_time_days"] == 45 and card["supply"]


def test_every_rule_has_at_least_two_tasks_in_every_language():
    for target, rule in kb.rules.items():
        for lang in ("en", "hi", "mr"):
            assert len(rule["tasks"][lang]) >= 2, (target, lang)


def test_dose_scales_with_field_area():
    a1 = advisory.compose(kb, "rice_brown_spot", "en", area_acres=1)
    a2 = advisory.compose(kb, "rice_brown_spot", "en", area_acres=2)
    q1 = next(r for r in a1["ladder"] if r["tier"] == "chemical")["quantity"]["amount"]
    q2 = next(r for r in a2["ladder"] if r["tier"] == "chemical")["quantity"]["amount"]
    assert q2 == pytest.approx(2 * q1)


def _safety_lines(card: dict) -> list[str]:
    """Every line of an advice card that names a pesticide or a preparation,
    gives a dose or says what not to spray."""
    keys = ("timing", "label_rule", "waiting", "dose", "for_field", "name")
    out = list(card["what_to_avoid"])
    for r in [*(r for r in card["ladder"] if r["tier"] == "chemical"), *card["organic"], *card["homemade"]]:
        out += [r[k] for k in keys if r.get(k)] + list(r.get("recipe") or [])
        if r.get("hazard"):
            out.append(r["hazard"]["label"])
    return out + ([card["chemical_none"]] if card.get("chemical_none") else [])


@pytest.mark.parametrize("target", ["cotton_whitefly", "rice_blast", "soybean_tobacco_caterpillar"])
def test_the_advice_cards_pesticide_lines_in_a_machine_language_are_reviewed_or_english(monkeypatch, target):
    """Krishi's answers kept pesticide lines to reviewed translations; the
    advice card its "open advice" button leads to still gave Tamil farmers
    the machine's "Do not spray ..." and every dose. With nothing approved,
    the card's safety lines are the English card's, and it says so."""
    from app import i18n
    monkeypatch.setattr(advisory, "lookup_reviewed", lambda en, lang: None)
    ta = advisory.compose(kb, target, "ta", area_acres=2)
    en = advisory.compose(kb, target, "en", area_acres=2)
    assert _safety_lines(ta) == _safety_lines(en)
    assert ta["in_english"] and not en["in_english"]
    assert i18n.lookup(en["what_to_avoid"][0], "ta")  # there is a machine one, unused
    # The rest is the ordinary translation: what the problem is.
    assert ta["name"] != en["name"]


def test_the_advice_card_uses_a_line_once_every_part_of_it_is_approved(monkeypatch):
    """A dose line is a template and a unit: both approved, it is shown in the
    language; the unit alone unapproved, the whole line is the English, never
    a Tamil sentence with an English unit in it."""
    approved = lambda en, lang: f"«{en}»"  # noqa: E731
    monkeypatch.setattr(advisory, "lookup_reviewed", approved)
    card = advisory.compose(kb, "cotton_whitefly", "ta", area_acres=2)
    assert not card["in_english"] and card["what_to_avoid"][0].startswith("«Do not spray")
    chem = next(r for r in card["ladder"] if r["tier"] == "chemical")
    assert chem["for_field"].startswith("«For your 2 acre field") and "«ml»" in chem["for_field"]

    monkeypatch.setattr(advisory, "lookup_reviewed", lambda en, lang: None if en == "ml" else approved(en, lang))
    card = advisory.compose(kb, "cotton_whitefly", "ta", area_acres=2)
    chem = next(r for r in card["ladder"] if r["tier"] == "chemical")
    assert card["in_english"] and chem["for_field"] == "For your 2 acre field: about 400 ml in 400 litres of water."
    assert card["what_to_avoid"][0].startswith("«Do not spray")


def test_the_advice_card_in_hindi_and_marathi_is_their_own_words():
    for lang in ("hi", "mr"):
        card = advisory.compose(kb, "cotton_whitefly", lang, area_acres=2)
        assert not card["in_english"]
        assert card["what_to_avoid"][0] == kb.advisories["cotton_whitefly"]["what_to_avoid"][0][lang]


# --- label check -----------------------------------------------------------

ENDORSE = ("safe", "approved", "you can use", "सुरक्षित", "सुरक्षित आहे")


def test_label_check_never_endorses():
    for lang in ("en", "hi", "mr"):
        for code, text in labelcheck.VERDICTS.items():
            assert not any(w in text[lang].lower() for w in ENDORSE), (code, lang)


def test_label_check_verdicts():
    chk = lambda q, t: labelcheck.check(kb, q, "rice", t, "en")["code"]  # noqa: E731
    # Copper oxychloride is not registered on rice (CIB&RC major uses, 30.09.2026);
    # copper hydroxide 53.8% DF is, for bacterial leaf blight.
    assert chk("copper oxychloride", "rice_bacterial_leaf_blight") == "WRONG_CROP"
    assert chk("Copper hydroxide 53.8% DF", "rice_bacterial_leaf_blight") == "NO_OBJECTION_FOUND"
    assert chk("tricyclazole", "rice_bacterial_leaf_blight") == "NOT_FOR_TARGET"
    assert chk("emamectin", "rice_bacterial_leaf_blight") == "WRONG_CLASS"
    assert chk("roundup", "rice_brown_spot") == "HERBICIDE"
    assert chk("unobtainium 9000", "rice_brown_spot") == "NOT_IN_RECORDS"
    assert labelcheck.check(kb, "carbendazim", "soybean", "soybean_rust", "en")["code"] == "WRONG_CROP"


def test_a_product_on_the_register_is_not_refused_for_missing_from_our_advice():
    """The verdict came from the two or three products our advice names, so a
    registered product was told "Do not spray this": carbendazim 50% WP on rice
    blast (250-500 g/ha), spinetoram 11.7% SC on rice leaf folder. Both are on
    the CIB&RC major-uses list as on 30.09.2026."""
    chk = lambda q, crop, t: labelcheck.check(kb, q, crop, t, "en")["code"]  # noqa: E731
    assert chk("carbendazim 50 WP", "rice", "rice_blast") == "NO_OBJECTION_FOUND"
    assert chk("spinetoram", "rice", "rice_leaf_folder") == "NO_OBJECTION_FOUND"
    assert chk("chlorantraniliprole 18.5 SC", "maize", "maize_fall_armyworm") == "NO_OBJECTION_FOUND"
    # Registered on the crop, but only as a seed treatment for this problem.
    assert chk("carbendazim", "rice", "rice_sheath_blight") == "NOT_FOR_TARGET"
    # Registered on soybean, but for pests the app does not diagnose there.
    assert chk("flonicamid", "soybean", "soybean_girdle_beetle") == "NOT_FOR_TARGET"


def test_every_registration_says_where_it_was_read():
    for ing, regs in kb.registrations.items():
        assert ing in kb.pesticides, ing
        for reg in regs:
            assert reg["source"].startswith("CIB&RC") and reg["register_says"] and reg["line"] > 0, (ing, reg)
            assert all(kb.targets[t]["crop"] == reg["crop"] for t in reg["targets"]), (ing, reg)


def test_registrations_agree_with_the_register_text():
    """registrations.json is read by hand, and reading by hand missed two
    cotton rows in the middle of chlorpyrifos 20% EC's block: the spray check
    told a farmer a registered cotton use was "not listed for Cotton". When the
    register text is present (data/raw is not committed), the diff script must
    find nothing: no crop the register lists that we do not, none we list that
    it does not, and every `line` where the product's block starts."""
    import importlib.util

    script = config.BACKEND_DIR.parent / "data" / "check_registrations.py"
    spec = importlib.util.spec_from_file_location("check_registrations", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not mod.RAW.exists():
        pytest.skip("the CIB&RC register text (data/raw/cibrc) is not on this machine")
    assert mod.check() == []


def test_a_registered_cotton_use_of_chlorpyrifos_is_not_refused():
    chk = lambda q, t: labelcheck.check(kb, q, "cotton", t, "en")["code"]  # noqa: E731
    assert chk("chlorpyrifos", "cotton_aphid") == "NO_OBJECTION_FOUND"
    assert chk("chlorpyrifos", "cotton_jassid") == "NOT_FOR_TARGET"


# --- risk ------------------------------------------------------------------

def _window(days, rh, tmin, tmax, rain=0.0, start=date(2026, 9, 1)):
    return Window([Day(start + timedelta(i), rh, tmin, tmax, rain) for i in range(days)], "test", None)


def _score(target, window, stage, das, history=False, satellite=None):
    t = kb.targets[target]
    stage_names = next(s["names"] for s in kb.crops[t["crop"]]["stages"] if s["key"] == stage)
    return risk.score_rule(target, kb.rules[target], target_name=t["names"], stage=stage,
                           stage_name=stage_names, das=das, window=window, has_history=history,
                           today=date(2026, 9, 14), satellite=satellite)


def test_weather_rule_fires_on_consecutive_run_and_says_why():
    s = _score("rice_brown_spot", _window(5, 90, 23, 31), "flowering", 80)
    assert s.fired and s.level == "medium" and "5 days in a row" in s.reason["en"]
    assert s.reason["mr"] and s.reason["hi"]


def test_weather_rule_needs_the_full_run():
    assert not _score("rice_brown_spot", _window(3, 90, 23, 31), "flowering", 80).fired


def test_missing_reading_breaks_a_run():
    w = _window(6, 90, 23, 31)
    w.days[2] = Day(w.days[2].on, None, 23, 31, 0)
    assert not _score("rice_brown_spot", w, "flowering", 80).fired


def test_a_missing_calendar_day_breaks_a_run():
    """A day the source had nothing for is a hole, not a neighbour: 27, 28,
    then 30 Nov to 2 Dec is a run of three, not five."""
    days = [Day(date(2026, 11, 27) + timedelta(i), 90, 23, 31, 0) for i in range(6) if i != 2]
    run, first, last = risk.longest_run(days, kb.rules["rice_brown_spot"]["weather"])
    assert (run, first.on, last.on) == (3, date(2026, 11, 30), date(2026, 12, 2))


def test_sensor_days_from_a_fortnight_ago_do_not_join_this_week():
    """merge_sensor appends older sensor days to the window; two of them and
    three of this week's are two spells, not five."""
    old = [Day(date(2026, 11, 18), 95, 23, 31, 0, True), Day(date(2026, 11, 19), 95, 23, 31, 0, True)]
    week = [Day(date(2026, 11, 28) + timedelta(i), 95, 23, 31, 0) for i in range(3)]
    assert risk.longest_run(old + week, kb.rules["rice_brown_spot"]["weather"])[0] == 3


def test_a_forecast_spell_is_told_as_a_forecast():
    """Five humid days that have not happened yet are 'expected', not 'stayed'."""
    s = _score("rice_brown_spot", _window(5, 90, 23, 31, start=date(2026, 9, 16)), "flowering", 80)
    assert s.fired and "is expected to stay above" in s.reason["en"]
    assert "stayed" not in s.reason["en"] and "अनुमान" in s.reason["hi"] and "अंदाज" in s.reason["mr"]


def test_a_spell_running_through_today_says_it_continues():
    s = _score("rice_brown_spot", _window(5, 90, 23, 31, start=date(2026, 9, 12)), "flowering", 80)
    assert s.fired and "has stayed above" in s.reason["en"] and "continuing to 16 Sep" in s.reason["en"]


def test_a_spell_that_is_over_is_told_in_the_past():
    s = _score("rice_brown_spot", _window(5, 90, 23, 31, start=date(2026, 9, 8)), "flowering", 80)
    assert s.fired and s.reason["en"].startswith("Humidity stayed above")


def test_a_current_spell_beats_an_equally_long_one_that_is_over():
    """Three humid days last week and three in the forecast: the warning is
    about the three that are coming."""
    w = kb.rules["rice_blast"]["weather"]
    past = [Day(date(2026, 9, 8) + timedelta(i), 95, 24, 27, 0) for i in range(3)]
    dry = [Day(date(2026, 9, 11) + timedelta(i), 50, 24, 27, 0) for i in range(4)]
    ahead = [Day(date(2026, 9, 15) + timedelta(i), 95, 24, 27, 0) for i in range(3)]
    run, first, _ = risk.longest_run(past + dry + ahead, w, date(2026, 9, 14))
    assert (run, first.on) == (3, date(2026, 9, 15))


def test_leaf_curl_does_not_fire_in_saturated_air():
    """Its whitefly multiplies in hot, drier weather: the rule caps humidity
    at 75%, and a monsoon week at 100% is not that weather."""
    w = kb.rules["cotton_leaf_curl"]["weather"]
    assert not risk.favourable(Day(date(2026, 9, 1), 100, 25, 35, 0), w)
    assert risk.favourable(Day(date(2026, 9, 1), 60, 25, 35, 0), w)


def test_every_weather_condition_a_rule_names_is_one_the_engine_checks():
    """A condition in the knowledge base that nothing reads is a citation for
    a check that is never made."""
    for target, rule in kb.rules.items():
        assert not risk.unknown_weather_keys(rule.get("weather") or {}), target


def test_wrong_stage_never_fires():
    assert not _score("rice_brown_spot", _window(10, 95, 23, 31), "nursery", 10).fired


def test_history_bumps_level():
    assert _score("rice_brown_spot", _window(5, 90, 23, 31), "flowering", 80, history=True).level == "high"


DROP = {"before": 0.62, "after": 0.49, "d1": "2026-09-05", "d2": "2026-09-14"}


def test_satellite_drop_bumps_a_fired_rule_and_says_so():
    """Weather suspects it; the field is measurably losing greenness. Both agree."""
    plain = _score("rice_brown_spot", _window(5, 90, 23, 31), "flowering", 80)
    s = _score("rice_brown_spot", _window(5, 90, 23, 31), "flowering", 80, satellite=DROP)
    assert plain.level == "medium" and s.level == "high"
    assert "0.62" in s.reason["en"] and "0.49" in s.reason["en"]
    assert s.reason["mr"] != s.reason["en"] and s.reason["hi"] != s.reason["en"]
    assert s.detail["satellite_bump"] == DROP


def test_satellite_drop_never_fires_a_rule_by_itself():
    """A falling NDVI says the crop is struggling, not what is wrong with it."""
    assert not _score("rice_brown_spot", _window(2, 90, 23, 31), "flowering", 80, satellite=DROP).fired
    assert not _score("rice_brown_spot", _window(10, 95, 23, 31), "nursery", 10, satellite=DROP).fired


def test_satellite_and_history_together_stay_within_the_bands():
    s = _score("rice_brown_spot", _window(5, 90, 23, 31), "flowering", 80, history=True, satellite=DROP)
    assert s.level == "high"  # bumps cap at the top band


def test_stale_or_absent_scenes_do_not_corroborate():
    from app import services
    assert services.satellite_drop(None) is None
    assert services.satellite_drop({"available": False}) is None
    assert services.satellite_drop({"available": True, "drop": False}) is None
    fresh = {"available": True, "drop": True, "age_days": 3,
             "latest": {"mean": 0.49, "on": "2026-09-14"}, "previous": {"mean": 0.62, "on": "2026-09-05"}}
    assert services.satellite_drop(fresh) == DROP
    assert services.satellite_drop(fresh | {"age_days": 30}) is None


def test_trap_rule_needs_consecutive_nights_over_etl():
    rule = kb.rules["cotton_pink_bollworm"]
    d = date(2026, 9, 14)
    over = [{"recorded_on": d - timedelta(i), "count": 30, "traps": 3, "nights": 1} for i in range(3)]
    assert risk.score_traps("cotton_pink_bollworm", rule, over, d).fired
    gap = over[:1] + [{"recorded_on": d - timedelta(1), "count": 3, "traps": 3, "nights": 1}] + over[2:]
    assert not risk.score_traps("cotton_pink_bollworm", rule, gap, d).fired


def test_trap_readings_of_another_kind_or_from_the_future_do_not_count():
    """The pink bollworm ETL is per pheromone trap. A light trap catches far
    more of everything, so its count says nothing against that line; and a
    reading dated after today is not a night that has happened."""
    rule = kb.rules["cotton_pink_bollworm"]
    d = date(2026, 9, 14)
    light = [{"recorded_on": d - timedelta(i), "count": 300, "traps": 1, "nights": 1, "trap_type": "light"}
             for i in range(3)]
    assert not risk.score_traps("cotton_pink_bollworm", rule, light, d).fired
    ahead = [{"recorded_on": d + timedelta(i), "count": 30, "traps": 1, "nights": 1, "trap_type": "pheromone"}
             for i in range(1, 4)]
    assert not risk.score_traps("cotton_pink_bollworm", rule, ahead, d).fired


def test_two_readings_of_one_night_are_pooled_not_overwritten():
    """Two rows covering one night used to keep whichever came last: a quiet
    second trap could hide a night over the line, or a busy one invent it.
    Catches and traps add up, and the night is judged on the pooled rate."""
    rule = kb.rules["cotton_pink_bollworm"]  # ETL 8 moths per trap per night, three nights
    d = date(2026, 9, 14)
    busy = [{"recorded_on": d - timedelta(i), "count": 30, "traps": 3, "nights": 1, "trap_type": "pheromone"}
            for i in range(3)]                                 # 10 per trap-night
    quiet = [{"recorded_on": d - timedelta(1), "count": 0, "traps": 1, "nights": 1, "trap_type": "pheromone"}]
    # Pooled, the middle night is 30 moths over 4 traps: 7.5, under the line.
    assert risk.score_traps("cotton_pink_bollworm", rule, busy, d).fired
    assert not risk.score_traps("cotton_pink_bollworm", rule, busy + quiet, d).fired
    # And the order the rows arrive in no longer decides it.
    assert not risk.score_traps("cotton_pink_bollworm", rule, quiet + busy, d).fired
    # A three-night reading spreads its catch over its nights.
    week = [{"recorded_on": d, "count": 90, "traps": 1, "nights": 3, "trap_type": "pheromone"}]
    assert risk.score_traps("cotton_pink_bollworm", rule, week, d).detail["streak"] == 3


def _trap_nights(count, *, traps=1, device=None, d=date(2026, 9, 14)):
    return {"recorded_on": d, "count": count, "traps": traps, "nights": 3, "device_id": device}


@pytest.mark.parametrize("devices", [(1, 2), (None, None), (1, None)])
def test_several_traps_on_one_night_are_all_their_moths_over_all_their_trap_nights(devices):
    """Whichever was read last used to speak for the whole field."""
    rule, d = kb.rules["cotton_pink_bollworm"], date(2026, 9, 14)
    full, empty = _trap_nights(60, device=devices[0]), _trap_nights(0, device=devices[1])
    for order in ([full, empty], [empty, full]):
        s = risk.score_traps("cotton_pink_bollworm", rule, order, d)
        assert s.fired and s.detail["rate"] == 10
    # Weighted by traps, not an average of two averages: 60 moths, 12 trap-nights.
    assert not risk.score_traps("cotton_pink_bollworm", rule,
                                [full, _trap_nights(0, traps=3, device=devices[1])], d).fired


def test_a_trap_that_sends_a_night_again_corrects_itself():
    rule, d = kb.rules["cotton_pink_bollworm"], date(2026, 9, 14)
    s = risk.score_traps("cotton_pink_bollworm", rule, [_trap_nights(0, device=1), _trap_nights(30, device=1)], d)
    assert s.fired and s.detail["rate"] == 10


# --- routing a case to an officer -------------------------------------------

def _cand(uid, load, last=None):
    return assign.Candidate(uid, load, last)


def test_case_goes_to_the_officer_carrying_least():
    """4, 6, 8, 2, 5 open cases — the next one goes to the officer holding 2."""
    board = [_cand(1, 4), _cand(2, 6), _cand(3, 8), _cand(4, 2), _cand(5, 5)]
    assert assign.pick(board) == 4


def test_equal_load_goes_to_whoever_has_been_free_longest():
    now = datetime(2026, 9, 24, 12, 0)
    board = [
        _cand(1, 3, now - timedelta(hours=2)),
        _cand(2, 3, now - timedelta(days=3)),   # free longest
        _cand(3, 3, now - timedelta(minutes=5)),
    ]
    assert assign.pick(board) == 2


def test_an_officer_who_never_held_a_case_is_the_most_free():
    now = datetime(2026, 9, 24, 12, 0)
    board = [_cand(1, 0, now - timedelta(days=9)), _cand(2, 0, None)]
    assert assign.pick(board) == 2


def test_load_beats_idleness():
    """Idle for a month does not help an officer already holding the most work."""
    now = datetime(2026, 9, 24, 12, 0)
    board = [_cand(1, 7, now - timedelta(days=30)), _cand(2, 1, now)]
    assert assign.pick(board) == 2


def test_no_officers_means_no_assignment():
    assert assign.pick([]) is None


def test_ties_are_broken_the_same_way_every_time():
    board = [_cand(3, 2, None), _cand(1, 2, None), _cand(2, 2, None)]
    assert assign.pick(board) == assign.pick(list(reversed(board))) == 1


# --- vegetation check (reject non-crop photos before trusting the softmax) --

@pytest.mark.parametrize("rgb", [(128, 128, 128), (160, 110, 60), (190, 150, 100), (120, 85, 55), (205, 150, 120)])
def test_non_plant_colours_fail_the_vegetation_check(rgb):
    from PIL import Image

    from app.config import MIN_VEGETATION_FRACTION
    from app.engine.vision import vegetation_fraction

    assert vegetation_fraction(Image.new("RGB", (64, 64), rgb)) < MIN_VEGETATION_FRACTION


@pytest.mark.parametrize("rgb", [(70, 130, 50), (200, 200, 60), (210, 190, 120)])
def test_leaf_and_straw_colours_pass_the_vegetation_check(rgb):
    from PIL import Image

    from app.config import MIN_VEGETATION_FRACTION
    from app.engine.vision import vegetation_fraction

    assert vegetation_fraction(Image.new("RGB", (64, 64), rgb)) >= MIN_VEGETATION_FRACTION


def _leafy_jpeg() -> bytes:
    """A sharp, textured leaf: one flat green is what an unfocused phone sees,
    and the photo path rightly sends that back as blurred before any gate."""
    from tests.photos import leaf_jpeg

    return leaf_jpeg()


@pytest.mark.parametrize("crop", sorted(kb.crops))
@pytest.mark.parametrize("scenario,outcome", [("clear", "advise"), ("torn", "clarify"), ("unsure", "escalate")])
def test_the_stub_shows_every_gate_band_for_every_crop(monkeypatch, crop, scenario, outcome):
    """Without trained weights the labelled stub stands in, and it has to be
    able to show all three answers on every crop the app offers. A cotton field
    handed rice guesses failed the crop check on every photo, so half the crops
    could only ever be "sent to an expert"."""
    monkeypatch.setattr(vision, "_real_model", lambda: None)
    tk = vision.classify(_leafy_jpeg(), crop, scenario)
    assert tk.is_stub
    assert {gate.crop_of(p.target) for p in tk.predictions} == {crop}
    # Every guess is something the app can name: a target, or the crop's healthy class.
    assert all(p.target in kb.targets or gate.is_healthy(p.target) for p in tk.predictions)
    d = run_gate(tk, crop)
    assert d.outcome == outcome, (crop, scenario, d.reason)


def test_a_lab_trained_class_must_clear_its_own_higher_bar():
    # rice_blast is named less reliably than the rest, so ml/tune_gate.py gave it
    # a bar of its own. Read it rather than restate it: re-measuring the table is
    # a routine thing and should not need this test edited.
    bar = config.gate_for("rice_blast")
    assert bar > config.GATE, "this test needs a class that carries its own bar"
    under, over = round(bar - 0.05, 2), min(round(bar + 0.02, 2), 0.99)
    # Over its bar, blast is one no bar makes reliable: asked about first, for
    # that reason and not for the bar's (the next test has the rest of it).
    d = run_gate(topk(("rice_blast", over), ("rice_brown_spot", 0.01)))
    assert (d.outcome, d.reason) == ("clarify", "LOOKALIKE_CONFIRM")

    d = run_gate(topk(("rice_blast", under), ("rice_brown_spot", 0.05)))
    assert (d.outcome, d.reason) == ("clarify", "LAB_CLASS_CONFIRM") and d.cue_id
    d = run_gate(topk(("rice_blast", under), ("rice_leaf_folder", 0.05)))
    assert (d.outcome, d.reason) == ("escalate", "LAB_CLASS_BELOW_GATE")
    # above its bar it is advised, unless it is one no bar makes reliable
    # (asked about below, in test_a_class_no_bar_makes_reliable_...)
    steady = next(t for t in config.TARGET_GATE if not config.lookalike_for(t)
                  and t not in config.FEW_TEST_PHOTOS
                  and kb.targets[t]["tier"] == "diagnosable" and t in kb.advisories)
    # Just above and just below its own bar, not only at 0.99: a bar read as
    # one global number, or compared the wrong way round, would pass at 0.99.
    edge = config.gate_for(steady)
    crop = steady.split("_")[0]
    assert run_gate(topk((steady, edge + 0.01), (f"{crop}_healthy", 0.005)), crop=crop).outcome == "advise"
    assert run_gate(topk((steady, edge - 0.01), (f"{crop}_healthy", 0.005)), crop=crop).outcome != "advise"
    # a class on the global gate is unaffected by any of it
    plain = next(t for t in ("rice_false_smut", "rice_leaf_folder", "rice_brown_spot")
                 if config.gate_for(t) == config.GATE and t not in config.FEW_TEST_PHOTOS)
    assert run_gate(topk((plain, 0.75), ("rice_blast", 0.05))).outcome == "advise"


def test_a_class_no_bar_makes_reliable_is_confirmed_with_its_look_alike_question():
    # rice_blast stays below 0.95 precision at every bar, and most of its
    # mistakes are brown spot, which the spot-shape question separates. So
    # even a confident blast is asked about first — whatever came second —
    # and the answer settles it the way it does for two close guesses.
    assert config.lookalike_for("rice_blast"), "this test needs a class with a look-alike to confirm"
    partner = config.lookalike_for("rice_blast")
    cue = kb.cue_for("rice_blast", partner)
    for runner_up in (partner, "rice_leaf_folder"):
        d = run_gate(topk(("rice_blast", 0.99), (runner_up, 0.005)))
        assert (d.outcome, d.reason, d.cue_id) == ("clarify", "LOOKALIKE_CONFIRM", cue["id"])
    # the stored result asks the same question when it is shown again
    assert gate.clarify_cue("LOOKALIKE_CONFIRM", "rice_blast", "rice_leaf_folder", kb.cue_for) is cue
    # every entry has a question that tells the pair apart
    for t, p in config.CONFIRM_LOOKALIKE.items():
        assert kb.cue_for(t, p), f"{t}: no field question separates it from {p}"


def test_closed_form_cam_is_the_same_map_as_grad_cam():
    # The heatmap is computed without a backward pass, which is only allowed
    # because for a single Linear layer on pooled features the two are the same
    # map. If the head ever stops being linear, cam_from_map must return None
    # and the backward pass must come back.
    torch = pytest.importorskip("torch")

    from app.engine.model import Net, cam_from_map, gradcam

    net = Net("mobilenet_v3_large", 4, "finetune", pretrained=False).train(False)
    x = torch.rand(1, 3, 96, 96)
    with torch.no_grad():
        fmap = net.feature_map(x)
    for c in range(4):
        closed = cam_from_map(net, fmap, c)
        assert closed is not None
        assert abs(closed - gradcam(net, x.clone().requires_grad_(True), c)).max() < 1e-4

    deep = Net("mobilenet_v3_large", 4, "ann", pretrained=False).train(False)
    assert cam_from_map(deep, fmap, 0) is None  # no closed form: fall back


def test_familiarity_rejects_what_is_far_from_every_training_photo():
    import torch

    from app.engine.model import Classifier
    clf = Classifier.__new__(Classifier)  # no weights needed for the similarity maths
    clf.bank = torch.nn.functional.normalize(torch.tensor([[1.0, 0, 0], [0.9, 0.1, 0], [0.95, 0, 0.05]]), dim=1)
    clf.familiar_min, clf.familiar_k = 0.8, 2
    near = clf.familiarity(torch.tensor([1.0, 0.05, 0.0]))
    far = clf.familiarity(torch.tensor([0.0, 0.0, 1.0]))
    assert clf.is_familiar(near) and not clf.is_familiar(far)
    clf.bank = clf.familiar_min = None
    # No bank: no evidence the photo is the kind the model knows. It used to
    # count as familiar (the gate failed open); now it does not.
    assert not clf.is_familiar(clf.familiarity(torch.tensor([1.0, 0.05, 0.0])))


def test_the_other_plant_screen_compares_both_neighbourhoods():
    import torch

    from app.engine.model import Classifier
    clf = Classifier.__new__(Classifier)
    clf.bank = torch.nn.functional.normalize(torch.tensor([[1.0, 0, 0], [0.9, 0.1, 0]]), dim=1)
    clf.familiar_k = 2
    clf.other_bank = torch.nn.functional.normalize(torch.tensor([[0.0, 1.0, 0], [0.1, 0.9, 0]]), dim=1)
    clf.other_k, clf.other_margin = 2, 0.0
    crop_like, weed_like = torch.tensor([1.0, 0.05, 0.0]), torch.tensor([0.05, 1.0, 0.0])
    assert not clf.other_plant(crop_like, clf.familiarity(crop_like))
    assert clf.other_plant(weed_like, clf.familiarity(weed_like))
    clf.other_margin = 2.0  # no photo is that much nearer other plants
    assert not clf.other_plant(weed_like, clf.familiarity(weed_like))
    clf.other_bank = None
    assert clf.other_plant(crop_like, clf.familiarity(crop_like))  # no bank: fails closed


def test_translation_memory_refuses_broken_placeholders(tmp_path, monkeypatch):
    """A machine translation that mangles {name} or {dep:+.0f} must show the
    English, not crash the request that formats it (Home in Telugu once did)."""
    import json

    from app import i18n
    from app.kb import tr

    src = "{month} so far: {obs} mm ({dep:+.0f}%)."
    (tmp_path / "te.json").write_text(json.dumps({"strings": {
        src: "{month} వరకు: {obs} మిమీ ({డిప్ః +.0f}%).", "Rain": "వర్షం"}}), encoding="utf-8")
    monkeypatch.setattr(i18n, "MEMORY_DIR", tmp_path)
    i18n.memory.cache_clear()
    try:
        assert tr({"en": src, "hi": "x"}, "te") == src
        assert tr({"en": src, "hi": "x"}, "te").format(month="Sep", obs=1, dep=-2.0) == "Sep so far: 1 mm (-2%)."
        assert tr({"en": "Rain", "hi": "x"}, "te") == "వర్షం"
        assert i18n.protect(src)[1] == ["month", "obs", "dep:+.0f"]
    finally:
        i18n.memory.cache_clear()


@pytest.mark.parametrize(("text", "shown"), [
    ("Water is just plain water. It does not treat fall armyworm.", True),
    ("Kerosene is a fuel, not a pesticide, and can harm the crop.", True),
    ("Use Mancozeb instead for this disease.", False),      # names a chemical
    ("Try tricyclazole, it works well.", False),            # names a chemical
    ("Emamectin benzoate is the right choice here.", False),
    ("Spray 2 ml per litre of water.", False),              # a dose
    ("Apply 500 g per acre.", False),
])
def test_an_ai_note_may_explain_but_never_recommend(text, shown):
    """The spray check asks a model what an unrecognised input is. It is told to
    explain and never to prescribe; this is the part that does not rely on it
    having listened. A named chemical or any dose is dropped, and the farmer
    keeps the verified refusal."""
    from app.engine.labelcheck import safe_suggestion

    assert (safe_suggestion(kb, text) is not None) is shown


def test_a_pesticide_warning_is_never_shown_machine_translated_before_review(monkeypatch):
    """A mistranslated spray warning can hurt someone, so the spray check shows
    a machine-translated line only after a native speaker approved it; until
    then the farmer sees the English."""
    from app import i18n
    from app.kb import tr_reviewed

    line = {"en": "Do not spray this.", "hi": "इसका छिड़काव न करें।"}
    monkeypatch.setattr(i18n, "memory", lambda lang: {"Do not spray this.": "এটা স্প্রে করবেন না।"})
    monkeypatch.setattr(i18n, "reviewed", lambda lang: frozenset())
    assert tr_reviewed(line, "bn") == "Do not spray this."           # machine line, not yet approved
    assert tr_reviewed(line, "hi") == "इसका छिड़काव न करें।"            # authored language, as ever
    monkeypatch.setattr(i18n, "reviewed", lambda lang: frozenset({"Do not spray this."}))
    assert tr_reviewed(line, "bn") == "এটা স্প্রে করবেন না।"           # approved: now shown


def test_a_candidate_is_never_deployed_for_a_crop_that_failed_its_checks():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "ml" / "deploy_candidate.py"
    spec = importlib.util.spec_from_file_location("deploy_candidate", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    meta = {"classes": ["rice_blast", "cotton_wilt", "soybean_rust"], "deploy_checks": [
        {"check": "ICAR accuracy-when-advised within 1 point of deployed", "passed": True, "value": "0.98"},
        {"check": "cotton_wilt recall >= 0.70", "passed": True, "value": "0.92"},
        {"check": "soybean_rust recall >= 0.70", "passed": False, "value": "0.57"}]}
    assert mod.refusals(meta, ["rice", "cotton"]) == []
    assert any("soybean_rust" in r for r in mod.refusals(meta, ["cotton", "soybean"]))
    assert any("no classes for maize" in r for r in mod.refusals(meta, ["maize"]))
    icar_bad = meta | {"deploy_checks": [{"check": "ICAR test top-1", "passed": False, "value": "0.80"}]}
    assert mod.refusals(icar_bad, ["cotton"])  # rice and maize must never get worse


def test_translation_repairs_what_bhashini_breaks():
    """Two systematic slips: a colon written as a visarga (a letter that only
    looks like one), and a marker's closing '>' dropped before a word — which
    used to throw away the whole translated line."""
    from app.i18n import colons, restore
    assert colons("Crop: {crop}.", "শস্যঃ {crop}।") == "শস্য: {crop}।"
    assert colons("A sad day", "দুঃখের দিন") == "দুঃখের দিন"  # a real visarga stays
    assert restore("মাঠঃ <0 একর", ["area"]) == "মাঠঃ {area} একর"


def test_a_marker_a_translator_will_carry():
    """`<0>` reads as punctuation and the models delete it or flatten it to a
    bare `0` — "near <0>°C, frost can form" came back as "near 0°C", a frost
    warning with the wrong number in it. A run of capitals is a word, and words
    come back. Both shapes still restore, because the memory holds eight
    thousand strings translated under the old one."""
    from app.i18n import protect, restore

    safe, names = protect("Yes, your {crop} needs about {etc} mm")
    assert safe == "Yes, your XX0XX needs about XX1XX mm" and names == ["crop", "etc"]
    assert restore("XX0XX ਨੂੰ XX1XX ਮਿ.ਮੀ.", names) == "{crop} ਨੂੰ {etc} ਮਿ.ਮੀ."
    assert restore("XX 0 XX ਨੂੰ XX1XX", names) == "{crop} ਨੂੰ {etc}"   # spaced out
    assert restore("<0> ਨੂੰ <1>", names) == "{crop} ਨੂੰ {etc}"         # the old shape
    assert restore("ਨੂੰ XX1XX", names) is None                         # one lost


def test_an_em_dash_reaches_the_translator_as_a_comma():
    """Three ways of carrying the dash itself were tried and all lost.

    Left alone it came back welded between two words ("মাঠ থাকে-কেবল"), 236
    strings deep. Repaired afterwards it could not be told from a real
    compound, and the repair turned "বেগুনি-দাগযুক্ত" (purple-stained) into a
    dash while leaving the glued one. Sent as a marker it survived four times
    in five and landed mid-clause when it did — between a verb and its object.

    A comma has none of those failures, and is the punctuation these scripts
    break a clause with anyway."""
    from app.i18n import protect, restore

    safe, names = protect("The field stays — only {crop} ends.")
    assert safe == "The field stays, only XX0XX ends." and names == ["crop"]
    assert protect("About {mm} mm of rain—much washes off.")[0] == "About XX0XX mm of rain, much washes off."
    assert restore("মাঠ থাকে, কেবল XX0XX শেষ", ["crop"]) == "মাঠ থাকে, কেবল {crop} শেষ"
    # A hyphen the translator wrote itself is nobody's business but its own.
    assert restore("বেগুনি-দাগযুক্ত XX0XX", ["crop"]) == "বেগুনি-দাগযুক্ত {crop}"


def test_a_number_may_not_change_places_with_another_one():
    """Word order is the translator's business — Gujarati puts the verb last —
    but "{name} on a {crop} farm {km} km from you" pins each placeholder to the
    words beside it. Both engines moved one without the other and produced
    "{crop} kilometres away": every marker present, every count right, and the
    number is a crop. Twenty-four shipped translations read like that, a spray
    dose among them."""
    from app.i18n import UNIT_BOUND, kept_order

    dose = "For your {area} acre field: about {qty} {unit} in {water} litres of water."
    assert UNIT_BOUND.search(dose), "a placeholder standing next to a unit"
    assert not UNIT_BOUND.search("I can judge {crop} but not {other}")

    assert kept_order("XX0XX ಕ್ಕೆ XX1XX XX2XX ಇನ್ XX3XX", 4)
    assert not kept_order("XX1XX કિલોમીટર દૂર XX2XX ફાર્મ XX0XX", 3)   # the Gujarati shuffle
    assert kept_order("<0> a <1> b <2>", 3)                            # the old shape counts too
    assert not kept_order("XX0XX a XX2XX", 3)                          # one went missing


# --------------------------------------------------------------------------
# Which date the farmer gave us
# --------------------------------------------------------------------------


class _Farm:
    def __init__(self, crop, sowing_date, date_basis="sown"):
        self.crop, self.sowing_date, self.date_basis = crop, sowing_date, date_basis


def test_rice_transplanting_date_is_counted_back_to_the_nursery():
    """The same date means two different crops depending on what it is.

    Rice sits in the nursery about three weeks. A farmer who gives the
    transplanting date (लावणी, the day they remember) is describing a crop three
    weeks older than one who gives the nursery sowing — a whole stage, and every
    risk rule and spray window is keyed to the stage."""
    kb = get_kb()
    given, today = date(2026, 6, 11), date(2026, 9, 23)
    sown_stage, sown_das = kb.stage_of(_Farm("rice", given), today)
    tp_stage, tp_das = kb.stage_of(_Farm("rice", given, "transplanted"), today)
    assert sown_das == 104 and sown_stage == "grain_filling"
    assert tp_das == 125 and tp_stage == "grain_filling"
    assert tp_das - sown_das == kb.crops["rice"]["nursery_days"]


def test_a_transplanted_rice_farm_reaches_maturity_three_weeks_earlier():
    kb = get_kb()
    given = date(2026, 6, 11)
    on = date(2026, 9, 25)  # 106 days after the given date
    assert kb.stage_of(_Farm("rice", given), on)[0] == "grain_filling"
    assert kb.stage_of(_Farm("rice", given, "transplanted"), on)[0] == "maturity"


def test_direct_sown_crops_ignore_the_basis():
    """Maize, cotton and soybean are sown where they grow: one date, one meaning."""
    kb = get_kb()
    given, today = date(2026, 7, 4), date(2026, 9, 23)
    for crop in ("maize", "cotton", "soybean"):
        assert kb.crops[crop].get("nursery_days", 0) == 0
        assert kb.stage_of(_Farm(crop, given), today) == kb.stage_of(_Farm(crop, given, "transplanted"), today)


def test_a_farm_row_without_the_column_still_reads():
    """Farms created before the question was asked default to 'sown'."""
    kb = get_kb()
    class Old:  # noqa: D106  a row from before date_basis existed
        crop, sowing_date = "rice", date(2026, 6, 11)
    assert kb.stage_of(Old(), date(2026, 9, 23))[1] == 104


def test_the_nursery_is_as_long_as_that_state_transplants():
    """Three weeks in Maharashtra, a month in the Cauvery delta.

    The gap between sowing a rice nursery and planting it out is regional, and
    it is the gap this app adds back when a farmer gives the transplanting
    date. ICAR puts Maharashtra's medium-duration kharif nursery at 21 to 25
    days; 319 paddy plots in the SICKLE dataset measure the Cauvery delta's at
    a median of 31. On the same date that is a whole stage of difference."""
    kb = get_kb()
    given, today = date(2026, 6, 11), date(2026, 9, 23)

    def farm(state):
        return type("F", (), {"crop": "rice", "sowing_date": given,
                              "date_basis": "transplanted", "state": state})()

    assert kb.nursery_days("rice", "Maharashtra") == 21
    assert kb.nursery_days("rice", "Tamil Nadu") == 31
    assert kb.nursery_days("rice", "a state we have never seen") == 21

    mh_stage, mh_das = kb.stage_of(farm("Maharashtra"), today)
    tn_stage, tn_das = kb.stage_of(farm("Tamil Nadu"), today)
    assert tn_das - mh_das == 10
    assert mh_stage == "grain_filling"
    assert tn_stage == "maturity"


def test_a_state_only_matters_when_the_date_is_a_transplanting():
    """A farmer who sowed where the crop grows gave us the clock's own start."""
    kb = get_kb()
    given, today = date(2026, 6, 11), date(2026, 9, 23)

    def farm(state):
        return type("F", (), {"crop": "rice", "sowing_date": given,
                              "date_basis": "sown", "state": state})()

    assert kb.stage_of(farm("Tamil Nadu"), today) == kb.stage_of(farm("Maharashtra"), today)


def test_a_farm_with_no_state_still_reads():
    """Rows from before the column, and farms whose state we never captured."""
    kb = get_kb()
    class NoState:  # noqa: D106
        crop, sowing_date, date_basis = "rice", date(2026, 6, 11), "transplanted"
    assert kb.stage_of(NoState(), date(2026, 9, 23))[1] == 125


def _wet_week(rain_per_day: float, rh: float = 92.0) -> Window:
    return Window([Day(clock.today() - timedelta(6 - i), rh, 23, 30, rain_per_day) for i in range(7)], "test", None)


DOWNY = {"stages": ["nursery"], "weather": {"rh_min": 85, "days": 3, "rain_total_min": 40}}


def score_downy(window):
    return risk.score_rule("rice_downy_mildew", DOWNY, target_name={"en": "Downy mildew"}, stage="nursery",
                           stage_name={"en": "Nursery"}, das=12, window=window, has_history=False)


def test_downy_mildew_fires_when_the_water_actually_stood():
    """It waits for water, not for a temperature. Three humid days carrying
    40 mm between them is the rule its own CABI note describes."""
    s = score_downy(_wet_week(20))
    assert s.fired is True
    assert s.detail["rain_mm"] >= 40
    text = risk.reason_text(risk.reason_of(s.reason["_parts"]) if isinstance(s.reason, dict) and "_parts" in s.reason
                            else s.reason, "en")
    assert "mm of rain" in text and "Water standing" in text, text
    assert "temperature" not in text, "a rain rule must not claim a temperature band it does not have"


def test_downy_mildew_stays_quiet_in_a_humid_dry_week():
    """Humidity for three days in a dry week is not standing water. Before
    this the rain was a key the engine never read, so it would have fired."""
    s = score_downy(_wet_week(2))
    assert s.fired is False
    assert "mm" in s.detail["why"], s.detail


def test_a_half_written_window_still_cannot_fire():
    """Neither a temperature band nor the rain it needs: that is half a rule,
    and it must say so rather than alert on humidity alone — or crash, which
    is what it used to do."""
    s = risk.score_rule("x", {"stages": ["nursery"], "weather": {"rh_min": 85, "days": 3}},
                        target_name={"en": "X"}, stage="nursery", stage_name={"en": "Nursery"},
                        das=12, window=_wet_week(20), has_history=False)
    assert s.fired is False
    assert "temperature band or the rain" in s.detail["why"], s.detail
    assert risk.missing_weather_keys({"rh_min": 85, "days": 3, "t_min": 20, "t_max": 30}) == []
    assert risk.missing_weather_keys({"rh_min": 85, "days": 3, "rain_total_min": 40}) == []


def test_the_most_specific_product_name_wins():
    """'Copper hydroxide 53.8% DF' contains 'copper hydroxide', an alias of the
    77% WP. Taking the first match named the wrong product."""
    assert kb.match_pesticide("Copper hydroxide 53.8% DF") == "copper_hydroxide_53_8df"
    assert kb.match_pesticide("copper hydroxide") == "copper_hydroxide_77wp"
    assert kb.match_pesticide("Buprofezin 70% DF") == "buprofezin_70df"
    assert kb.match_pesticide("thiamethoxam + lambda-cyhalothrin") == "thiamethoxam_lambda_zc"
    assert kb.match_pesticide("mancozeb") == "mancozeb_75wp"


def test_every_chemical_rung_rests_on_a_registered_use():
    """No spray reaches a farmer unless the CIB&RC major-uses list registers that
    product on that crop for that pest (data/verify_doses.py), and its dose is
    the registered amount per hectare at the registered water volume."""
    import re
    acre = 0.4047
    for target, adv in kb.advisories.items():
        crop = target.split("_")[0]
        for rung in adv["ladder"]:
            if rung["tier"] != "chemical":
                continue
            reg = rung.get("registration")
            assert rung.get("verified") and reg, (target, rung["ingredient"])
            assert reg["source"].startswith("CIB&RC Major Uses of Pesticides"), target
            names = {"rice": ("rice", "paddy"), "maize": ("maize", "corn"), "cotton": ("cotton",), "soybean": ("soybean",)}
            assert any(n in reg["crop"].lower() for n in names[crop]), (target, reg["crop"])
            if rung.get("dose_per_litre") is None:
                continue
            # product per hectare at our dose and water, against the registered range
            per_ha = rung["dose_per_litre"] * rung["water_l_per_acre"] / acre
            nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", reg["formulation_per_ha"].replace(",", ""))]
            if "kg" in reg["formulation_per_ha"]:
                nums = [n * 1000 for n in nums]
            if "%" in reg["formulation_per_ha"]:
                continue  # a concentration, checked by hand
            lo, hi = min(nums), max(nums)
            assert 0.9 * lo <= per_ha <= 1.1 * hi, (target, rung["ingredient"], round(per_ha), reg["formulation_per_ha"])


def test_the_waiting_period_reaches_the_farmer():
    a = advisory.compose(kb, "rice_blast", "hi", area_acres=1)
    chem = next(r for r in a["ladder"] if r["tier"] == "chemical")
    assert "30" in chem["waiting"] and chem["verified"]


def test_every_organic_option_rests_on_a_registered_use():
    """The organic options are the bio-pesticides and neem products the CIB&RC
    bio lists register for that crop and pest (data/organic_options.py), at the
    registered amount per hectare."""
    import re
    acre = 0.4047
    names = {"rice": ("rice", "paddy"), "maize": ("maize", "corn"), "cotton": ("cotton",), "soybean": ("soybean",)}
    seen = 0
    for target, adv in kb.advisories.items():
        crop = target.split("_")[0]
        for o in adv.get("organic", []):
            seen += 1
            assert kb.pesticides[o["ingredient"]].get("organic"), (target, o["ingredient"])
            reg = o["registration"]
            assert reg["source"].startswith("CIB&RC Major Uses of Pesticides — Bio-"), target
            assert any(n in reg["crop"].lower() for n in names[crop]), (target, reg["crop"])
            if o["use"] != "spray":
                continue
            if o.get("per_acre"):
                per_ha = o["per_acre"]["amount"] / acre
            else:
                per_ha = o["dose_per_litre"] * o["water_l_per_acre"] / acre
            text = reg["formulation_per_ha"]
            nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", text)]
            if "kg" in text or "litre" in text:
                nums = [n * 1000 for n in nums]
            lo, hi = min(nums), max(nums)
            assert 0.9 * lo <= per_ha <= 1.1 * hi, (target, o["ingredient"], round(per_ha), text)
    assert seen >= 25


def test_organic_options_come_before_the_chemical_and_say_when_there_are_none():
    a = advisory.compose(kb, "rice_leaf_folder", "en", area_acres=1)
    products = [o["product"] for o in a["organic"]]
    assert any("thuringiensis" in p for p in products) and any("Azadirachtin" in p for p in products)
    neem = next(o for o in a["organic"] if o["kind"] == "botanical")
    assert neem["for_field"] and "5 days" in neem["waiting"]
    assert advisory.compose(kb, "maize_ear_rot", "en")["organic"] == []
    hi = advisory.compose(kb, "rice_bacterial_leaf_blight", "hi")
    dip = next(o for o in hi["organic"] if o["use"] == "root_dip")
    assert "30" in dip["dose"] and "मिनट" in dip["dose"]


def test_the_spray_check_knows_registered_organic_products():
    chk = lambda q, c, t: labelcheck.check(kb, q, c, t, "en")["code"]  # noqa: E731
    assert chk("neem", "rice", "rice_leaf_folder") == "NO_OBJECTION_FOUND"
    assert chk("Trichoderma viride", "rice", "rice_sheath_blight") == "NO_OBJECTION_FOUND"
    assert chk("Trichoderma viride", "rice", "rice_blast") == "NOT_FOR_TARGET"
    assert chk("Beauveria bassiana 1.5% AS", "maize", "maize_fall_armyworm") == "NO_OBJECTION_FOUND"
    assert chk("Bacillus thuringiensis", "rice", "rice_sheath_blight") == "WRONG_CLASS"


def test_homemade_options_name_their_source_and_read_in_the_farmers_language():
    # A preparation made at home has no label and no registration, so the
    # government source that recommends it for this problem is what it rests on.
    with_homemade = [t for t, a in kb.advisories.items() if a.get("homemade")]
    assert with_homemade, "no advisory offers a homemade option"
    for t in with_homemade:
        for lang in ("en", "hi", "mr"):
            out = advisory.compose(kb, t, lang, 1.0)["homemade"]
            for h in out:
                assert h["source"] and h["recipe"] and h["dose"] and h["timing"]
                if lang != "en":  # authored, never the English left standing in
                    assert h["name"] != kb.homemade[h["prep"]]["name"]["en"]
    # strength reaches the farmer as the source gives it: 5% NSKE is 50 g a litre
    faw = advisory.compose(kb, "maize_fall_armyworm", "en", 1.0)["homemade"]
    assert any(h["prep"] == "nske_5" and "50 g" in h["dose"] and "500 g" in h["dose"] for h in faw)
    # and an advisory with none says nothing rather than something made up
    assert advisory.compose(kb, "rice_bacterial_leaf_blight", "en", 1.0)["homemade"] == []


def test_every_organic_option_says_who_stands_behind_it():
    """Three levels, never blurred: a product CIB&RC registers for this crop and
    pest; a step or preparation ICAR, a university or the government IPM
    packages recommend; a preparation from the ICAR natural farming protocol."""
    for target in kb.advisories:
        a = advisory.compose(kb, target, "en", 1.0)
        assert all(o["backing"] == "registered" for o in a["organic"]), target
        assert all(h["backing"] in ("recommended", "natural_farming") for h in a["homemade"]), target
        for h in a["homemade"]:
            if h["backing"] == "natural_farming":
                assert h["source"].startswith("ICAR, Generic Protocols for Natural Farming"), (target, h["prep"])
        for r in a["ladder"]:
            if r.get("backing"):
                assert r["tier"] != "chemical" and r.get("source"), target


def test_natural_farming_goes_only_where_the_protocol_points_it():
    """The protocol names sucking pests, borers, caterpillars and fungal
    diseases. Nothing reaches a bacterium, a virus or a soil-borne wilt."""
    for target, adv in kb.advisories.items():
        agent = kb.targets[target].get("agent", "")
        nf = [h for h in adv.get("homemade", []) if kb.homemade[h["prep"]].get("backing") == "natural_farming"]
        if "bacterium" in agent or kb.targets[target]["kind"] in ("virus", "deficiency", "disorder") \
                or target in ("cotton_wilt", "maize_ear_rot"):
            assert not nf, target
    fungal = {h["prep"] for h in kb.advisories["rice_blast"]["homemade"]}
    assert fungal == {"sonthastra", "khatti_lassi"}
    sucking = {h["prep"] for h in kb.advisories["cotton_whitefly"]["homemade"]}
    assert {"neemastra", "brahmastra"} <= sucking
    # per acre, as the protocol gives it
    agni = next(h for h in advisory.compose(kb, "rice_yellow_stem_borer", "en", 1.0)["homemade"]
                if h["prep"] == "agniastra")
    assert "6 to 8 litres in 200 litres" in agni["dose"]


def test_the_registered_pink_bollworm_rope_reads_as_dispensers():
    """PB Rope L is on the bio-insecticide list for cotton pink bollworm: 9875
    dispensers for 25 ha, 160 an acre. It is tied on the plants, not sprayed."""
    a = advisory.compose(kb, "cotton_pink_bollworm", "en", 2.0)
    rope = next(o for o in a["organic"] if o["ingredient"] == "pb_rope_l")
    assert rope["use"] == "dispenser" and "160 dispensers per acre" in rope["dose"]
    assert "320 dispensers" in rope["for_field"] and "water" not in rope["dose"]
    assert ("cotton", "cotton_pink_bollworm") in kb.registered_uses("pb_rope_l")


def test_a_pau_step_replaces_the_unsourced_one_it_gives_numbers_for():
    """One Trichogramma release per pest, the sourced one: two doses for one
    thing is worse than none."""
    for target in ("rice_yellow_stem_borer", "rice_white_stem_borer", "rice_leaf_folder", "maize_stem_borer"):
        tricho = [r for r in kb.advisories[target]["ladder"] if "Trichogramma" in r.get("action", {}).get("en", "")]
        assert len(tricho) == 1 and tricho[0]["source"].startswith("PAU Ludhiana"), target


def test_every_pest_and_disease_gives_an_organic_route_and_a_chemical_answer():
    # A farmer always gets both sides. Organic: at least two steps before any
    # chemical, field practice and natural control or an organic product. Chemical:
    # a product CIB&RC registers for that crop and pest, or a plain statement
    # that India registers none, never an empty space.
    for target in kb.advisories:
        if kb.targets[target].get("kind") not in ("pest", "disease", "virus"):
            continue
        a = advisory.compose(kb, target, "en", 1.0)
        organic = [r for r in a["ladder"] if r["tier"] != "chemical"] + a["organic"] + a["homemade"]
        assert len(organic) >= 2, f"{target}: {len(organic)} organic step(s)"
        chem = [r for r in a["ladder"] if r["tier"] == "chemical"]
        assert chem or a["chemical_none"], f"{target}: no chemical and no word on why"
        assert not (chem and a["chemical_none"]), target
        for r in chem:
            assert r["dose"], f"{target}: {r['product']} has no dose"


def test_seed_treatment_rungs_read_as_seed_treatments():
    wilt = advisory.compose(kb, "cotton_wilt", "hi", 2.0)
    seed = [r for r in wilt["ladder"] if r["tier"] == "chemical"]
    assert seed and seed[0]["use"] == "seed" and "बीज" in seed[0]["dose"]
    assert "for_field" not in seed[0]  # a dose per kg of seed, not a tank to fill


def test_a_field_quantity_is_given_in_kilograms_and_litres_when_it_is_large():
    a = advisory.compose(kb, "rice_false_smut", "en", 30.0)
    chem = next(r for r in a["ladder"] if r["tier"] == "chemical")
    assert " kg in " in chem["for_field"] and " g in " not in chem["for_field"]


def test_a_number_cannot_change_in_translation():
    # Translated one by one (18 Nov 2026), "18,000-20,000 eggs" came back from
    # Malayalam as 1,000 and from Punjabi as 000. Numbers now travel as markers.
    from app.i18n import protect, restore

    src = "Tricho-card: 18,000-20,000 eggs; 1.5 g per litre at 06:00, 5 times at 7-10 day intervals."
    safe, names = protect(src, "ml")
    for n in ("18,000-20,000", "1.5", "06:00", "7-10"):
        assert n not in safe, f"{n} reached the translator"
    assert restore(safe, names) == src
    # a translator that drops a marker loses the line (it stays English), never the number
    assert restore(safe.replace("XX0XX", "", 1), names) is None


def test_a_masking_token_left_by_the_service_never_reaches_the_farmer():
    from app.i18n import restore

    assert restore("വിളവ് ശേഷി <ഐ. ഡി. 1> ക്യു/ഹെക്ടർ.", []) is None


def test_glossary_terms_come_back_as_the_extension_service_words():
    from app.i18n import GLOSSARY, protect, restore

    safe, names = protect("A virus that kills only fall armyworm larvae.", "ta")
    assert "armyworm" not in safe
    assert GLOSSARY["fall armyworm"]["ta"] in restore(safe, names)


def test_every_glossary_term_has_a_word_in_every_machine_language():
    from app.i18n import GLOSSARY, MACHINE, NAMES_ONLY

    langs = [x for x in MACHINE if x != "od"]
    for term, words in {**GLOSSARY, **NAMES_ONLY}.items():
        assert term == term.lower(), term
        missing = [x for x in langs if not (words.get(x) or "").strip()]
        assert not missing, (term, missing)


def test_field_words_are_swapped_whole_and_longest_first():
    """'10 hills' came back as ten mountains and 'at heading' as 'in the
    title'. A term matches only as a whole word, the longest name wins, and
    a plain word that shares letters is left alone."""
    from app.i18n import GLOSSARY, protect

    _, names = protect("Count dead hearts on 10 hills at heading.", "pa")
    assert "#" + GLOSSARY["dead hearts"]["pa"] in names and "#" + GLOSSARY["hills"]["pa"] in names
    safe, _ = protect("Check 5 spots of 1 square metre; plants wilt at noon.", "pa")
    assert "square metre" in safe and "wilt" in safe  # 'squares' and the names-only 'wilt' do not match
    _, names = protect("Downy mildew (crazy top) on rice.", "ta")
    assert names == ["#" + GLOSSARY["downy mildew (crazy top)"]["ta"]]


def test_a_pest_name_comes_from_the_glossary_not_the_machine_memory():
    """'Rice hispa' came back as papaya, pumpkin, gram flour and swan; the
    name shown is the hand-written one whatever the memory holds."""
    from app.i18n import NAMES_ONLY, lookup

    assert lookup("Rice hispa", "pa") == "ਝੋਨੇ ਦੀ ਹਿਸਪਾ ਭੂੰਡੀ"
    assert lookup("Wilt", "ta") == NAMES_ONLY["wilt"]["ta"]
    assert lookup("Rice hispa", "hi") is None  # Hindi is authored in the KB, never looked up


def test_the_services_misspelt_letters_are_put_right():
    """Bhashini ends an Odia sentence with a vertical bar, splits the Odia
    "what" with a quotation mark, and writes the Punjabi letter rra as two."""
    from app.i18n import house_spelling

    assert house_spelling('ଏହା କ "ଣ | ଦେଖନ୍ତୁ |', "od") == "ଏହା କଣ। ଦେଖନ୍ତୁ।"
    assert house_spelling("ਖਡ਼੍ਹਾ", "pa") == "ਖੜ੍ਹਾ"
    assert house_spelling("a | b", "ta") == "a | b"


def test_a_translation_that_loops_is_refused():
    """A Malayalam line came back with "nitrogen" forty-five times."""
    from app.i18n import runaway

    src = "Do not give extra nitrogen late; heavy late nitrogen and hot nights make it worse."
    assert runaway(src, "അധിക നൈട്രജൻ " + "നൈട്രജൻ " * 40)
    assert not runaway(src, "വൈകി അധിക നൈട്രജൻ നൽകരുത്; ചൂടുള്ള രാത്രികളും ഇത് വഷളാക്കും.")


def test_reference_photos_come_only_from_sets_whose_licence_allows_showing_them():
    """Sets downloaded without a licence are for training only (DATASETS.md)."""
    allowed = {"ICAR Data Use License", "CC0", "CC BY 4.0"}
    for tid, p in kb.reference_photos.items():
        assert tid in kb.targets, tid
        assert p["licence"] in allowed and p["url"].startswith("https://"), (tid, p)
        assert not p["path"].startswith(("paddy_640", "hf_640", "local_640", "confirmed")), (tid, p)
        assert ".." not in p["path"], (tid, p)


# --- the chemical rungs rest on their own register rows (3 Dec 2026) -------------

def test_every_chemical_rung_names_its_target_in_its_own_register_row():
    """A bare 'Bollworm' row is the American bollworm and a bare 'Leaf blight'
    covers no disease it does not name (registrations.json's own rule), yet
    profenofos and thiodicarb carried pink bollworm and mancozeb carried both
    maize leaf blights on exactly those rows. Each rung's target is now in the
    register row of its own product, on its own crop: named there, or the
    virus whose vector the row names."""
    for target, adv in kb.advisories.items():
        crop = kb.targets[target]["crop"]
        for r in adv["ladder"]:
            if r["tier"] != "chemical":
                continue
            rows = [g for g in kb.registrations.get(r["ingredient"], []) if g["crop"] == crop]
            assert any(target in g["targets"] for g in rows), (target, r["ingredient"])


def test_pink_bollworm_and_maize_leaf_blight_use_products_that_name_them():
    chem = lambda t: [r["ingredient"] for r in kb.advisories[t]["ladder"] if r["tier"] == "chemical"]  # noqa: E731
    assert chem("cotton_pink_bollworm") == ["spinetoram_11_7sc", "cypermethrin_10ec"]
    assert "mancozeb_75wp" not in chem("maize_turcicum_leaf_blight") + chem("maize_maydis_leaf_blight")
    assert set(chem("maize_maydis_leaf_blight")) == {"mefentrifluconazole_pyraclostrobin_sc", "hexaconazole_zineb_wp"}


def test_a_pest_with_one_chemical_spray_has_no_other_registered_or_says_why():
    """Fall armyworm had one insecticide and a card that says never to repeat
    the same one, while the register carries spinetoram for it (dropped as
    "not registered on maize"; it is). A pest left with one spray must have no
    other non-organic insecticide on the register for it, or say why."""
    for target, adv in kb.advisories.items():
        if kb.targets[target]["kind"] != "pest":
            continue
        crop = kb.targets[target]["crop"]
        sprays = {r["ingredient"] for r in adv["ladder"] if r["tier"] == "chemical" and r.get("use", "spray") == "spray"}
        if len(sprays) != 1:
            continue
        others = {i for i, regs in kb.registrations.items() for g in regs
                  if g["crop"] == crop and target in g["targets"] and g.get("use") != "seed"
                  and kb.pesticides[i]["class"] == "insecticide" and not kb.pesticides[i].get("organic")} - sprays
        assert not others or adv.get("one_chemical_why"), (target, sorted(others))
    faw = [r for r in kb.advisories["maize_fall_armyworm"]["ladder"] if r["tier"] == "chemical"]
    spinetoram = next(r for r in faw if r["ingredient"] == "spinetoram_11_7sc")
    assert spinetoram["registration"]["waiting_days"] == 32 and spinetoram["dose_per_litre"] == 0.5


def test_every_spray_tells_the_farmer_its_waiting_period_or_to_read_the_label():
    """Mancozeb on maize, copper hydroxide on false smut and chlorpyrifos on
    rice hispa had no waiting period in the register, and the card said
    nothing in its place, which reads as "no restriction"."""
    for lang in ("en", "hi", "mr"):
        for target in kb.advisories:
            for r in advisory.compose(kb, target, lang, 1.0)["ladder"]:
                if r["tier"] == "chemical" and r["use"] == "spray":
                    assert r.get("waiting"), (target, r["product"], lang)
    hispa = next(r for r in advisory.compose(kb, "rice_hispa", "en")["ladder"] if r["tier"] == "chemical")
    assert "label" in hispa["waiting"] and "register gives none" in hispa["waiting"]
    mr = next(r for r in advisory.compose(kb, "rice_hispa", "mr")["ladder"] if r["tier"] == "chemical")
    assert "लेबल" in mr["waiting"]


def test_a_moderately_hazardous_product_gets_stronger_care_and_comes_after_the_rest():
    """Profenofos and chlorpyrifos, WHO class II organophosphates of the kind
    behind the 2017 Yavatmal poisonings, reached the farmer with the same
    'wear gloves and a mask' as neem."""
    for ing, p in kb.pesticides.items():
        if not ing.startswith("_") and not p.get("organic"):
            assert "who_class" in p, ing
    hispa = next(r for r in advisory.compose(kb, "rice_hispa", "hi")["ladder"] if r["tier"] == "chemical")
    assert hispa["hazard"]["who_class"] == "II" and "WHO" in hispa["hazard"]["label"]
    assert "ज़हर" in hispa["label_rule"] and hispa["label_rule"] != advisory.tr(advisory.LABEL_RULE, "hi")
    pbw = [r for r in advisory.compose(kb, "cotton_pink_bollworm", "en")["ladder"] if r["tier"] == "chemical"]
    assert [r["ingredient"] for r in pbw] == ["spinetoram_11_7sc", "cypermethrin_10ec"]
    assert "hazard" not in pbw[0] and pbw[1]["hazard"]["who_class"] == "II"
    assert "poison" in pbw[1]["label_rule"] and "poison" not in pbw[0]["label_rule"]
    # The card never calls the rest harmless: nothing is said for them.
    assert all("hazard" not in r for r in pbw[:1])
    for target in kb.advisories:
        chem = [r for r in advisory.compose(kb, target, "en")["ladder"] if r["tier"] == "chemical"]
        flags = ["hazard" in r for r in chem]
        assert flags == sorted(flags), target


def test_a_product_who_has_not_classed_sends_the_farmer_to_the_pack_triangle_and_never_comes_first():
    """Pyraclostrobin and mefentrifluconazole are not in WHO's 2019 list. They
    got neem's "wear gloves and a mask" and sorted with the low-hazard
    products, as if unclassed meant harmless. Their line now says WHO has not
    classed them and points to the colour triangle on the pack, and a known
    low-hazard product goes before them."""
    unclassed = {i for i, p in kb.pesticides.items()
                 if not i.startswith("_") and not p.get("organic") and p.get("who_class") is None
                 and p.get("class") != "herbicide"}
    assert {"pyraclostrobin_20wg", "mefentrifluconazole_pyraclostrobin_sc"} <= unclassed
    seen = 0
    for target in kb.advisories:
        for lang in ("en", "hi", "mr"):
            chem = [r for r in advisory.compose(kb, target, lang)["ladder"] if r["tier"] == "chemical"]
            ranks = [2 if "hazard" in r else 1 if r["ingredient"] in unclassed else 0 for r in chem]
            assert ranks == sorted(ranks), (target, lang)
            for r in chem:
                if r["ingredient"] in unclassed:
                    seen += 1
                    assert r["label_rule"] == advisory.tr(advisory.LABEL_RULE_UNCLASSED, lang)
                    assert "WHO" in r["label_rule"] and "hazard" not in r
    assert seen
    blight = [r for r in advisory.compose(kb, "maize_turcicum_leaf_blight", "en")["ladder"] if r["tier"] == "chemical"]
    assert "triangle" in next(r for r in blight if r["ingredient"] == "mefentrifluconazole_pyraclostrobin_sc")["label_rule"]


def test_yellow_mosaic_whitefly_is_not_fought_with_a_pyrethroid():
    """Soybean yellow mosaic's only chemical was half bifenthrin, while the
    cotton cards say whitefly resurges after pyrethroids. Flonicamid is
    registered on soybean whitefly and is neither."""
    chem = [r for r in kb.advisories["soybean_yellow_mosaic"]["ladder"] if r["tier"] == "chemical"]
    assert chem and not any("pyrethroid" in kb.pesticides[r["ingredient"]].get("families", []) for r in chem)
    assert {r["ingredient"] for r in chem} == {"flonicamid_50wg", "thiamethoxam_30fs"}
    timing = next(r for r in kb.advisories["cotton_whitefly"]["ladder"] if r.get("ingredient") == "pyriproxyfen_10ec")["timing"]
    assert "nymphs" in timing["en"] and "hoppers" not in timing["en"]


def test_every_biological_step_is_sourced_and_no_card_gives_two_doses_for_one_product():
    """31 of 38 biological steps had no source; rice blast's said Pseudomonas
    1% WP at 10 g a litre beside the registered 0.5% WP option at 2 g."""
    seen = 0
    for target, adv in kb.advisories.items():
        registered = {(o["ingredient"], o.get("use")) for o in adv.get("organic", [])}
        for r in adv["ladder"]:
            if r["tier"] != "biological":
                continue
            seen += 1
            assert r.get("source") and r.get("backing") == "recommended", (target, r["action"]["en"])
            for ing in r.get("ingredients", []):
                assert (ing, r.get("use")) not in registered, (target, ing)
    assert seen >= 20
    bad = copy.deepcopy(kb)
    bad.advisories["rice_blast"]["ladder"].insert(1, {
        "tier": "biological", "action": {"en": "Spray Pseudomonas fluorescens at 10 g per litre."}})
    errors = validate(bad)
    assert any("no source" in e for e in errors) and any("not which product" in e for e in errors)


def test_natural_farming_fungal_recipes_stay_off_diseases_the_protocol_cannot_reach():
    """Sonthastra and sour buttermilk, which the protocol gives 'for fungus',
    were on false smut, both rusts and banded leaf and sheath blight."""
    for target in ("rice_false_smut", "soybean_rust", "maize_common_rust",
                   "maize_banded_leaf_sheath_blight", "rice_sheath_blight"):
        preps = {h["prep"] for h in kb.advisories[target].get("homemade", [])}
        assert not preps & {"sonthastra", "khatti_lassi"}, target
    blast = next(h for h in advisory.compose(kb, "rice_blast", "en")["homemade"] if h["prep"] == "sonthastra")
    assert "not been tested on this disease" in blast["timing"]


def test_a_risk_rule_states_the_numbers_it_fires_on():
    """Sheath blight's rule fired at 90% humidity and 27 °C under a source
    sentence that says 95% and 28–32 °C, and blast's tested a daily mean of
    22–28 °C under a source about night temperatures of 20–26 °C. Every
    number a weather rule fires on is now in its source or its basis, and the
    basis says why it differs."""
    from app.kb import rule_numbers_unstated

    sheath = kb.rules["rice_sheath_blight"]["weather"]
    assert (sheath["rh_min"], sheath["t_min"], sheath["t_max"]) == (95, 28, 32)
    assert "night" in kb.rules["rice_blast"]["basis"]
    for target, rule in kb.rules.items():
        assert rule_numbers_unstated(rule) == [], target
    bad = copy.deepcopy(kb)
    bad.rules["rice_sheath_blight"]["weather"]["rh_min"] = 90
    assert any("rh_min 90 is in neither" in e for e in validate(bad))


def test_rice_maize_and_soybean_traps_can_raise_an_alert():
    """Only the two cotton bollworms had a trap rule, so rice, maize and
    soybean farmers set the traps their advice told them to, typed in the
    catch, and nothing could ever happen. Rice stem borers now have the IPM
    package's weekly level; fall armyworm and tobacco caterpillar, whose
    sources give no trap threshold, raise a watch at the first catch."""
    today = date(2026, 8, 10)

    def reading(days_ago, count, traps=2, nights=1):
        return {"recorded_on": today - timedelta(days=days_ago), "count": count, "traps": traps, "nights": nights}

    ysb = kb.rules["rice_yellow_stem_borer"]
    below = risk.score_traps("rice_yellow_stem_borer", ysb, [reading(i, 6) for i in range(7)], today)
    assert not below.fired and below.detail["week_total"] == 21
    over = risk.score_traps("rice_yellow_stem_borer", ysb, [reading(i, 8) for i in range(7)], today)
    assert over.fired and over.level == "high" and "25" in over.reason["en"] and "28" in over.reason["en"]
    assert "{" not in over.reason["mr"] and over.reason["mr"] != over.reason["en"]

    faw = kb.rules["maize_fall_armyworm"]
    name = kb.targets["maize_fall_armyworm"]["names"]
    none = risk.score_traps("maize_fall_armyworm", faw, [reading(0, 0)], today, target_name=name)
    first = risk.score_traps("maize_fall_armyworm", faw, [reading(0, 3)], today, target_name=name)
    assert not none.fired and first.fired and first.level == "medium" and first.detail["arrival"]
    # A device that sends the night again corrects itself; two traps add up.
    sent = [reading(0, 12) | {"device_id": 5}, reading(0, 0) | {"device_id": 5}]
    assert not risk.score_traps("maize_fall_armyworm", faw, sent, today, target_name=name).fired
    both = risk.score_traps("maize_fall_armyworm", faw, [*sent, reading(0, 2) | {"device_id": 6}, reading(0, 3)],
                            today, target_name=name)
    assert both.detail["caught"] == 5
    assert "arrived" in first.reason["en"] and name["en"] in first.reason["en"]
    assert name["hi"] in first.reason["hi"]

    for target in ("rice_yellow_stem_borer", "rice_white_stem_borer", "maize_fall_armyworm",
                   "soybean_tobacco_caterpillar", "cotton_pink_bollworm"):
        assert kb.target_view(target, "en")["trap"], target
    bad = copy.deepcopy(kb)
    bad.rules["rice_yellow_stem_borer"]["trap"]["etl_per_trap_week"] = 30
    assert any("trap level 30 is in no source" in e for e in validate(bad))


def test_maharashtras_other_major_pests_and_diseases_are_covered():
    """Rice gall midge, cotton thrips, mealybug and grey mildew, and soybean
    stem fly, anthracnose and charcoal rot had no advisory, risk rule or field
    check. They are inspection-tier problems now: found by walking the field,
    not by a photo, each on its crop's national IPM package and a register row
    that names it."""
    added = {"rice_gall_midge": "PACHOR", "cotton_thrips": "THRITB", "cotton_mealybug": "PHENSO",
             "cotton_grey_mildew": "RAMUGO", "soybean_stem_fly": "MEAGSO",
             "soybean_anthracnose": "COLLDU", "soybean_charcoal_rot": "MCPHPH"}
    for target, code in added.items():
        t = kb.targets[target]
        assert t["tier"] == "inspection" and t["eppo"]["code"] == code, target
        assert all(t["names"].get(x) and t["signature"].get(x) for x in ("en", "hi", "mr")), target
        assert kb.rules[target]["source"].startswith("NCIPM & DPPQS"), target
        urls = [c["url"] for c in kb.advisories[target]["citations"]]
        assert any(u.startswith("https://niphm.gov.in/IPMPackages/") for u in urls), target
        a = advisory.compose(kb, target, "mr", 1.0)
        assert [r for r in a["ladder"] if r["tier"] == "chemical"] and not a["chemical_none"], target
        assert all(r.get("source") for r in a["ladder"] if r["tier"] != "chemical"), target
    # The spray check knows the products the new cards name.
    assert labelcheck.check(kb, "sulfoxaflor", "cotton", "cotton_mealybug", "en")["code"] == "NO_OBJECTION_FOUND"
    assert labelcheck.check(kb, "tebuconazole", "soybean", "soybean_anthracnose", "en")["code"] == "NO_OBJECTION_FOUND"


def test_a_maharashtra_field_is_dosed_at_maharashtras_own_seed_rate():
    """Every seed rate was Punjab's (PAU). Soybean's whole-field seed treatment
    now follows VNMKV Parbhani's 65 kg a hectare in Maharashtra, and the
    national IPM package's 65-75 kg elsewhere; rice and maize keep PAU's rate
    only with a basis saying what Maharashtra source was looked for."""
    def field(state):
        a = advisory.compose(kb, "soybean_stem_fly", "en", 2.0, state)
        return next(r["for_field"] for r in a["ladder"] if r.get("use") == "seed")
    assert "52 kg of seed" in field("Maharashtra") and "at 26 kg of seed an acre" in field("Maharashtra")
    assert "52–60 kg of seed" in field("Karnataka") and field(None) == field("Karnataka")
    assert kb.seed_rate("soybean", "Maharashtra")["source"].startswith("VNMKV Parbhani")
    assert "PAU" not in kb.seed_rate("soybean")["source"]
    for crop in ("rice", "maize"):
        assert "Maharashtra" in kb.seed_rate(crop, "Maharashtra")["basis"], crop
    bad = copy.deepcopy(kb)
    del bad.crops["rice"]["seed_kg_per_acre"]["basis"]
    assert any("rice: the default seed rate does not say why" in e for e in validate(bad))
    bad.crops["soybean"]["seed_kg_per_acre_by_state"]["Maharashtra"]["source"] = ""
    assert any("soybean: the Maharashtra seed rate has no amount or no source" in e for e in validate(bad))


def test_the_farmers_state_reaches_the_seed_rate_from_every_door():
    """The card a farmer gets for their own field, the Krishi answer and the
    tapped chip all pass the field's state, so a Maharashtra farmer is never
    dosed at another state's rate."""
    from types import SimpleNamespace

    from app import cropqa
    farm = SimpleNamespace(crop="soybean", area_acres=2.0, state="Maharashtra")
    said = cropqa.answer(kb, "chemical for soybean stem fly", "en", farm)
    tapped = cropqa.from_topic(kb, "crop:soybean_stem_fly:chemical", "en", 2.0, "Maharashtra")
    for out in (said, tapped):
        assert out and "26 kg of seed an acre" in " ".join(out["steps"]), out


def test_every_citation_points_at_its_document():
    """86 of 96 citations were bare homepages. Each now links the document it
    cites (the IPM package PDF, the IRRI or TNAU fact sheet, the DPPQS
    advisory) or says why it cannot yet: the site did not answer."""
    bare = 0
    for tid, adv in kb.advisories.items():
        for c in adv["citations"]:
            if not c["url"].split("://", 1)[-1].partition("/")[2].strip("/"):
                assert "did not answer" in c["link_note"], (tid, c)
                bare += 1
    assert bare <= 44
    rice = [c["url"] for c in kb.advisories["rice_blast"]["citations"]]
    assert "https://niphm.gov.in/IPMPackages/Rice.pdf" in rice
    assert not any("AESA-based" in c["title"] for a in kb.advisories.values() for c in a["citations"])
    bad = copy.deepcopy(kb)
    bad.advisories["rice_blast"]["citations"][0]["url"] = "https://niphm.gov.in/"
    assert any("links a homepage, not the document" in e for e in validate(bad))


def test_maharashtra_sources_set_the_trap_counts_they_give():
    """VNMKV Parbhani's leaflets say 5 pheromone traps a hectare to watch for
    fall armyworm and soybean caterpillars; the cards said 5 an acre, two and a
    half times as many, with no source."""
    for target in ("maize_fall_armyworm", "soybean_tobacco_caterpillar"):
        a = advisory.compose(kb, target, "mr", 1.0)
        trap = next(r for r in a["ladder"] if "कामगंध" in r["action"])
        assert "हेक्टरी 5" in trap["action"] and trap["source"].startswith("VNMKV Parbhani"), target
        assert any("vnmkv.ac.in" in c["url"] for c in a["citations"]), target


# --- leaf wetness ----------------------------------------------------------
#
# The one measurement no forecast carries and only a device in the canopy can
# make. It is allowed to raise a warning that the weather already earned, and
# never to cancel one: a probe sited in the wind, or reading low, must not be
# able to silence an alert the regional weather stands behind.

def _wet_window(hours, days=5, rh=94, start=date(2026, 9, 1)):
    """A favourable maize window whose days carry a leaf-wetness reading."""
    return Window([Day(start + timedelta(i), rh, 23, 28, 0.0, True, leaf_wetness_h=hours)
                   for i in range(days)], "test", None)


def test_leaf_wetness_past_the_sourced_infection_period_raises_the_level():
    dry = _score("maize_gray_leaf_spot", _window(5, 94, 23, 28), "whorl", 40)
    wet = _score("maize_gray_leaf_spot", _wet_window(13), "whorl", 40)
    assert dry.fired and wet.fired
    assert risk.LEVELS.index(wet.level) == risk.LEVELS.index(dry.level) + 1
    assert "13 hours of leaf wetness" in wet.reason["en"]
    assert wet.detail["leaf_wetness_h"] == 13


def test_leaf_wetness_below_the_infection_period_changes_nothing():
    """Short of the threshold the alert stands exactly as the weather left it —
    the sensor neither raises it nor takes it away."""
    dry = _score("maize_gray_leaf_spot", _window(5, 94, 23, 28), "whorl", 40)
    damp = _score("maize_gray_leaf_spot", _wet_window(6), "whorl", 40)
    assert damp.fired and damp.level == dry.level
    assert "leaf wetness" not in damp.reason["en"]


def test_the_longest_wet_night_counts_not_the_sum_of_several():
    """Infection happens in one unbroken wet period: four nights of six hours
    is not one night of twelve, and adding them up would say it was."""
    w = _window(5, 94, 23, 28)
    w.days = [Day(d.on, d.rh_max, d.t_min, d.t_max, d.rain_mm, True, leaf_wetness_h=6) for d in w.days]
    assert "leaf wetness" not in _score("maize_gray_leaf_spot", w, "whorl", 40).reason["en"]


def test_a_leaf_wetness_threshold_has_to_name_its_source():
    """The number raises a farmer's warning a level, so it is held to the same
    rule as every other number in the knowledge base."""
    for tid, rule in kb.rules.items():
        if (rule.get("weather") or {}).get("leaf_wetness_min_h") is not None:
            assert rule.get("leaf_wetness_source"), tid
