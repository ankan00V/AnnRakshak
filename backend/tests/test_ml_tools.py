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
    return dc, dc.build(icar, PREV, per_class, {}, [], by_crop, {})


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
