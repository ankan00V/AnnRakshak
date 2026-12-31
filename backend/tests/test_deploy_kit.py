# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The deploy kit: what docker compose up actually puts in front of farmers.

It shipped as the API, Postgres and Redis and nothing else. No HTTPS, so no
camera, no Secure cookie and no phone alerts for anyone outside localhost; no
backup of the database or the photographs behind every case; logs that grew
until the disk was full; and no ceiling on any container, so one heavy
diagnosis could starve the database beside it. These tests read the files the
operator runs, and run the backup script itself against a stand-in pg_dump.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
SERVICES = COMPOSE["services"]
CADDYFILE = (ROOT / "deploy" / "Caddyfile").read_text()
BACKUP_SH = ROOT / "deploy" / "backup.sh"


# --- compose ----------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(SERVICES))
def test_every_container_has_a_capped_log_and_a_ceiling(name):
    svc = SERVICES[name]
    opts = svc["logging"]["options"]
    assert svc["logging"]["driver"] == "json-file" and opts["max-size"] and int(opts["max-file"]) <= 10
    limits = svc["deploy"]["resources"]["limits"]
    assert limits["cpus"] and limits["memory"]


def test_https_is_in_front_and_the_api_is_reachable_only_through_it():
    proxy, api = SERVICES["proxy"], SERVICES["api"]
    assert proxy["image"].startswith("caddy:")
    assert any(str(p).startswith("443:443") for p in proxy["ports"])
    assert "./deploy/Caddyfile:/etc/caddy/Caddyfile:ro" in proxy["volumes"]
    # Trusting X-Forwarded-For is safe only while nothing but the proxy can
    # reach the API: a published port lets a caller write the header itself.
    assert "ports" not in api
    # One proxy unless .env says more. A bare "1" here outranked .env and
    # silently threw away the count an operator behind a balancer set.
    assert api["environment"]["ANNRAKSHAK_TRUST_PROXY"] == "${ANNRAKSHAK_TRUST_PROXY:-1}"


def test_a_load_balancer_in_front_of_caddy_can_be_trusted_from_env():
    """Caddy keeps an X-Forwarded-For only from a proxy it trusts; from anyone
    else it writes the address it saw. Behind a balancer that address is the
    balancer's, every farmer shared one per-IP limit, and raising the app's
    hop count could not undo it. The ranges come from .env, through compose."""
    assert "trusted_proxies static {$SITE_TRUSTED_PROXIES:127.0.0.1/32}" in CADDYFILE
    assert SERVICES["proxy"]["environment"]["SITE_TRUSTED_PROXIES"] == "${SITE_TRUSTED_PROXIES:-127.0.0.1/32}"
    template = (ROOT / ".env.example").read_text()
    assert "# SITE_TRUSTED_PROXIES=" in template and "# ANNRAKSHAK_TRUST_PROXY=2" in template


def test_two_trusted_proxies_find_the_farmer_behind_a_balancer_and_caddy():
    """What the two settings together produce. The caller writes anything; the
    balancer appends the farmer; Caddy, trusting it, appends the balancer."""
    from app.limits import forwarded_for  # noqa: PLC0415

    assert forwarded_for("6.6.6.6, 203.0.113.7, 10.0.0.5", 2) == "203.0.113.7"
    # Caddy not told to trust the balancer: only the balancer is left to see.
    assert forwarded_for("10.0.0.5", 2) == "10.0.0.5"


def test_the_proxy_streams_alerts_and_the_live_walk_instead_of_buffering_them():
    assert "reverse_proxy api:8010" in CADDYFILE
    assert "flush_interval -1" in CADDYFILE
    assert "Strict-Transport-Security" in CADDYFILE
    assert "{$SITE_ADDRESS}" in CADDYFILE
    # The app's own numbers stay on the compose network.
    assert "respond /metrics 404" in CADDYFILE
    # The app compresses its own responses and never the event stream.
    assert not any(line.strip().startswith("encode") for line in CADDYFILE.splitlines())
    # read_body is a deadline on the whole request, streamed answer included:
    # it cut an HTTP/1.1 phone's alert stream every time it ran out.
    assert not any(line.strip().startswith("read_body") for line in CADDYFILE.splitlines())
    assert "max_size 20MB" in CADDYFILE


def _blocks(text: str) -> dict[str, list[str]]:
    """The Caddyfile's lines by the block they are in ("site/reverse_proxy ...")."""
    out: dict[str, list[str]] = {}
    path: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line == "}":
            path.pop()
            continue
        out.setdefault("/".join(path), []).append(line)
        if line.endswith("{"):
            path.append(line.removesuffix("{").strip() or "global")
    assert path == []
    return out


def test_the_proxy_never_writes_down_an_address_or_a_header():
    """Its access log held both as they came: the SMS callback's secret (in the
    path, or in X-Annrakshak-Secret) and every unsubscribe token."""
    blocks = _blocks(CADDYFILE)
    assert not any(line.split()[0] == "log" for line in blocks["{$SITE_ADDRESS}"]), "an access log is back"
    # What is left is Caddy's own errors, which quote the request.
    assert "log {" in blocks["global"]
    assert set(blocks["global/log/format filter/fields"]) == {"request>uri delete", "request>headers delete"}


def test_a_body_has_a_deadline_at_the_proxy_and_a_stream_does_not():
    from app import bodylimit  # noqa: PLC0415

    blocks = _blocks(CADDYFILE)
    site = blocks["{$SITE_ADDRESS}"]
    (matcher,) = [line for line in site if line.startswith("@sends_a_body")]
    # The alert stream is a GET, and so is a WebSocket (CONNECT over HTTP/2).
    assert matcher.split()[1:3] == ["not", "method"] and {"GET", "CONNECT"} <= set(matcher.split()[3:])
    # The rate makes it a deadline: without one it starts again with every byte.
    assert blocks["{$SITE_ADDRESS}/timeouts @sends_a_body"] == ["read_timeout 10m 1000000000"]
    assert blocks["{$SITE_ADDRESS}/request_body"] == ["max_size 20MB"]   # no deadline on everything
    assert bodylimit.UPLOAD_SECONDS == 600


def test_the_map_tile_server_reaches_the_built_app():
    args = SERVICES["api"]["build"]["args"]
    assert "VITE_MAP_TILE_URL" in args and "VITE_MAP_TILE_ATTRIBUTION" in args
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert 'ARG VITE_MAP_TILE_URL=""' in dockerfile
    assert dockerfile.index("ARG VITE_MAP_TILE_URL") < dockerfile.index("npm run build")


def test_the_image_takes_the_server_s_code_and_nothing_else_from_backend():
    """`COPY backend/ backend/` took whatever a working checkout had lying in
    backend/: the server's log (phone numbers, emails, an SMS callback secret
    written before the redaction), translation-review exports, notes. The CI
    image job plants those and looks; this keeps the Dockerfile honest where
    there is no Docker to build with."""
    dockerfile = (ROOT / "Dockerfile").read_text()
    copies = [line.split()[-2] for line in dockerfile.splitlines()
              if line.startswith("COPY") and "--from=" not in line and " backend/" in line]
    assert sorted(copies) == ["backend/app/", "backend/kb/", "backend/requirements.txt"]
    # What the server reads from disk at run time is all inside those two.
    config = (ROOT / "backend" / "app" / "config.py").read_text()
    assert 'KB_DIR = BACKEND_DIR / "kb"' in config


@pytest.mark.parametrize("pattern", ["**/*.log", "backend/reviews", "**/*.md", "!**/README.md",
                                     "**/.DS_Store", "**/.pytest_cache", "**/.ruff_cache",
                                     "backend/.data", "**/.data", "**/.certs", ".env", ".env.*"])
def test_the_build_context_leaves_out_what_gitignore_keeps_off_the_repository(pattern):
    """Belt and braces for the line above, and for the frontend stage, which
    still copies frontend/ whole."""
    ignored = [line.strip() for line in (ROOT / ".dockerignore").read_text().splitlines()]
    assert pattern in ignored


def test_redis_is_waited_for_and_has_a_ceiling_that_spares_the_lease():
    cache = SERVICES["cache"]
    cmd = cache["command"]
    assert cmd[cmd.index("--maxmemory-policy") + 1] == "volatile-lru"
    assert SERVICES["api"]["depends_on"]["cache"]["condition"] == "service_healthy"


def test_the_backup_runs_on_the_database_s_own_image_and_reaches_the_photographs():
    backup = SERVICES["backup"]
    assert backup["image"] == SERVICES["db"]["image"], "pg_dump must match the server's major version"
    assert "./deploy/backup.sh:/backup.sh:ro" in backup["volumes"]
    assert "annrakshak-data:/data" in backup["volumes"]
    assert any(v.endswith(":/backups") for v in backup["volumes"])
    assert "last-success" in " ".join(backup["healthcheck"]["test"])


def test_the_env_template_carries_what_production_refuses_to_start_without():
    template = (ROOT / ".env.example").read_text()
    for name in ("SITE_ADDRESS", "POSTGRES_PASSWORD", "ANNRAKSHAK_PUBLIC_URL", "TURNSTILE_SITEKEY",
                 "TURNSTILE_SECRET", "VAPID_PRIVATE_KEY", "SMTP_HOST", "VITE_MAP_TILE_URL",
                 "BACKUP_KEEP_DAYS"):
        assert f"{name}=" in template, name


# --- the backup script ---------------------------------------------------------

@pytest.fixture()
def kit(tmp_path):
    """A stand-in pg_dump on PATH, a photographs folder and an empty backup dir."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "pg_dump"
    fake.write_text('#!/bin/sh\n'
                    'for a in "$@"; do case "$a" in --file=*) f="${a#--file=}";; esac; done\n'
                    'if [ -n "${FAIL_DUMP:-}" ]; then echo half > "$f"; exit 1; fi\n'
                    'echo "PGDMP stand-in" > "$f"\n')
    fake.chmod(0o755)
    photos, backups = tmp_path / "uploads", tmp_path / "backups"
    photos.mkdir()
    for name in ("a.jpg", "b.jpg"):
        (photos / name).write_bytes(name.encode() * 100)

    def run(*args, **env):
        e = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "BACKUP_DIR": str(backups),
             "PHOTO_DIR": str(photos), **env}
        return subprocess.run(["sh", str(BACKUP_SH), *args], env=e, capture_output=True, text=True, timeout=60)

    return run, photos, backups


def _nights(backups: Path) -> list[Path]:
    return sorted((backups / "photos").iterdir())


def test_a_night_saves_the_database_and_every_photograph(kit):
    run, photos, backups = kit
    r = run("once")
    assert r.returncode == 0, r.stderr
    dumps = list((backups / "db").glob("annrakshak-*.dump"))
    assert len(dumps) == 1 and dumps[0].read_text().startswith("PGDMP")
    assert not list((backups / "db").glob("*.part"))
    (night,) = _nights(backups)
    assert sorted(p.name for p in night.iterdir()) == ["a.jpg", "b.jpg"]
    assert (night / "a.jpg").read_bytes() == (photos / "a.jpg").read_bytes()
    assert (backups / "last-success").exists()


def test_no_other_account_on_the_machine_can_read_a_backup(kit):
    """Dumps and photographs were written with whatever the shell's default was,
    0644 in 0755 folders: every farmer's phone number, readable by any login."""
    run, photos, backups = kit
    (photos / "2026").mkdir()
    (photos / "2026" / "c.jpg").write_bytes(b"c")
    for d in (backups, backups / "db", backups / "photos"):     # left open by the version before
        d.mkdir(mode=0o755)
        d.chmod(0o755)
    assert run("once").returncode == 0
    (night,) = _nights(backups)
    for d in (backups, backups / "db", backups / "photos", night, night / "2026"):
        assert d.stat().st_mode & 0o777 == 0o700, d
    (dump,) = (backups / "db").glob("*.dump")
    for f in (dump, backups / "last-success"):
        assert f.stat().st_mode & 0o077 == 0, f


def test_the_next_night_links_what_it_already_has_and_leaves_out_an_erased_photograph(kit):
    run, photos, backups = kit
    assert run("once").returncode == 0
    (night,) = _nights(backups)
    earlier = night.rename(night.parent / "20000101")  # as if it were last night
    (photos / "b.jpg").unlink()  # the farmer erased their account
    (photos / "c.jpg").write_bytes(b"new today")

    assert run("once").returncode == 0
    today = _nights(backups)[-1]
    assert today != earlier
    assert sorted(p.name for p in today.iterdir()) == ["a.jpg", "c.jpg"]
    # The same photograph, not a second copy of it.
    assert (today / "a.jpg").stat().st_ino == (earlier / "a.jpg").stat().st_ino
    # Still in last night's copy, until that night is pruned.
    assert (earlier / "b.jpg").exists()


def test_nights_older_than_the_retention_are_pruned_and_with_them_an_erased_farmer(kit):
    run, _, backups = kit
    assert run("once").returncode == 0
    (night,) = _nights(backups)
    old = night.rename(night.parent / "20000101")
    (dump,) = list((backups / "db").glob("*.dump"))
    old_dump = dump.rename(dump.parent / "annrakshak-20000101-023000.dump")
    month_ago = time.time() - 30 * 86400
    os.utime(old, (month_ago, month_ago))
    os.utime(old_dump, (month_ago, month_ago))

    assert run("once", BACKUP_KEEP_DAYS="14").returncode == 0
    assert not old.exists() and not old_dump.exists()
    assert len(_nights(backups)) == 1 and len(list((backups / "db").glob("*.dump"))) == 1


def test_a_failed_dump_is_never_stamped_a_success(kit):
    run, _, backups = kit
    r = run("once", FAIL_DUMP="1")
    assert r.returncode != 0
    assert not (backups / "last-success").exists()
    assert not list((backups / "db").glob("*")), "a half-written dump was left looking like a backup"


def test_a_night_s_photographs_can_be_put_back(kit):
    run, photos, _ = kit
    assert run("once").returncode == 0
    day = time.strftime("%Y%m%d")
    for p in photos.iterdir():
        p.unlink()
    r = run("restore-photos", day)
    assert r.returncode == 0, r.stderr
    assert sorted(p.name for p in photos.iterdir()) == ["a.jpg", "b.jpg"]
    assert run("restore-photos", "19990101").returncode != 0
