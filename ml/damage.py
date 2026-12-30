# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The photos a cheap phone takes in a hurry, made from sharp ones.

One definition, shared by every measurement that asks how the model does on
them (ml/scan.py for the deployed model and its photo checks, ml/train.py for
a candidate's deploy checks), so a candidate and the model it would replace
are judged on the same damaged photos, damaged the same way.
"""

from __future__ import annotations

import hashlib
import io

from PIL import Image, ImageFilter

VARIANTS = ("blur2", "blur4", "blur6", "jpeg10")
"""Gaussian blur of 2, 4 and 6 px at 640 px (a hand that moved, a lens that
never focused), and JPEG at quality 10 (a photo squeezed for a slow network)."""

SAMPLE_EVERY = 5
"""One held-out photo in this many is also read damaged: enough for a few
hundred per crop, without reading every photo five times."""


def in_sample(path: str) -> bool:
    """Whether a held-out photo is one of those read damaged. Decided by the
    photo's own path, not a random draw, so every model is judged on the same
    ones."""
    return int(hashlib.sha1(path.encode()).hexdigest()[:8], 16) % SAMPLE_EVERY == 0


def damaged(img: Image.Image, variant: str) -> Image.Image:
    """The photo as a hurried phone would have taken it, at 640 px, after the
    JPEG round trip every upload makes."""
    im = img.convert("RGB")
    im.thumbnail((640, 640))
    quality = 85
    if variant.startswith("blur"):
        im = im.filter(ImageFilter.GaussianBlur(int(variant[4:])))
    elif variant.startswith("jpeg"):
        quality = int(variant[4:])
    else:
        raise ValueError(f"no such damage: {variant}")
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality)
    buf.seek(0)
    with Image.open(buf) as out:
        return out.convert("RGB")
