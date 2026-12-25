# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Synthetic photos the suite sends through the photo path.

A flat green rectangle used to stand in for a leaf. The photo path now refuses
a picture with no detail in it (vision.refusal: BLURRY), as it should: a solid
colour is exactly what a phone sees when it never focused. So the stand-in
leaf is green with texture, like a leaf at arm's length, and sharp enough for
every check the image itself has to pass.
"""

from __future__ import annotations

import io

import numpy as np
from PIL import Image, ImageFilter


def leaf(seed: int = 0, *, size: tuple[int, int] = (320, 240), blur: float = 0, dark: bool = False,
         grey: bool = False) -> Image.Image:
    """A sharp, green, textured frame; each seed is a different view."""
    w, h = size
    rng = np.random.default_rng(seed)
    base = np.array([128, 128, 128] if grey else [70, 150, 55], dtype=np.float32)
    # large-scale shading (differs per view) + fine texture (makes it sharp)
    coarse = np.asarray(Image.fromarray(rng.uniform(0, 255, (4, 5)).astype(np.uint8)).resize((w, h), Image.BICUBIC))
    shade = (coarse.astype(np.float32) - 128)[..., None] * 0.35
    a = np.clip(base + shade + rng.normal(0, 6 if grey else 38, (h, w, 3)), 0, 255)
    if dark:
        a *= 0.15
    im = Image.fromarray(a.astype(np.uint8))
    return im.filter(ImageFilter.GaussianBlur(blur)) if blur else im


def jpeg(im: Image.Image, quality: int = 85) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def leaf_jpeg(seed: int = 0, **kw) -> bytes:
    return jpeg(leaf(seed, **kw))
