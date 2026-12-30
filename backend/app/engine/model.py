# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Model architecture, preprocessing, inference and Grad-CAM — shared by
ml/train.py and the API so training and serving cannot drift apart.

Two families, following the two reference papers:
  * "finetune": an ImageNet backbone fine-tuned end to end (Haider et al.,
    VTSE 2024, EfficientNetV2 transfer learning).
  * "ann":      a frozen ImageNet backbone feeding a 1024-512-256-128 ANN
    head (Singh et al., IJCISIM 2026, DenseNet201 features + ANN).
Both are one nn.Module (features -> pool -> head), so Grad-CAM works the same
way on either.

Only imported when trained artifacts exist; the API keeps running on the stub
when torch or the artifacts are absent.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from PIL import Image
from torchvision import models, transforms

log = logging.getLogger("annrakshak.model")

MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)

BACKBONES = {
    # name: (constructor, weights enum, feature dim)
    "efficientnet_v2_s": (models.efficientnet_v2_s, models.EfficientNet_V2_S_Weights.IMAGENET1K_V1, 1280),
    "densenet201": (models.densenet201, models.DenseNet201_Weights.IMAGENET1K_V1, 1920),
    "mobilenet_v3_large": (models.mobilenet_v3_large, models.MobileNet_V3_Large_Weights.IMAGENET1K_V2, 960),
}


class Net(nn.Module):
    def __init__(self, backbone: str, n_classes: int, head: str, pretrained: bool = True):
        super().__init__()
        ctor, weights, dim = BACKBONES[backbone]
        base = ctor(weights=weights if pretrained else None)
        self.features = base.features
        self.needs_relu = backbone == "densenet201"  # torchvision applies it in forward()
        if head == "ann":
            self.head = nn.Sequential(
                nn.Linear(dim, 1024), nn.ReLU(), nn.Dropout(0.4),
                nn.Linear(1024, 512), nn.ReLU(), nn.Dropout(0.3),
                nn.Linear(512, 256), nn.ReLU(), nn.Dropout(0.2),
                nn.Linear(256, 128), nn.ReLU(),
                nn.Linear(128, n_classes),
            )
        else:
            self.head = nn.Sequential(nn.Dropout(0.3), nn.Linear(dim, n_classes))

    def feature_map(self, x: torch.Tensor) -> torch.Tensor:
        f = self.features(x)
        return F.relu(f) if self.needs_relu else f

    def pooled(self, x: torch.Tensor) -> torch.Tensor:
        return torch.flatten(F.adaptive_avg_pool2d(self.feature_map(x), 1), 1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.head(self.pooled(x))


def test_transform(size: int):
    return transforms.Compose([
        transforms.Resize(int(size * 1.14)),
        transforms.CenterCrop(size),
        transforms.ToTensor(),
        transforms.Normalize(MEAN, STD),
    ])


def train_transform(size: int):
    return transforms.Compose([
        transforms.RandomResizedCrop(size, scale=(0.45, 1.0)),
        transforms.RandomHorizontalFlip(),
        transforms.RandomVerticalFlip(),
        transforms.RandomApply([transforms.RandomRotation(90)], p=0.5),
        transforms.ColorJitter(0.3, 0.3, 0.3, 0.03),
        transforms.ToTensor(),
        transforms.Normalize(MEAN, STD),
    ])


def best_device() -> torch.device:
    if torch.backends.mps.is_available():
        return torch.device("mps")
    if torch.cuda.is_available():
        return torch.device("cuda")
    return torch.device("cpu")


def _normalise(cam: torch.Tensor) -> np.ndarray:
    """A heatmap scaled to [0, 1]. Dividing by (max + eps) instead would make
    the result depend on the map's absolute scale, and the two ways of
    computing the same map differ by a constant factor."""
    cam = (cam - cam.min()).detach().cpu()
    top = float(cam.max())
    return (cam / top).numpy() if top > 0 else cam.numpy()


def linear_head_weights(model: Net) -> torch.Tensor | None:
    """The class-by-feature weight matrix, when the head is one Linear layer on
    the pooled features (the "finetune" head). None for the deep "ann" head."""
    linear = [m for m in model.head if isinstance(m, nn.Linear)]
    return linear[0].weight if len(linear) == 1 else None


def cam_from_map(model: Net, fmap: torch.Tensor, class_idx: int) -> np.ndarray | None:
    """Grad-CAM without the backward pass.

    Grad-CAM weights each feature channel by the mean gradient of the class
    logit with respect to it. When the head is a single Linear layer on global
    average pooling, that gradient is a constant: d logit_c / d fmap[k] is
    W[c, k] / (H*W) everywhere. So the gradient-weighted sum is just the class's
    own weight row — the identical map, up to the scale that normalising
    removes. The backward pass was 93% of the time a scan took (2845 ms of
    3116 ms), and it was recomputing the forward pass to get there.

    Returns None when the head is not linear, and the caller falls back.
    """
    w = linear_head_weights(model)
    if w is None:
        return None
    return _normalise(F.relu((w[class_idx].view(-1, 1, 1) * fmap[0]).sum(0)))


def gradcam(model: Net, x: torch.Tensor, class_idx: int) -> np.ndarray:
    """Grad-CAM on the last feature map: which regions pushed the score for
    `class_idx` up. Returns an HxW array in [0, 1]."""
    model.zero_grad(set_to_none=True)
    fmap = model.feature_map(x)
    fmap.retain_grad()
    logits = model.head(torch.flatten(F.adaptive_avg_pool2d(fmap, 1), 1))
    logits[0, class_idx].backward()
    weights = fmap.grad.mean(dim=(2, 3), keepdim=True)
    return _normalise(F.relu((weights * fmap).sum(dim=1))[0])


MODEL_VERSION_MAX = 255
TARGET_MAX = 60
"""What a checkpoint may call itself and its labels, from the columns that
have to hold them (diagnosis.model_version, problem.target and the other
target columns; test_column_widths pins these numbers to the schema).

A checkpoint is built outside this app. Its name is assembled from the
datasets folded in, and its labels from the folders those datasets unpack
into, so both grow as data/ingest_*.py bring in more -- neither is written by
hand and neither is bounded by anything. A name two characters too long once
cost a day of photo diagnoses, failing one write at a time with nothing left
behind to notice it by. Checked here, where the artifact enters the app, so a
checkpoint the database cannot record is a loud failure at load rather than a
quiet one per farmer."""


def _check_storable(version: str, class_to_target: dict[str, str]) -> None:
    too_long = sorted({t for t in class_to_target.values() if len(t) > TARGET_MAX})
    if len(version) > MODEL_VERSION_MAX:
        raise ValueError(f"model_version is {len(version)} characters, more than the {MODEL_VERSION_MAX} "
                         f"a diagnosis can record: {version!r}")
    if too_long:
        raise ValueError(f"these labels are longer than the {TARGET_MAX} characters a diagnosis can "
                         f"record, so any photo they name would fail to save: {too_long}")


def knn_similarity(bank: torch.Tensor, feat: torch.Tensor, k: int) -> float:
    """Mean cosine similarity of a feature to its k nearest rows of a bank of
    unit-length features."""
    sims = bank @ F.normalize(feat, dim=0)
    return float(sims.topk(min(k, len(sims))).values.mean())


class ArtifactMismatch(RuntimeError):
    """A model file is not the file its record says it is."""


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def verify(path: Path, expected: str | None) -> bool:
    """True when the file matches the checksum recorded for it, False when no
    checksum was recorded. A mismatch raises: weights that are not the ones the
    published numbers were measured on must never answer a farmer."""
    if not expected:
        return False
    got = sha256_of(path)
    if got != expected:
        raise ArtifactMismatch(f"{path.name} is not the file its record names: sha256 {got[:12]}..., "
                               f"recorded {expected[:12]}... Fetch the release again (ml/model_release.py fetch).")
    return True


@dataclass(frozen=True)
class Reading:
    """One image as the model reads it, before any gate."""

    preds: list[tuple[str, float]]
    """Top-k advisory targets, calibrated confidence, descending."""
    familiarity: float | None
    feature: torch.Tensor
    """Pooled features, unit length: what familiarity and the other-plant check compare."""
    heatmap: dict | None = None


class Classifier:
    """Loads ml/artifacts/{model.pt,meta.json}. look() returns top-3 KB
    targets with calibrated confidences, a Grad-CAM grid, and what the two
    photo screens make of the image.

    The screens are part of the model, not an extra: a softmax always picks a
    class, so without them a weed or a face gets a disease name. Each is
    built for one model version (ml/build_familiarity.py, ml/fit_photo_checks.py)
    and a missing or mismatched one is not skipped — `screens_ready` is False,
    the photo path sends every photo to an expert, the reason is logged at
    load and production refuses to start (vision.model_problems)."""

    def __init__(self, artifacts: Path, meta: dict | None = None):
        meta = meta or json.loads((artifacts / "meta.json").read_text())
        self.meta = meta
        self.version = meta["model_version"]
        self.classes: list[str] = meta["classes"]
        self.class_to_target: dict[str, str] = meta["class_to_target"]
        _check_storable(self.version, self.class_to_target)
        self.temperature: float = meta.get("temperature", 1.0)
        self.size: int = meta["img_size"]
        self.problems: list[str] = []
        """What is wrong with these artifacts, in words; empty when nothing is."""
        sums = meta.get("sha256") or {}
        if not verify(artifacts / "model.pt", sums.get("model.pt")):
            self.problems.append("meta.json records no sha256 for model.pt, so nothing shows these weights "
                                 "are the ones its numbers were measured on (ml/model_release.py pack)")
        self.model = Net(meta["backbone"], len(self.classes), meta["head"], pretrained=False)
        state = torch.load(artifacts / "model.pt", map_location="cpu", weights_only=True)
        self.model.load_state_dict(state)
        self.model.train(False)  # inference mode: dropout off, batch-norm frozen
        self.tf = test_transform(self.size)
        self._load_familiarity(artifacts)
        self._load_other_plants(artifacts)
        for p in self.problems:
            log.error("photo model %s: %s", self.version, p)

    def _bound(self, artifacts: Path, cfg_name: str, bank_name: str, built_by: str) -> tuple[dict, np.ndarray] | None:
        """A screen's settings and bank, when both exist, were built for this
        model and are the files their settings name; else None, with the
        reason added to self.problems."""
        bank, cfg = artifacts / bank_name, artifacts / cfg_name
        if not (bank.exists() and cfg.exists()):
            self.problems.append(f"{cfg_name} or {bank_name} is missing: run {built_by}")
            return None
        conf = json.loads(cfg.read_text())
        if conf.get("model_version") != self.version:  # a bank from another model means nothing
            self.problems.append(f"{cfg_name} was built for {conf.get('model_version')!r}, not this model: "
                                 f"run {built_by}")
            return None
        if not verify(bank, conf.get("bank_sha256")):
            # The same proof asked of model.pt: a bank nobody recorded could be
            # any bank of the right shape, and the screen's numbers were
            # measured on one in particular.
            self.problems.append(f"{cfg_name} records no bank_sha256 for {bank_name}, so nothing shows this "
                                 "bank is the one its numbers were measured on (ml/model_release.py pack)")
        return conf, np.load(bank).astype(np.float32)

    def _load_familiarity(self, artifacts: Path) -> None:
        """Familiarity: how close a photo's features are to the training photos'.
        A softmax always picks a class, even for a face; this says whether the
        photo is the kind of thing the model knows at all (ml/build_familiarity.py)."""
        self.bank = None
        self.familiar_min = None
        self.familiar_k = 5
        got = self._bound(artifacts, "familiarity.json", "familiarity_bank.npy", "ml/build_familiarity.py")
        if got:
            conf, bank = got
            self.bank = torch.from_numpy(bank)
            self.familiar_min = float(conf["threshold"])
            self.familiar_k = int(conf.get("k", 5))

    def _load_other_plants(self, artifacts: Path) -> None:
        """The other-plant screen: photos of plants that are none of the four
        crops (weeds, beans, tomato and the rest of PlantVillage) sit closer to
        a bank of such photos than to any training photo, by a margin fitted
        on held-out photos (ml/fit_photo_checks.py). Familiarity alone let
        about a quarter of them through to disease advice."""
        self.other_bank = None
        self.other_margin = None
        got = self._bound(artifacts, "other_plants.json", "other_plants_bank.npy", "ml/fit_photo_checks.py")
        if got:
            conf, bank = got
            self.other_bank = torch.from_numpy(bank)
            self.other_margin = float(conf["margin"])
            self.other_k = int(conf.get("k", 5))

    @property
    def screens_ready(self) -> bool:
        """Both photo screens are loaded for this model. Without them the model
        must not answer on its own."""
        return self.bank is not None and self.other_bank is not None

    def embed(self, img: Image.Image) -> torch.Tensor:
        x = self.tf(img.convert("RGB")).unsqueeze(0)
        with torch.no_grad():
            return F.normalize(self.model.pooled(x), dim=1)[0]

    def familiarity(self, feat: torch.Tensor) -> float | None:
        """Mean cosine similarity to the k nearest training photos (None if no bank)."""
        if self.bank is None:
            return None
        return knn_similarity(self.bank, feat, self.familiar_k)

    def is_familiar(self, fam: float | None) -> bool:
        """Fails closed: with no bank there is no evidence the photo is the
        kind the model knows, so it is not treated as one."""
        return fam is not None and self.familiar_min is not None and fam >= self.familiar_min

    def other_plant(self, feat: torch.Tensor, fam: float | None) -> bool:
        """Closer to the photos of other plants than to the training photos, by
        more than the fitted margin. Fails closed, like familiarity: with no
        bank every photo counts as possibly another plant."""
        if self.other_bank is None or fam is None:
            return True
        return knn_similarity(self.other_bank, feat, self.other_k) - fam > self.other_margin

    def _ranked(self, probs: np.ndarray, k: int) -> list[tuple[str, float]]:
        """Class probabilities summed per advisory target, top k."""
        by_target: dict[str, float] = {}
        for cls, v in zip(self.classes, probs):
            t = self.class_to_target[cls]
            by_target[t] = by_target.get(t, 0.0) + float(v)
        ranked = sorted(by_target.items(), key=lambda kv: kv[1], reverse=True)[:k]
        return [(t, round(c, 4)) for t, c in ranked]

    def read(self, imgs: list[Image.Image], k: int = 3) -> list[Reading]:
        """Several images in one batch, with no heatmap: what the model says,
        how familiar each image is, and the features both came from. The
        cheap first pass over the parts of a photo, and the pass the offline
        measurements (ml/scan.py) make over thousands of held-out photos —
        the same arithmetic the app runs, so what they measure is what serves."""
        device = next(self.model.parameters()).device  # the server's is the CPU; ml/scan.py may move it
        x = torch.stack([self.tf(im.convert("RGB")) for im in imgs]).to(device)
        with torch.no_grad():
            feat = self.model.pooled(x)
            probs = torch.softmax(self.model.head(feat) / self.temperature, dim=1).cpu().numpy()
            feat = feat.cpu()
        return [Reading(self._ranked(p, k), self.familiarity(f), F.normalize(f, dim=0))
                for p, f in zip(probs, feat)]

    def survey(self, imgs: list[Image.Image], k: int = 3) -> list[tuple[list[tuple[str, float]], float | None]]:
        """(top-k targets, familiarity) for several images in one batch."""
        return [(r.preds, r.familiarity) for r in self.read(imgs, k)]

    def predict(self, img: Image.Image, k: int = 3, with_heatmap: bool = True) -> tuple[list[tuple[str, float]], dict | None]:
        r = self.look(img, k, with_heatmap)
        return r.preds, r.heatmap

    def analyse(self, img: Image.Image, k: int = 3, with_heatmap: bool = True):
        """(top-k targets, Grad-CAM grid or None, familiarity or None) from one forward pass."""
        r = self.look(img, k, with_heatmap)
        return r.preds, r.heatmap, r.familiarity

    def look(self, img: Image.Image, k: int = 3, with_heatmap: bool = True) -> Reading:
        """One photo, one forward pass: top-k targets, familiarity, the
        features the screens compare, and the Grad-CAM grid unless it is not
        wanted (live frames: the heatmap is never shown)."""
        x = self.tf(img.convert("RGB")).unsqueeze(0)
        with torch.no_grad():
            fmap = self.model.feature_map(x)
            feat = torch.flatten(F.adaptive_avg_pool2d(fmap, 1), 1)
            logits = self.model.head(feat)[0]
        fam = self.familiarity(feat[0])
        probs = torch.softmax(logits / self.temperature, dim=0).numpy()
        ranked = self._ranked(probs, k)
        unit = F.normalize(feat[0], dim=0)
        if not with_heatmap:
            return Reading(ranked, fam, unit)
        top_class = int(np.argmax(probs))
        cam = cam_from_map(self.model, fmap, top_class)
        if cam is None:  # the deep "ann" head has no closed form
            with torch.enable_grad():
                cam = gradcam(self.model, x.requires_grad_(True), top_class)
        return Reading(ranked, fam, unit, {
            "grid": np.round(cam, 3).tolist(),
            "rows": cam.shape[0],
            "cols": cam.shape[1],
            "method": "grad-cam",
            "class": self.classes[top_class],
        })
