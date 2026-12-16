"""What the district office can do: issue an advisory, ask for an inspection,
let an officer in, plan the indent, and see what the model cannot name."""

from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import cache, clock, geo, office, services
from app.db import Base, SessionLocal, engine
from app.kb import get_kb
from app.main import app
from app.models import Alert, ExpertProfile, Farm, OfficerAdvisory, User

SOWN = date.today() - timedelta(days=60)


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(geo, "locate", lambda state, district, village=None: {"lat": 21.17, "lon": 79.65})
    cache._counts.clear()
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        with SessionLocal() as db:
            for district, n in (("Bhandara", 3), ("Gondia", 2)):
                for i in range(n):
                    db.add(Farm(farmer_name=f"{district}{i}", crop="rice", sowing_date=SOWN,
                                district=district, lat=21.17 + i / 100, lon=79.65, area_acres=2.5,
                                is_demo=True))
            db.add(Farm(farmer_name="Cotton", crop="cotton", sowing_date=SOWN, district="Bhandara",
                        lat=21.2, lon=79.7, area_acres=4, is_demo=True))
            db.commit()
        yield c


def _officer(demo=True, name="Dr. Kale"):
    with SessionLocal() as db:
        u = User(role="expert", name=name, email=f"{name.replace(' ', '')}@kvk.test", is_demo=demo)
        db.add(u)
        db.flush()
        db.add(ExpertProfile(user_id=u.id, designation="kvk_scientist", organisation="KVK",
                             employee_id="E1", qualification="msc_agri", experience_years=5,
                             districts=["Bhandara"], crops=["rice"], specialities=["plant_pathology"],
                             languages=["en"], verified=True))
        db.commit()
        return db.get(User, u.id)


def test_preview_says_who_it_reaches_before_anything_is_sent(client):
    officer = _officer()
    with SessionLocal() as db:
        view = office.preview(db, get_kb(), target="rice_brown_spot", crop="rice",
                              districts=["Bhandara"], kind="advisory", note=None,
                              officer=officer.name, demo=True)
        assert view["farms"] == 3 and view["by_district"] == {"Bhandara": 3}
        assert "Brown spot" in view["reason"]["en"] and officer.name in view["reason"]["en"]
        assert view["reason"]["mr"] != view["reason"]["en"]   # every language, before sending
        assert view["tasks"]["en"]                            # and it carries something to check
        assert db.scalar(select(Alert.id)) is None            # nothing was sent


def test_an_advisory_reaches_that_crop_in_those_districts_only(client):
    officer = _officer()
    with SessionLocal() as db:
        out = office.issue(db, get_kb(), target="rice_brown_spot", crop="rice",
                           districts=["Bhandara"], kind="advisory", level="high",
                           note=None, officer=officer, demo=True)
        assert out["sent"] == 3
        alerts = db.scalars(select(Alert)).all()
        farms = {db.get(Farm, a.farm_id) for a in alerts}
        assert {f.district for f in farms} == {"Bhandara"}
        assert {f.crop for f in farms} == {"rice"}
        assert all(a.trigger == "officer" and a.tasks["en"] for a in alerts)


def test_a_registered_officers_note_reaches_the_farmer(client):
    officer = _officer(demo=False, name="Dr. Real")
    with SessionLocal() as db:
        db.add(Farm(farmer_name="Real", crop="rice", sowing_date=SOWN, district="Bhandara",
                    lat=21.17, lon=79.65, area_acres=2, is_demo=False))
        db.commit()
        out = office.issue(db, get_kb(), target="rice_brown_spot", crop="rice", districts=["Bhandara"],
                           kind="advisory", level="high", note="Scouts found it in Sakoli.",
                           officer=officer, demo=False)
        assert out["sent"] == 1
        assert "Scouts found it in Sakoli." in db.scalar(select(Alert)).reason["en"]


def test_issuing_twice_in_a_day_does_not_send_twice(client):
    officer = _officer()
    with SessionLocal() as db:
        kb = get_kb()
        first = office.issue(db, kb, target="rice_brown_spot", crop="rice", districts=[],
                             kind="advisory", level="high", note=None, officer=officer, demo=True)
        second = office.issue(db, kb, target="rice_brown_spot", crop="rice", districts=[],
                              kind="advisory", level="high", note=None, officer=officer, demo=True)
        assert first["sent"] == 5 and second["sent"] == 0 and second["skipped"] == 5


def test_an_inspection_is_worded_as_a_check_not_a_warning(client):
    officer = _officer()
    with SessionLocal() as db:
        office.issue(db, get_kb(), target="rice_brown_spot", crop="rice", districts=["Gondia"],
                     kind="inspection", level="medium", note=None, officer=officer, demo=True)
        alert = db.scalars(select(Alert)).first()
        assert alert.trigger == "inspection"
        assert "checked" in alert.reason["en"]


def test_a_demo_officer_cannot_send_to_a_real_farmer(client):
    officer = _officer()
    with SessionLocal() as db:
        db.add(Farm(farmer_name="Real", crop="rice", sowing_date=SOWN, district="Bhandara",
                    lat=21.17, lon=79.65, area_acres=2, is_demo=False))
        db.commit()
        out = office.issue(db, get_kb(), target="rice_brown_spot", crop="rice", districts=["Bhandara"],
                           kind="advisory", level="high", note=None, officer=officer, demo=True)
        assert out["sent"] == 3  # the real farm is not one of them
        reached = {db.get(Farm, a.farm_id).is_demo for a in db.scalars(select(Alert)).all()}
        assert reached == {True}


def test_the_office_keeps_a_record_of_what_it_sent(client):
    officer = _officer()
    with SessionLocal() as db:
        office.issue(db, get_kb(), target="rice_brown_spot", crop="rice", districts=["Bhandara"],
                     kind="advisory", level="high", note=None, officer=officer, demo=True)
        row = db.scalar(select(OfficerAdvisory))
        assert row.issued_by == officer.id and row.farms == 3 and row.districts == ["Bhandara"]
        assert office.history(db, demo=True)[0]["issued_by"] == officer.name


def test_the_history_says_whether_anyone_acted_on_it(client):
    """An advisory nobody answers is the thing worth seeing."""
    from app.models import Alert
    officer = _officer()
    with SessionLocal() as db:
        office.issue(db, get_kb(), target="rice_brown_spot", crop="rice", districts=["Bhandara"],
                     kind="advisory", level="high", note=None, officer=officer, demo=True)
        alerts = db.scalars(select(Alert).where(Alert.trigger == "officer")).all()
        assert len(alerts) == 3
        alerts[0].outcome = "found"            # one farmer looked and found it
        alerts[1].outcome = "nothing_found"    # one looked and did not
        db.commit()                            # the third never answered

        row = office.history(db, demo=True)[0]
        assert row["farms"] == 3
        assert row["inspected"] == 2 and row["found"] == 1 and row["still_waiting"] == 1


def test_a_problem_with_no_authored_tasks_cannot_be_broadcast(client):
    """Every alert carries something to check; without that it is just noise."""
    officer = _officer()
    kb = get_kb()
    target = next((t for t in kb.targets if not (kb.rules.get(t, {}).get("tasks") or {}).get("en")), None)
    if target is None:
        pytest.skip("every target has tasks authored")
    with SessionLocal() as db:
        with pytest.raises(ValueError):
            office.issue(db, kb, target=target, crop=kb.targets[target]["crop"], districts=[],
                         kind="advisory", level="high", note=None, officer=officer, demo=True)


def test_an_officer_reviews_nothing_until_the_office_says_so(client):
    with SessionLocal() as db:
        u = User(role="expert", name="New Joiner", email="new@kvk.test", is_demo=True)
        db.add(u)
        db.flush()
        db.add(ExpertProfile(user_id=u.id, designation="agriculture_officer", organisation="DAO",
                             employee_id="E9", qualification="bsc_agri", experience_years=2,
                             districts=["Bhandara"], crops=["rice"], specialities=[], languages=["mr"],
                             verified=False))
        db.commit()
        uid = u.id
        assert [o["user_id"] for o in office.pending_officers(db, demo=True)] == [uid]
        # Unverified: the router will not hand them a case.
        assert all(c.user_id != uid for c in services.officers_for(db, "Bhandara", demo=True))
        office.set_verified(db, uid, True)
        assert office.pending_officers(db, demo=True) == []
        # Let in by a script, not a supervisor: still the demo line's record.
        assert [a["action"] for a in office.actions(db, demo=True)] == ["verify_officer"]
        assert office.actions(db, demo=False) == []
        assert any(c.user_id == uid for c in services.officers_for(db, "Bhandara", demo=True))


def test_the_indent_plan_counts_farms_and_acres_and_names_the_lead_time(client):
    officer = _officer()
    with SessionLocal() as db:
        kb = get_kb()
        office.issue(db, kb, target="rice_leaf_folder", crop="rice", districts=[],
                     kind="advisory", level="high", note=None, officer=officer, demo=True)
        rows = office.indent(db, kb, demo=True)
        row = next(r for r in rows if r["target"] == "rice_leaf_folder")
        assert row["farms"] == 5 and row["acres"] == 12.5
        assert sorted(row["districts"]) == ["Bhandara", "Gondia"]
        tricho = [s for s in row["suggested"] if "tricho" in s["input"].lower()]
        if tricho:   # the ICAR repository entry for leaf folder is a Tricho-card
            assert tricho[0]["order_by"] == (date.today() + timedelta(days=45)).isoformat()
        csv_text = office.indent_csv(rows)
        assert "Problem,Crop,Farms" in csv_text and "Rice leaf folder" in csv_text


def test_everything_the_indent_hands_the_screen_is_printable(client):
    """An institute is a record in the knowledge base, not a name — handing the
    object straight to the page blanked the whole console once."""
    officer = _officer()
    with SessionLocal() as db:
        kb = get_kb()
        office.issue(db, kb, target="rice_leaf_folder", crop="rice", districts=[],
                     kind="advisory", level="high", note=None, officer=officer, demo=True)
        for row in office.indent(db, kb, demo=True):
            for s in row["suggested"]:
                assert isinstance(s["input"], str)
                assert s["institute"] is None or isinstance(s["institute"], str)
                assert isinstance(s["quantity"], str)


def test_an_advisory_can_go_only_to_the_farms_already_alerted(client):
    """The blunt instrument is every farm of a crop; this is the sharp one."""
    from app.models import Alert
    officer = _officer()
    with SessionLocal() as db:
        kb = get_kb()
        farms = db.scalars(select(Farm).where(Farm.district == "Bhandara", Farm.crop == "rice")).all()
        db.add(Alert(farm_id=farms[0].id, target="rice_brown_spot", trigger="weather", level="high",
                     reason={"en": "x"}, tasks={"en": ["look"]}, issued_on=date.today()))
        db.commit()

        everyone = office.preview(db, kb, target="rice_brown_spot", crop="rice", districts=["Bhandara"],
                                  kind="advisory", note=None, officer="x", demo=True, audience="all")
        alerted = office.preview(db, kb, target="rice_brown_spot", crop="rice", districts=["Bhandara"],
                                 kind="advisory", note=None, officer="x", demo=True, audience="alerted")
        assert everyone["farms"] == 3 and alerted["farms"] == 1

        out = office.issue(db, kb, target="rice_brown_spot", crop="rice", districts=["Bhandara"],
                           kind="advisory", level="high", note=None, officer=officer, demo=True,
                           audience="alerted")
        assert out["sent"] == 1


def test_an_officer_can_record_what_a_farmer_reported(client):
    """Most farmers ring the office. The answer belongs on the alert either way."""
    from app.models import Alert
    officer = _officer()
    with SessionLocal() as db:
        office.issue(db, get_kb(), target="rice_brown_spot", crop="rice", districts=["Bhandara"],
                     kind="advisory", level="high", note=None, officer=officer, demo=True)
        alert = db.scalars(select(Alert)).first()
        alert.outcome = "found"
        db.commit()
        row = office.history(db, demo=True)[0]
        assert row["inspected"] == 1 and row["found"] == 1 and row["still_waiting"] == 2


def test_trends_say_whether_it_is_getting_worse(client):
    from app.models import Case, Problem
    with SessionLocal() as db:
        farm = db.scalar(select(Farm))
        for days_ago in (1, 2, 10):
            p = Problem(farm_id=farm.id, status="open")
            db.add(p)
            db.flush()
            db.add(Case(problem_id=p.id, status="open", reason="BELOW_FLOOR",
                        created_at=datetime.now() - timedelta(days=days_ago)))
        db.commit()
        t = office.trends(db, demo=True)
    assert len(t["cases"]["series"]) == 14
    assert t["cases"]["this_week"] == 2 and t["cases"]["last_week"] == 1
    assert t["cases"]["change_pct"] == 100


def test_the_weekly_report_is_a_file_the_office_can_file(client):
    with SessionLocal() as db:
        text = office.weekly_report(db, get_kb(), demo=True)
    assert "AnnRakshak — week to" in text
    assert "District,Farms,Open cases" in text
    assert "Bhandara" in text and "Gondia" in text


def test_the_worklist_puts_the_longest_wait_first(client):
    """Cases past the 24-hour mark, oldest first — that is the queue that matters."""
    from app.models import Case, Problem
    with SessionLocal() as db:
        ids = []
        for hours in (3, 40, 70):
            p = Problem(farm_id=1, status="open")
            db.add(p)
            db.flush()
            c = Case(problem_id=p.id, status="open", reason="BELOW_FLOOR",
                     created_at=datetime.now() - timedelta(hours=hours))
            db.add(c)
            db.flush()
            ids.append((hours, c.id))
        db.commit()
        work = office.worklist(db, get_kb(), demo=True)
    assert work["overdue_count"] == 2
    assert [r["id"] for r in work["overdue_cases"]] == [ids[2][1], ids[1][1]]
    assert work["sla_hours"] == 24
    assert len(work["unrouted"]) == 3    # nobody verified covers them yet


def test_an_advisory_is_written_in_every_language_the_app_speaks(client):
    """The one message an officer writes to farmers directly.

    office.py carried its own three-language list, so a Tamil or Bengali
    household was sent English while the rest of the app spoke to them in their
    own language — and the officer previewing it could not even see what would
    arrive."""
    from app.i18n import LANGS

    officer = _officer()
    with SessionLocal() as db:
        view = office.preview(db, get_kb(), target="rice_brown_spot", crop="rice", districts=["Bhandara"],
                              kind="advisory", note="Scouts found it in Sakoli.", officer=officer.name, demo=True)

    assert sorted(view["reason"]) == sorted(LANGS)
    assert sorted(view["tasks"]) == sorted(LANGS)
    english = view["reason"]["en"]
    for lang in LANGS:
        if lang == "en":
            continue
        assert view["reason"][lang] != english, f"{lang} fell back to English"
        assert view["tasks"][lang], f"{lang} has no inspection task"
        # The officer's own note is prefixed by a line of ours; it must be
        # translated too, not left in English in front of Tamil text.
        assert "Officer's note" not in view["reason"][lang], f"{lang} kept the English note label"


def test_a_problem_the_icar_catalogue_misses_still_says_what_to_stock(client):
    """The repository is a curated list and it reaches ten of our forty-eight
    problems, so most rows of the indent were blank — which reads as "nothing
    to stock" rather than "nothing catalogued". The advice ladder already
    carries the biological step, authored and translated and already going to
    farmers; where the catalogue is silent that is what the office is buying."""
    officer = _officer()
    with SessionLocal() as db:
        kb = get_kb()
        for target, crop in (("rice_blast", "rice"), ("rice_leaf_folder", "rice")):
            office.issue(db, kb, target=target, crop=crop, districts=[], kind="advisory",
                         level="high", note=None, officer=officer, demo=True)
        rows = {r["target"]: r for r in office.indent(db, kb, demo=True)}

        blast = rows["rice_blast"]
        assert not blast["suggested"], "no ICAR product is catalogued for blast"
        assert "Pseudomonas" in blast["biological"], blast["biological"]

        # A problem the repository does cover keeps its catalogued entry and
        # does not also carry the ladder line.
        folder = rows["rice_leaf_folder"]
        assert folder["suggested"] and folder["biological"] is None

        # The file an office attaches to an indent carries it too.
        assert "Pseudomonas" in office.indent_csv(list(rows.values()))

        # And it follows the officer's language, like everything else here.
        mr = {r["target"]: r for r in office.indent(db, kb, demo=True, lang="mr")}
        assert mr["rice_blast"]["biological"] != blast["biological"]


def test_a_problem_with_nothing_to_stock_says_nothing_rather_than_guessing(client):
    """Herbicide damage is a disorder: there is no bio-input for it and the
    column should stay empty rather than reach for the nearest sentence."""
    officer = _officer()
    with SessionLocal() as db:
        kb = get_kb()
        office.issue(db, kb, target="cotton_herbicide_damage", crop="cotton", districts=[],
                     kind="advisory", level="high", note=None, officer=officer, demo=True)
        row = next(r for r in office.indent(db, kb, demo=True)
                   if r["target"] == "cotton_herbicide_damage")
        assert not row["suggested"] and row["biological"] is None


def test_a_line_nobody_signed_in_for_must_say_which_side_of_the_demo_line_it_is_on(client):
    """A script's line used to fall to the real side by default, which put the
    demo story's made-up inspections into every real supervisor's log."""
    with SessionLocal() as db:
        with pytest.raises(ValueError):
            office.record(db, actor=None, action="record_inspection", subject="alert", subject_id=1)
        office.record(db, actor=None, demo=True, action="record_inspection", subject="alert", subject_id=1)
        db.commit()
        assert [a["subject_id"] for a in office.actions(db, demo=True)] == [1]
        assert office.actions(db, demo=False) == []


def test_an_officers_line_is_on_their_own_side_of_the_demo_line(client):
    officer = _officer(demo=True)
    with SessionLocal() as db:
        with pytest.raises(ValueError):
            office.record(db, actor=officer, demo=False, action="snooze", subject="case", subject_id=1)
        office.record(db, actor=officer, action="snooze", subject="case", subject_id=1)
        db.commit()
        assert office.actions(db, demo=False) == []
        assert [a["actor"] for a in office.actions(db, demo=True)] == ["Dr. Kale"]


def test_the_indent_never_stocks_what_the_farmers_spray_check_refuses(client):
    """The ICAR catalogue lists Bt NBAIR-BT25 and Metarhizium Ma-35 for maize
    fall armyworm; neither is registered on maize, so the office was buying
    what the farmer's own spray check said not to spray. Every microbial
    pesticide on a row passes the spray check for that crop and problem, or
    is withheld with the reason."""
    from app.engine import labelcheck

    officer = _officer()
    with SessionLocal() as db:
        db.add(Farm(farmer_name="Maize", crop="maize", sowing_date=SOWN, district="Bhandara",
                    lat=21.21, lon=79.71, area_acres=3, is_demo=True))
        db.commit()
        kb = get_kb()
        for target, crop in (("maize_fall_armyworm", "maize"), ("cotton_american_bollworm", "cotton")):
            office.issue(db, kb, target=target, crop=crop, districts=[], kind="advisory",
                         level="high", note=None, officer=officer, demo=True)
        rows = {r["target"]: r for r in office.indent(db, kb, demo=True)}
        for target, row in rows.items():
            for item in row["inputs"]:
                tech = next(t for t in kb.technologies if t["id"] == item["id"])
                verdict = labelcheck.tech_verdict(kb, tech, target)
                assert not (verdict or {}).get("is_veto"), (target, item["short"], verdict["code"])
        faw = rows["maize_fall_armyworm"]
        withheld = {w["input"] for w in faw["withheld"]}
        assert {"Bt NBAIR-BT25", "Metarhizium Ma-35", "SpfrNPV virus"} <= withheld
        assert not {s["input"] for s in faw["suggested"]} & withheld
        assert all("CIB&RC" in w["why"] for w in faw["withheld"])
        # Registered on cotton bollworm, so the same Bt strain family is stocked there.
        assert "Bt NBAIR-BTG4" in {s["input"] for s in rows["cotton_american_bollworm"]["suggested"]}
        mr = {r["target"]: r for r in office.indent(db, kb, demo=True, lang="mr")}
        assert mr["maize_fall_armyworm"]["withheld"][0]["why"] != faw["withheld"][0]["why"]


def test_the_outlook_and_the_referral_never_offer_what_the_spray_check_refuses(client):
    """The indent withheld Bt NBAIR-BT25, Metarhizium Ma-35 and SpfrNPV for
    maize fall armyworm, but the officer's outlook (the screen that says when
    to order) still listed all three with "order ahead", and the expert's
    referral still sent the farmer to them. Every screen that lists ICAR
    products for a problem now asks the register the same question."""
    from app.engine import labelcheck

    officer = _officer(demo=False, name="Dr. Live")
    with SessionLocal() as db:
        db.add(Farm(farmer_name="Maize", crop="maize", sowing_date=SOWN, district="Bhandara",
                    lat=21.21, lon=79.71, area_acres=3, is_demo=False))
        db.commit()
        kb = get_kb()
        office.issue(db, kb, target="maize_fall_armyworm", crop="maize", districts=[], kind="advisory",
                     level="high", note=None, officer=officer, demo=False)
    refused = {"Bt NBAIR-BT25", "Metarhizium Ma-35", "SpfrNPV virus"}

    rows = {r["target"]: r for r in client.get("/api/officials/outlook").json()}
    faw = rows["maize_fall_armyworm"]
    assert not {x["short"] for x in faw["icar_inputs"]} & refused
    assert refused <= {w["input"] for w in faw["icar_withheld"]}
    assert all("CIB&RC" in w["why"] for w in faw["icar_withheld"])
    for row in rows.values():
        for item in row["icar_inputs"]:
            tech = next(t for t in kb.technologies if t["id"] == item["id"])
            assert not (labelcheck.tech_verdict(kb, tech, row["target"]) or {}).get("is_veto"), item["short"]

    referral = services.icar_referral(kb, ["maize_fall_armyworm"], "maize", "en")
    assert not {x["short"] for x in referral} & refused
    assert "Faw_ipm app" in {x["short"] for x in referral}  # not a pesticide: still referred
    # On cotton bollworm the register carries Bt, so the referral keeps it.
    cotton = services.icar_referral(kb, ["cotton_american_bollworm"], "cotton", "en")
    assert "Bt NBAIR-BTG4" in {x["short"] for x in cotton}


def test_every_microbial_pesticide_in_the_icar_catalogue_names_its_problem():
    """The referral's crop-level entries skip the register question because
    they name no problem. That holds only while every catalogued microbial
    pesticide is linked to a target, so it is pinned here."""
    from app.engine import labelcheck

    kb = get_kb()
    for t in kb.technologies:
        if t["type"] == "biocontrol" and (t.get("ingredient") or t.get("pesticide")):
            assert t["targets"], t["id"]
            assert labelcheck.tech_verdict(kb, t, t["targets"][0]) is not None


def test_the_farmers_card_leaves_out_an_icar_product_the_spray_check_would_refuse():
    from app.engine import advisory

    kb = get_kb()
    shorts = {o["short"] for o in advisory.compose(kb, "maize_fall_armyworm", "en")["icar_options"]}
    assert not shorts & {"Bt NBAIR-BT25", "Metarhizium Ma-35", "SpfrNPV virus"}
    assert "Faw_ipm app" in shorts  # not a pesticide: no register applies


def test_an_advisory_reaches_the_open_app_and_the_phone_as_it_is_sent(client, monkeypatch):
    """'Sent to N farms' used to mean N rows in a table: no event for an open
    app, a push at the watcher's next pass, and nothing at all with it off.

    A registered officer, sending to real fields: the shared demo officer
    previews and is refused the send (test_security)."""
    from app import notify
    from app.routers import officials as o

    officer = _officer(demo=False, name="Dr. Real")
    with SessionLocal() as db:
        for farm in db.scalars(select(Farm).where(Farm.district == "Bhandara", Farm.crop == "rice")):
            farm.is_demo = False
        db.commit()
    monkeypatch.setattr(o, "_me", lambda request, db: db.get(User, officer.id))
    monkeypatch.setattr(o, "_within_reach", lambda request, db, asked: asked)
    morning = datetime.combine(date.today(), datetime.min.time()).replace(hour=10)
    monkeypatch.setattr(clock, "now", lambda: morning)
    told = []
    monkeypatch.setattr(notify.broker, "publish", lambda fid, ev: told.append((fid, ev["type"])) or 1)
    r = client.post("/api/officials/advisories",
                    json={"target": "rice_brown_spot", "crop": "rice", "districts": ["Bhandara"]})
    assert r.status_code == 200, r.text
    assert r.json()["sent"] == 3 and r.json()["held_until_morning"] is False
    with SessionLocal() as db:
        alerts = db.scalars(select(Alert)).all()
        assert {a.level for a in alerts} == {"medium"}  # not high unless the officer says so
        assert all(a.notified_at is not None for a in alerts)  # handled on the phone channel now
        assert sorted(told) == sorted((a.farm_id, "alert") for a in alerts)


def test_a_farm_hears_from_the_office_at_most_twice_a_day(client):
    officer = _officer()
    with SessionLocal() as db:
        kb = get_kb()
        sent = [office.issue(db, kb, target=t, crop="rice", districts=["Bhandara"], kind="advisory",
                             level="medium", note=None, officer=officer, demo=True)
                for t in ("rice_brown_spot", "rice_blast", "rice_sheath_blight")]
        assert [s["sent"] for s in sent] == [3, 3, 0] and sent[2]["capped"] == 3
        assert office.MAX_OFFICE_ALERTS_PER_FARM_PER_DAY == 2


def test_the_preview_says_what_each_level_does(client):
    officer = _officer()
    with SessionLocal() as db:
        view = office.preview(db, get_kb(), target="rice_brown_spot", crop="rice", districts=["Bhandara"],
                              kind="advisory", note=None, officer=officer.name, demo=True)
        assert "texted" in view["level_effects"]["high"] and "Not texted" in view["level_effects"]["medium"]
