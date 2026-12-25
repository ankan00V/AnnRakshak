# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Every email, in every language the menu offers.

The summary and the warning used to be checked in Marathi alone, so a language
whose translation was missing, or had lost its {crop}, would have reached its
farmers with nobody told. These build each email the way the watcher does, from
a field and its weather, and read it as the farmer would: no raw key, no empty
placeholder, all three lights there, and short enough for a phone.
"""

import email
import email.policy
import re
from datetime import timedelta

import pytest

from app import mailer, notify
from app.config import OTP_TTL_MINUTES
from app.db import SessionLocal
from app.i18n import LANGS, lookup
from app.kb import get_kb, tr
from app.models import Farm
from tests.test_weather import NOW, bundle, humid, storm, world  # noqa: F401  (fixture)

kb = get_kb()

SCRIPT = {"hi": "\u0900-\u097f", "mr": "\u0900-\u097f", "bn": "\u0980-\u09ff", "ta": "\u0b80-\u0bff",
          "te": "\u0c00-\u0c7f", "kn": "\u0c80-\u0cff", "ml": "\u0d00-\u0d7f", "gu": "\u0a80-\u0aff",
          "pa": "\u0a00-\u0a7f"}
"""The letters each language is written in: a line without any is English."""

WORDS_AT_A_GLANCE = 160
"""The summary is read on a phone, in the field. Past this it is a letter."""


def _sentences(text: str) -> str:
    """The email without its links, whose addresses are nobody's language."""
    return re.sub(r"https?://\S+", "", text)


def _visible(html: str) -> str:
    return re.sub(r"<[^>]+>", " ", html)


def _reads_clean(subject: str, text: str, html: str) -> None:
    for part in (subject, _sentences(text), _visible(html)):
        assert "{" not in part and "}" not in part, f"an unfilled placeholder: {part}"
        assert "None" not in part, part
        raw = re.findall(r"\b[a-z]+_[a-z_]+\b", _sentences(part))
        assert not raw, f"raw keys: {raw}"


def _in_script(line: str, lang: str) -> bool:
    return lang == "en" or bool(re.search(f"[{SCRIPT[lang]}]", line))


def _field(db, lang: str) -> Farm:
    farm = db.get(Farm, 1)
    farm.lang = lang
    db.flush()
    return farm


def test_every_language_in_the_menu_has_its_script_here():
    assert set(SCRIPT) == set(LANGS) - {"en"}


@pytest.mark.parametrize("lang", LANGS)
def test_every_email_line_is_written_in_every_language(lang):
    """A line missing from a language falls back to English without a word."""
    for key, line in mailer.T.items():
        if lang in ("en", "hi", "mr"):
            assert line.get(lang), (key, lang)
        else:
            said = lookup(line["en"], lang)
            assert said, f"{key} shows in English to a {lang} farmer"
            assert set(re.findall(r"\{\w+\}", said)) == set(re.findall(r"\{\w+\}", line["en"])), (key, lang, said)


@pytest.mark.parametrize("lang", LANGS)
def test_the_morning_summary_reads_whole(world, lang):  # noqa: F811
    with SessionLocal() as db:
        farm = _field(db, lang)
        d = notify.digest_data(db, kb, farm, bundle(hour=lambda t, row: (storm(t, row), humid(t, row))), NOW)
        rows = mailer.lights(d, lang)
        subject, text, html = mailer.digest(d, lang)
    _reads_clean(subject, text, html)
    crop = tr(kb.crops["rice"]["names"], lang)
    assert crop in subject and "Sunita" in text and f'lang="{lang}"' in html

    # The storm first, then the three lights: water, spray, pests.
    assert [r[1] for r in rows] == [mailer.t(k, lang) for k in ("weather", "water", "spray", "pests")]
    lines = text.splitlines()
    for _, label, verdict, why in rows:
        assert verdict and f"{label}: {verdict}" in lines
        assert _in_script(label, lang) and _in_script(verdict, lang) and _in_script(why or label, lang), (label, verdict, why)
        assert mailer._e(verdict) in html
    dots = re.findall(r"width:14px;height:14px;border-radius:7px;background:(#\w{6})", html)
    assert dots == [r[0] for r in rows]

    assert len(_sentences(text).split()) < WORDS_AT_A_GLANCE
    # Letters are only spaced out in English: spacing breaks joined Indian letters.
    assert ("letter-spacing:.09em" in html) is (lang == "en")
    assert d["unsubscribe_url"] in text and mailer._e(d["unsubscribe_url"]) in html


@pytest.mark.parametrize("verdict", ["stop_stage", "rain_due", "dry", "hold_rain", "irrigate", "ok"])
@pytest.mark.parametrize("lang", ["en", "hi", "ta"])
def test_every_answer_about_water_has_its_words(world, lang, verdict):  # noqa: F811
    """Each verdict the water balance can give (agromet) has a line and a
    reason: one with no words would stop the whole morning's email."""
    with SessionLocal() as db:
        d = notify.digest_data(db, kb, _field(db, lang), bundle(), NOW)
    d["weather"]["water"] = {"available": True, "verdict": verdict, "deficit": 23.4}
    label, said, why = next(r[1:] for r in mailer.lights(d, lang) if r[1] == mailer.t("water", lang))
    assert _in_script(said, lang) and why and _in_script(why, lang)
    if verdict in ("irrigate", "dry", "rain_due"):
        assert "23" in why
    _reads_clean(*mailer.digest(d, lang))


@pytest.mark.parametrize("lang", LANGS)
def test_a_warning_says_what_to_do_now(world, lang):  # noqa: F811
    with SessionLocal() as db:
        farm = _field(db, lang)
        b = bundle(hour=storm)
        d = notify.digest_data(db, kb, farm, b, NOW)
        warned = [a for a in d["weather"]["advisories"] if a["severity"] == "warning"]
        subject, text, html = mailer.alert(d, warned, lang)
        no_weather = mailer.alert(notify.bare_data(kb, farm), warned, lang)
    assert warned, "the storm in the bundle is a warning"
    for s, body, page in ((subject, text, html), no_weather):
        _reads_clean(s, body, page)
        assert s.startswith("⚠ ") and warned[0]["title"] in s
        assert _in_script(warned[0]["title"], lang)
        assert mailer._e(mailer.t("do_now", lang)) in page
        for step in warned[0]["do"][:3]:
            assert f"-> {step}" in body and mailer._e(step) in page and _in_script(step, lang)
        assert mailer.t("unsubscribe", lang) in body
    # The weather line goes with the weather: a warning still leaves without it.
    cur = d["weather"]["current"]
    now = mailer.t("now_line", lang, temp=mailer._n(cur["temp"]), rh=mailer._n(cur["rh"]), wind=mailer._n(cur["wind"]))
    assert now in text and now not in no_weather[1]


@pytest.mark.parametrize("lang", LANGS)
def test_the_code_and_the_alerts_on_note(world, lang):  # noqa: F811
    for purpose in ("login", "signup", "email"):
        subject, text, html = mailer.otp_message("481902", purpose, OTP_TTL_MINUTES, lang)
        _reads_clean(subject, text, html)
        assert "481902" in subject and "481902" in text and "481902" in html
        assert str(OTP_TTL_MINUTES) in text and _in_script(text, lang)
        assert mailer.t("otp_never", lang) in text
    with SessionLocal() as db:
        d = notify.bare_data(kb, _field(db, lang))
    subject, text, html = mailer.test_message(d, lang)
    _reads_clean(subject, text, html)
    assert _in_script(subject.replace("AnnRakshak", ""), lang) and mailer.t("test_daily", lang) in text


def test_a_name_somebody_typed_cannot_write_the_email(world):  # noqa: F811
    with SessionLocal() as db:
        farm = _field(db, "en")
        farm.farmer_name = "<b>Sunita</b>"
        d = notify.digest_data(db, kb, farm, bundle(), NOW)
    _, _, html = mailer.digest(d, "en")
    assert "<b>Sunita" not in html and "&lt;b&gt;Sunita" in html


def test_the_other_fields_ride_in_one_summary(world):  # noqa: F811
    with SessionLocal() as db:
        first = _field(db, "hi")
        second = Farm(farmer_name="Sunita", crop="cotton", sowing_date=NOW.date() - timedelta(days=60), lang="hi",
                      district="Yavatmal", village="Ner", lat=20.49, lon=77.88, area_acres=2, user_id=first.user_id)
        db.add(second)
        db.flush()
        d = notify.digest_data(db, kb, first, bundle(), NOW)
        d["others"] = [notify.other_field(db, kb, second, bundle(hour=storm), NOW)]
    _, text, html = mailer.digest(d, "hi")
    line = next(x for x in text.splitlines() if "Ner" in x)
    assert tr(kb.crops["cotton"]["names"], "hi") in line and mailer.t("weather", "hi") in line  # its storm, not its water
    assert mailer._e(d["others"][0]["verdict"]) in html


def test_the_message_id_is_at_the_domain_the_email_comes_from(monkeypatch, tmp_path):
    monkeypatch.setattr(mailer, "OUTBOX", tmp_path)
    monkeypatch.setattr(mailer, "EMAIL_FROM", "AnnRakshak <helpdesk@example.org>")
    assert mailer.send("sunita@example.in", "s", "t", "<p>h</p>") == ("outbox", None)
    sent = email.message_from_bytes(next(tmp_path.glob("*.eml")).read_bytes(), policy=email.policy.default)
    assert sent["Message-ID"].endswith("@example.org>")
