# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The trained model itself, when this machine has it.

The rest of the suite forces the labelled stub, so nothing else ever loads the
weights: a checkpoint that no longer matches the code, a screen built for
another model or a checksum that fails would all pass CI. This loads the real
artifacts (fetched by `ml/model_release.py fetch` in CI's real-model job, or a
developer's own) and runs real photos through the real path. It is skipped,
and says so, where there are no weights to load.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from app.engine import vision

ROOT = Path(__file__).resolve().parents[2]
PIN = ROOT / "ml" / "model_release.json"

pytestmark = pytest.mark.skipif(
    os.environ.get("ANNRAKSHAK_REAL_MODEL") != "1",
    reason="set ANNRAKSHAK_REAL_MODEL=1 with ml/artifacts in place to test the trained model",
)


@pytest.fixture(scope="module")
def real(request):
    mp = pytest.MonkeyPatch()
    mp.delenv("ANNRAKSHAK_VISION", raising=False)
    vision._why_no_model.cache_clear()
    vision._loaded.cache_clear()
    yield vision._real_model()
    mp.undo()
    vision._why_no_model.cache_clear()
    vision._loaded.cache_clear()


def test_the_served_model_is_the_pinned_one_and_whole(real):
    assert real is not None, vision._why_no_model()
    assert vision.model_problems() == []
    pin = json.loads(PIN.read_text())
    assert real.version == pin["model_version"]
    status = vision.model_status()
    assert status["familiarity_enabled"] and status["other_plant_check_enabled"]


def test_a_real_photo_goes_through_the_real_path(real):
    photo = (ROOT / "frontend" / "landing" / "public" / "field" / "rice.webp").read_bytes()
    topk = vision.classify(photo, "rice")
    assert not topk.is_stub and topk.model_version == real.version
    assert len(topk.predictions) == 3
    assert all(0.0 <= p.confidence <= 1.0 for p in topk.predictions)
    assert topk.oos_reason in (None, "UNFAMILIAR_PHOTO", "OTHER_PLANT", "NOT_A_CROP_PHOTO")
