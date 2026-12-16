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
