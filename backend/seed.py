# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Demo farms across Maharashtra's rice, maize, cotton and soybean belts, and
the presenter accounts a live demonstration is given from.

    .venv/bin/python backend/seed.py                  # demo farms, if there are none yet
    .venv/bin/python backend/seed.py --reset          # wipe the database first (a local one only)
    .venv/bin/python backend/seed.py --presenter      # + presenter accounts (see below)
    .venv/bin/python backend/seed.py --season-day 60  # every crop 60 days after sowing (--help: which days)
    .venv/bin/python backend/seed.py --check          # is every demo and presenter field growing?
    .venv/bin/python backend/seed.py --code presenter-rice@annrakshak.test   # the last code sent there

Two kinds of account come out of this, and they are kept apart on purpose.

The demo line (is_demo) is what "Try the demo" opens: four shared fields, one
per crop, and the demo officer who reviews their cases. A demo is read-only.
Krishi and Darpan greet it and send the visitor to register. It is for looking
around, and it ends when the tab closes.

The presenter accounts (--presenter) are ordinary accounts, verified and
signed in with an emailed code like anyone else's: one farmer per crop, and a
verified supervisor officer for their districts, and an ordinary officer beside
them, to show what a post does not allow. A demonstration is given from
these, because only a real account can do what is being demonstrated: photograph
a leaf, answer the Doubt Doctor, walk the field live, check a bottle, ask Krishi,
confirm a case and warn the neighbours. Codes go to <name>+presenter-<crop>@...
when --presenter-email gives an address, and to the email outbox otherwise
(DATA_DIR/outbox, read with --code). Production refuses to seed them.

--reset and --presenter only run against a database on this machine: a SQLite
file, or a server on the loopback. A .env that points ANNRAKSHAK_DB_URL at the
shared cloud database would otherwise have them wipe it, or put a made-up
supervisor among the real officers (refuse_shared_database).

Sowing dates are counted back from today, not written down. A date fixed in
June had every field past its season by December, and a field past its season
is 'dormant': no risk alerts, no spread warnings, and not counted as growing.
Each crop is put where its story is (rice flowering, cotton flowering with the
bollworm about), and the run ends by checking that every field it made is
still growing.

Every field also has two or three neighbours of the same crop within 2 km,
on its own side of the line. A confirmed case warns the farms of that crop
within SPREAD_RADIUS_KM; with nobody nearby, "N nearby farms warned" could
only ever read 0. The demo neighbours belong to a demo account nobody signs in
to, so the demo farmer's own list stays the four shared fields.

Diagnoses, cases, confirmations and alerts come from running the real flows
(backend/demo_story.py) — nothing on the officials' dashboard is written here.
"""

from __future__ import annotations

import argparse
import email
import re
import sys
from datetime import date, timedelta
from email import policy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.engine import URL  # noqa: E402

from app import clock
from app import config, services  # noqa: E402
from app.config import SPREAD_RADIUS_KM  # noqa: E402
from app.db import SUPERVISOR_DESIGNATIONS, Base, SessionLocal, engine, init_db  # noqa: E402
from app.services import haversine_km  # noqa: E402
from app.kb import get_kb  # noqa: E402
from app.models import ExpertProfile, Farm, FarmerProfile, User  # noqa: E402

# (name, lang, crop, variety, district, village, lat, lon, acres, soil)
#
# One shared demo field per crop, in the district that crop is actually grown
# in. The demo used to carry twenty — eight rice farms, six maize — which made
# the farmer's own first screen a list to read rather than a choice to make.
FARMS = [
    ("Sunita Bhoyar", "mr", "rice", "Sakoli-8", "Bhandara", "Pahela", 21.170, 79.650, 2.5, "clay loam"),
    ("Dnyaneshwar Jadhav", "mr", "maize", "hybrid", "Chhatrapati Sambhajinagar", "Karmad", 19.880, 75.340, 3.0, "black"),
    ("Vijay Thakre", "mr", "cotton", "Bt hybrid", "Yavatmal", "Lohara", 20.390, 78.120, 5.0, "black"),
    ("Balaji Shinde", "mr", "soybean", "JS 335", "Latur", "Chincholi", 18.400, 76.560, 4.0, "medium black"),
]

# The presenter fields: same crops and districts, another village, so the two
# lines are never mistaken for each other on a map.
PRESENTER_FARMS = [
    ("Asha Meshram", "mr", "rice", "Sakoli-8", "Bhandara", "Sakoli", 21.083, 79.983, 2.0, "clay loam"),
    ("Ganesh Pawar", "mr", "maize", "hybrid", "Chhatrapati Sambhajinagar", "Sillod", 20.300, 75.650, 3.0, "black"),
    ("Rekha Rathod", "mr", "cotton", "Bt hybrid", "Yavatmal", "Ner", 20.490, 77.880, 4.0, "black"),
    ("Sachin Kale", "mr", "soybean", "JS 335", "Latur", "Ausa", 18.250, 76.500, 3.5, "medium black"),
]

#: Days after sowing each crop is at on the day it is seeded: where its part of
#: the story is. Rice flowering (blast weather matters most now), maize at
#: tasselling, cotton flowering with pink bollworm about, soybean flowering.
#: Every one is well short of its crop's last stage (kb/crops.json), so the
#: field is growing for weeks after a seed, not days.
SEASON_DAY = {"rice": 78, "maize": 50, "cotton": 90, "soybean": 50}

#: Where the neighbours sit, as (degrees north, degrees east, days sown after
#: the field they surround). 0.01° of latitude is 1.1 km; every offset here
#: lands 1.3-1.7 km away, inside 2 km and well inside SPREAD_RADIUS_KM.
NEIGHBOUR_OFFSETS = [(0.011, 0.006, -4), (-0.008, 0.012, 3), (0.004, -0.015, -9)]
NEIGHBOUR_KM = 2.0

NEIGHBOUR_NAMES = {
    "rice": ["Prakash Hatwar", "Shobha Kapgate", "Nilesh Brahmankar"],
    "maize": ["Kailas Gore", "Manisha Wagh", "Santosh Dhage"],
    "cotton": ["Pundlik Chavan", "Lata Gawande", "Rajesh Ade"],
    "soybean": ["Mahadev Kamble", "Sangita Mane", "Vitthal Biradar"],
}
PRESENTER_NEIGHBOUR_NAMES = {
    "rice": ["Dilip Bisen", "Kavita Lanjewar", "Moreshwar Katre"],
    "maize": ["Bhagwan Shelke", "Sunanda Kakde", "Amol Tayde"],
    "cotton": ["Ramesh Jadhao", "Vandana Pawar", "Suresh Ingle"],
    "soybean": ["Shivaji Jadhav", "Rukmini Gaikwad", "Bharat Suryavanshi"],
}

PRESENTER_DOMAIN = "annrakshak.test"
"""A reserved name (RFC 2606): nothing is ever delivered there, so without
--presenter-email the codes can only be read from the email outbox."""

PRESENTER_TAG = "presenter-"
"""In the local part of every presenter address, which is how --check finds
them again without a column of its own."""

PRESENTER_OFFICE = {
    "department": "kvk",
    "office_address": "Krishi Vigyan Kendra, Sakoli Road",
    "block": "Sakoli",
    "state": "Maharashtra",
    "pincode": "441802",
    # No phone, and contacts only at the reserved domain: this record sits
    # among real officers', and a made-up number or a gov.in-looking address
    # could be somebody's, and would be dialled or written to.
    "office_phone": None,
    "joined_service_on": date(2015, 7, 1),
    "posted_since": date(2021, 6, 1),
    "reporting_name": "District Superintending Agriculture Officer",
    "reporting_designation": "District Superintending Agriculture Officer",
    "reporting_contact": f"{PRESENTER_TAG}dsao@{PRESENTER_DOMAIN}",
}
PRESENTER_EMPLOYEE_ID = "PRESENTER-001"
"""Plainly not a service number, where a real officer's list shows it."""

PRESENTER_ASSISTANT = {
    "designation": "agri_assistant", "organisation": "Agriculture Department, Bhandara",
    "employee_id": "PRESENTER-002", "qualification": "bsc_agri", "experience_years": 4,
    "districts": ["Bhandara"], "crops": ["maize", "soybean"], "specialities": ["agronomy"],
    "languages": ["mr", "hi"],
}
"""The ordinary officer: verified, and not a supervisor, so the console shows
what a post does not allow (no Officers tab, no moving another desk's cases).

Their district is the rice presenter's but rice is not their crop, and every
other presenter field is in another district. Cases are ranked by district,
then crop (app.engine.assign), so what a presenter farmer sends on stage still
lands with the supervisor presenter, and not here."""


# --------------------------------------------------------------------------
# Dates
# --------------------------------------------------------------------------

def sowing_for(crop: str, today: date, season_day: int | None) -> date:
    """The sowing date that puts this crop `season_day` days in today."""
    return today - timedelta(days=SEASON_DAY[crop] if season_day is None else season_day)


def season_day_range(kb) -> tuple[int, int]:
    """The --season-day values that leave every field, neighbours included,
    sown and short of its crop's last stage.

    The neighbours are what bound it, not the field they surround: one is sown
    up to 3 days after it and another up to 9 days before (NEIGHBOUR_OFFSETS).
    Checked against the anchor alone, --season-day 1 sowed a neighbour two days
    in the future, and 100 put six neighbours at maturity, with nothing left to
    protect."""
    later = max(0, *(days for _, _, days in NEIGHBOUR_OFFSETS))
    earlier = -min(0, *(days for _, _, days in NEIGHBOUR_OFFSETS))
    last_stage = min(kb.crops[c]["stages"][-1]["das"][0] for c in SEASON_DAY)
    # The latest neighbour at least a day in; the earliest a day short of the last stage.
    return later + 1, last_stage - 1 - earlier


# --------------------------------------------------------------------------
# Accounts and fields
# --------------------------------------------------------------------------

def presenter_address(base: str | None, who: str) -> str:
    """Where a presenter account's sign-in codes go.

    With an address of your own, plus-addressing sends every presenter's code to
    that one inbox (you+presenter-rice@gmail.com). Without one they go to a
    reserved domain and are read from the outbox."""
    if not base:
        return f"{PRESENTER_TAG}{who}@{PRESENTER_DOMAIN}"
    local, _, domain = base.strip().partition("@")
    if not local or "." not in domain:
        raise SystemExit(f"--presenter-email needs a full address, not {base!r}")
    return f"{local.split('+')[0]}+{PRESENTER_TAG}{who}@{domain}".lower()


def _farm(row, *, sown: date, is_demo: bool, user: User | None) -> Farm:
    name, lang, crop, variety, district, village, lat, lon, acres, soil = row
    return Farm(farmer_name=name, lang=lang, crop=crop, variety=variety, sowing_date=sown, date_basis="sown",
                state="Maharashtra", district=district, village=village, lat=lat, lon=lon,
                area_acres=acres, soil=soil, is_demo=is_demo, user_id=user.id if user else None,
                email=user.email if user else None, location_source="gps")


def seed_neighbours(db, anchors: list[Farm], names: dict[str, list[str]], owner: User) -> list[Farm]:
    """Two or three fields of the same crop within 2 km of each anchor.

    They belong to `owner`, an account nobody signs in to: a neighbour is
    somebody's field, not another showcase. On the demo line that is also what
    keeps them off the demo farmer's own list, which shows the shared fields."""
    out = []
    for anchor in anchors:
        for (dlat, dlon, days), name in zip(NEIGHBOUR_OFFSETS, names[anchor.crop], strict=True):
            f = Farm(farmer_name=name, lang=anchor.lang, crop=anchor.crop, variety=anchor.variety,
                     sowing_date=anchor.sowing_date + timedelta(days=days), date_basis="sown",
                     state=anchor.state, district=anchor.district, village=anchor.village,
                     lat=round(anchor.lat + dlat, 4), lon=round(anchor.lon + dlon, 4),
                     area_acres=round(anchor.area_acres * 0.6 + 0.5, 1), soil=anchor.soil,
                     is_demo=anchor.is_demo, user_id=owner.id, location_source="gps")
            db.add(f)
            out.append(f)
    db.flush()
    return out


def _owner_of_neighbours(db, *, is_demo: bool, address: str | None) -> User:
    """The account the neighbouring fields hang from. No phone; on the demo
    line no address either, so there is no way to sign in to it at all."""
    u = User(role="farmer", name="Neighbouring farmers", email=address, lang="mr", is_demo=is_demo)
    db.add(u)
    db.flush()
    db.add(FarmerProfile(user_id=u.id, state="Maharashtra", district=FARMS[0][4], consent_at=clock.now()))
    return u


def seed_officers(db, districts: list[str]) -> int:
    """One demo officer, covering the demo districts.

    A real district office staffs five to a district and the queue hands the
    next case to the freest of them; that rule lives in the engine
    (app.engine.assign) and applies to every officer who signs up for real. It
    does not need to be acted out in the demo. Sixty-five seeded names only
    made the roster a page to scroll and put other people's names on the cases
    a visitor opened.
    """
    u = User(role="expert", name="Dr. Kale", email="officer.demo@krishi.test", lang="mr", is_demo=True)
    db.add(u)
    db.flush()
    db.add(ExpertProfile(
        user_id=u.id, designation="kvk_scientist", organisation=f"KVK {sorted(districts)[0]}",
        employee_id="MH-DEMO-001", qualification="phd", experience_years=14,
        districts=sorted(districts), crops=["rice", "maize", "cotton", "soybean"],
        specialities=["plant_pathology", "entomology"], languages=["mr", "hi", "en"],
        verified=True,
        # The rank follows the post, exactly as it does for a real sign-up.
        supervisor="kvk_scientist" in SUPERVISOR_DESIGNATIONS))
    return 1


def seed_demo(db, today: date, season_day: int | None) -> list[Farm]:
    """The shared demo fields, their neighbours and the demo officer."""
    anchors = [_farm(row, sown=sowing_for(row[2], today, season_day), is_demo=True, user=None) for row in FARMS]
    db.add_all(anchors)
    db.flush()
    neighbours = seed_neighbours(db, anchors, NEIGHBOUR_NAMES, _owner_of_neighbours(db, is_demo=True, address=None))
    seed_officers(db, sorted({f[4] for f in FARMS}))
    return anchors + neighbours


def seed_presenters(db, today: date, season_day: int | None, base_email: str | None) -> list[dict]:
    """A farmer per crop, a supervisor for their districts and an ordinary
    officer beside them: verified accounts that sign in with an emailed code like anyone's.

    Idempotent: an account already there is left exactly as it is, so running
    this again on the morning of a demonstration does not undo the rehearsal."""
    made = []
    for row in PRESENTER_FARMS:
        name, lang, crop, _, district, village, lat, lon, acres, _ = row
        address = presenter_address(base_email, crop)
        if db.scalar(select(User.id).where(User.email == address)):
            continue
        user = User(role="farmer", name=name, email=address, lang=lang, email_pref="off", sms_pref="off")
        db.add(user)
        db.flush()
        db.add(FarmerProfile(user_id=user.id, state="Maharashtra", district=district, village=village,
                             total_land_acres=acres + 1.0, consent_at=clock.now()))
        farm = _farm(row, sown=sowing_for(crop, today, season_day), is_demo=False, user=user)
        db.add(farm)
        db.flush()
        owner = db.scalar(select(User).where(User.email == presenter_address(base_email, "neighbours"))) \
            or _owner_of_neighbours(db, is_demo=False, address=presenter_address(base_email, "neighbours"))
        seed_neighbours(db, [farm], PRESENTER_NEIGHBOUR_NAMES, owner)
        made.append({"role": "farmer", "crop": crop, "name": name, "email": address})

    address = presenter_address(base_email, "officer")
    if not db.scalar(select(User.id).where(User.email == address)):
        u = User(role="expert", name="Dr. Priya Deshmukh", email=address, lang="en", email_pref="off")
        db.add(u)
        db.flush()
        db.add(ExpertProfile(
            user_id=u.id, designation="kvk_scientist", organisation="KVK Sakoli, Bhandara",
            employee_id=PRESENTER_EMPLOYEE_ID, qualification="phd", experience_years=12,
            districts=sorted({r[4] for r in PRESENTER_FARMS}), crops=["rice", "maize", "cotton", "soybean"],
            specialities=["plant_pathology", "entomology"], languages=["mr", "hi", "en"],
            verified=True, declared_at=clock.now(),
            # A presenter is shown routing a backlog and verifying a colleague,
            # which a supervisor does. The post carries the rank, as it does for
            # anyone (app.db.SUPERVISOR_DESIGNATIONS).
            supervisor="kvk_scientist" in SUPERVISOR_DESIGNATIONS,
            **PRESENTER_OFFICE))
        made.append({"role": "expert", "crop": "all four", "name": "Dr. Priya Deshmukh", "email": address})

    address = presenter_address(base_email, "assistant")
    if not db.scalar(select(User.id).where(User.email == address)):
        u = User(role="expert", name="Nitin Borkar", email=address, lang="mr", email_pref="off")
        db.add(u)
        db.flush()
        db.add(ExpertProfile(
            user_id=u.id, verified=True, declared_at=clock.now(),
            supervisor=PRESENTER_ASSISTANT["designation"] in SUPERVISOR_DESIGNATIONS,
            **PRESENTER_ASSISTANT, **(PRESENTER_OFFICE | {
                "department": "state_agri", "office_address": "Taluka Agriculture Office, Sakoli"})))
        made.append({"role": "expert", "crop": "ordinary", "name": "Nitin Borkar", "email": address})
    db.flush()
    return made


# --------------------------------------------------------------------------
# Checks
# --------------------------------------------------------------------------

def showcase_farms(db) -> list[Farm]:
    """Every field a demonstration leans on: the demo line, and every field
    owned by a presenter account (their neighbours included)."""
    owners = select(User.id).where(User.email.like(f"%{PRESENTER_TAG}%"))
    return list(db.scalars(select(Farm).where(Farm.is_demo.is_(True) | Farm.user_id.in_(owners))
                           .order_by(Farm.id)).all())


def not_growing(db, kb, farms: list[Farm], today: date) -> list[str]:
    """The fields that would stand idle in a demonstration: past their season
    (dormant), harvested, or with no same-crop neighbour to warn.

    Read the same way the app reads it (services.season_end_on), so what this
    passes is what the farmer's screen and the district totals will say."""
    problems = []
    for f in farms:
        if f.sowing_date > today:
            # The app reads a field sown in the future as at its first stage,
            # so nothing else here would notice it.
            problems.append(f"#{f.id} {f.farmer_name} ({f.crop}, {f.district}) is sown in the future: {f.sowing_date}")
            continue
        if f.status != "growing" or today > services.season_end_on(kb, f, today):
            problems.append(f"#{f.id} {f.farmer_name} ({f.crop}, {f.district}) is not growing: "
                            f"sown {f.sowing_date}, season ends {services.season_end_on(kb, f, today)}")
            continue
        stage, das = kb.stage_of(f, today)
        if stage == kb.crops[f.crop]["stages"][-1]["key"]:
            problems.append(f"#{f.id} {f.farmer_name} ({f.crop}) is at {stage} ({das} days): nothing left to protect")
    by_line: dict[tuple[bool, str], list[Farm]] = {}
    for f in farms:
        by_line.setdefault((f.is_demo, f.crop), []).append(f)
    for f in farms:
        if f.user_id is not None and f.is_demo:
            continue  # a demo neighbour: it is the one being warned, not the one warning
        near = [g for g in by_line[(f.is_demo, f.crop)]
                if g.id != f.id and haversine_km(f.lat, f.lon, g.lat, g.lon) <= min(NEIGHBOUR_KM, SPREAD_RADIUS_KM)]
        if f.user_id is None or _is_presenter_field(db, f):
            if len(near) < 2:
                problems.append(f"#{f.id} {f.farmer_name} ({f.crop}) has {len(near)} same-crop neighbour(s) "
                                f"within {NEIGHBOUR_KM:g} km; a confirmed case there would warn almost nobody")
    return problems


def _is_presenter_field(db, farm: Farm) -> bool:
    owner = db.get(User, farm.user_id) if farm.user_id else None
    return bool(owner and owner.email and PRESENTER_TAG in owner.email and "neighbours" not in owner.email)


def check(db, kb, today: date) -> int:
    farms = showcase_farms(db)
    problems = not_growing(db, kb, farms, today)
    if not farms:
        print("no demo or presenter fields in this database")
        return 1
    for p in problems:
        print(f"  NOT READY  {p}")
    print(f"{len(farms) - len({p.split()[0] for p in problems})}/{len(farms)} demo and presenter fields "
          f"growing with neighbours on {today}" + ("" if not problems else
                                                     " — reseed with --reset (and --season-day) to fix"))
    return 1 if problems else 0


# --------------------------------------------------------------------------
# The sign-in code, for a laptop with no mail server
# --------------------------------------------------------------------------

def last_code(address: str) -> str | None:
    """The newest sign-in code the outbox holds for this address.

    On a laptop with no mail server every email is written to DATA_DIR/outbox
    instead of being sent (config.EMAIL_BACKEND). A presenter signs in exactly
    as a farmer would — asks for a code on the sign-in screen — and reads the
    code here instead of from an inbox."""
    from app.mailer import OUTBOX  # noqa: PLC0415

    if not OUTBOX.exists():
        return None
    for path in sorted(OUTBOX.glob("*.eml"), key=lambda p: p.stat().st_mtime, reverse=True):
        msg = email.message_from_bytes(path.read_bytes(), policy=policy.default)
        if (msg["To"] or "").strip().lower() != address.strip().lower():
            continue
        found = re.search(rf"\b(\d{{{config.OTP_DIGITS}}})\b", msg["Subject"] or "")
        if found:
            return found.group(1)
    return None


# --------------------------------------------------------------------------
# Which database this may wipe
# --------------------------------------------------------------------------

LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def database_host(url: URL) -> str:
    """The database a URL names, said without its password: what a person
    has to recognise before agreeing to change it."""
    if url.get_backend_name() == "sqlite":
        return f"the sqlite file {url.database}" if url.database not in (None, "", ":memory:") else "sqlite in memory"
    return f"{url.host or 'an unnamed host'}{f':{url.port}' if url.port else ''}/{url.database or '?'}"


def is_local(url: URL) -> bool:
    """A database on this machine: a SQLite file, or a server on the loopback
    (the throwaway Postgres the test suite and CI run against)."""
    return url.get_backend_name() == "sqlite" or (url.host or "").lower() in LOCAL_HOSTS


def refuse_shared_database(args: argparse.Namespace, url: URL) -> None:
    """Stop --reset and --presenter before they touch a database that is not
    this machine's own, unless the person running it names that database's host.

    config.PROD alone cannot tell. It reads ANNRAKSHAK_ENV, and a laptop whose
    .env points ANNRAKSHAK_DB_URL at the shared cloud database and says nothing
    about the environment is "not production" while holding every real
    farmer's record. --reset drops every table there. --presenter writes a
    verified supervisor and sixteen fields onto the real line, where routing
    would hand real farmers' cases to an officer nobody is, and the district
    totals would count fields nobody sowed. Where the database is decides it.
    Typing its host (--on-shared-database HOST) is the way through for somebody
    who really means it: a stray .env cannot type it for them."""
    if args.presenter and config.PROD:
        raise SystemExit("presenter accounts are for a demonstration machine, not production")
    asked = [s for s, on in (("--reset", args.reset), ("--presenter", args.presenter)) if on]
    if not asked or is_local(url):
        return
    if (args.on_shared_database or "").strip().lower() == (url.host or "").lower() != "":
        print(f"{' and '.join(asked)} on {database_host(url)}, as --on-shared-database says")
        return
    # With no host in the URL the server is wherever the driver's defaults
    # say, which is nothing a person can name, so there is no way through.
    through = (f"or, if that really is the database to change, say so: --on-shared-database {url.host}"
               if url.host else "or put the server's host in ANNRAKSHAK_DB_URL, so it can be named")
    raise SystemExit(
        f"{' and '.join(asked)} would change {database_host(url)}, which is not a database on this machine "
        "(ANNRAKSHAK_DB_URL, from .env or the shell).\nGive the demonstration a database of its own, "
        f"for example:\n  export ANNRAKSHAK_DB_URL=sqlite:///$PWD/backend/.data/demo.db\n{through}")


# --------------------------------------------------------------------------

def parse(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--reset", action="store_true", help="drop every table first (a local database only)")
    ap.add_argument("--presenter", action="store_true",
                    help="add the presenter accounts (a local database only, never production)")
    ap.add_argument("--presenter-email", help="send presenter codes to this inbox, plus-addressed per account")
    lo, hi = season_day_range(get_kb())
    ap.add_argument("--season-day", type=int,
                    help=f"days after sowing for every crop, instead of each crop's own ({lo} to {hi})")
    ap.add_argument("--check", action="store_true", help="only check that every demo and presenter field is growing")
    ap.add_argument("--code", metavar="EMAIL", help="print the last sign-in code the outbox holds for EMAIL")
    ap.add_argument("--on-shared-database", metavar="HOST",
                    help="let --reset or --presenter change a database that is not on this machine, named by host")
    # Every switch is ours: a typo such as --season_day 60 must stop the run,
    # not reseed with the defaults and report success.
    args = ap.parse_args(argv)
    if args.season_day is not None and not lo <= args.season_day <= hi:
        ap.error(f"--season-day must be between {lo} and {hi}: outside that a neighbouring field "
                 "is sown in the future or has reached maturity")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse(sys.argv[1:] if argv is None else argv)
    today = clock.today()
    if args.code:
        code = last_code(args.code)
        print(code or f"no code for {args.code} in the outbox — ask for one on the sign-in screen first")
        return 0 if code else 1
    kb = get_kb()
    if args.check:
        init_db()
        with SessionLocal() as db:
            return check(db, kb, today)
    refuse_shared_database(args, engine.url)
    if args.reset:
        Base.metadata.drop_all(bind=engine)
    init_db()
    with SessionLocal() as db:
        if db.scalar(select(func.count(Farm.id)).where(Farm.is_demo.is_(True))):
            print("demo farms already present; use --reset to start over")
        else:
            farms = seed_demo(db, today, args.season_day)
            print(f"seeded {len(FARMS)} demo farms, {len(farms) - len(FARMS)} neighbours and 1 officer "
                  f"across {len({f[4] for f in FARMS})} districts into {database_host(engine.url)}")
        if args.presenter:
            made = seed_presenters(db, today, args.season_day, args.presenter_email)
            for m in made:
                print(f"  presenter {m['role']:6s} {m['crop']:9s} {m['name']:20s} {m['email']}")
            if made:
                where = ("that inbox" if args.presenter_email or config.EMAIL_BACKEND != "outbox"
                         else f"the outbox — read it with: seed.py --code {made[0]['email']}")
                print(f"sign in on the sign-in screen with the address above; the code goes to {where}")
            else:
                print("presenter accounts already present; left as they are")
        db.commit()
        return check(db, kb, today)


if __name__ == "__main__":
    sys.exit(main())
