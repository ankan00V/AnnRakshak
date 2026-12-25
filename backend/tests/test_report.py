# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The farmer's data report: a document they can read, not a dump.

"Download everything we hold" used to hand back a .json file. A farmer in
Bhandara cannot read JSON, so being answered that way is the same as not being
answered. This renders the same content as a PDF in their own language.

What these tests hold onto: it is a PDF; every script is actually drawn, the
headings included; "everything" means every table that holds something about
the person; what reaches the page is words in their language, not codes; and a
farmer with hundreds of alerts or long messages still gets a document, quickly.
"""

import shutil
import subprocess
import time
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import ForeignKey  # noqa: F401  (the schema walk reads foreign keys)

from app import erasure, report
from app.config import UPLOAD_DIR
from app.db import Base, SessionLocal, engine
from app.i18n import LANGS
from app.models import (Advisory, Alert, Case, Confirmation, Diagnosis, Farm, FarmDevice, FarmerProfile, FollowUp,
                        LabReferral, LiveScan, Notice, Observation, OwnBrowser, Problem, PushSubscription, Season,
                        SensorReading, SmsLog, TrapReading, User, UserSession)

NOTE = "Sold to the trader in Tumsar"
EXPERT_NOTE = "Blast lesions on the flag leaf"
LAB_NOTE = "Bipolaris spores under the microscope"


@pytest.fixture()
def farmer():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    from PIL import Image
    Image.new("RGB", (800, 600), (40, 120, 50)).save(UPLOAD_DIR / "report-leaf.jpg", "JPEG")
    with SessionLocal() as db:
        u = User(role="farmer", name="सुनीता भोयर", phone="+919876500001",
                 email="sunita@example.com", lang="mr")
        db.add(u)
        db.flush()
        db.add(FarmerProfile(user_id=u.id, district="Bhandara", village="Sakoli",
                             taluka="Sakoli", total_land_acres=2.5, consent_at=datetime.now()))
        farm = Farm(user_id=u.id, farmer_name="सुनीता भोयर", crop="rice",
                    sowing_date=date.today() - timedelta(days=60), district="Bhandara",
                    village="Sakoli", lat=21.17, lon=79.65, area_acres=2.5, lang="mr", irrigation="canal")
        db.add(farm)
        db.flush()
        problem = Problem(farm_id=farm.id, target="rice_brown_spot", status="open")
        db.add(problem)
        db.flush()
        db.add(Diagnosis(problem_id=problem.id, image_path="report-leaf.jpg",
                         topk=[{"target": "rice_brown_spot", "confidence": 0.9}],
                         gate_outcome="advise", gate_reason="ABOVE_GATE", confidence=0.9,
                         model_version="test-1", is_stub=False))
        db.add(Season(farm_id=farm.id, season_no=1, crop="rice", sowing_date=date(2025, 6, 20),
                      harvested_on=date(2025, 10, 30), note=NOTE))
        db.add(Observation(problem_id=problem.id, kind="field_note", question="", answer="Spots after rain"))
        db.add(Advisory(problem_id=problem.id, target="rice_brown_spot", source="model"))
        case = Case(problem_id=problem.id, status="resolved", reason="BELOW_GATE")
        db.add(case)
        db.flush()
        db.add(Confirmation(case_id=case.id, problem_id=problem.id, verdict="confirmed",
                            final_label="rice_brown_spot", expert_name="Dr. Kale", notes=EXPERT_NOTE))
        db.add(LabReferral(case_id=case.id, problem_id=problem.id, lab_id="kvk_sakoli", referred_by="Dr. Kale",
                           status="result_recorded", result_label="rice_brown_spot", result_notes=LAB_NOTE))
        db.add(FarmDevice(farm_id=farm.id, label="North corner trap", kind="trap", token_hash="0" * 64,
                          token_prefix="ark_xxxxxxxx", readings=7))
        db.add(FollowUp(problem_id=problem.id, due_on=date.today(), response="improved"))
        db.add(LiveScan(farm_id=farm.id, lat=21.171, lon=79.651, location_source="gps", frames=40,
                        verdict="seen", findings={"seen": [{"target": "rice_blast"}], "possible": []},
                        context={}, problem_ids=[], model_version="test-1"))
        db.add(TrapReading(farm_id=farm.id, target="rice_yellow_stem_borer", trap_type="pheromone", count=12,
                           traps=2, nights=3, recorded_on=date.today()))
        db.add(SensorReading(farm_id=farm.id, on=date.today(), rh_max=92, t_min=22, t_max=31, rain_mm=4))
        db.add(Notice(farm_id=farm.id, rule="thunderstorm", severity="warning", category="safety",
                      dedupe_key="thunderstorm:1", values={"when": datetime.now().strftime("%Y-%m-%dT%H:%M")},
                      valid_until=datetime.now() + timedelta(hours=6), created_at=datetime.now()))
        db.add(SmsLog(farm_id=farm.id, direction="in", kind="answer", number="••••0001", body="1", status="received",
                      at=datetime.now()))
        db.add(PushSubscription(farm_id=farm.id, endpoint="https://fcm.googleapis.com/x", p256dh="k", auth="a"))
        db.add(UserSession(user_id=u.id, token_hash="h" * 64, created_at=datetime.now(),
                           expires_at=datetime.now() + timedelta(days=1), last_seen_at=datetime.now(),
                           user_agent="Mozilla/5.0 (Linux; Android 12)"))
        for i in range(120):   # a farmer who has been with the app a while
            db.add(Alert(farm_id=farm.id, target="rice_brown_spot", trigger="weather",
                         level="high", reason={"en": "x"}, tasks={"en": ["look"]},
                         issued_on=date.today() - timedelta(days=i)))
        db.commit()
        yield db.get(User, u.id)
    (UPLOAD_DIR / "report-leaf.jpg").unlink(missing_ok=True)


def _export(user):
    with SessionLocal() as db:
        return erasure.export_account(db, db.get(User, user.id))


def _text(pdf_bytes: bytes, tmp_path) -> str:
    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext is not installed here")
    src = tmp_path / "r.pdf"
    src.write_bytes(pdf_bytes)
    return subprocess.run(["pdftotext", "-enc", "UTF-8", str(src), "-"], capture_output=True, text=True,
                          check=True).stdout


def test_it_is_a_pdf(farmer):
    out = report.render(_export(farmer), "mr")
    assert out[:5] == b"%PDF-", "the farmer asked for their data, not for a parser's breakfast"
    assert out.endswith(b"%%EOF\n") or b"%%EOF" in out[-32:]


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("style", ["", "B"])
def test_every_word_the_report_says_has_a_font_in_every_language(lang, style):
    """Bold text in the seven scripts that ship only a regular face found no
    font at all, so the title, every heading and every column head came out
    blank in Tamil, Telugu, Bengali, Gujarati, Punjabi, Kannada and Malayalam.
    Each character of every label must be in the primary face of that weight
    or reachable through a fallback."""
    pdf = report._Report(lang)
    primary = pdf.fonts[f"{report.PRIMARY}{style}"]
    blank = {ch for key in report.L for ch in report._t(key, lang)
             if not ch.isspace() and ord(ch) not in primary.cmap and pdf.get_fallback_font(ch, style) is None}
    assert not blank, f"{lang} {style or 'regular'}: drawn as nothing: {''.join(sorted(blank))}"


def test_a_label_never_runs_into_its_value(farmer):
    """A fixed 42 mm label column printed the long Tamil labels over the
    value beside them. The column is sized to the language's longest label;
    beyond a cap, the label wraps inside it."""
    for lang in LANGS:
        pdf = report.build({"account": {"name": "x"}}, lang)
        pdf.set_font(report.PRIMARY, "", 8.5)
        widest = max(pdf.get_string_width(report._t(k, lang)) for k in report.PAIR_LABELS)
        assert pdf.label_w >= min(widest + 3, pdf.usable * 0.42), lang


def test_every_table_that_holds_a_person_is_in_their_copy():
    """The promise is everything we hold. A table that points at a person, a
    field or a problem must be exported, or set aside with a reason, and every
    section exported must be printed."""
    people = {"app_user.id", "farm.id", "problem.id", "case.id"}
    holds = {name for name, t in Base.metadata.tables.items()
             if name == "app_user" or any(fk.target_fullname in people for c in t.columns for fk in c.foreign_keys)}
    unaccounted = holds - set(erasure.EXPORTED) - set(erasure.NOT_EXPORTED)
    assert not unaccounted, f"held about a person, and in nobody's copy: {sorted(unaccounted)}"
    assert set(erasure.EXPORTED.values()) <= set(report.SECTIONS)


def test_the_export_has_every_section_and_the_report_prints_each(farmer):
    data = _export(farmer)
    assert set(data) - {"exported_at"} == set(report.SECTIONS)
    for key in ("seasons", "answers", "advice", "expert_reviews", "followups", "live_walks",
                "trap_readings", "sensor_readings", "weather_notices", "sms", "devices", "sign_ins",
                "laboratory_samples", "field_devices"):
        assert data[key], f"the fixture holds {key}, and the export left it out"
    assert data["seasons"][0]["note"] == NOTE and data["expert_reviews"][0]["notes"] == EXPERT_NOTE
    assert data["live_walks"][0]["location"] == {"lat": 21.171, "lon": 79.651}


def test_a_browser_remembered_as_theirs_is_in_their_copy_without_its_key(farmer):
    """auth.known_device keeps a hash of a browser's cookie and when it was
    first and last used. The dates are about the farmer and go in their copy;
    the hash is a key, and stays out."""
    first, last = datetime(2026, 7, 1, 9, 30), datetime(2026, 11, 2, 18, 5)
    with SessionLocal() as db:
        db.add(OwnBrowser(user_id=farmer.id, token_hash="k" * 64, created_at=first, last_used_at=last))
        db.commit()
    data = _export(farmer)
    remembered = [x for x in data["sign_ins"] if x.get("remembered_browser")]
    assert [(x["started"], x["last_seen"]) for x in remembered] == [(first.isoformat(), last.isoformat())]
    assert "k" * 64 not in str(data)
    assert report.render(data, "mr")[:5] == b"%PDF-"     # a row with no device name still prints


def test_what_reaches_the_page_is_words_not_codes(farmer, tmp_path):
    """'advise / ABOVE_GATE' and 'rice_brown_spot' mean nothing to the person
    holding the paper; nor does 'acres' or 'Sep' in a Marathi copy."""
    text = _text(report.render(_export(farmer), "en"), tmp_path)
    for code in ("ABOVE_GATE", "BELOW_GATE", "rice_brown_spot", "rice_blast", "canal\n"):
        assert code not in text, f"the raw code {code!r} reached the page"
    assert "Brown spot" in text or "brown spot" in text.lower()
    assert NOTE in text and EXPERT_NOTE in text   # their own words, and the expert's
    assert "Gave advice" in text and "Canal" in text
    # Where the sample went by its name, what came back, and the trap in the field.
    assert "Sakoli" in text and "kvk_sakoli" not in text and LAB_NOTE in text
    assert "North corner trap" in text


def test_a_marathi_copy_has_its_title_and_headings(farmer, tmp_path):
    text = _text(report.render(_export(farmer), "mr"), tmp_path)
    assert "AnnRakshak" in text
    assert "acres" not in text and " Sep " not in text


def test_a_tamil_copy_has_its_title_and_headings(farmer, tmp_path):
    """The bug in one line: in Tamil there was no title and no heading."""
    text = _text(report.render(_export(farmer), "ta"), tmp_path)
    for key in ("title", "account", "farms", "photographs", "alerts"):
        word = report._t(key, "ta").split()[0]
        assert word in text, f"the Tamil {key} heading is not on the page"


def test_a_farmer_with_a_hundred_alerts_still_gets_a_document(farmer):
    """Rendered as labelled blocks this was twenty-five pages. Nothing is left
    out to shorten it — the repeating sections are a table instead."""
    out = report.render(_export(farmer), "mr")
    pages = out.count(b"/Type /Page")
    assert 0 < pages <= 14, f"{pages} pages is a ream, not a record"


def test_long_messages_in_a_fallback_script_are_kept_whole_and_quick(farmer):
    """Cutting each cell a character at a time measured the string again on
    every pass: a hundred long Tamil messages took eighteen seconds. They are
    wrapped now, whole."""
    data = _export(farmer)
    data["sms"] = [{"direction": "out", "kind": "warning", "text": "மழைக்குப் பிறகு இலைகளில் புள்ளிகள் " * 12,
                    "status": "sent", "at": datetime.now().isoformat()} for _ in range(100)]
    started = time.monotonic()
    report.render(data, "ta")
    assert time.monotonic() - started < 15


def test_an_empty_account_is_a_short_report_not_a_crash():
    """A farmer who signed up this morning holds almost nothing."""
    out = report.render({"account": {"name": "New"}, "farms": [], "problems": [],
                         "photographs": [], "alerts": [], "sprays": [],
                         "emails_we_sent": []}, "en")
    assert out[:5] == b"%PDF-"
