# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Train, compare, calibrate and report the ICAR rice & maize classifier.

    .venv/bin/python ml/train.py            # full run (~15-25 min on an M-series Mac)
    .venv/bin/python ml/train.py --quick    # smoke run, 1 epoch each

Pipeline
  1. Stratified 70/15/15 train/val/test split of the 835 de-duplicated images
     (data/processed/icar_images.csv, from data/ingest.py). The test split is
     touched only for the final numbers.
  2. Benchmark, following Singh et al. (IJCISIM 2026): frozen ImageNet
     backbones (DenseNet201, EfficientNetV2-S, MobileNetV3) + a
     1024-512-256-128 ANN head trained on pooled features.
  3. Fine-tune, following Haider et al. (VTSE 2024): EfficientNetV2-S end to
     end with rotation/flip/crop augmentation.
  4. Deploy the candidate with the best validation macro-F1; fit a softmax
     temperature on validation so a 0.8 means right ~80% of the time.
  5. Run the real confidence gate over the test set: how often it advises,
     asks or escalates, and how accurate it is when it does advise.

Writes ml/artifacts/{model.pt,meta.json} (gitignored) and ml/reports/
(MODEL_REPORT.md stays local — only READMEs are committed; the confusion
matrix and Grad-CAM gallery images are committed).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import torch  # noqa: E402
import torch.nn.functional as F  # noqa: E402
from PIL import Image  # noqa: E402
from sklearn.metrics import confusion_matrix, precision_recall_fscore_support  # noqa: E402
from sklearn.model_selection import train_test_split  # noqa: E402
from torch.utils.data import DataLoader, Dataset, WeightedRandomSampler  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.engine.model import Net, best_device, gradcam, test_transform, train_transform  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deploy_checks  # noqa: E402
import replay  # noqa: E402
from composite import composite  # noqa: E402
from damage import VARIANTS, damaged, in_sample  # noqa: E402
from splits import (  # noqa: E402
    NEAR_DUPLICATE_BITS,
    dataset_description,
    hold_out_source,
    field_test_split,
    held_out_conflict,
    refuse_in_sample,
    split_by_class,
    trained_paths,
)

MANIFEST = ROOT / "data" / "processed" / "icar_images.csv"
EXTRA_MANIFEST = ROOT / "data" / "processed" / "extra_images.csv"
MORE_MANIFEST = ROOT / "data" / "processed" / "more_images.csv"
PADDY_MANIFEST = ROOT / "data" / "processed" / "paddy_images.csv"
ASDID_MANIFEST = ROOT / "data" / "processed" / "asdid_images.csv"
LOCAL_MANIFEST = ROOT / "data" / "processed" / "local_images.csv"
COTTON_MANIFEST = ROOT / "data" / "processed" / "cotton_images.csv"
PESTS_MANIFEST = ROOT / "data" / "processed" / "pests_images.csv"
DHAN_MANIFEST = ROOT / "data" / "processed" / "dhan_images.csv"
RICEBD_MANIFEST = ROOT / "data" / "processed" / "ricebd_images.csv"
HF_MANIFEST = ROOT / "data" / "processed" / "hf_images.csv"
VNRICE_MANIFEST = ROOT / "data" / "processed" / "vnrice_images.csv"
MENDELEY2_MANIFEST = ROOT / "data" / "processed" / "mendeley2_images.csv"
CDS_MANIFEST = ROOT / "data" / "processed" / "cds_images.csv"
ART = ROOT / "ml" / "artifacts"
CKPT = ROOT / "ml" / "artifacts" / "epoch_checkpoint.pt"
REP = ROOT / "ml" / "reports"
SEED = 42
IMG = 300
# --with-extra: how many extra-source images per class may enter each split.
# Classes the ICAR set already has get fewer, so its field photos keep weight.
EXTRA_CAP_NEW = {"train": 300, "val": 40, "test": 80}
EXTRA_CAP_EXISTING = {"train": 150, "val": 30, "test": 60}
# --with-more: the cotton, soybean and extra maize/rice sets (data/ingest_more.py).
# Cotton and soybean have no ICAR photos at all — their classes are carried by
# this source alone, so it may bring as much as it has. Raised from 420 after the
# first cotton/soybean candidate missed the deploy bar on soybean rust, septoria
# and caterpillar recall: those classes have 300-865 images and were being cut in
# half for no reason.
MORE_CAP_NEW = {"train": 700, "val": 100, "test": 150}
PADDY_CAP = {"train": 900, "val": 120, "test": 200}
"""Paddy Doctor is rice photographed in the field on a phone — the closest
thing we have to what a farmer sends — so it gets the largest cap, and its
healthy plants become the backgrounds rice was short of (34 before)."""
ASDID_CAP = {"train": 900, "val": 120, "test": 200}
"""ASDID is the second camera and the second country soybean has ever seen
(data/ingest_asdid.py). Its three shared classes are capped like Paddy Doctor so
Alabama cannot outvote the Indian photos, and its five new classes come in whole."""
LOCAL_CAP = {"train": 900, "val": 120, "test": 200}
"""The hand-downloaded rice sets (data/ingest_downloads.py): Bangladesh field
photos for the four rice problems farmers send most, plus Brazilian soybean
canopies for caterpillar damage. Capped like Paddy Doctor."""
COTTON_CAP = {"train": 700, "val": 100, "test": 150}
THIN_CAP = {"train": 900, "val": 120, "test": 200}
"""The three sets fetched on 29 Sep for classes that had about fifty photographs
each — rice leaf folder and sheath blight above all. Those classes are why the
candidate of that morning missed its last deploy check by four photos, two of
them leaf folder read as something else. Nothing here is capped below what it
brought, because the point of fetching it was that there was not enough."""
"""Three Mendeley cotton sets (data/ingest_cotton.py). Cotton had six classes
from two sources; these bring jassid, which the app advised on without ever
having seen it, and two problems that are not diseases at all."""
MORE_CAP_EXISTING = {"train": 350, "val": 50, "test": 90}
COMPOSITE_P = 0.85


def seed_all(s: int = SEED) -> None:
    random.seed(s)
    np.random.seed(s)
    torch.manual_seed(s)


class Images(Dataset):
    """backgrounds: {crop: [paths]} of healthy field photos. Rows flagged
    bg=plain are pasted onto one of them — with probability p when training,
    always (and deterministically per index) for evaluation."""

    def __init__(self, rows, class_idx, tf, backgrounds=None, p=0.0, deterministic=False):
        self.rows, self.class_idx, self.tf = rows, class_idx, tf
        self.backgrounds, self.p, self.deterministic = backgrounds or {}, p, deterministic

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, i):
        r = self.rows[i]
        with Image.open(ROOT / r["path"]) as im:
            im = im.convert("RGB")
            pool = self.backgrounds.get(r["crop"])
            if pool and r.get("bg") == "plain":
                rng = random.Random(SEED * 100003 + i) if self.deterministic else random
                if self.deterministic or rng.random() < self.p:
                    with Image.open(ROOT / rng.choice(pool)) as bg:
                        im = composite(im, bg, rng)
            x = self.tf(im)
        return x, self.class_idx[r["train_class"]]


MERGED_CLASSES = {"maize_fall_armyworm_damage": "maize_fall_armyworm"}
"""Two class names that are one answer.

ICAR photographed the caterpillar and the whorl damage it leaves as separate
folders, and CCMT's field photos went in beside the second. Both carry the
target maize_fall_armyworm, so the app says the same thing either way — but the
deploy gate scores recall per class, which counted "damage" for a "caterpillar"
photo as a miss and held two thin classes (156 and 334) where the pest has 490
photos. The manifests keep the names their sources used; the merge happens
here, where the model is built, and undoing it is deleting a line."""


def canon(rows: list[dict]) -> list[dict]:
    for r in rows:
        r["train_class"] = MERGED_CLASSES.get(r["train_class"], r["train_class"])
    return rows


def load_split():
    rows = list(csv.DictReader(MANIFEST.open()))
    labels = [r["train_class"] for r in rows]
    train, rest = train_test_split(rows, test_size=0.30, stratify=labels, random_state=SEED)
    val, test = train_test_split(rest, test_size=0.50, stratify=[r["train_class"] for r in rest],
                                 random_state=SEED)
    return train, val, test


# 2 workers, not 4: on a 16 GB laptop the extra copies of the dataset cost more
# in memory pressure than they save in decode time (an item takes ~4 ms).
#
# Give the machine a moment after a big import before starting a run. Writing
# the 19k Paddy Doctor and ASDID files set Spotlight and the file-provider
# daemon indexing them, and while that ran the training crawled at 0.3 img/s
# and its loader workers were killed outright. It was not the data pipeline: a
# synthetic MPS step measured 0.1 img/s at the time and 20.3 once the indexing
# finished. data/raw and data/processed now carry .metadata_never_index so the
# next import does not do it again.
#
# Four workers then lost a run at epoch five to "DataLoader worker killed by
# signal: Killed: 9" — SIGKILL, which is the system reclaiming memory, not a
# crash in the run. Swap was at 10.6 GB of 12 GB with a browser, a database and
# two other projects' servers up. Check free memory before raising this; on a
# busy machine two workers that finish beat four that get killed at hour three.
WORKERS = int(os.environ.get("ANNRAKSHAK_WORKERS", "2"))


class Damaged:
    """A test transform that first damages the photo as a hurried phone would
    (ml/damage.py). A class, not a closure, so loader workers can pickle it."""

    def __init__(self, tf, variant: str):
        self.tf, self.variant = tf, variant

    def __call__(self, im):
        return self.tf(damaged(im, self.variant))


def loader(rows, class_idx, tf, shuffle, bs=16, sampler=None, **ds):
    # timeout: a worker that the system kills under memory pressure takes the
    # run with it — the parent waits on a queue nothing will ever fill. Twice
    # on this laptop that looked like a training run still going after six
    # hours with one epoch done. 120 s is many times a batch's worth of decode,
    # so it fires only when a worker is really gone, and it fires as an error.
    return DataLoader(Images(rows, class_idx, tf, **ds), batch_size=bs, shuffle=shuffle and sampler is None,
                      sampler=sampler, num_workers=WORKERS, persistent_workers=WORKERS > 0,
                      timeout=120 if WORKERS else 0)


def balanced_sampler(rows, epoch_size, icar_share=0.5):
    """Every class equally likely per epoch; inside a class that has both ICAR
    and extra-source photos, the ICAR field photos get `icar_share` of the
    class's weight and the extra sources split the rest."""
    by_class: dict[str, Counter] = {}
    for r in rows:
        by_class.setdefault(r["train_class"], Counter())[r.get("source", "icar")] += 1
    w = []
    def field(s):  # real field photos: ICAR's, and farmers' photos an expert labelled
        return s in ("icar", "confirmed")

    for r in rows:
        src = by_class[r["train_class"]]
        s = r.get("source", "icar")
        n_field = sum(v for k, v in src.items() if field(k))
        n_other = sum(v for k, v in src.items() if not field(k))
        if not n_field or not n_other:
            share, pool = 1.0, (n_field or n_other)
        elif field(s):
            share, pool = icar_share, n_field
        else:
            share, pool = 1.0 - icar_share, n_other
        w.append(share / pool)
    return WeightedRandomSampler(torch.tensor(w, dtype=torch.double), num_samples=epoch_size, replacement=True)


def load_extra_split(manifest=None, cap_new=None, cap_existing=None, known=None, trained=frozenset()):
    """Extra-source rows split per class (seeded), capped. A class the ICAR set
    already covers gets the smaller cap, so ICAR's field photos keep their
    weight.

    Split by near-duplicate group, not by photo. Cut photo by photo, a burst of
    shots of one leaf landed on both sides of the split, and the held-out
    accuracy behind the cotton and soybean claims was partly the model
    recognising photos it had nearly seen (2026-12 review: 9-19% of each
    source's test photos within 6 bits of a training photo).

    `trained`: the photos the deployed model learnt (splits.trained_paths). Its
    split was cut photo by photo, so a fresh grouped cut would put some of them,
    and their near-twins, in this run's test — in-sample for a warm start, and
    in-sample for the deployed model the candidate is compared with. Every
    group that holds one stays in training (splits.split_by_class)."""
    rows = list(csv.DictReader((manifest or EXTRA_MANIFEST).open()))
    icar_classes = known if known is not None else {r["train_class"] for r in csv.DictReader(MANIFEST.open())}
    return split_by_class(rows, icar_classes, cap_new or EXTRA_CAP_NEW, cap_existing or EXTRA_CAP_EXISTING,
                          trained, SEED)


@torch.no_grad()
def logits_of(net, dl, device):
    net.train(False)
    out, ys = [], []
    for x, y in dl:
        out.append(net(x.to(device)).float().cpu())
        ys.append(y)
    return torch.cat(out), torch.cat(ys)


def scores(y, pred):
    p, r, f, _ = precision_recall_fscore_support(y, pred, average="macro", zero_division=0)
    return {"accuracy": float((np.asarray(y) == np.asarray(pred)).mean()),
            "precision": float(p), "recall": float(r), "f1": float(f)}


# --------------------------------------------------------------------------
# Paper 2 method: frozen backbone features + ANN head
# --------------------------------------------------------------------------

@torch.no_grad()
def extract(net, rows, class_idx, tf, device, views=1):
    net.train(False)
    feats, ys = [], []
    for _ in range(views):
        for x, y in loader(rows, class_idx, tf, shuffle=False, bs=32):
            feats.append(net.pooled(x.to(device)).float().cpu())
            ys.append(y)
    return torch.cat(feats), torch.cat(ys)


def train_ann(backbone, train, val, class_idx, device, quick):
    n = len(class_idx)
    net = Net(backbone, n, "ann").to(device)
    t0 = time.time()
    views = 1 if quick else 4
    xtr, ytr = extract(net, train, class_idx, train_transform(IMG), device, views)
    xva, yva = extract(net, val, class_idx, test_transform(IMG), device)
    head = net.head.cpu()
    opt = torch.optim.Adam(head.parameters(), lr=1e-3, weight_decay=1e-4)
    best, best_state, patience = -1.0, None, 0
    for epoch in range(5 if quick else 300):  # noqa: B007  (printed after the loop)
        head.train()
        perm = torch.randperm(len(xtr))
        for i in range(0, len(perm), 64):
            idx = perm[i:i + 64]
            loss = F.cross_entropy(head(xtr[idx]), ytr[idx], label_smoothing=0.1)
            opt.zero_grad()
            loss.backward()
            opt.step()
        head.train(False)
        with torch.no_grad():
            f1 = scores(yva.numpy(), head(xva).argmax(1).numpy())["f1"]
        if f1 > best:
            best, best_state, patience = f1, {k: v.clone() for k, v in head.state_dict().items()}, 0
        else:
            patience += 1
            if patience >= 40:
                break
    head.load_state_dict(best_state)
    net.head = head.to(device)
    print(f"  {backbone}+ANN: val macro-F1 {best:.3f} ({time.time() - t0:.0f}s, {epoch + 1} epochs)")
    return net, best


# --------------------------------------------------------------------------
# Paper 1 method: fine-tune end to end
# --------------------------------------------------------------------------

def warm_start(net, state: dict, old_classes: list[str], class_idx: dict[str, int]) -> list[str]:
    """Continual learning: load a deployed model's backbone, and copy its head
    rows for every class it already knows. Only new classes start from scratch,
    so what the old model learnt from the ICAR photos is kept, not relearnt."""
    net.features.load_state_dict({k[len("features."):]: v for k, v in state.items() if k.startswith("features.")})
    w_old, b_old = state["head.1.weight"], state["head.1.bias"]
    lin = net.head[1]
    new = []
    with torch.no_grad():
        for c, i in class_idx.items():
            if c in old_classes:
                j = old_classes.index(c)
                lin.weight[i].copy_(w_old[j])
                lin.bias[i].copy_(b_old[j])
            else:
                new.append(c)
    return new


def finetune(backbone, train, val, class_idx, device, quick, epochs, backgrounds=None, val_backgrounds=None,
             epoch_size=None, init=None, icar_share=0.5, freeze_all=False, lr_override=None, provenance=None):
    """provenance: where the run's weights started and which source it leaves
    out, kept in the checkpoint so a --resume or --score-only of it knows
    whether its test is still unseen (splits.held_out_conflict)."""
    net = Net(backbone, len(class_idx), "finetune").to(device)
    lr_feat, lr_head, warm = 1.5e-4, 1e-3, 3
    if init is not None:  # (state_dict, class list) of the deployed model
        new = warm_start(net, init[0], init[1], class_idx)
        net.to(device)
        # A gentle rate protects what the model already knows, and is right when a
        # run only refreshes known classes. Bringing in a whole new crop is not
        # that: those head rows start from noise, and at 5e-5 the backbone never
        # moves far enough to grow features for them. So the rate follows how much
        # is actually new (this is why the first cotton/soybean candidate plateaued).
        share_new = len(new) / max(len(class_idx), 1)
        if share_new > 0.1:
            lr_feat, lr_head, warm = 1.2e-4, 1e-3, 3
        else:
            lr_feat, lr_head, warm = 5e-5, 5e-4, 2
        if freeze_all:
            # The backbone stays exactly as the deployed model learnt it, so the
            # rice and maize features that model was trusted for cannot be
            # damaged; only the head learns, and it is the only thing that has to.
            lr_feat, lr_head, warm = 0.0, 2e-3, 0
        if lr_override:  # a continuation that must barely move the backbone
            lr_feat, lr_head, warm = lr_override[0], lr_override[1], 1
        # `new` is empty on a --resume, where the weights are the run's own and
        # every class already has a head row: say where they came from truthfully.
        print(f"  warm start from {'a checkpoint of this run' if not new else 'the deployed model'}"
              f"; new classes ({len(new)}): {new}")
        print(f"  lr feat {lr_feat:g} head {lr_head:g} ({share_new:.0%} of classes are new)")
    if backgrounds:
        dl_tr = loader(train, class_idx, train_transform(IMG), shuffle=True,
                       sampler=balanced_sampler(train, epoch_size or len(train), icar_share),
                       backgrounds=backgrounds, p=COMPOSITE_P)
        dl_va = loader(val, class_idx, test_transform(IMG), shuffle=False,
                       backgrounds=val_backgrounds, deterministic=True)
    else:
        dl_tr = loader(train, class_idx, train_transform(IMG), shuffle=True)
        dl_va = loader(val, class_idx, test_transform(IMG), shuffle=False)
    n_seen = len(dl_tr.sampler) if backgrounds else len(train)
    epochs = 1 if quick else epochs
    warm = 0 if quick else warm
    params = [
        {"params": net.features.parameters(), "lr": lr_feat},
        {"params": net.head.parameters(), "lr": lr_head},
    ]
    opt = torch.optim.AdamW(params, weight_decay=0.02)
    sched = torch.optim.lr_scheduler.OneCycleLR(
        opt, max_lr=[lr_feat, lr_head], total_steps=(epochs + warm) * len(dl_tr), pct_start=0.15)
    best, best_state, history = -1.0, None, []
    t0 = time.time()
    for epoch in range(warm + epochs):
        frozen = freeze_all or epoch < warm
        for p in net.features.parameters():
            p.requires_grad = not frozen
        net.train()
        if frozen:
            # requires_grad=False stops the weights moving; it does NOT stop
            # batch-norm updating its running mean and variance, and in training
            # mode it does that on every batch. The backbone would drift while
            # being called frozen — exactly what this run exists to prevent — so
            # the feature extractor is put in inference mode as well.
            net.features.train(False)
        total = 0.0
        t_ep = time.time()
        for step, (x, y) in enumerate(dl_tr, 1):
            if step % 100 == 0:  # a stalled run shows within minutes, not after hours
                print(f"    epoch {epoch + 1} batch {step}/{len(dl_tr)}  "
                      f"{step * len(y) / (time.time() - t_ep):.1f} img/s", flush=True)
            x, y = x.to(device), y.to(device)
            if frozen:  # no gradients through the backbone: the forward pass is
                with torch.no_grad():  # then the only cost, and epochs halve
                    feats = net.pooled(x)
                logits = net.head(feats)
            else:
                logits = net(x)
            loss = F.cross_entropy(logits, y, label_smoothing=0.1)
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()
            total += loss.item() * len(y)
        lv, yv = logits_of(net, dl_va, device)
        s = scores(yv.numpy(), lv.argmax(1).numpy())
        history.append({"epoch": epoch + 1, "frozen_backbone": frozen,
                        "train_loss": round(total / n_seen, 4), "val_f1": round(s["f1"], 4),
                        "val_acc": round(s["accuracy"], 4)})
        print(f"  {backbone} fine-tune epoch {epoch + 1:2d}{' (head only)' if frozen else ''}: "
              f"loss {total / n_seen:.3f}  val acc {s['accuracy']:.3f}  F1 {s['f1']:.3f}  "
              f"[{time.time() - t0:.0f}s]", flush=True)
        if s["f1"] > best:
            best, best_state = s["f1"], {k: v.detach().clone() for k, v in net.state_dict().items()}
        # An epoch here is a quarter of an hour, a run is most of a day, and a
        # run has now been lost twice to something outside it — a killed loader
        # worker, a stray signal. The best weights so far are written after
        # every epoch so the next crash costs one epoch, not the day.
        CKPT.parent.mkdir(parents=True, exist_ok=True)
        torch.save({"epoch": epoch + 1, "best_f1": best, "history": history, "provenance": provenance,
                    "classes": sorted(class_idx, key=class_idx.get),
                    "state": {k: v.cpu() for k, v in best_state.items()}}, CKPT)
        if device.type == "mps":  # a 16 GB laptop swaps without this
            torch.mps.empty_cache()
    net.load_state_dict(best_state)
    return net, best, history


# --------------------------------------------------------------------------
# Calibration and the gate
# --------------------------------------------------------------------------

def fit_temperature(logits: torch.Tensor, y: torch.Tensor) -> float:
    """One scale for the whole model, fitted so its confidence matches how
    often it is right — every class counting the same.

    Counting rows instead lets the biggest classes set the scale. On 22 Sep the
    validation set was 125 ICAR photos against 1,520 from the extra sources and
    the fit came out at T=0.824; weighting every class the same — as the
    training sampler already draws them — gives 0.858 on the same logits. It did
    not change what the gate decided that day, and it stops the scale drifting
    further as the Paddy Doctor and ASDID imports pile thousands of rows onto a
    few classes."""
    counts = torch.bincount(y, minlength=logits.shape[1]).clamp(min=1)
    w = (1.0 / counts).to(logits.dtype)
    log_t = torch.zeros(1, requires_grad=True)
    opt = torch.optim.LBFGS([log_t], lr=0.1, max_iter=200)

    def closure():
        opt.zero_grad()
        loss = F.cross_entropy(logits / log_t.exp(), y, weight=w)
        loss.backward()
        return loss

    opt.step(closure)
    return float(log_t.exp().clamp(0.05, 20.0).detach())


def ece(probs: np.ndarray, y: np.ndarray, bins: int = 10) -> float:
    conf, pred = probs.max(1), probs.argmax(1)
    edges = np.linspace(0, 1, bins + 1)
    total = 0.0
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (conf > lo) & (conf <= hi)
        if m.any():
            total += m.mean() * abs((pred[m] == y[m]).mean() - conf[m].mean())
    return float(total)


def gate_simulation(probs, rows, classes, class_to_target, model_targets=None):
    """model_targets: targets this model was trained on — treated as
    photo-diagnosable even if the KB still lists them as inspection-only
    (the KB tier is updated when such a model is deployed). The tally itself
    is replay.simulate, shared with ml/evaluate.py, which scores the deployed
    model the same way for the next candidate to be compared with."""
    ranked_rows = []
    for p, r in zip(probs, rows):
        by_t: dict[str, float] = {}
        for c, v in zip(classes, p):
            by_t[class_to_target[c]] = by_t.get(class_to_target[c], 0.0) + float(v)
        ranked = sorted(by_t.items(), key=lambda kv: kv[1], reverse=True)[:3]
        ranked_rows.append((ranked, r["crop"], r["target"]))
    return replay.simulate(ranked_rows, model_targets)


def gate_by_crop(probs, rows, classes, class_to_target, model_targets=None) -> dict:
    """gate_simulation for each crop's photos on its own: one weak crop is
    not averaged away by three strong ones."""
    out = {}
    for crop in sorted({r["crop"] for r in rows}):
        idx = [i for i, r in enumerate(rows) if r["crop"] == crop]
        out[crop] = gate_simulation(probs[idx], [rows[i] for i in idx], classes, class_to_target, model_targets)
    return out


def probabilities(net, T, class_idx, rows, device, backgrounds=None, damage=None):
    """(raw, calibrated, labels) for `rows` through `net` at temperature T,
    the photo optionally damaged as a hurried phone would (ml/damage.py)."""
    tf = Damaged(test_transform(IMG), damage) if damage else test_transform(IMG)
    dl = loader(rows, class_idx, tf, shuffle=False, backgrounds=backgrounds, deterministic=True)
    lt, yt = logits_of(net, dl, device)
    return torch.softmax(lt, 1).numpy(), torch.softmax(lt / T, 1).numpy(), yt.numpy()


def known_to(meta: dict, rows: list[dict]) -> np.ndarray:
    """Which rows are of a class this model was trained on: the only photos
    it can be scored on, and so the only ones a comparison with it can use."""
    known = set(meta["classes"])
    return np.array([r["train_class"] in known for r in rows], dtype=bool)


def score_deployed(prev_meta: dict, rows: list[dict], damaged_rows: list[dict], device) -> dict:
    """The deployed model scored on this candidate's own test photos, as the
    app serves it: its weights, its classes, its temperature.

    The deploy checks used to read the figures the deployed model recorded on
    its own test split, an older and leakier set of photos (a quarter of them
    had a near-twin in its training). A candidate could be refused, or passed,
    for the photos rather than the model. Now both are counted on the same
    photos the same way. `rows` and `damaged_rows` must already be cut to the
    classes it knows (known_to); damaged_rows is the damage sample once per
    ml/damage.py variant, in VARIANTS order."""
    classes = prev_meta["classes"]
    idx = {c: i for i, c in enumerate(classes)}
    c2t = prev_meta["class_to_target"]
    targets = prev_meta.get("model_targets")
    net = Net(prev_meta.get("backbone", "efficientnet_v2_s"), len(classes), prev_meta.get("head", "finetune"),
              pretrained=False)
    net.load_state_dict(torch.load(ART / "model.pt", map_location="cpu"))
    net.to(device)
    T = float(prev_meta.get("temperature") or 1.0)
    _, p, y = probabilities(net, T, idx, rows, device)
    per_variant = len(damaged_rows) // len(VARIANTS)
    dmg = [probabilities(net, T, idx, damaged_rows[:per_variant], device, damage=v)[1] for v in VARIANTS]
    return {"model_version": prev_meta.get("model_version"), "n": len(rows),
            "per_class": per_class_recall(y, p.argmax(1), classes),
            "gate_by_crop": gate_by_crop(p, rows, classes, c2t, targets),
            "gate_damaged_by_crop": gate_by_crop(np.concatenate(dmg), damaged_rows, classes, c2t, targets)}


# --------------------------------------------------------------------------
# Reports
# --------------------------------------------------------------------------

def plot_confusion(y, pred, classes, path):
    cm = confusion_matrix(y, pred, labels=range(len(classes)))
    fig, ax = plt.subplots(figsize=(11, 9))
    ax.imshow(cm, cmap="Greens")
    ax.set_xticks(range(len(classes)), classes, rotation=75, ha="right", fontsize=8)
    ax.set_yticks(range(len(classes)), classes, fontsize=8)
    for i in range(len(classes)):
        for j in range(len(classes)):
            if cm[i, j]:
                ax.text(j, i, cm[i, j], ha="center", va="center", fontsize=8,
                        color="white" if cm[i, j] > cm.max() / 2 else "black")
    ax.set_xlabel("Predicted")
    ax.set_ylabel("True")
    ax.set_title("Held-out test set — confusion matrix")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def plot_gradcam(net, rows, classes, device, path, n=12):
    tf = test_transform(IMG)
    picks = rows[:: max(1, len(rows) // n)][:n]
    fig, axes = plt.subplots(3, 4, figsize=(13, 10))
    net = net.to(device)
    for ax, r in zip(axes.flat, picks):
        with Image.open(ROOT / r["path"]) as im:
            im = im.convert("RGB")
            x = tf(im).unsqueeze(0).to(device).requires_grad_(True)
        with torch.no_grad():
            pred = int(net(x).argmax(1))
        with torch.enable_grad():
            cam = gradcam(net, x, pred)
        shown = im.resize((IMG, IMG))
        ax.imshow(shown)
        ax.imshow(np.array(Image.fromarray((cam * 255).astype(np.uint8)).resize((IMG, IMG), Image.BILINEAR)),
                  cmap="jet", alpha=0.4)
        ok = classes[pred] == r["train_class"]
        ax.set_title(f"true: {r['train_class']}\npred: {classes[pred]}", fontsize=8,
                     color="darkgreen" if ok else "crimson")
        ax.axis("off")
    fig.suptitle("Grad-CAM: where the model looked (test images)")
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--epochs", type=int, default=22)
    ap.add_argument("--skip-benchmark", action="store_true")
    ap.add_argument("--with-confirmed", action="store_true",
                    help="with --with-extra: add expert-labelled field photos from ml/export_confirmed.py")
    ap.add_argument("--warm-start", action="store_true",
                    help="with --with-extra: continue from the deployed model instead of ImageNet weights")
    ap.add_argument("--from-candidate", action="store_true",
                    help="continue from ml/artifacts/candidate (a run that did not pass the deploy gate)")
    ap.add_argument("--score-only", action="store_true",
                    help="skip training: score the epoch checkpoint and write the candidate and report")
    ap.add_argument("--resume", action="store_true",
                    help="pick up the weights of the last finished epoch (ml/artifacts/epoch_checkpoint.pt)")
    ap.add_argument("--per-class", type=int, default=120,
                    help="with --with-extra: samples drawn per class per epoch")
    ap.add_argument("--with-paddy", action="store_true",
                    help="also Paddy Doctor field rice photos (data/processed/paddy_images.csv)")
    ap.add_argument("--with-asdid", action="store_true",
                    help="add the ASDID Alabama soybean photos (data/ingest_asdid.py)")
    ap.add_argument("--with-local", action="store_true",
                    help="add the hand-downloaded rice and soybean sets (data/ingest_downloads.py)")
    ap.add_argument("--with-cotton", action="store_true",
                    help="add the Mendeley cotton sets (data/ingest_cotton.py)")
    ap.add_argument("--with-pests", action="store_true",
                    help="add the rice leaf folder photos (data/ingest_pests.py)")
    ap.add_argument("--with-dhan", action="store_true",
                    help="add Dhan-Shomadhan rice, sheath blight above all (data/ingest_dhan.py)")
    ap.add_argument("--with-ricebd", action="store_true",
                    help="add the Sirajganj/Pabna rice set (data/ingest_ricebd.py)")
    ap.add_argument("--with-hf", action="store_true",
                    help="add the Hugging Face maize and cotton sets (data/ingest_hf.py)")
    ap.add_argument("--with-vnrice", action="store_true",
                    help="add rice false smut from Odisha and Hugging Face (data/ingest_vnrice.py)")
    ap.add_argument("--with-mendeley2", action="store_true",
                    help="add the Bangladesh maize and cotton aphid sets (data/ingest_mendeley2.py)")
    ap.add_argument("--with-cds", action="store_true",
                    help="add CD&S field photos of northern leaf blight (data/ingest_cds.py)")
    ap.add_argument("--with-more", action="store_true",
                    help="also the cotton, soybean and extra maize/rice sets (data/processed/more_images.csv)")
    ap.add_argument("--lr-feat", type=float, default=None,
                    help="backbone learning rate for a continuation (with --lr-head)")
    ap.add_argument("--lr-head", type=float, default=3e-4)
    ap.add_argument("--freeze-backbone", action="store_true",
                    help="train only the head; the deployed model's features are left untouched")
    ap.add_argument("--hold-out-source", default=None,
                    help="leave this source out of training and test on all of it (a measurement, never deployed); "
                         "a data/processed folder (paddy, asdid) or a manifest source (mh_soya)")
    ap.add_argument("--with-extra", action="store_true",
                    help="v2: add the extra sources (blast, rust, field FAW) with background randomisation")
    args = ap.parse_args()
    if args.with_extra:
        return main_extra(args)
    seed_all()
    device = best_device()
    ART.mkdir(parents=True, exist_ok=True)
    REP.mkdir(parents=True, exist_ok=True)

    train, val, test = load_split()
    classes = sorted({r["train_class"] for r in train + val + test})
    class_idx = {c: i for i, c in enumerate(classes)}
    class_to_target = {r["train_class"]: r["target"] for r in train + val + test}
    print(f"device={device}  train={len(train)} val={len(val)} test={len(test)}  classes={len(classes)}")
    (ART / "split.json").write_text(json.dumps(
        {k: [r["path"] for r in v] for k, v in {"train": train, "val": val, "test": test}.items()}, indent=0))

    candidates = []
    if not args.skip_benchmark:
        print("benchmark — frozen backbone + ANN head (Singh et al.):")
        for bb in ("densenet201", "efficientnet_v2_s", "mobilenet_v3_large"):
            net, f1 = train_ann(bb, train, val, class_idx, device, args.quick)
            candidates.append({"name": f"{bb} + ANN (frozen)", "backbone": bb, "head": "ann",
                               "val_f1": f1, "net": net, "history": None})
    print("fine-tune — EfficientNetV2-S end to end (Haider et al.):")
    net, f1, hist = finetune("efficientnet_v2_s", train, val, class_idx, device, args.quick, args.epochs)
    candidates.append({"name": "efficientnet_v2_s fine-tuned", "backbone": "efficientnet_v2_s",
                       "head": "finetune", "val_f1": f1, "net": net, "history": hist})

    dl_va = loader(val, class_idx, test_transform(IMG), shuffle=False)
    dl_te = loader(test, class_idx, test_transform(IMG), shuffle=False)
    table = []
    for c in candidates:
        lt, yt = logits_of(c["net"], dl_te, device)
        s = scores(yt.numpy(), lt.argmax(1).numpy())
        c["test"] = s
        table.append({"model": c["name"], "val_f1": round(c["val_f1"], 4),
                      **{k: round(v, 4) for k, v in s.items()}})
        print(f"  TEST {c['name']:34s} acc {s['accuracy']:.3f}  P {s['precision']:.3f}  "
              f"R {s['recall']:.3f}  F1 {s['f1']:.3f}")

    best = max(candidates, key=lambda c: c["val_f1"])
    net = best["net"]
    lv, yv = logits_of(net, dl_va, device)
    T = fit_temperature(lv, yv)
    lt, yt = logits_of(net, dl_te, device)
    p_raw = torch.softmax(lt, 1).numpy()
    p_cal = torch.softmax(lt / T, 1).numpy()
    y = yt.numpy()
    pred = p_cal.argmax(1)
    gate = gate_simulation(p_cal, test, classes, class_to_target)
    per_class = precision_recall_fscore_support(y, pred, labels=range(len(classes)), zero_division=0)

    version = f"icar-{best['backbone']}-{best['head']}-{datetime.now(UTC):%Y%m%d}"
    meta = {
        "model_version": version,
        "backbone": best["backbone"],
        "head": best["head"],
        "img_size": IMG,
        "classes": classes,
        "class_to_target": class_to_target,
        "temperature": round(T, 4),
        "trained_at": datetime.now(UTC).isoformat(),
        "dataset": "ICAR Crop Disease and Insect-pest Image Dataset for Rice and Maize (835 unique images)",
        "split": {"train": len(train), "val": len(val), "test": len(test), "seed": SEED, "stratified": True},
        "test": {**{k: round(v, 4) for k, v in best["test"].items()},
                 "ece_before": round(ece(p_raw, y), 4), "ece_after": round(ece(p_cal, y), 4)},
        "gate_on_test": gate,
        "benchmark": table,
        "history": best["history"],
        "quick": args.quick,
    }
    torch.save(net.cpu().state_dict(), ART / "model.pt")
    (ART / "meta.json").write_text(json.dumps(meta, indent=1))

    plot_confusion(y, pred, classes, REP / "confusion_matrix.png")
    plot_gradcam(net, test, classes, torch.device("cpu"), REP / "gradcam_samples.png")

    lines = [
        "# AnnRakshak vision model — report",
        "",
        f"Generated {datetime.now(UTC):%Y-%m-%d %H:%M} UTC by `ml/train.py`{' (QUICK smoke run — not real numbers)' if args.quick else ''}.",
        "",
        f"**Data:** {meta['dataset']}; 17 training classes (fall armyworm larvae and damage are separate classes "
        f"merged into one advisory target). Stratified split, seed {SEED}: "
        f"{len(train)} train / {len(val)} validation / {len(test)} test. Exact duplicate images were removed "
        "before splitting so no photo appears on both sides.",
        "",
        "## Model comparison (held-out test set)",
        "",
        "| Model | Val macro-F1 | Test accuracy | Precision | Recall | F1 |",
        "|---|---|---|---|---|---|",
        *[f"| {r['model']} | {r['val_f1']:.3f} | {r['accuracy']:.3f} | {r['precision']:.3f} | "
          f"{r['recall']:.3f} | {r['f1']:.3f} |" for r in table],
        "",
        f"Deployed: **{best['name']}** (best validation macro-F1). Version `{version}`.",
        "",
        "## Calibration",
        "",
        f"Softmax temperature fitted on validation: **T = {T:.3f}**. Expected calibration error on test: "
        f"{meta['test']['ece_before']:.3f} → **{meta['test']['ece_after']:.3f}**. Calibrated confidence is what the "
        "gate compares against its thresholds.",
        "",
        "## The confidence gate on the test set",
        "",
        "Every test image run through the production gate (same code as the API), using the image's own crop as "
        "the farm crop:",
        "",
        f"- Advised directly: **{gate['advise_pct']}%** of images, and **{100 * (gate['accuracy_when_advised'] or 0):.1f}%** "
        f"of those advisories were correct (vs {100 * best['test']['accuracy']:.1f}% raw top-1 accuracy).",
        f"- Sent to the Doubt Doctor: {gate['clarify_pct']}% — the true label was one of the two candidates in "
        f"{100 * (gate['clarify_pair_contains_truth'] or 0):.1f}% of those.",
        f"- Escalated to an expert: {gate['escalate_pct']}%.",
        "",
        "## Per-class results (deployed model, test set)",
        "",
        "| Class | Precision | Recall | F1 | Test images |",
        "|---|---|---|---|---|",
        *[f"| {c} | {per_class[0][i]:.2f} | {per_class[1][i]:.2f} | {per_class[2][i]:.2f} | {per_class[3][i]} |"
          for i, c in enumerate(classes)],
        "",
        "![confusion matrix](confusion_matrix.png)",
        "",
        "![Grad-CAM samples](gradcam_samples.png)",
        "",
        "## Read this before quoting the numbers",
        "",
        "- ~50 images per class and a test set of about 8 images per class: one image is ~12 points of per-class "
        "recall. Treat per-class numbers as indicative.",
        "- The images come from one dataset; field photos from farmers' phones will differ (lighting, framing, "
        "damage rather than the insect). Field accuracy is measured separately, from expert confirmations, on the "
        "officials' dashboard.",
        "- The model cannot recognise diseases it was never shown (e.g. rice blast). Those stay on the risk-alert "
        "and inspection path; see data/DATASETS.md.",
    ]
    (REP / "MODEL_REPORT.md").write_text("\n".join(lines) + "\n")
    print(f"deployed {best['name']} → {ART / 'model.pt'}  T={T:.3f}  gate={gate}")


# --------------------------------------------------------------------------
# v2: ICAR + extra sources, background randomisation, deploy-if-not-worse
# --------------------------------------------------------------------------

def per_class_recall(y, pred, classes):
    out = {}
    for i, c in enumerate(classes):
        m = y == i
        if m.any():
            out[c] = {"n": int(m.sum()), "recall": round(float((pred[m] == i).mean()), 4)}
    return out


def main_extra(args):
    held_out = getattr(args, "hold_out_source", None)
    resumes = (getattr(args, "resume", False) or getattr(args, "score_only", False)) and CKPT.exists()
    ck_provenance = (torch.load(CKPT, map_location="cpu").get("provenance") or {}) if resumes else None
    conflict = held_out_conflict(held_out, args.warm_start, args.from_candidate, ck_provenance)
    if conflict:
        sys.exit(conflict)
    seed_all()
    device = best_device()
    cand_dir = ART / "candidate"
    cand_dir.mkdir(parents=True, exist_ok=True)
    REP.mkdir(parents=True, exist_ok=True)

    icar = {r["path"]: r for r in csv.DictReader(MANIFEST.open())}
    for r in icar.values():
        r["source"], r["bg"] = "icar", "field"
    prev_meta = json.loads((ART / "meta.json").read_text()) if (ART / "meta.json").exists() else None
    split_file = ART / "split.json"
    if split_file.exists():  # keep the deployed model's ICAR split so the test set is identical
        sp = json.loads(split_file.read_text())
        i_tr, i_va, i_te = ([icar[p] for p in sp[k]] for k in ("train", "val", "test"))
    else:
        i_tr, i_va, i_te = load_split()
    # Every photo the deployed model learnt (and the model it was warm-started
    # from, kept in previous/ by ml/deploy_candidate.py), plus the candidate's
    # when continuing it: these and their near-twins stay in training, so the
    # test below is unseen by the starting weights and by the deployed model
    # the candidate is compared with.
    trained = trained_paths(split_file, ART / "previous" / "split.json",
                            *((cand_dir / "split.json",) if args.from_candidate else ()))
    e_tr, e_va, e_te = load_extra_split(trained=trained)
    field_test: list[dict] = []  # farmers' photos an expert confirmed, from farms never trained on
    if getattr(args, "with_more", False):
        known = {r["train_class"] for r in list(icar.values()) + e_tr + e_va + e_te}
        m_tr, m_va, m_te = load_extra_split(MORE_MANIFEST, MORE_CAP_NEW, MORE_CAP_EXISTING, known, trained)
        e_tr, e_va, e_te = e_tr + m_tr, e_va + m_va, e_te + m_te
        print(f"with cotton, soybean and more maize/rice: {len(m_tr)}/{len(m_va)}/{len(m_te)} "
              f"images over {len({r['train_class'] for r in m_tr})} classes (data/ingest_more.py)")
    if getattr(args, "with_paddy", False) and PADDY_MANIFEST.exists():
        p_tr, p_va, p_te = load_extra_split(PADDY_MANIFEST, PADDY_CAP, PADDY_CAP, set(), trained)
        e_tr, e_va, e_te = e_tr + p_tr, e_va + p_va, e_te + p_te
        print(f"with Paddy Doctor field rice: {len(p_tr)}/{len(p_va)}/{len(p_te)} images over "
              f"{len({r['train_class'] for r in p_tr})} classes (data/ingest_paddy.py)")
    if getattr(args, "with_asdid", False) and ASDID_MANIFEST.exists():
        a_tr, a_va, a_te = load_extra_split(ASDID_MANIFEST, ASDID_CAP, ASDID_CAP, set(), trained)
        e_tr, e_va, e_te = e_tr + a_tr, e_va + a_va, e_te + a_te
        print(f"with ASDID field soybean: {len(a_tr)}/{len(a_va)}/{len(a_te)} images over "
              f"{len({r['train_class'] for r in a_tr})} classes (data/ingest_asdid.py)")
    for flag, manifest, cap, what in (
            ("with_local", LOCAL_MANIFEST, LOCAL_CAP, "hand-downloaded rice and soybean (data/ingest_downloads.py)"),
            ("with_cotton", COTTON_MANIFEST, COTTON_CAP, "Mendeley cotton (data/ingest_cotton.py)"),
            ("with_pests", PESTS_MANIFEST, THIN_CAP, "rice leaf folder (data/ingest_pests.py)"),
            ("with_dhan", DHAN_MANIFEST, THIN_CAP, "Dhan-Shomadhan rice (data/ingest_dhan.py)"),
            ("with_ricebd", RICEBD_MANIFEST, THIN_CAP, "Sirajganj/Pabna rice (data/ingest_ricebd.py)"),
            ("with_hf", HF_MANIFEST, THIN_CAP, "Hugging Face maize and cotton (data/ingest_hf.py)"),
            ("with_vnrice", VNRICE_MANIFEST, THIN_CAP, "rice false smut, Odisha and Hugging Face (data/ingest_vnrice.py)"),
            ("with_mendeley2", MENDELEY2_MANIFEST, THIN_CAP, "Bangladesh maize and cotton aphid (data/ingest_mendeley2.py)"),
            ("with_cds", CDS_MANIFEST, THIN_CAP, "CD&S northern leaf blight (data/ingest_cds.py)")):
        if getattr(args, flag, False) and manifest.exists():
            x_tr, x_va, x_te = load_extra_split(manifest, cap, cap, set(), trained)
            e_tr, e_va, e_te = e_tr + x_tr, e_va + x_va, e_te + x_te
            print(f"with {what}: {len(x_tr)}/{len(x_va)}/{len(x_te)} images over "
                  f"{len({r['train_class'] for r in x_tr})} classes")
    if getattr(args, "with_confirmed", False):
        conf_csv = ROOT / "data" / "processed" / "confirmed.csv"
        if conf_csv.exists():
            known = {r["train_class"] for r in list(icar.values()) + e_tr}
            confirmed = [r for r in csv.DictReader(conf_csv.open()) if r["train_class"] in known]
            # To training, except one farm in three: the field test, the only
            # test photos from farmers' own phones and fields. Kept out of
            # extra_test so that set stays comparable from run to run.
            c_tr, field_test = field_test_split(confirmed, trained=trained)
            e_tr = e_tr + c_tr
            print(f"with {len(confirmed)} expert-labelled field photos (ml/export_confirmed.py): "
                  f"{len(c_tr)} to training, {len(field_test)} from {len({r.get('farm_id') for r in field_test})} "
                  "farm(s) kept as the field test")
    i_tr, i_va, i_te = canon(i_tr), canon(i_va), canon(i_te)
    e_tr, e_va, e_te = canon(e_tr), canon(e_va), canon(e_te)
    if held_out:
        e_tr, e_va, e_te = hold_out_source(held_out, e_tr, e_va, e_te)
        print(f"leaving {held_out} out: {len(e_te)} of its photos are the test set")
    elif args.warm_start or args.from_candidate or resumes:
        # Kept out by construction above; checked here so a split cut any other
        # way stops the run instead of publishing in-sample figures.
        refuse_in_sample(e_te + field_test, trained,
                         "the candidate" if args.from_candidate else "the deployed model")
    train, val = i_tr + e_tr, i_va + e_va
    classes = sorted({r["train_class"] for r in train + val + i_te + e_te})
    class_idx = {c: i for i, c in enumerate(classes)}
    class_to_target = {r["train_class"]: r["target"] for r in train + val + i_te + e_te}
    model_targets = sorted(set(class_to_target.values()))

    def healthy(rows, crop):
        return [r["path"] for r in rows if r["train_class"] == f"{crop}_healthy" and r["bg"] == "field"]

    crops = tuple(sorted({r["crop"] for r in train + val + i_te + e_te}))
    bgs = {"train": {c: healthy(i_tr + e_tr, c) for c in crops},
           "val": {c: healthy(i_va + e_va, c) for c in crops},
           "test": {c: healthy(i_te + e_te, c) for c in crops}}
    epoch_size = 96 if args.quick else args.per_class * len(classes)
    print(f"device={device}  classes={len(classes)}  ICAR {len(i_tr)}/{len(i_va)}/{len(i_te)}  "
          f"extra {len(e_tr)}/{len(e_va)}/{len(e_te)}  epoch={epoch_size or len(train)} samples  "
          f"backgrounds train={ {c: len(v) for c, v in bgs['train'].items()} }")

    init, icar_share = None, 0.5
    provenance = {"start": "imagenet", "hold_out_source": held_out}
    if getattr(args, "resume", False) and CKPT.exists():
        ck = torch.load(CKPT, map_location="cpu")
        init, icar_share = (ck["state"], ck["classes"]), 0.75
        provenance = ck.get("provenance") or {"start": "unknown"}
        print(f"resuming from epoch {ck['epoch']} of the run that stopped (val F1 {ck['best_f1']:.3f})")
    elif args.warm_start or args.from_candidate:
        # --from-candidate continues a candidate that did not pass the deploy gate,
        # without touching the model the app is serving.
        src = cand_dir if args.from_candidate else ART
        src_meta = json.loads((src / "meta.json").read_text()) if (src / "meta.json").exists() else None
        if not src_meta or not (src / "model.pt").exists():
            sys.exit(f"warm start needs a model in {src}")
        init = (torch.load(src / "model.pt", map_location="cpu"), src_meta["classes"])
        provenance = {"start": "candidate" if args.from_candidate else "deployed", "hold_out_source": None}
        # The ICAR field photos anchor the classes both sources share. Raised
        # from 0.75 on 24 Sep: the week's imports took the training set from
        # 21k images to 47k, all of it rice, soybean and cotton, and inside a
        # shared class like rice_leaf_blast the 50 ICAR photos were being drawn
        # against thousands from Paddy Doctor and Bangladesh. The candidate that
        # came out of that lost ICAR rice (0.879 -> 0.864) and maize
        # (0.917 -> 0.883) and the gate refused it. ICAR's are the real field
        # photographs and the ones the deploy checks measure.
        icar_share = 0.85
    if getattr(args, "score_only", False):
        # Everything below — temperature, the held-out sets, the background
        # swap, the gate simulation, the deploy checks, the report — is the
        # same code a finished run goes through. Only the training is skipped,
        # so a checkpoint whose run was interrupted can still be judged, and
        # judged by exactly the bar a complete run would have faced.
        if not CKPT.exists():
            sys.exit(f"--score-only needs {CKPT.relative_to(ROOT)}")
        ck = torch.load(CKPT, map_location="cpu")
        if ck["classes"] != classes:
            sys.exit(f"checkpoint has {len(ck['classes'])} classes, this data makes {len(classes)}")
        net = Net("efficientnet_v2_s", len(classes), "finetune", pretrained=False)
        net.load_state_dict(ck["state"])
        net.to(device)
        f1, hist = ck["best_f1"], ck["history"]
        print(f"scoring the checkpoint of epoch {ck['epoch']} without training it further "
              f"(validation macro-F1 {f1:.4f})")
    else:
        print("fine-tune — EfficientNetV2-S, ICAR + extra sources, background randomisation"
              f"{', warm start' if init else ''}:")
        net, f1, hist = finetune("efficientnet_v2_s", train, val, class_idx, device, args.quick, args.epochs,
                                 backgrounds=bgs["train"], val_backgrounds=bgs["val"], epoch_size=epoch_size or None,
                                 init=init, icar_share=icar_share, freeze_all=args.freeze_backbone,
                                 lr_override=(args.lr_feat, args.lr_head) if args.lr_feat else None,
                                 provenance=provenance)

    dl_va = loader(val, class_idx, test_transform(IMG), shuffle=False, backgrounds=bgs["val"], deterministic=True)
    lv, yv = logits_of(net, dl_va, device)
    T = fit_temperature(lv, yv)

    def evaluate(rows, backgrounds=None, damage=None):
        return probabilities(net, T, class_idx, rows, device, backgrounds, damage)

    p_raw, p_cal, y = evaluate(i_te)
    pred = p_cal.argmax(1)
    icar_test = {**{k: round(v, 4) for k, v in scores(y, pred).items()},
                 "ece_before": round(ece(p_raw, y), 4), "ece_after": round(ece(p_cal, y), 4)}
    gate = gate_simulation(p_cal, i_te, classes, class_to_target, model_targets)

    _, pe_cal, ye = evaluate(e_te)
    plain_te = [r for r in e_te if r["bg"] == "plain"]
    _, ps_cal, ys = evaluate(plain_te, bgs["test"])
    _, po_cal, yo = evaluate(plain_te)
    extra = {
        "original_background": {"accuracy": round(float((pe_cal.argmax(1) == ye).mean()), 4),
                                "per_class": per_class_recall(ye, pe_cal.argmax(1), classes)},
        "plain_rows_original": {"accuracy": round(float((po_cal.argmax(1) == yo).mean()), 4),
                                "per_class": per_class_recall(yo, po_cal.argmax(1), classes)},
        "plain_rows_swapped": {"accuracy": round(float((ps_cal.argmax(1) == ys).mean()), 4),
                               "per_class": per_class_recall(ys, ps_cal.argmax(1), classes)},
        "gate_original": gate_simulation(pe_cal, e_te, classes, class_to_target, model_targets),
        "gate_swapped": gate_simulation(ps_cal, plain_te, classes, class_to_target, model_targets),
        "gate_by_crop": gate_by_crop(pe_cal, e_te, classes, class_to_target, model_targets),
    }
    # The same held-out photos a cheap phone would have taken in a hurry: one
    # in five, chosen by path (ml/damage.py), each blurred three ways and
    # squeezed to JPEG 10. Every variant pooled per crop.
    sample = [r for r in e_te if in_sample(r["path"])]
    pd_rows, pd_probs = [], []
    for variant in VARIANTS:
        _, p_dmg, _ = evaluate(sample, damage=variant)
        pd_rows += sample
        pd_probs.append(p_dmg)
    extra["gate_damaged_by_crop"] = gate_by_crop(np.concatenate(pd_probs), pd_rows, classes, class_to_target,
                                                 model_targets)
    new_classes = [c for c in classes if prev_meta and c not in prev_meta["classes"]]

    # The deployed model on these same test photos: the only fair thing to
    # compare with. A crop is compared over the classes both models know, so
    # neither is credited or blamed for photos the other could not answer.
    baseline, cmp_by_crop, cmp_damaged, why = None, extra["gate_by_crop"], extra["gate_damaged_by_crop"], ""
    if prev_meta and held_out:
        why = f"not compared: the deployed model trained on {held_out}"
    elif prev_meta and not (ART / "model.pt").exists():
        why = "not compared: the deployed weights are not in ml/artifacts"
    elif prev_meta:
        known, known_dmg = known_to(prev_meta, e_te), known_to(prev_meta, pd_rows)
        shared = [r for r, k in zip(e_te, known) if k]
        shared_dmg = [r for r, k in zip(pd_rows, known_dmg) if k]
        print(f"scoring the deployed model on this run's {len(shared)} test photos of classes it knows")
        baseline = score_deployed(prev_meta, shared, shared_dmg, device)
        cmp_by_crop = gate_by_crop(pe_cal[known], shared, classes, class_to_target, model_targets)
        cmp_damaged = gate_by_crop(np.concatenate(pd_probs)[known_dmg], shared_dmg, classes, class_to_target,
                                   model_targets)
        extra["deployed_on_these_photos"] = baseline | {"candidate_gate_by_crop": cmp_by_crop,
                                                        "candidate_gate_damaged_by_crop": cmp_damaged}

    # Deploy only if nothing measured got worse beyond what the photo counts
    # explain — the ICAR field test, every class, every crop, and the damaged
    # photos — and the new classes survive the background swap (the model
    # learnt the leaf, not the backdrop). ml/deploy_checks.py says how.
    checks = deploy_checks.build(
        (icar_test | {"n": len(i_te)}, gate) if prev_meta else None, prev_meta,
        extra["original_background"]["per_class"], extra["plain_rows_swapped"]["per_class"], new_classes,
        cmp_by_crop, cmp_damaged, baseline, why)
    unguarded = deploy_checks.crops_without_checks(
        [{"check": n, "passed": ok, "value": v} for n, ok, v in checks], list(crops))
    if prev_meta and unguarded:
        checks.append((f"every crop has a measured check ({', '.join(unguarded)} has none)", False, "0"))
    if held_out:
        checks.append((f"leave-one-source-out run ({held_out} held out) is a measurement",
                       False, "never deployed"))
    deploy = not args.quick and all(ok for _, ok, _ in checks)

    version = (f"icar+extra{'+more' if getattr(args, 'with_more', False) else ''}"
               f"{'+paddy' if getattr(args, 'with_paddy', False) else ''}"
               f"{'+asdid' if getattr(args, 'with_asdid', False) else ''}"
               f"{'+local' if getattr(args, 'with_local', False) else ''}"
               f"{'+cotton' if getattr(args, 'with_cotton', False) else ''}"
               f"{'+thin' if getattr(args, 'with_dhan', False) else ''}"
               f"{'+wave3' if getattr(args, 'with_vnrice', False) else ''}"
               f"{'+cds' if getattr(args, 'with_cds', False) else ''}-"
               f"efficientnet_v2_s-{'warmstart' if init else 'finetune'}-"
               f"{datetime.now(UTC):%Y%m%d}")
    meta = {
        "model_version": version, "backbone": "efficientnet_v2_s", "head": "finetune", "img_size": IMG,
        "classes": classes, "class_to_target": class_to_target, "model_targets": model_targets,
        "temperature": round(T, 4), "trained_at": datetime.now(UTC).isoformat(),
        "dataset": dataset_description(train + val + i_te + e_te),
        "split": {"train": len(train), "val": len(val), "test": len(i_te), "extra_test": len(e_te),
                  "seed": SEED, "stratified": True, "icar_split": "same as previous deployed model",
                  "extra_split": (f"by near-duplicate group (dHash within {NEAR_DUPLICATE_BITS} bits); every group "
                                  f"holding one of the {len(trained):,} photos the deployed model trained on "
                                  "kept in training"),
                  **({"held_out_source": held_out} if held_out else {})},
        "test": icar_test, "gate_on_test": gate, "extra_test": extra,
        "deploy_checks": [{"check": n, "passed": ok, "value": v} for n, ok, v in checks],
        "deployed": deploy,
        "benchmark": (prev_meta or {}).get("benchmark", []),
        "benchmark_note": "ICAR-only benchmark from the previous run (frozen backbones + ANN vs fine-tune)",
        "previous": ({"model_version": prev_meta["model_version"], "test": prev_meta["test"],
                      "gate_on_test": prev_meta["gate_on_test"]} if prev_meta else None),
        "history": hist, "quick": args.quick,
    }
    split_out = {"train": [r["path"] for r in i_tr], "val": [r["path"] for r in i_va],
                 "test": [r["path"] for r in i_te], "extra_train": [r["path"] for r in e_tr],
                 "extra_val": [r["path"] for r in e_va], "extra_test": [r["path"] for r in e_te],
                 "field_test": [r["path"] for r in canon(field_test)]}
    torch.save({k: v.detach().cpu() for k, v in net.state_dict().items()}, cand_dir / "model.pt")
    (cand_dir / "meta.json").write_text(json.dumps(meta, indent=1))
    (cand_dir / "split.json").write_text(json.dumps(split_out, indent=0))

    rep_name = "MODEL_REPORT.md" if deploy else "CANDIDATE_REPORT.md"
    cm_name = "confusion_matrix.png" if deploy else "candidate_confusion.png"
    cam_name = "gradcam_samples.png" if deploy else "candidate_gradcam.png"
    all_te_rows = i_te + e_te
    _, pall, yall = evaluate(all_te_rows)
    plot_confusion(yall, pall.argmax(1), classes, REP / cm_name)
    rng = random.Random(SEED)
    cam_rows = rng.sample(i_te, 6) + rng.sample([r for r in e_te if r["train_class"] in new_classes] or e_te, 6)
    plot_gradcam(net, cam_rows, classes, torch.device("cpu"), REP / cam_name)

    if deploy:
        import shutil  # noqa: PLC0415
        for f in ("model.pt", "meta.json", "split.json"):
            shutil.copy(cand_dir / f, ART / f)

    def pc_table(block):
        return [f"| {c} | {v['n']} | {v['recall']:.2f} |" for c, v in sorted(block["per_class"].items())]

    prev = meta["previous"]
    lines = [
        "# AnnRakshak vision model — report" + ("" if deploy else " (CANDIDATE — not deployed)"),
        "",
        f"Generated {datetime.now(UTC):%Y-%m-%d %H:%M} UTC by `ml/train.py --with-extra`. Version `{version}`.",
        "",
        f"**Data:** {meta['dataset']}. {len(classes)} training classes → {len(model_targets)} targets "
        f"(rice leaf and neck blast, fall armyworm larvae and damage, are separate classes merged into one advisory "
        f"target). The ICAR train/validation/test split is the one the previous model used, so the ICAR test numbers "
        f"below compare like for like. Extra sources are split per class (70/15/15, seed {SEED}) and capped "
        f"(new classes ≤{EXTRA_CAP_NEW['train']} train images, classes ICAR already has ≤{EXTRA_CAP_EXISTING['train']}); "
        f"training samples classes evenly and, inside a class, gives the ICAR field photos {icar_share:.0%} of the weight."
        + (" **Warm start:** training continues from the deployed model — its backbone and its head rows for every "
           "class it already knew — at a third of the usual learning rate, so only the new classes are learnt from "
           "scratch (continual learning)." if init else ""),
        "",
        "**Why background randomisation:** the extra rice photos are single leaves on white paper and the maize ones "
        "are PlantVillage leaves on black/grey — each class with its own backdrop. A network learns the backdrop. "
        f"So {int(COMPOSITE_P * 100)}% of the time in training (and always in validation) the leaf is cut out and "
        "pasted on a healthy ICAR field photo of the same crop (`ml/composite.py`). The background-swap test below "
        "pastes held-out test leaves on held-out field backgrounds: if the model had learnt backdrops, it would fail there.",
        "",
        "## 1. ICAR field test set (same 126 images as the previous model)",
        "",
        "| | Top-1 accuracy | Macro-F1 | Advised | Accuracy when advised | Calibration error |",
        "|---|---|---|---|---|---|",
        (f"| previous ({prev['model_version']}) | {prev['test']['accuracy']:.3f} | {prev['test']['f1']:.3f} | "
         f"{prev['gate_on_test']['advise_pct']}% | {prev['gate_on_test']['accuracy_when_advised']} | "
         f"{prev['test'].get('ece_after')} |") if prev else "",
        f"| **this model** | {icar_test['accuracy']:.3f} | {icar_test['f1']:.3f} | {gate['advise_pct']}% | "
        f"{gate['accuracy_when_advised']} | {icar_test['ece_after']} |",
        "",
        "## 2. Extra-source test images",
        "",
        f"- Original backgrounds: accuracy **{extra['original_background']['accuracy']:.3f}** "
        f"({len(e_te)} images); gate advises {extra['gate_original']['advise_pct']}%, right "
        f"{extra['gate_original']['accuracy_when_advised']} of the time.",
        f"- Plain-backdrop images only: {extra['plain_rows_original']['accuracy']:.3f} on the original backdrop → "
        f"**{extra['plain_rows_swapped']['accuracy']:.3f}** with the backdrop swapped for an unseen field photo "
        f"(gate right {extra['gate_swapped']['accuracy_when_advised']} of the time when it advises).",
        "",
        "Per-class recall, background swapped:",
        "",
        "| Class | Test images | Recall |",
        "|---|---|---|",
        *pc_table(extra["plain_rows_swapped"]),
        "",
        "## 3. Deployment checks",
        "",
        *[f"- {'✅' if ok else '❌'} {n}: {v}" for n, ok, v in checks],
        "",
        f"**{'Deployed' if deploy else 'Not deployed — the previous model stays live.'}**",
        "",
        f"![confusion matrix]({cm_name})",
        "",
        f"![Grad-CAM samples]({cam_name})",
        "",
        "## Read this before quoting the numbers",
        "",
        "- The extra rice and maize photos are lab-style; field photos from farmers' phones will differ more than "
        "the swap test can show. Blast and rust are new photo classes: expert confirmations on the officials' "
        "dashboard are the field test that counts.",
        "- The ICAR test is ~8 images per class; one image is ~12 points of per-class recall.",
        "- The Crop Diseases download lost 1,695 relevant images to a damaged download (data/raw/crop_diseases/"
        "archive_LOST.txt); a clean re-download would add them.",
    ]
    (REP / rep_name).write_text("\n".join(x for x in lines if x is not None) + "\n")
    print(f"{'DEPLOYED' if deploy else 'candidate only'}: {version}  ICAR acc {icar_test['accuracy']:.3f}  "
          f"gate {gate}  swap acc {extra['plain_rows_swapped']['accuracy']:.3f}  checks {checks}")


if __name__ == "__main__":
    main()
