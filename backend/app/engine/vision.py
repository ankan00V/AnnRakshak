# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Image classification behind one function: classify(image_bytes, farm_crop).

Real model: when ml/artifacts/ holds a trained checkpoint (produced by
ml/train.py on the ICAR rice & maize dataset), predictions are calibrated
softmax outputs with a Grad-CAM heatmap.

Stub model: until then, a deterministic stand-in returns one of three canned
scenarios (clear / torn between two / unsure) so every gate band can be shown.
It ALWAYS sets is_stub=True and the app must show a banner — a stub that looks
like a real diagnosis is worse than no feature.

The vegetation and sharpness checks are real in both modes: a softmax with no
reject class puts its mass somewhere even for a photo of a shoe or a smear, so
a photo with almost no plant-coloured pixels, or too blurred to show a lesion,
is sent back before any label is trusted. With the real model two screens
follow (model.Classifier): is this the kind of photo the model learnt from,
and is it one of our four crops at all rather than a weed or a bean.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from app.config import BACKEND_DIR, BLUR_BAR, CLEARLY_VEGETATION, MIN_HUE_SPREAD, MIN_VEGETATION_FRACTION
from app.engine.gate import Prediction, TopK

log = logging.getLogger("annrakshak.vision")

ARTIFACTS = BACKEND_DIR.parent / "ml" / "artifacts"

STUB_SCENARIOS = {
    # Labels are classes the trained model has, so the stub never names
    # something the real model could not. Every crop needs its own three: a
    # cotton field handed rice guesses fails the gate's crop check on every
    # photo, and the stub could then only ever show "sent to an expert".
    "rice": {
        "clear": [("rice_bacterial_leaf_blight", 0.87), ("rice_brown_spot", 0.07), ("rice_sheath_blight", 0.03)],
        "torn": [("rice_brown_spot", 0.51), ("rice_bacterial_leaf_blight", 0.40), ("rice_sheath_blight", 0.05)],
        "unsure": [("rice_sheath_blight", 0.34), ("rice_brown_spot", 0.27), ("rice_false_smut", 0.21)],
    },
    "maize": {
        "clear": [("maize_fall_armyworm", 0.88), ("maize_aphid", 0.06), ("maize_healthy", 0.03)],
        "torn": [("maize_turcicum_leaf_blight", 0.50), ("maize_maydis_leaf_blight", 0.42), ("maize_curvularia_leaf_spot", 0.05)],
        "unsure": [("maize_curvularia_leaf_spot", 0.31), ("maize_turcicum_leaf_blight", 0.28), ("maize_downy_mildew", 0.20)],
    },
    # "torn" is a pair the knowledge base has a field question for
    # (kb/cues.json), so it reaches the Doubt Doctor rather than an expert.
    "cotton": {
        "clear": [("cotton_bacterial_blight", 0.87), ("cotton_alternaria_leaf_spot", 0.07), ("cotton_healthy", 0.03)],
        "torn": [("cotton_herbicide_damage", 0.50), ("cotton_leaf_curl", 0.41), ("cotton_wilt", 0.05)],
        "unsure": [("cotton_wilt", 0.33), ("cotton_alternaria_leaf_spot", 0.27), ("cotton_jassid", 0.20)],
    },
    "soybean": {
        # Soybean rust has a bar of its own (config.TARGET_GATE, 0.90): a
        # "clear" stub answer under it was sent to an expert, not advised.
        "clear": [("soybean_rust", 0.93), ("soybean_frogeye_leaf_spot", 0.04), ("soybean_healthy", 0.02)],
        "torn": [("soybean_target_spot", 0.51), ("soybean_frogeye_leaf_spot", 0.40), ("soybean_septoria_brown_spot", 0.05)],
        "unsure": [("soybean_cercospora_leaf_blight", 0.34), ("soybean_downy_mildew", 0.27), ("soybean_bacterial_blight", 0.21)],
    },
}
SCENARIO_ORDER = ("clear", "torn", "unsure")


class UnreadableImage(ValueError):
    pass


# A photograph of a leaf is a few megapixels; a 48 MP phone sensor is 48. Past
# that it is not a farmer's camera, and the arithmetic matters: a decoded pixel
# costs three bytes of RAM whatever the file cost to send, so a 200 KB PNG can
# ask for a gigabyte. PIL only warns at its own limit and errors at twice it,
# so the size is read from the header — Image.open parses it without decoding —
# and the picture is refused before a single row is expanded.
MAX_PIXELS = 60_000_000
Image.MAX_IMAGE_PIXELS = MAX_PIXELS  # PIL's own backstop, for any other caller


def open_image(image_bytes: bytes) -> Image.Image:
    try:
        img = Image.open(io.BytesIO(image_bytes))
        w, h = img.size
        if w * h > MAX_PIXELS:
            raise UnreadableImage(f"image too large to decode: {w}x{h}")
        img = ImageOps.exif_transpose(img)
        return img.convert("RGB")
    except UnreadableImage:
        raise
    except Exception as exc:  # PIL raises a zoo of types on bad input
        raise UnreadableImage("not a readable image") from exc


def vegetation_fraction(img: Image.Image) -> float:
    """Share of pixels whose hue is in the green-yellow band with enough
    saturation and brightness to be plant tissue. Lesions are brown, but a
    leaf photo still keeps plenty of green around them."""
    small = img.copy()
    small.thumbnail((160, 160))
    hsv = np.asarray(small.convert("HSV"), dtype=np.int16)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    # PIL hue is 0-255 over 360°: 26..130 ≈ 37°..184° (straw-yellow to teal).
    # Starting at 37° rather than 28° keeps wood and cardboard (≈30°) out.
    plant = (h >= 26) & (h <= 130) & (s >= 40) & (v >= 40)
    return float(plant.mean())


CGROUP = Path("/sys/fs/cgroup")


def cpu_budget(cgroup: Path = CGROUP, environ=os.environ) -> int:
    """How many CPUs this process may really use.

    torch sizes its thread pool from the host's core count, which inside a
    container limited to two CPUs on a sixteen-core machine is sixteen threads
    taking turns on two: every photo slower, and the database beside it starved
    while they do. The quota the container runs under is in its cgroup (v2's
    cpu.max, v1's cfs quota); an operator who knows better sets
    ANNRAKSHAK_TORCH_THREADS, or OMP_NUM_THREADS as torch itself reads it."""
    for name in ("ANNRAKSHAK_TORCH_THREADS", "OMP_NUM_THREADS"):
        if (environ.get(name) or "").strip().isdigit() and int(environ[name]) > 0:
            return int(environ[name])
    cores = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    quota = _cgroup_quota(cgroup)
    return max(1, min(cores, int(quota)) if quota else cores)


def _cgroup_quota(cgroup: Path) -> float | None:
    """CPUs allowed by the container's quota, or None when it has none."""
    try:
        v2 = cgroup / "cpu.max"
        if v2.is_file():
            limit, period = v2.read_text().split()[:2]
            return None if limit == "max" else int(limit) / int(period)
        limit = int((cgroup / "cpu" / "cpu.cfs_quota_us").read_text())
        period = int((cgroup / "cpu" / "cpu.cfs_period_us").read_text())
        return None if limit <= 0 else limit / period
    except (OSError, ValueError):
        return None


def _cap_threads(torch) -> int:
    """Hold torch to the CPUs the container has. One inter-op thread: the server
    runs one photo's layers at a time and parallelises inside each."""
    n = cpu_budget()
    torch.set_num_threads(n)
    try:
        torch.set_num_interop_threads(1)
    except RuntimeError:  # already fixed for this process (a reload); intra-op is what matters
        pass
    return n


SHARP_WORK = 256
"""Long side, in pixels, at which sharpness is measured — the photo path and
the live walk alike. A fixed working size makes the number mean the same for a
640 px upload and a 4000 px one: blur is judged against the leaf, not against
how many pixels the phone happened to spend on it."""


def sharpness(gray: np.ndarray) -> float:
    """Variance of the Laplacian — the standard blur measure."""
    g = gray.astype(np.float32)
    if g.shape[0] < 3 or g.shape[1] < 3:
        return 0.0  # too small to have edges (and var() of nothing is NaN, which is not JSON)
    lap = (-4 * g[1:-1, 1:-1] + g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:])
    return float(lap.var())


def photo_sharpness(img: Image.Image) -> float:
    """sharpness() of a photo at the working size."""
    small = img.copy()
    small.thumbnail((SHARP_WORK, SHARP_WORK))
    return sharpness(np.asarray(small.convert("L"), dtype=np.float32))


def hue_spread(img: Image.Image) -> float:
    """How many colours a photo has: the circular standard deviation of hue
    over its coloured pixels, in PIL's 0-255 hue units. One flat green is
    near 0; a leaf photo has yellowing, veins, lesions and background, and
    held-out crop photos sit around 12."""
    small = img.copy()
    small.thumbnail((160, 160))
    hsv = np.asarray(small.convert("HSV"), dtype=np.float32)
    coloured = (hsv[..., 1] >= 40) & (hsv[..., 2] >= 40)
    if coloured.sum() < 10:
        return 0.0
    angle = hsv[..., 0][coloured] * (2 * np.pi / 256)
    # The mean direction's length is at most 1, but every pixel on one hue
    # rounds it a hair over, and the log of that under a square root is NaN —
    # which no bar is ever above, so one-dye cloth passed as many colours.
    r = min(1.0, float(np.hypot(np.cos(angle).mean(), np.sin(angle).mean())))
    return float(np.sqrt(-2 * np.log(max(r, 1e-9))) * 256 / (2 * np.pi))


def stub_chosen() -> bool:
    """ANNRAKSHAK_VISION=stub: the labelled stand-in on purpose (tests, CI, a
    laptop with no weights). Anything else means a real model is expected."""
    return os.environ.get("ANNRAKSHAK_VISION") == "stub"


@lru_cache
def _why_no_model() -> str | None:
    """Why there is no real model to load, in words; None when there is one."""
    meta_path = ARTIFACTS / "meta.json"
    if not (meta_path.exists() and (ARTIFACTS / "model.pt").exists()):
        return (f"no trained photo model in {ARTIFACTS} (model.pt and meta.json): fetch the release "
                "with ml/model_release.py fetch")
    if json.loads(meta_path.read_text()).get("quick"):
        return "ml/artifacts holds a smoke-run checkpoint (quick=true), which is not a model"
    try:
        import torch  # noqa: F401, PLC0415
    except ImportError:
        return "torch is not installed, so the photo model cannot run"
    return None


def _load_model():
    """The trained checkpoint, read and checked. Raises when it cannot be: a
    checksum mismatch (model.ArtifactMismatch), a corrupt file, a label too
    long to store."""
    import torch  # noqa: PLC0415
    from app.engine.model import Classifier  # noqa: PLC0415  needs torch
    _cap_threads(torch)
    return Classifier(Path(ARTIFACTS), json.loads((ARTIFACTS / "meta.json").read_text()))


@lru_cache
def _loaded() -> tuple[object | None, str | None]:
    """(the model, why it failed to load), each None when it does not apply.

    The failure is cached with the model. Raised from inside lru_cache it was
    not: every photo hashed the 80 MB weights again and answered with a 500
    instead of a refusal."""
    if stub_chosen() or _why_no_model():
        return None, None
    try:
        return _load_model(), None
    except Exception as exc:  # noqa: BLE001  any of them means no model may answer
        log.error("photo model failed to load; every photo goes to an expert: %s", exc)
        return None, f"the photo model failed to load: {exc}"


def _real_model():
    """The trained model, or None: absent, ANNRAKSHAK_VISION=stub (tests need
    the deterministic scenarios), or failed to load (load_failure() says why).
    Never silently: model_problems() says why, and production refuses to
    start on any of them."""
    return _loaded()[0]


def load_failure() -> str | None:
    """Why a real model that was expected failed to load, or None."""
    return _loaded()[1]


def model_problems() -> list[str]:
    """What is wrong with the photo model this process would serve, for the
    start checks. Empty for a sound real model, and for the stub when it was
    chosen (ANNRAKSHAK_VISION=stub). A missing or unreadable model, weights
    that fail their checksum, or a screen that is missing or built for another
    model is named here — production refuses to start on any of them, and a
    laptop logs them."""
    if stub_chosen():
        return []
    why = _why_no_model()
    if why:
        return [f"{why}; every photo would get the labelled stub (set ANNRAKSHAK_VISION=stub to mean that)"]
    failed = load_failure()
    if failed:
        return [failed]
    return [f"photo model: {p}" for p in _real_model().problems]


CLOSER_LOOK_SCALES = ((0.5, 3), (0.7, 2))
"""(side as a share of the photo's short side, positions along each axis): a
3x3 grid of half-size squares and a 2x2 grid of larger ones, 13 views."""


def _views(img: Image.Image) -> list[tuple[float, float, float, float]]:
    """Square parts of the photo, as (x0, y0, x1, y1) in pixels."""
    w, h = img.size
    boxes = []
    for share, n in CLOSER_LOOK_SCALES:
        side = share * min(w, h)
        xs = [i * (w - side) / (n - 1) for i in range(n)]
        ys = [i * (h - side) / (n - 1) for i in range(n)]
        boxes += [(x, y, x + side, y + side) for y in ys for x in xs]
    return boxes


def _in_frame(box, size: tuple[int, int]) -> list[float] | None:
    """A part of the photo as fractions of the frame the farmer sees: the
    photo's central square, the same square the model reads. None when the
    part lies outside it."""
    w, h = size
    s = min(w, h)
    ox, oy = (w - s) / 2, (h - s) / 2
    x0, y0, x1, y1 = box
    f = [max(0.0, (x0 - ox) / s), max(0.0, (y0 - oy) / s), min(1.0, (x1 - ox) / s), min(1.0, (y1 - oy) / s)]
    if f[2] - f[0] < 0.1 or f[3] - f[1] < 0.1:
        return None
    return [round(v, 3) for v in f]


def closer_region(model, img: Image.Image) -> list[float] | None:
    """Where a close-up would help, in a plant photo the model found unfamiliar
    as a whole.

    A wide shot of a field is unlike the close-ups the model learnt from, even
    when the problem is plainly in it: an early false smut panicle, a few orange
    balls in a green canopy. The photo is cut into parts and the part most like
    the training photos is marked, so the farmer can photograph that part up
    close. It is not used to answer. Read from a part, held-out photos the
    model found unfamiliar were advised correctly 10 times in 29, and 158 of
    600 photos of other plants (beans, weeds, PlantVillage's other crops) went
    on to advice (2026-11-18, data/fetch_ood.py) — a close-up the farmer takes
    goes through every check from the start instead."""
    boxes = _views(img)
    surveyed = model.survey([img.crop(tuple(round(v) for v in b)) for b in boxes])
    order = sorted(range(len(boxes)), key=lambda i: surveyed[i][1] if surveyed[i][1] is not None else -1, reverse=True)
    for i in order:
        if not model.is_familiar(surveyed[i][1]):
            return None
        region = _in_frame(boxes[i], img.size)
        if region is not None:
            return region
    return None


def photo_labels() -> frozenset[str] | None:
    """The problems the serving model has a class for, healthy crops included;
    None when no real model is loaded and so nothing can be said."""
    m = _real_model()
    return frozenset(m.class_to_target.values()) if m else None


def model_status() -> dict:
    """Which model answers, and whether its photo screens are loaded. A model
    that failed to load is reported as no model: nothing answers in its name."""
    m = _real_model()
    return {"is_stub": m is None, "model_version": m.version if m else "stub-0",
            "familiarity_enabled": bool(m and m.bank is not None),
            "other_plant_check_enabled": bool(m and m.other_bank is not None)}


def _refused(topk: TopK, reason: str, heatmap: dict | None = None) -> TopK:
    return TopK(topk.predictions, topk.model_version, topk.is_stub,
                out_of_scope=True, oos_reason=reason, heatmap=heatmap)


def refusal(model, veg: float, sharp: float, hue: float, feature=None,
            familiarity: float | None = None) -> str | None:
    """Why a photo is not read, or None when the gate may judge what the model
    said. Every check in order, in one place: the server runs it on each photo
    and the offline measurements (ml/fit_photo_checks.py) replay it over
    thousands of held-out ones, so the numbers they publish are the ones this
    function produces. `model` is None for the labelled stub, which has only
    the image checks.

      too little plant colour                 -> NOT_A_CROP_PHOTO (retake)
      too blurred to show a lesion            -> BLURRY (retake)
      screens missing or built for another
      model                                   -> PHOTO_CHECKS_MISSING (expert)
      nearer other plants than our crops      -> OTHER_PLANT (retake)
      familiar                                -> read
      unfamiliar, and not clearly a plant
      (too little plant colour, or one flat
      hue: cloth, a wall, a screen)           -> NOT_A_CROP_PHOTO (retake)
      unfamiliar, but plainly a plant photo   -> UNFAMILIAR_PHOTO (expert)
    """
    if veg < MIN_VEGETATION_FRACTION:
        return "NOT_A_CROP_PHOTO"
    # Blurred, the model's mistakes pile onto a few classes at high
    # confidence, and the farmer can fix it in a second. Measured, not
    # assumed: config.BLUR_BAR.
    if sharp < BLUR_BAR:
        return "BLURRY"
    if model is None:
        return None
    if not model.screens_ready:
        # Fail closed: without both screens nothing tells a weed or a face
        # from a crop photo, so no photo is answered by the model alone.
        return "PHOTO_CHECKS_MISSING"
    if model.other_plant(feature, familiarity):
        return "OTHER_PLANT"
    if model.is_familiar(familiarity):
        return None
    # Two very different photos score low on familiarity, and they need
    # different answers. A face, a room, a document — or green cloth, a
    # painted wall — is not a crop photo and the farmer should take another.
    # A photo that is mostly plant is a crop photo unlike the ones the model
    # was trained on — a wide phone shot of a chewed whorl, say — and sending
    # that farmer back to retake it is wrong, so an expert looks at it. Green
    # alone does not make a plant: green cloth reached the expert queue as an
    # "unfamiliar crop photo" until a photo also had to hold more than one hue.
    if veg < CLEARLY_VEGETATION or hue < MIN_HUE_SPREAD:
        return "NOT_A_CROP_PHOTO"
    return "UNFAMILIAR_PHOTO"


def _unread() -> TopK:
    """A photo no model read, because the one expected failed to load (the
    reason was logged once, at load, and is in model_problems()). Not the
    stub: the stub stands in only when chosen on purpose. Refused as
    PHOTO_CHECKS_MISSING, so an expert looks, as for a model without its
    screens."""
    try:
        version = json.loads((ARTIFACTS / "meta.json").read_text())["model_version"]
    except (OSError, ValueError, KeyError):
        version = "unloaded"
    return TopK([], version, is_stub=False, out_of_scope=True, oos_reason="PHOTO_CHECKS_MISSING")


def classify(image_bytes: bytes, farm_crop: str, scenario: str | None = None) -> TopK:
    img = open_image(image_bytes)
    veg = vegetation_fraction(img)

    model = _real_model()
    if model is None and load_failure():
        return _unread()
    if model is not None:
        look = model.look(img)
        topk = TopK([Prediction(t, c) for t, c in look.preds], model.version, is_stub=False,
                    heatmap=look.heatmap)
    else:
        look = None
        if farm_crop not in STUB_SCENARIOS:
            # A crop with no scenarios of its own would be handed another crop's
            # guesses and fail the crop check on every photo; say so instead.
            raise KeyError(f"the stub model has no scenarios for {farm_crop}")
        crop = farm_crop
        if scenario not in SCENARIO_ORDER:
            digest = hashlib.sha256(image_bytes).digest()
            scenario = SCENARIO_ORDER[digest[0] % len(SCENARIO_ORDER)]
        preds = [Prediction(t, c) for t, c in STUB_SCENARIOS[crop][scenario]]
        topk = TopK(preds, "stub-0", is_stub=True)

    why = refusal(model, veg, photo_sharpness(img), hue_spread(img),
                  look.feature if look else None, look.familiarity if look else None)
    if why is None:
        return topk
    heatmap = None
    if why in ("UNFAMILIAR_PHOTO", "PHOTO_CHECKS_MISSING"):
        # An expert will look at it, and the heatmap helps them; for a plant
        # the model found unfamiliar as a whole, the part most like its
        # training photos is marked for a close-up.
        heatmap = look.heatmap
        region = closer_region(model, img) if why == "UNFAMILIAR_PHOTO" else None
        if region is not None and heatmap is not None:
            heatmap = {**heatmap, "closer_region": region}
    return _refused(topk, why, heatmap)
