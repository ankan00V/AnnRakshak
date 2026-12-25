# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""What must be true before this faces a farmer.

`config.start_checks` is the whole of the difference between a laptop and
production: a laptop logs the list and carries on, a process that says it is
production refuses to start on it. That makes the list itself the security
boundary, so each item is worth a test — a check quietly dropped would never
show up as a failure anywhere else.
"""

from __future__ import annotations

import pytest

from app import config


@pytest.fixture()
def safe(monkeypatch):
    """A configuration with nothing wrong with it, to vary one thing at a time."""
    monkeypatch.setattr(config, "DEMO_LOGIN", False)
    monkeypatch.setattr(config, "EXPERT_AUTO_VERIFY", False)
    monkeypatch.setattr(config, "COOKIE_SECURE", True)
    monkeypatch.setattr(config, "DB_URL", "postgresql+psycopg://user@host/annrakshak")
    monkeypatch.setattr(config, "PUBLIC_APP_URL", "https://annrakshak.in")
    monkeypatch.setattr(config, "EMAIL_BACKEND", "ses")
    monkeypatch.setattr(config, "TURNSTILE_SECRET", "0xAREALSECRETFROMCLOUDFLARE")
    monkeypatch.setattr(config, "REDIS_URL", "redis://cache:6379/0")
    monkeypatch.setattr(config, "VAPID_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\\n...")
    monkeypatch.setattr(config, "AUTH_ENFORCE", True)
    monkeypatch.setattr(config, "TRUST_PROXY_SET", True)
    return monkeypatch


def test_a_sound_configuration_has_nothing_to_say(safe):
    assert config.start_checks() == []


@pytest.mark.parametrize("attr,value,expect", [
    ("DEMO_LOGIN", True, "DEMO_LOGIN"),
    ("EXPERT_AUTO_VERIFY", True, "EXPERT_AUTO_VERIFY"),
    ("COOKIE_SECURE", False, "COOKIE_SECURE"),
    ("DB_URL", "sqlite:///./annrakshak.db", "SQLite"),
    ("PUBLIC_APP_URL", "http://localhost:5173", "PUBLIC_URL"),
    ("EMAIL_BACKEND", "outbox", "EMAIL_BACKEND"),
    ("REDIS_URL", None, "REDIS_URL"),
    ("REDIS_URL", "", "REDIS_URL"),
    ("VAPID_PRIVATE_KEY", None, "VAPID_PRIVATE_KEY"),
    # The switch the oldest tests use to skip signing in: in front of farmers
    # it opens every farm, case and photograph to anyone (F52).
    ("AUTH_ENFORCE", False, "ANNRAKSHAK_AUTH"),
    # Behind the TLS proxy production needs, an unset count makes every
    # per-IP limit one bucket for the whole state (F11).
    ("TRUST_PROXY_SET", False, "TRUST_PROXY"),
])
def test_each_setting_is_caught_on_its_own(safe, attr, value, expect):
    safe.setattr(config, attr, value)
    problems = config.start_checks()
    assert len(problems) == 1
    assert expect in problems[0]


@pytest.mark.parametrize("secret", sorted(config.TURNSTILE_TEST_SECRETS))
def test_every_cloudflare_test_secret_is_refused(safe, secret):
    """Not just the one that always passes.

    "Always fails" and "already spent" are no better: the answer was decided
    before the request arrived, so the box is theatre either way — and one of
    them locks every real person out instead of letting every script in.
    """
    safe.setattr(config, "TURNSTILE_SECRET", secret)
    problems = config.start_checks()
    assert len(problems) == 1
    assert "TURNSTILE_SECRET" in problems[0]


def test_a_real_turnstile_secret_passes(safe):
    safe.setattr(config, "TURNSTILE_SECRET", "0x4AAAAAAABsomethingrealfromthedashboard")
    assert config.start_checks() == []


def test_turnstile_switched_off_entirely_is_not_flagged(safe):
    """An empty secret takes the box away, which is a decision, not an accident.

    The failure this check is about is the opposite: a box that is shown, is
    answered, goes to Cloudflare and comes back a tick, and refuses nobody.
    """
    safe.setattr(config, "TURNSTILE_SECRET", "")
    assert config.start_checks() == []


def test_the_default_shipped_in_the_repository_is_one_of_the_refused_keys():
    """A deploy that forgets the variable has to be caught, not let through.

    The default lives in the source rather than the environment, so this reads
    it from there — the running process may have been handed a real key.
    """
    import ast
    import pathlib

    source = pathlib.Path(config.__file__).read_text()
    tree = ast.parse(source)
    default = next(
        node.value.args[1].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and getattr(node.targets[0], "id", None) == "TURNSTILE_SECRET"
    )

    assert default in config.TURNSTILE_TEST_SECRETS


# --- the photo model ---------------------------------------------------------
# A fresh clone or a wrong mount used to start on the labelled stub, with
# nothing but /health to say so. The model is part of the start checks now.

import asyncio  # noqa: E402
import json  # noqa: E402

from app import main  # noqa: E402
from app.engine import vision  # noqa: E402


@pytest.fixture()
def real_model_expected(monkeypatch, tmp_path):
    """No ANNRAKSHAK_VISION=stub, and an empty artifacts folder."""
    cached = (vision._why_no_model, vision._loaded)
    monkeypatch.delenv("ANNRAKSHAK_VISION", raising=False)
    monkeypatch.setattr(vision, "ARTIFACTS", tmp_path)
    for f in cached:
        f.cache_clear()
    yield tmp_path
    for f in cached:
        f.cache_clear()


def test_the_stub_on_purpose_is_not_a_problem(monkeypatch):
    monkeypatch.setenv("ANNRAKSHAK_VISION", "stub")
    assert vision.model_problems() == []


def test_no_weights_is_named_with_the_way_to_get_them(real_model_expected):
    problems = vision.model_problems()
    assert len(problems) == 1
    assert "model_release.py fetch" in problems[0] and "ANNRAKSHAK_VISION=stub" in problems[0]


def test_a_smoke_run_checkpoint_is_not_a_model(real_model_expected):
    (real_model_expected / "model.pt").write_bytes(b"")
    (real_model_expected / "meta.json").write_text(json.dumps({"quick": True}))
    assert "quick=true" in vision.model_problems()[0]


def test_a_model_with_a_missing_screen_is_named(monkeypatch, real_model_expected):
    class Loaded:
        problems = ["other_plants.json or other_plants_bank.npy is missing: run ml/fit_photo_checks.py"]

    monkeypatch.setattr(vision, "_why_no_model", lambda: None)
    monkeypatch.setattr(vision, "_load_model", lambda: Loaded())
    assert vision.model_problems() == [f"photo model: {Loaded.problems[0]}"]


def test_weights_that_fail_their_checksum_are_named(monkeypatch, real_model_expected):
    from app.engine.model import ArtifactMismatch

    def corrupt():
        raise ArtifactMismatch("model.pt is not the file its record names")

    monkeypatch.setattr(vision, "_why_no_model", lambda: None)
    monkeypatch.setattr(vision, "_load_model", corrupt)
    assert "failed to load" in vision.model_problems()[0]
    assert vision.model_status()["is_stub"]  # and nothing pretends otherwise


def test_weights_that_fail_their_checksum_send_photos_to_an_expert_not_a_500(monkeypatch, real_model_expected):
    """Off production the server still starts, and every photo used to raise
    the mismatch again — a 500, after hashing 80 MB of weights once more. The
    failure is remembered and each photo is refused to an expert instead: not
    the stub, which stands in only when chosen on purpose."""
    from app.engine import gate
    from app.engine.model import ArtifactMismatch
    from app.kb import get_kb
    from tests.photos import jpeg, leaf

    loads = []

    def corrupt():
        loads.append(1)
        raise ArtifactMismatch("model.pt is not the file its record names")

    (real_model_expected / "meta.json").write_text(json.dumps({"model_version": "m-7"}))
    monkeypatch.setattr(vision, "_why_no_model", lambda: None)
    monkeypatch.setattr(vision, "_load_model", corrupt)
    kb = get_kb()
    for seed in (1, 2, 3):
        topk = vision.classify(jpeg(leaf(seed)), "rice")
        assert topk.out_of_scope and topk.oos_reason == "PHOTO_CHECKS_MISSING"
        assert not topk.is_stub and topk.model_version == "m-7" and topk.predictions == []
        d = gate.decide(topk, farm_crop="rice", tier_of=lambda t: kb.targets.get(t, {}).get("tier"),
                        has_advisory=lambda t: t in kb.advisories, cue_for=kb.cue_for)
        assert (d.outcome, d.reason) == ("escalate", "PHOTO_CHECKS_MISSING")
    assert len(loads) == 1  # tried once, not once per photo


def test_production_refuses_to_start_without_its_photo_model(safe, real_model_expected):
    safe.setattr(main, "PROD", True)

    async def start():
        async with main.lifespan(main.app):
            pass

    with pytest.raises(RuntimeError, match="photo model|model_release"):
        asyncio.run(start())


@pytest.mark.parametrize("email_from, public_url, subject", [
    ("AnnRakshak <helpdesk@example.org>", "https://app.example.org", "mailto:helpdesk@example.org"),
    ("alerts@farm.example.in", "http://localhost:5173", "mailto:alerts@farm.example.in"),
    # No mail server, or a name kept for tests: nobody reads mail there.
    ("AnnRakshak <alerts@localhost>", "https://app.example.org", "https://app.example.org"),
    ("AnnRakshak <demo@annrakshak.test>", "https://app.example.org", "https://app.example.org"),
    ("AnnRakshak <alerts@localhost>", "http://localhost:5173", "mailto:alerts@localhost"),
    ("AnnRakshak <alerts@localhost>", "https://example.org/farm", "mailto:alerts@localhost"),
    ("", "http://localhost:5173", "mailto:alerts@localhost"),
])
def test_push_services_are_given_a_contact_that_answers(email_from, public_url, subject):
    """They were given an address at a domain nobody had registered. What they
    get now is also a form the signing library takes: refused there, no phone
    is notified of anything."""
    from py_vapid import Vapid02

    assert config.push_subject(email_from, public_url) == subject
    key = Vapid02()
    key.generate_keys()
    assert key.sign({"sub": subject, "aud": "https://fcm.googleapis.com"})


def test_no_default_contact_is_at_a_domain_we_do_not_have():
    for said in (config.VAPID_SUBJECT, config.GEOCODER_CONTACT):
        assert "annrakshak.in" not in said
