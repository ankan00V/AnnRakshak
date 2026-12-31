# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

import os
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

# Point the app at a throwaway data dir BEFORE app.config is imported.
_tmp = tempfile.mkdtemp(prefix="annrakshak-test-")
os.environ["ANNRAKSHAK_DATA_DIR"] = _tmp
# Erasing an account deletes its photographs' training copies, found by
# diagnosis id. Test ids start at 1 like the real ones, so left pointing at
# data/processed this suite would delete real exported photos.
os.environ["ANNRAKSHAK_CONFIRMED_DIR"] = str(Path(_tmp) / "confirmed")
# Hermetic: never call the paid Sarvam API from tests (load_dotenv does not
# override an already-set variable, so an empty value wins over .env).
os.environ["SARVAM_API_KEY"] = ""
os.environ["SARVAM_API_KEYS"] = ""
os.environ["BHASHINI_INFERENCE_KEY"] = ""  # same for Bhashini: tests never call the platform
# Deterministic stub scenarios, even when a trained model sits in ml/artifacts.
os.environ["ANNRAKSHAK_VISION"] = "stub"
# Krishi's matcher and its fallbacks are what the tests pin down; the model that
# reads messy questions is a network call and would make them flaky and slow.
#
# This switch was ANNRAKSHAK_NIM when the model was NVIDIA's. The provider
# changed to Groq and the setting became ANNRAKSHAK_LLM; this line did not,
# so for a while the suite was calling the live API on every run of Krishi and
# Darpan — slow, rate-limited, and flaky in a way that moved from file to file.
# The keys are blanked too, so a stray read cannot reach the network either.
os.environ["ANNRAKSHAK_LLM"] = "off"
os.environ["GROQ_API_KEY"] = ""
os.environ["GROQ_API_KEYS"] = ""
# The sign-in widget is a call to Cloudflare. Blank keys take the box off, so
# the suite neither reaches the network nor has to carry a token through every
# sign-up; the tests that pin the check down set it themselves.
os.environ["TURNSTILE_SITEKEY"] = ""
os.environ["TURNSTILE_SECRET"] = ""
# No background watcher, no real weather key, no real email in tests.
os.environ["ANNRAKSHAK_WATCH"] = "off"
os.environ["OPENWEATHER_API_KEY"] = ""
os.environ["AGRO_API_KEY"] = ""
os.environ["EMAIL_BACKEND"] = "outbox"
os.environ["SMTP_HOST"] = ""
os.environ["REDIS_URL"] = ""  # in-process fallbacks; never the shared Redis
# A person checks a random sample of the model's own advice. Random has no
# place in a test that counts cases: off here, and the tests that pin the
# sample down make the draw certain themselves.
os.environ["ANNRAKSHAK_AI_AUDIT_RATE"] = "0"
os.environ["ANNRAKSHAK_AI_AUDIT_RATE_UNPROVEN"] = "0"
os.environ["ANNRAKSHAK_AUTH"] = "off"  # the older flow tests; tests/test_auth.py switches it on
# Tests never touch the cloud database or Redis from .env.
#
# SQLite by default, because it is fast and needs nothing installed. But it
# does not enforce a VARCHAR length and Postgres does, which is how a column
# two characters too narrow passed every test here and then lost a day of
# photo diagnoses in production. Set ANNRAKSHAK_TEST_DB_URL to run the same
# suite against a real Postgres; CI does, so that class of bug fails here.
#
# The suite drops every table it finds, so the override is only honoured for a
# database that is plainly disposable: on this machine, or named for testing.
# The production database is none of those and cannot be reached this way.
_requested = os.environ.get("ANNRAKSHAK_TEST_DB_URL", "").strip()
if _requested:
    _parts = urlsplit(_requested)
    _host = (_parts.hostname or "").lower()
    _dbname = _parts.path.lstrip("/").lower()
    _disposable = (_requested.startswith("sqlite")
                   or _host in ("localhost", "127.0.0.1", "::1", "postgres", "db")
                   or "test" in _dbname)
    if not _disposable:
        raise SystemExit(
            f"ANNRAKSHAK_TEST_DB_URL points at {_host or 'an unnamed host'}/{_dbname or '?'}, which does not "
            "look like a throwaway database. This suite drops every table. Use a local Postgres, or a "
            "database whose name contains 'test'.")
    os.environ["ANNRAKSHAK_DB_URL"] = _requested
else:
    os.environ["ANNRAKSHAK_DB_URL"] = f"sqlite:///{Path(_tmp) / 'test.db'}"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

import offline  # noqa: E402


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "offline_ok: the test means to exercise what the app does when the network is down")


@pytest.fixture(autouse=True)
def _no_internet(request, monkeypatch):
    """Every test runs with Open-Meteo answered from tests/offline.py and every
    other outside host refused. A test that reached for one fails at teardown
    with the host named, even when the app swallowed the error, unless it is
    marked as a test of the offline path."""
    offline.install(monkeypatch)
    offline.attempts.clear()
    yield
    tried = sorted(set(offline.attempts))
    offline.attempts.clear()
    if tried and request.node.get_closest_marker("offline_ok") is None:
        pytest.fail(f"this test tried to reach the internet: {', '.join(tried)}. Answer it in "
                    "tests/offline.py, monkeypatch the call, or mark the test @pytest.mark.offline_ok.",
                    pytrace=False)


@pytest.fixture(autouse=True)
def _the_minute_does_not_turn_mid_test(monkeypatch):
    """A rate limit counts by the clock's own minute or hour, so a test whose
    requests fell on both sides of the turn saw one let through that it
    expected refused, about once in a few hundred runs. Within one test a
    window lasts its whole length from the first thing counted in it; a test
    that moves the clock past that still gets a new one."""
    import time

    from app import cache

    began: dict[tuple[str, int], float] = {}

    def bucket(key: str, window_s: int) -> str:
        now = time.time()
        if not 0 <= now - began.get((key, window_s), -window_s) < window_s:
            began[key, window_s] = now
        return f"{cache.NS}rl:{key}:{int(began[key, window_s] // window_s)}"

    monkeypatch.setattr(cache, "_bucket", bucket)


@pytest.fixture(autouse=True)
def _desk_news_in_line(monkeypatch):
    """An officer is told about a case on a thread of its own once the
    assignment commits (app.desk). In tests it is sent in line, so nothing is
    still writing when the next test drops the tables."""
    from app import desk

    monkeypatch.setattr(desk, "_spawn", desk.deliver)


@pytest.fixture(autouse=True)
def _alert_delivery_in_line(monkeypatch):
    """The same for the outbreak alerts an expert's verdict raises next door
    (notify.deliver_after_commit): in line, so no thread outlives its test."""
    from app import notify

    monkeypatch.setattr(notify, "_spawn", notify.deliver_in_background)


if _requested and not _requested.startswith("sqlite") and _host not in ("localhost", "127.0.0.1", "::1"):
    @pytest.fixture(autouse=True)
    def _seed_may_reset_the_test_database(monkeypatch):
        """seed.py resets only a database on this machine. A test database on
        another host (a compose service called `db`, say) has passed the
        disposable check above, so the seed tests may reset it too."""
        import seed  # noqa: PLC0415

        monkeypatch.setattr(seed, "LOCAL_HOSTS", (*seed.LOCAL_HOSTS, _host))
