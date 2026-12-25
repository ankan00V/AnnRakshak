# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The deployed model as one checksummed release: what serves, and proof of it.

The weights used to live on one laptop. Nothing recorded which file the
published numbers were measured on, a fresh clone had no way to get them, and
a wrong mount started the server on the labelled stub with only /health to say
so. This packs the files the server loads into one archive, records a sha256
for each where the server checks it at load (meta.json for the weights, each
screen's settings for its bank), and pins the archive in ml/model_release.json,
which is committed: the repository then names, byte for byte, the model it was
tested with.

    .venv/bin/python ml/model_release.py pack [--url URL]
        record checksums, write ml/release/<version>.tar and the pin
    .venv/bin/python ml/model_release.py fetch [--url URL-or-path]
        download the pinned archive (or copy it from a path on this machine),
        check it, unpack it into ml/artifacts
    .venv/bin/python ml/model_release.py verify
        check ml/artifacts against the pin, file by file

The archive is built the same way every time (fixed order, times and owners),
so packing the same files again gives the same checksum. Publishing it — a
GitHub release asset, an object store — is a person's decision; `pack --url`
records where it was put, and `fetch` reads that.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "ml" / "artifacts"
OUT = ROOT / "ml" / "release"
PIN = ROOT / "ml" / "model_release.json"

MODEL_FILES = ("model.pt", "meta.json", "split.json")
SCREENS = {  # settings file -> the bank it names, as model.Classifier loads them
    "familiarity.json": "familiarity_bank.npy",
    "other_plants.json": "other_plants_bank.npy",
}
RELEASE_FILES = MODEL_FILES + tuple(f for pair in SCREENS.items() for f in pair)


class ReleaseError(RuntimeError):
    pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def record_checksums(art: Path) -> None:
    """Write each checksum where the server checks it at load: the weights'
    in meta.json, each bank's in its screen's settings."""
    missing = [f for f in RELEASE_FILES if not (art / f).exists()]
    if missing:
        raise ReleaseError(f"not in {art}: {', '.join(missing)} — a release carries every file the server loads")
    meta_path = art / "meta.json"
    meta = json.loads(meta_path.read_text())
    meta["sha256"] = {"model.pt": sha256_file(art / "model.pt")}
    meta_path.write_text(json.dumps(meta, indent=1) + "\n")
    for cfg, bank in SCREENS.items():
        conf = json.loads((art / cfg).read_text())
        if conf.get("model_version") != meta["model_version"]:
            raise ReleaseError(f"{cfg} was built for {conf.get('model_version')!r}, not {meta['model_version']!r}")
        conf["bank_sha256"] = sha256_file(art / bank)
        (art / cfg).write_text(json.dumps(conf, indent=1) + "\n")


def build_archive(art: Path) -> bytes:
    """The release files as one tar, identical bytes for identical files."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name in RELEASE_FILES:
            data = (art / name).read_bytes()
            info = tarfile.TarInfo(name)
            info.size, info.mtime, info.mode = len(data), 0, 0o644
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def pack(art: Path = ART, out: Path = OUT, pin: Path = PIN, url: str | None = None) -> dict:
    record_checksums(art)
    meta = json.loads((art / "meta.json").read_text())
    data = build_archive(art)
    out.mkdir(parents=True, exist_ok=True)
    archive = out / f"{meta['model_version']}.tar"
    archive.write_bytes(data)
    digest = sha256_bytes(data)
    old = json.loads(pin.read_text()) if pin.exists() else {}
    record = {
        "model_version": meta["model_version"],
        "archive": archive.name,
        "sha256": digest,
        "bytes": len(data),
        # A URL is kept only while it names this same archive: a new pack is a new file.
        "url": url or (old.get("url") if old.get("sha256") == digest else None),
        "files": {name: sha256_file(art / name) for name in RELEASE_FILES},
    }
    pin.write_text(json.dumps(record, indent=1) + "\n")
    return record


def _safe_members(tar: tarfile.TarFile) -> list[tarfile.TarInfo]:
    """Only the release's own plain files: an archive that tries to write a
    link, a folder or a path outside ml/artifacts is refused whole."""
    members = tar.getmembers()
    names = [m.name for m in members]
    if sorted(names) != sorted(RELEASE_FILES) or not all(m.isfile() for m in members):
        raise ReleaseError(f"the archive does not hold exactly the release files: {names}")
    return members


def unpack(data: bytes, expected: dict, art: Path = ART) -> None:
    """Check the archive and every file in it against the pin, then move the
    files into place. Nothing in ml/artifacts changes unless all of it checks."""
    if sha256_bytes(data) != expected["sha256"]:
        raise ReleaseError(f"the download is not the pinned archive (sha256 {sha256_bytes(data)[:12]}..., "
                           f"pinned {expected['sha256'][:12]}...)")
    with tempfile.TemporaryDirectory() as tmp, tarfile.open(fileobj=io.BytesIO(data)) as tar:
        for m in _safe_members(tar):
            body = tar.extractfile(m).read()
            if sha256_bytes(body) != expected["files"][m.name]:
                raise ReleaseError(f"{m.name} in the archive does not match the pin")
            (Path(tmp) / m.name).write_bytes(body)
        art.mkdir(parents=True, exist_ok=True)
        for name in RELEASE_FILES:
            shutil.move(str(Path(tmp) / name), art / name)


def fetch(url: str | None = None, pin: Path = PIN, art: Path = ART) -> dict:
    """Install the pinned archive into `art`, from its published URL or from
    `url`: another URL, or the archive's path on this machine — another
    checkout's ml/release/<archive>.tar, until it has been published. Checked
    against the pin either way, so a local copy is held to the same bar."""
    expected = json.loads(pin.read_text())
    url = url or expected.get("url")
    if not url:
        raise ReleaseError(f"{pin.name} records no URL for {expected['archive']}: publish the archive from "
                           "ml/release/ and run `ml/model_release.py pack --url <where it is>`, or install a "
                           "copy on this machine with `ml/model_release.py fetch --url <path to the .tar>`")
    if "://" not in url:
        url = Path(url).expanduser().resolve().as_uri()
    with urllib.request.urlopen(url, timeout=600) as r:  # noqa: S310  the pin's own URL, checked below
        data = r.read()
    unpack(data, expected, art)
    return expected


def verify(pin: Path = PIN, art: Path = ART) -> list[str]:
    """Files in ml/artifacts that differ from the pin, in words; empty when
    every one matches."""
    expected = json.loads(pin.read_text())
    out = []
    for name, digest in expected["files"].items():
        p = art / name
        if not p.exists():
            out.append(f"{name} is missing")
        elif sha256_file(p) != digest:
            out.append(f"{name} differs from the pinned release")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pack")
    p.add_argument("--url", help="where the archive has been published")
    f = sub.add_parser("fetch")
    f.add_argument("--url", help="download from here instead of the pinned URL, or a path to the archive")
    sub.add_parser("verify")
    args = ap.parse_args()
    try:
        if args.cmd == "pack":
            r = pack(url=args.url)
            print(f"packed {r['model_version']}: ml/release/{r['archive']} ({r['bytes'] / 1e6:.0f} MB), "
                  f"sha256 {r['sha256']}\npinned in {PIN.relative_to(ROOT)}")
        elif args.cmd == "fetch":
            r = fetch(args.url)
            print(f"fetched and checked {r['model_version']} into {ART.relative_to(ROOT)}")
        else:
            bad = verify()
            print("ml/artifacts matches the pinned release" if not bad else "\n".join(bad))
            sys.exit(1 if bad else 0)
    except ReleaseError as exc:
        sys.exit(f"model release: {exc}")


if __name__ == "__main__":
    main()
