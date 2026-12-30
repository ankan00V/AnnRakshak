# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The offline tools behind the published model numbers and the served model.

They run on the training machine, not in the app, but they decide what the
app serves and what it claims about itself: which weights, which bars, which
figures on the model card. Each is tested here on small stand-ins, with no
weights and no network.
"""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import tarfile
from pathlib import Path

import numpy as np
import pytest

ML = Path(__file__).resolve().parents[2] / "ml"


def load(name: str):
    if str(ML) not in sys.path:
        sys.path.insert(0, str(ML))
    spec = importlib.util.spec_from_file_location(name, ML / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --- the model as a checksummed release ---------------------------------------

@pytest.fixture()
def release(tmp_path):
    mr = load("model_release")
    art = tmp_path / "artifacts"
    art.mkdir()
    version = "test-model-1"
    (art / "model.pt").write_bytes(b"weights" * 100)
    (art / "meta.json").write_text(json.dumps({"model_version": version}))
    (art / "split.json").write_text(json.dumps({"test": []}))
    for cfg, bank in mr.SCREENS.items():
        (art / cfg).write_text(json.dumps({"model_version": version}))
        np.save(art / bank, np.ones((3, 4), dtype=np.float16))
    return mr, art, tmp_path


def test_pack_records_each_checksum_where_the_server_checks_it(release):
    mr, art, tmp = release
    rec = mr.pack(art, tmp / "out", tmp / "pin.json")
    meta = json.loads((art / "meta.json").read_text())
    assert meta["sha256"]["model.pt"] == mr.sha256_file(art / "model.pt")
    assert json.loads((art / "familiarity.json").read_text())["bank_sha256"] == mr.sha256_file(
        art / "familiarity_bank.npy")
    assert rec["files"]["model.pt"] == meta["sha256"]["model.pt"]
    # The same files pack to the same bytes, so the pin is reproducible.
    again = mr.pack(art, tmp / "out", tmp / "pin.json")
    assert again["sha256"] == rec["sha256"]
    assert mr.verify(tmp / "pin.json", art) == []


def test_fetch_unpacks_only_an_archive_that_matches_the_pin(release):
    mr, art, tmp = release
    rec = mr.pack(art, tmp / "out", tmp / "pin.json")
    data = (tmp / "out" / rec["archive"]).read_bytes()
    fresh = tmp / "fresh"
    mr.unpack(data, rec, fresh)
    assert mr.verify(tmp / "pin.json", fresh) == []
    with pytest.raises(mr.ReleaseError, match="not the pinned archive"):
        mr.unpack(data[:-1] + b"x", rec, tmp / "other")
    assert not (tmp / "other").exists()  # nothing written from a bad download


def test_an_archive_that_reaches_outside_the_folder_is_refused(release):
    mr, art, tmp = release
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        body = b"x"
        info = tarfile.TarInfo("../escape.txt")
        info.size = len(body)
        tar.addfile(info, io.BytesIO(body))
    data = buf.getvalue()
    with pytest.raises(mr.ReleaseError, match="exactly the release files"):
        mr.unpack(data, {"sha256": mr.sha256_bytes(data), "files": {}}, tmp / "x")
    assert not (tmp / "escape.txt").exists()


def test_fetch_without_a_published_url_says_how_to_publish(release):
    mr, art, tmp = release
    mr.pack(art, tmp / "out", tmp / "pin.json")
    with pytest.raises(mr.ReleaseError, match="pack --url"):
        mr.fetch(pin=tmp / "pin.json", art=tmp / "fresh")


def test_an_unpublished_archive_is_installed_from_another_checkout_and_checked(release):
    """Until the archive is published, the only copy is the ml/release/ of the
    checkout that packed it: fetch takes its path and holds it to the pin."""
    mr, art, tmp = release
    rec = mr.pack(art, tmp / "out", tmp / "pin.json")
    with pytest.raises(mr.ReleaseError, match="fetch --url <path"):
        mr.fetch(pin=tmp / "pin.json", art=tmp / "fresh")
    mr.fetch(str(tmp / "out" / rec["archive"]), pin=tmp / "pin.json", art=tmp / "fresh")
    assert mr.verify(tmp / "pin.json", tmp / "fresh") == []
    tampered = tmp / "tampered.tar"
    tampered.write_bytes((tmp / "out" / rec["archive"]).read_bytes()[:-1] + b"x")
    with pytest.raises(mr.ReleaseError, match="not the pinned archive"):
        mr.fetch(str(tampered), pin=tmp / "pin.json", art=tmp / "other")


def test_verify_names_a_changed_file(release):
    mr, art, tmp = release
    mr.pack(art, tmp / "out", tmp / "pin.json")
    (art / "model.pt").write_bytes(b"other weights")
    assert mr.verify(tmp / "pin.json", art) == ["model.pt differs from the pinned release"]


def test_the_server_refuses_weights_that_are_not_the_recorded_file(tmp_path):
    from app.engine.model import ArtifactMismatch, sha256_of, verify

    f = tmp_path / "model.pt"
    f.write_bytes(b"weights")
    assert verify(f, sha256_of(f)) is True
    assert verify(f, None) is False  # nothing recorded: no proof either way, said at load
    with pytest.raises(ArtifactMismatch):
        verify(f, "0" * 64)


def test_a_screen_bank_with_no_recorded_checksum_is_named_like_weights_with_none(tmp_path):
    """model.pt with no sha256 was a problem (production refuses it); a bank
    with no bank_sha256 was accepted without a word."""
    from app.engine.model import ArtifactMismatch, Classifier, sha256_of

    np.save(tmp_path / "familiarity_bank.npy", np.ones((3, 4), dtype=np.float16))
    c = Classifier.__new__(Classifier)
    c.version, c.problems = "m-1", []
    (tmp_path / "familiarity.json").write_text(json.dumps({"model_version": "m-1"}))
    assert c._bound(tmp_path, "familiarity.json", "familiarity_bank.npy", "x") is not None
    assert len(c.problems) == 1 and "records no bank_sha256" in c.problems[0]
    c.problems = []
    (tmp_path / "familiarity.json").write_text(json.dumps(
        {"model_version": "m-1", "bank_sha256": sha256_of(tmp_path / "familiarity_bank.npy")}))
    assert c._bound(tmp_path, "familiarity.json", "familiarity_bank.npy", "x") is not None and c.problems == []
    (tmp_path / "familiarity.json").write_text(json.dumps({"model_version": "m-1", "bank_sha256": "0" * 64}))
    with pytest.raises(ArtifactMismatch):
        c._bound(tmp_path, "familiarity.json", "familiarity_bank.npy", "x")


# --- what a candidate must show before it replaces the deployed model ---------

PREV = {
    "classes": ["rice_blast", "cotton_wilt", "soybean_rust"],
    "test": {"accuracy": 0.889}, "gate_on_test": {"n": 126, "advise_pct": 88.9, "accuracy_when_advised": 0.9732},
    "extra_test": {
        "original_background": {"per_class": {"rice_blast": {"n": 300, "recall": 0.90},
                                              "cotton_wilt": {"n": 200, "recall": 0.95},
                                              "soybean_rust": {"n": 250, "recall": 0.92}}},
        "gate_by_crop": {"rice": {"advised": 900, "right": 860}, "cotton": {"advised": 700, "right": 680},
                         "soybean": {"advised": 800, "right": 760}},
    },
}


def _checks(per_class, by_crop, icar_acc=0.889, advised_acc=0.9732):
    dc = load("deploy_checks")
    icar = ({"accuracy": icar_acc, "n": 126}, {"n": 126, "advise_pct": 88.9, "accuracy_when_advised": advised_acc})
    # The deployed model's figures as train.score_deployed measures them on the
    # candidate's own test photos.
    baseline = {"per_class": PREV["extra_test"]["original_background"]["per_class"],
                "gate_by_crop": PREV["extra_test"]["gate_by_crop"], "gate_damaged_by_crop": {}}
    return dc, dc.build(icar, PREV, per_class, {}, [], by_crop, {}, baseline)


def test_the_deployed_model_is_compared_only_on_the_candidates_own_photos():
    """Its recorded figures are from its own, older split (a quarter of those
    photos had a near-twin in its training): a candidate measured on other
    photos is not compared with them, and without a fresh score it is refused."""
    dc = load("deploy_checks")
    icar = ({"accuracy": 0.889, "n": 126}, {"n": 126, "advise_pct": 88.9, "accuracy_when_advised": 0.9732})
    per_class = {"cotton_wilt": {"n": 200, "recall": 0.80}}  # far below the recorded 0.95
    checks = dc.build(icar, PREV, per_class, {}, [], {"cotton": {"advised": 700, "right": 600}}, {},
                      None, "not compared: the deployed weights are not in ml/artifacts")
    assert [n for n, ok, _ in checks if not ok] == [dc.BASELINE_CHECK]
    assert not any("cotton" in n for n, _, _ in checks)  # nothing read from the old record
    # On the candidate's photos the deployed model also scores 0.80: no regression.
    same = {"per_class": {"cotton_wilt": {"n": 200, "recall": 0.80}},
            "gate_by_crop": {"cotton": {"advised": 700, "right": 600}}, "gate_damaged_by_crop": {}}
    checks = dc.build(icar, PREV, per_class, {}, [], {"cotton": {"advised": 700, "right": 600}}, {}, same)
    assert all(ok for _, ok, _ in checks)


def test_a_retrain_that_hurts_a_class_the_deployed_model_knew_is_refused():
    """Only new classes used to be checked: cotton wilt falling from 0.95 to
    0.80 on 200 photos would have deployed on its own."""
    per_class = {"rice_blast": {"n": 300, "recall": 0.91}, "cotton_wilt": {"n": 200, "recall": 0.80},
                 "soybean_rust": {"n": 250, "recall": 0.92}}
    _, checks = _checks(per_class, PREV["extra_test"]["gate_by_crop"])
    failed = [n for n, ok, _ in checks if not ok]
    assert failed == ["cotton_wilt held-out recall not worse than deployed"]


def test_a_crop_whose_direct_answers_got_worse_is_refused():
    per_class = PREV["extra_test"]["original_background"]["per_class"]
    by_crop = {**PREV["extra_test"]["gate_by_crop"], "soybean": {"advised": 800, "right": 700}}
    _, checks = _checks(per_class, by_crop)
    assert [n for n, ok, _ in checks if not ok] == ["soybean: accuracy-when-advised not worse than deployed"]


def test_two_photos_on_the_icar_set_are_noise_not_a_regression():
    """The 20261118 candidate was refused at 0.9533 against 0.9732 — about two
    of ~110 advised photos — while its extra-source accuracy rose."""
    per_class = PREV["extra_test"]["original_background"]["per_class"]
    _, checks = _checks(per_class, PREV["extra_test"]["gate_by_crop"], advised_acc=0.9533)
    icar = next(c for c in checks if c[0].startswith("ICAR accuracy-when-advised"))
    assert icar[1], icar
    _, worse = _checks(per_class, PREV["extra_test"]["gate_by_crop"], advised_acc=0.85)
    assert not next(c for c in worse if c[0].startswith("ICAR accuracy-when-advised"))[1]


def test_seven_photos_are_not_compared_and_say_so():
    dc = load("deploy_checks")
    name, ok, value = dc.not_worse("maize_aphid held-out recall", 5, 7, 7, 7, dc.ALPHA_PER_CLASS)
    assert ok and "too few photos" in value


def test_a_crop_with_nothing_measured_cannot_be_deployed_for():
    dc = load("deploy_checks")
    checks = [{"check": "ICAR test top-1 not worse than deployed", "passed": True, "value": "0.9 (n=126)"},
              {"check": "soybean_rust held-out recall not worse than deployed", "passed": True,
               "value": "too few photos to compare (5 vs 9, fewer than 20)"},
              {"check": "cotton: accuracy-when-advised recorded", "passed": True, "value": "0.9"}]
    assert dc.crops_without_checks(checks, ["rice", "maize", "cotton", "soybean"]) == ["cotton", "soybean"]
    dcand = load("deploy_candidate")
    meta = {"classes": ["rice_blast", "soybean_rust", "cotton_wilt"], "deploy_checks": checks}
    assert any("no check measured anything for soybean" in r for r in dcand.refusals(meta, ["soybean"]))
    assert dcand.refusals(meta, ["rice"]) == []
    # The ICAR checks alone do not stand in for the comparison that never ran.
    never = {"check": dc.BASELINE_CHECK, "passed": False, "value": "no baseline"}
    assert any(dc.BASELINE_CHECK in r for r in dcand.refusals(meta | {"deploy_checks": [*checks, never]}, ["rice"]))


def test_a_deploy_that_cannot_build_its_photo_screens_names_the_step():
    dcand = load("deploy_candidate")

    class Done:
        def __init__(self, code):
            self.returncode = code

    ran = []

    def run(cmd, cwd):
        ran.append(Path(cmd[-1]).name)
        return Done(1 if ran[-1] == "scan.py" else 0)

    assert dcand.build_screens(run) == ["scan.py"]
    assert ran == ["build_familiarity.py", "scan.py"]  # nothing after a step that failed


# --- how photos are divided between training and testing ----------------------

def _row(path, dhash, crop="rice", cls="rice_blast"):
    return {"path": path, "dhash": dhash, "crop": crop, "train_class": cls}


def test_near_duplicates_land_on_one_side_of_the_split():
    """A burst of shots of one leaf, cut photo by photo, put the same leaf in
    training and in test."""
    import random

    splits = load("splits")
    burst = [_row(f"data/processed/paddy_640/a/{i}.jpg", f"{0xF0F0F0F0F0F0F0F0 ^ (1 << i):016x}") for i in range(6)]
    others = [_row(f"data/processed/paddy_640/b/{i}.jpg", f"{(0x0123456789ABCDEF * (i + 3)) % (1 << 64):016x}")
              for i in range(40)]
    groups = splits.near_duplicate_groups(burst + others)
    burst_groups = [g for g in groups if any(r in burst for r in g)]
    assert len(burst_groups) == 1 and len(burst_groups[0]) == 6
    tr, va, te = splits.split_groups(groups, random.Random(42))
    sides = [side for side in (tr, va, te) if any(r in burst for r in side)]
    assert len(sides) == 1
    assert len(tr) + len(va) + len(te) == 46


def _far(rng) -> str:
    """A photo unlike any other: 64 random bits."""
    return f"{int(rng.integers(0, 1 << 62)) * 4 + int(rng.integers(0, 4)):016x}"


def test_a_photo_the_deployed_model_trained_on_and_its_near_twins_stay_in_training():
    """The deployed split was cut photo by photo; a fresh grouped cut would put
    some of its training photos, and their near-twins, in the next test, where
    a warm-started candidate and the deployed model it is compared with have
    both already seen them."""
    splits = load("splits")
    rng = np.random.default_rng(5)
    rows = [_row(f"data/processed/paddy_640/x/{i}.jpg", _far(rng)) for i in range(200)]
    burst = [_row(f"data/processed/paddy_640/b/{i}.jpg", f"{0xF0F0F0F0F0F0F0F0 ^ (1 << i):016x}") for i in range(4)]
    rows += burst
    _, _, fresh_test = splits.split_by_class(rows, set(), {"train": 999, "val": 999, "test": 999},
                                             {"train": 999, "val": 999, "test": 999})
    # The deployed model trained on every photo this fresh cut would test, and on one shot of the burst.
    trained = frozenset(r["path"] for r in fresh_test) | {burst[0]["path"]}
    tr, va, te = splits.split_by_class(rows, set(), {"train": 999, "val": 999, "test": 999},
                                       {"train": 999, "val": 999, "test": 999}, trained)
    assert te and splits.in_sample(te + va, trained) == []
    assert all(r in tr for r in burst)  # the whole burst, not only the shot it learnt
    assert len(tr) + len(va) + len(te) == len(rows)
    # Without the deployed model's photos the split is the one it always was.
    again = splits.split_by_class(rows, set(), {"train": 999, "val": 999, "test": 999},
                                  {"train": 999, "val": 999, "test": 999})
    assert again[2] == fresh_test


def test_a_warm_started_run_whose_test_holds_a_photo_it_trained_on_is_refused(tmp_path):
    splits = load("splits")
    art = tmp_path / "split.json"
    art.write_text(json.dumps({"train": ["icar/a.jpg"], "extra_train": ["paddy/b.jpg"], "extra_test": ["paddy/c.jpg"]}))
    trained = splits.trained_paths(art, tmp_path / "missing.json")
    assert trained == {"icar/a.jpg", "paddy/b.jpg"}  # val and test photos were never learnt
    splits.refuse_in_sample([{"path": "paddy/c.jpg"}], trained, "the deployed model")
    with pytest.raises(SystemExit, match="trained on by the deployed model"):
        splits.refuse_in_sample([{"path": "paddy/c.jpg"}, {"path": "paddy/b.jpg"}], trained, "the deployed model")


def test_a_farm_photo_the_deployed_model_learnt_is_not_moved_to_the_field_test():
    splits = load("splits")
    rows = [{"path": f"data/processed/confirmed/rice_blast/c{f}_d{f}.jpg", "farm_id": str(f),
             "dhash": f"{f:016x}" if f < 3 else f"{(f * 0x9E3779B97F4A7C15) % (1 << 64):016x}"} for f in range(1, 31)]
    _, test = splits.field_test_split(rows)
    learnt = frozenset({test[0]["path"]})
    _, test2 = splits.field_test_split(rows, trained=learnt)
    assert test[0] not in test2 and splits.in_sample(test2, learnt) == []


def test_a_source_left_out_is_measured_only_by_a_model_that_never_trained_on_it():
    splits = load("splits")
    assert splits.held_out_conflict("paddy", False, False) is None
    assert splits.held_out_conflict(None, True, True, {}) is None
    assert "--warm-start" in splits.held_out_conflict("paddy", True, False)
    assert "--from-candidate" in splits.held_out_conflict("paddy", False, True)
    # A checkpoint may be resumed only if it is itself that run from ImageNet weights.
    assert "checkpoint" in splits.held_out_conflict("paddy", False, False, {})
    assert "checkpoint" in splits.held_out_conflict("paddy", False, False,
                                                    {"start": "deployed", "hold_out_source": None})
    assert "checkpoint" in splits.held_out_conflict("paddy", False, False,
                                                    {"start": "imagenet", "hold_out_source": "asdid"})
    assert splits.held_out_conflict("paddy", False, False, {"start": "imagenet", "hold_out_source": "paddy"}) is None


def test_train_stops_a_warm_started_leave_one_source_out_run_before_touching_data():
    for mod in ("torch", "torchvision", "sklearn", "matplotlib"):
        pytest.importorskip(mod)
    import subprocess

    done = subprocess.run([sys.executable, str(ML / "train.py"), "--with-extra", "--hold-out-source", "paddy",
                           "--warm-start"], capture_output=True, text=True, timeout=300)
    assert done.returncode != 0
    assert "--hold-out-source paddy cannot be combined with --warm-start" in done.stderr


def test_leaving_a_source_out_makes_it_the_whole_test_set():
    splits = load("splits")
    tr = [_row("data/processed/paddy_640/a.jpg", "0"), _row("data/processed/more_640/mh_soya/b.jpg", "1")]
    tr[1]["source"] = "mh_soya"
    va = [_row("data/processed/paddy_640/c.jpg", "2")]
    te = [_row("data/processed/asdid_640/d.jpg", "3")]
    new_tr, new_va, new_te = splits.hold_out_source("mh_soya", tr, va, te)
    assert [r["path"] for r in new_te] == ["data/processed/more_640/mh_soya/b.jpg"]
    assert len(new_tr) == 1 and new_va == va
    _, _, paddy = splits.hold_out_source("paddy", tr, va, te)
    assert len(paddy) == 2


def test_the_dataset_line_is_written_from_the_photos():
    splits = load("splits")
    rows = [_row("data/processed/icar_640/x.jpg", "0", "rice"), _row("data/processed/cotton_640/y.jpg", "0", "cotton"),
            _row("data/processed/cotton_640/z.jpg", "0", "cotton")]
    line = splits.dataset_description(rows)
    assert line.startswith("cotton 2 photos (cotton 2); rice 1 photos (icar 1)")


def test_a_manifest_without_a_dhash_is_grouped_by_the_photos_themselves(tmp_path):
    """extra_images.csv was written before the ingest scripts kept a dHash, and
    a row without one stood alone: the crop_diseases set was still cut photo
    by photo, a burst of one leaf on both sides of the split."""
    from PIL import Image, ImageDraw

    splits = load("splits")
    paths = []
    for i, shade in enumerate((10, 12, 14)):  # one leaf, three shots a moment apart
        im = Image.new("RGB", (90, 80), (40, 140, 60))
        ImageDraw.Draw(im).ellipse((20 + i, 15, 70 + i, 65), fill=(shade, 90, 30))
        im.save(tmp_path / f"shot{i}.jpg")
        paths.append(str(tmp_path / f"shot{i}.jpg"))
    other = Image.new("RGB", (90, 80), (200, 200, 40))
    ImageDraw.Draw(other).rectangle((0, 0, 45, 80), fill=(20, 20, 20))
    other.save(tmp_path / "other.jpg")
    rows = [{"path": p, "sha1": p} for p in paths] + [{"path": str(tmp_path / "other.jpg"), "sha1": "o"}]
    groups = splits.near_duplicate_groups(splits.with_dhash(rows))
    assert sorted(len(g) for g in groups) == [1, 3]
    # A photo that cannot be read keeps standing alone rather than failing the run.
    assert splits.with_dhash([{"path": str(tmp_path / "gone.jpg")}]) == [{"path": str(tmp_path / "gone.jpg")}]


def test_the_share_of_test_photos_with_a_near_twin_in_training_is_counted_per_source():
    splits = load("splits")
    train = [_row("data/processed/paddy_640/a/t.jpg", f"{0xF0F0F0F0F0F0F0F0:016x}")]
    test = [_row("data/processed/paddy_640/a/1.jpg", f"{0xF0F0F0F0F0F0F0F1:016x}"),  # one bit away
            _row("data/processed/paddy_640/a/2.jpg", f"{0x0F0F0F0F0F0F0F0F:016x}"),  # every bit differs
            _row("data/processed/asdid_640/b/3.jpg", f"{0x0F0F0F0F0F0F0F0F:016x}")]
    assert splits.near_duplicate_share(test, train) == {"asdid": {"n": 1, "near": 0}, "paddy": {"n": 2, "near": 1}}


# --- photos of other plants, as a deploy check ----------------------------------

def test_a_model_whose_checks_let_weeds_through_is_not_deployed(tmp_path):
    """Before the other-plant check about one photo of a weed, a bean or a
    tomato in four got disease advice. A model is deployed only if its checks,
    once built, advise on at most one in twenty — and a model whose checks
    were never measured there fails rather than passes by having no number."""
    dc = load("deploy_checks")
    dcand = load("deploy_candidate")
    ok = {"other_plants_held_out_half": {"n": 295, "advise": 3}}
    leaky = {"other_plants_held_out_half": {"n": 295, "advise": 73}}
    assert dc.other_plant_check(ok)[1] and dc.other_plant_check(ok)[2] == "3 of 295 (1.0%)"
    assert not dc.other_plant_check(leaky)[1]
    assert not dc.other_plant_check(None)[1]
    (tmp_path / "other_plants.json").write_text(json.dumps({"measured": leaky}))
    assert not dcand.screens_check(tmp_path)[1]
    assert not dcand.screens_check(tmp_path / "nowhere")[1]


# --- the published numbers, from one replay of the app's own decision -----------

class _Screens:
    """The two photo screens, decided by the stored familiarity and the first
    feature: above 0.5 is "nearer other plants than our crops"."""

    screens_ready = True

    def is_familiar(self, fam):
        return fam is not None and fam >= 0.5

    def other_plant(self, feat, fam):
        return float(feat[0]) > 0.5


def _ood_path(half: str) -> str:
    replay = load("replay")
    return next(p for p in (f"data/raw/ood_plants/weeds/{i}.jpg" for i in range(100)) if replay.ood_half(p) == half)


def _scan(rows):
    """A replay.Scan from (part, path, truth, variant, top, conf, sharp, fam, other) tuples."""
    replay = load("replay")
    from app.config import BLUR_BAR

    cols = list(zip(*rows))
    n = len(rows)
    feat = np.zeros((n, 4), dtype=np.float16)
    feat[:, 0] = [1.0 if o else 0.0 for o in cols[8]]
    return replay.Scan(
        path=np.array(cols[1]), part=np.array(cols[0]), source=np.array(["x"] * n), truth=np.array(cols[2]),
        variant=np.array(cols[3]), top=np.array([list(t) + [""] * (3 - len(t)) for t in cols[4]]),
        conf=np.array([list(c) + [0.0] * (3 - len(c)) for c in cols[5]]),
        fam=np.array(cols[7], dtype=float), feat=feat,
        sharp=np.array([BLUR_BAR + 50 if s else BLUR_BAR / 2 for s in cols[6]]),
        veg=np.full(n, 0.6), hue=np.full(n, 12.0), model_version="test-0")


def _evaluated():
    ev = load("evaluate")
    from app.kb import get_kb

    rows = [
        ("report", "data/processed/icar_640/rice_brown_spot/a.jpg", "rice_brown_spot", "",
         ("rice_brown_spot", "rice_blast"), (0.97, 0.02), True, 0.9, False),            # right
        ("report", "data/processed/paddy_640/rice_brown_spot/b.jpg", "rice_brown_spot", "",
         ("rice_leaf_folder", "rice_brown_spot"), (0.97, 0.02), True, 0.9, False),      # wrong
        ("report", "data/processed/paddy_640/rice_brown_spot/c.jpg", "rice_brown_spot", "",
         ("rice_brown_spot",), (0.97,), False, 0.9, False),                              # blurred: retake
        ("report", "data/processed/cotton_640/cotton_wilt/d.jpg", "cotton_wilt", "",
         ("cotton_wilt", "cotton_healthy"), (0.96, 0.02), True, 0.9, False),            # right
        ("report", "data/processed/cotton_640/cotton_wilt/d.jpg", "cotton_wilt", "blur6",
         ("cotton_wilt",), (0.96,), False, 0.9, False),                                  # its blurred copy
        ("tune", "data/processed/cotton_640/cotton_wilt/e.jpg", "cotton_wilt", "",
         ("cotton_wilt",), (0.99,), True, 0.9, False),                                   # never reported
        ("ood", _ood_path("report"), "", "", ("cotton_wilt",), (0.95,), True, 0.9, True),   # turned away
        ("ood", _ood_path("report"), "", "", ("cotton_wilt",), (0.95,), True, 0.9, False),  # slipped through
        ("ood", _ood_path("fit"), "", "", ("cotton_wilt",), (0.95,), True, 0.9, False),     # the bank's half
    ]
    s = _scan(rows)
    return ev, s, ev.measure(s, _Screens(), get_kb(), {"data/processed/icar_640/rice_brown_spot/a.jpg"})


def test_the_published_numbers_are_the_apps_own_decision_on_test_photos_only():
    """Top-1, answered and right-when-answered per crop, with the count and a
    95% interval: rice's three test photos give one right answer, one wrong
    one and one retake; the validation photo the bars were fitted on is in no
    figure at all."""
    _, _, m = _evaluated()
    rice, cotton = m["by_crop"]["rice"], m["by_crop"]["cotton"]
    assert (rice["n"], rice["advise"], rice["right"], rice["retake"], rice["top1"]) == (3, 2, 1, 1, 2)
    assert rice["precision"] == 0.5 and rice["precision_ci"][0] < 0.5 < rice["precision_ci"][1]
    assert (cotton["n"], cotton["advise"], cotton["right"]) == (1, 1, 1)
    assert m["overall"]["n"] == 4 and m["icar_field"]["n"] == 1
    assert m["damaged"]["blur6"]["retake"] == 1 and m["damaged"]["blur2"]["n"] == 0
    # Other plants: only the half the check was not built from is reported.
    assert (m["other_plants"]["n"], m["other_plants"]["advise"]) == (2, 1)
    # Few test photos: every class here is still learning, and says so.
    assert m["learning"] == {"cotton_wilt": 1, "rice_brown_spot": 3}


def test_the_readme_block_is_written_from_the_record_and_only_between_its_markers(tmp_path):
    ev, _, m = _evaluated()
    meta = {"model_version": "test-0", "trained_at": "2026-11-17T20:32:35", "classes": ["a", "b"],
            "model_targets": ["a", "b"], "test": {"f1": 0.69, "ece_before": 0.115, "ece_after": 0.062},
            "deploy_checks": [{"check": "x", "passed": True, "value": "1"}],
            "benchmark": [{"model": "efficientnet_v2_s fine-tuned", "accuracy": 0.897, "f1": 0.896}],
            "measured": m | {"date": "2026-12-16", "other_plants_before": {"advise": 73, "n": 295},
                             "near_duplicates": {"paddy": {"n": 100, "near": 30, "share": 0.3}}}}
    block = ev.readme_block(meta)
    assert "| rice | 3 | 66.7% | 66.7% | **50.0%** (" in block
    assert "advice on **1 of 2** (50.0%), down from 73 of 295" in block
    assert "not as this model's score" in block and "paddy 30%" in block
    # A class answered alone that fell short on test is named with its count, from per_class
    # when the record predates below_target.
    old = meta | {"measured": {k: v for k, v in meta["measured"].items() if k != "below_target"}
                  | {"per_class": {"rice_sheath_blight": {"advised": 71, "right": 61, "learning": False}}}}
    assert "rice sheath blight (61 of 71)" in ev.readme_block(old)
    readme = tmp_path / "README.md"
    readme.write_text(f"# Title\n\nbefore\n{ev.START}\nstale 89.7% best\n{ev.END}\nafter\n")
    ev.write_readme(block, readme)
    text = readme.read_text()
    assert "stale" not in text and block in text and text.startswith("# Title\n\nbefore\n") and text.endswith(
        "after\n")
    plain = tmp_path / "plain.md"
    plain.write_text("# nothing to write into\n")
    with pytest.raises(SystemExit):
        ev.write_readme(block, plain)


def test_farmers_confirmed_photos_are_split_by_farm_and_stay_on_their_side():
    """The field test: whole farms, chosen by a hash of the farm so a farm does
    not change sides as confirmations accumulate, and a near-duplicate that
    reaches a test farm goes to the test with it."""
    splits = load("splits")

    def row(farm, n, dhash):
        return {"path": f"data/processed/confirmed/rice_blast/c{n}_d{n}.jpg", "farm_id": str(farm), "dhash": dhash}

    rng = np.random.default_rng(3)

    def far() -> str:  # a photo unlike any other: 64 random bits
        return f"{int(rng.integers(0, 1 << 62)) * 4 + int(rng.integers(0, 4)):016x}"

    rows = [row(f, 100 * f + k, far()) for f in range(1, 31) for k in range(3)]
    train, test = splits.field_test_split(rows)
    assert len(train) + len(test) == len(rows) and train and test
    test_farms = {r["farm_id"] for r in test}
    assert not test_farms & {r["farm_id"] for r in train}  # a farm is wholly on one side

    # More confirmations later: every farm keeps its side.
    more = rows + [row(f, 100 * f + 9, far()) for f in range(1, 31)]
    _, test2 = splits.field_test_split(more)
    assert {r["farm_id"] for r in test2} == test_farms

    # The same leaf uploaded from a training farm and a test farm is not learnt and then scored.
    t, a = next(iter(test_farms)), next(r["farm_id"] for r in train)
    twin = [row(int(a), 1, "00000000000000ff"), row(int(t), 2, "00000000000000fe")]
    tr, te = splits.field_test_split(twin)
    assert not tr and len(te) == 2

    # An export from before farm_id was kept falls back to the case.
    assert splits.field_of({"path": "data/processed/confirmed/rice_blast/c42_d7.jpg"}) == "c42"


def test_the_farmers_own_photos_get_their_own_row_once_there_are_any():
    ev, _, m = _evaluated()
    meta = {"model_version": "test-0", "trained_at": "2026-11-17", "classes": ["a"], "model_targets": ["a"],
            "measured": m | {"date": "2026-12-16"}}
    assert m["farmer_field"]["n"] == 0
    assert "None of these test photos is yet a farmer's own" in ev.readme_block(meta)
    farmers = m["icar_field"]  # any tally will do: a farmer's photo counted the same way
    block = ev.readme_block(meta | {"measured": meta["measured"] | {"farmer_field": farmers}})
    assert "| farmers' own photos, expert-confirmed | 1 |" in block and "None of these" not in block


def test_the_end_to_end_run_is_quoted_only_while_the_model_it_ran_on_serves():
    """ml/live_eval.py's photos and walks, counted the way LIVE_EVAL.md judges
    them. A walk that reports the true problem and another one as seen is
    right but says so; a run of an older model is not quoted at all — the
    README used to quote one two retrains old."""
    ev = load("evaluate")
    photo = [{"outcome": "advise", "top": "rice_blast", "truth": "rice_blast"},
             {"outcome": "advise", "top": "rice_brown_spot", "truth": "rice_blast"},
             {"outcome": "clarify", "top": "rice_blast", "truth": "rice_blast"},
             {"outcome": "retake", "top": "rice_blast", "truth": "rice_blast"}]
    walks = [{"truth": "rice_blast", "seen": ["rice_blast"], "possible": []},
             {"truth": "rice_hispa", "seen": ["rice_hispa", "rice_blast"], "possible": []},
             {"truth": "cotton_jassid", "seen": [], "possible": ["cotton_jassid"]},
             {"truth": "maize_healthy", "seen": ["maize_common_rust"], "possible": []},
             {"truth": "soybean_rust", "seen": [], "possible": []}]
    live = ev.end_to_end(photo, walks, "m-2")
    assert {k: live["photos"][k] for k in ("n", "advise", "right", "clarify", "retake", "escalate")} == {
        "n": 4, "advise": 2, "right": 1, "clarify": 1, "retake": 1, "escalate": 0}
    assert live["walks"] == {"n": 5, "right": 2, "right_with_another": 1, "cautious": 1, "missed": 1, "wrong": 1}

    para = "\n".join(ev.live_lines({"model_version": "m-2", "measured_live": live}))
    assert "4 test photos" in para and "**50.0%**" in para
    assert "**2 right** (1 of them also reported a second problem as seen), 1 cautious, 1 missed, 1 wrong" in para
    assert ev.live_lines({"model_version": "m-3", "measured_live": live}) == []
    assert ev.live_lines({"model_version": "m-3"}) == []


def test_the_deployed_model_is_counted_for_the_next_candidate_as_a_training_run_counts_it():
    """The deployed model's per-crop record (ml/evaluate.py) is counted as a
    training run counts a candidate: replay.simulate, the gate alone, no photo
    checks — so the blurred rice photo, retaken by the app, is counted as
    advised here exactly as a training run would."""
    ev, s, _ = _evaluated()
    replay = load("replay")
    extra = {str(p) for p in s.path if "icar_640" not in p}
    by_crop = ev.simulated_by_crop(s, {"model_targets": None}, extra, ("",))
    assert set(by_crop) == {"rice", "cotton"}
    assert (by_crop["rice"]["n"], by_crop["rice"]["advised"], by_crop["rice"]["right"]) == (2, 2, 1)
    same = replay.simulate([([("rice_leaf_folder", 0.97), ("rice_brown_spot", 0.02)], "rice", "rice_brown_spot"),
                            ([("rice_brown_spot", 0.97)], "rice", "rice_brown_spot")])
    assert {k: same[k] for k in ("n", "advised", "right")} == {k: by_crop["rice"][k] for k in ("n", "advised", "right")}
