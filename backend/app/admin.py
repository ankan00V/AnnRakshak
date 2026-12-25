# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""What only the person running the server may do, from the server's own shell.

  python -m app.admin make-supervisor --email dsao.bhandara@maha.gov.in
  python -m app.admin make-supervisor --email ... --districts Bhandara,Gondia --apply
  python -m app.admin close-officer --email ... --apply
  python -m app.admin vapid-key

make-supervisor appoints the first supervisor of a district. Production never
lets an officer's sign-up verify itself (config.EXPERT_AUTO_VERIFY), and only
a verified supervisor covering a district may verify an officer in it
(office.set_verified). On a new database nobody is that supervisor, so without
this every officer sign-up stayed pending for ever and the expert-validation
loop was dead outside the demo. seed.py makes only the demo officer, who by
design never crosses into real farmers' cases.

So the officer signs up the ordinary way, from the login screen, and the
operator who has checked who they are runs this. It is deliberately narrow:

  * an officer's own account, never a farmer's and never a demo account;
  * only for districts that have no supervisor yet. Once one exists, the next
    officer there is verified by that supervisor in the console, where the
    district office can see it happen. This is the bootstrap, not a back door;
  * written into the office's own record (officer_action) with the shell user
    and host that ran it, in the same transaction as the change itself.

Without --apply it shows who would be appointed, and where, and writes nothing.

close-officer closes the account of an officer who has left or asked to be
forgotten: their contact details, post and sign-ins go, their open cases go
back to the queue, and the answers they signed stay as the district's record.
An officer cannot do this from the app, so this is where that request ends.

vapid-key prints a new Web Push signing key in the form VAPID_PRIVATE_KEY wants
in .env. Every container must sign with the same key, or phones subscribed
through one are refused when another sends (config.start_checks asks for it).
"""

from __future__ import annotations

import argparse
import getpass
import socket
import sys

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import erasure, geo, office
from app.models import ExpertProfile, User


class Refused(ValueError):
    """The appointment cannot be made, and the message says why in plain words."""


def official_districts() -> set[str]:
    """The districts the Government publishes, which is what sign-up accepts."""
    return {d["name"] for v in geo.places().values() for d in v["districts"]}


def _officer(db: Session, email: str) -> tuple[User, ExpertProfile]:
    user = db.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))
    if user is None:
        raise Refused(f"no account uses {email}. The officer signs up first, as an officer, from the "
                      "login screen; then run this again.")
    if user.is_demo:
        raise Refused(f"{email} is a demo account. A demo officer never reaches real farmers' cases.")
    profile = db.get(ExpertProfile, user.id)
    if user.role != "expert" or profile is None:
        raise Refused(f"{email} is a farmer's account, not an officer's.")
    return user, profile


def _districts(profile: ExpertProfile, wanted: list[str] | None) -> list[str]:
    districts = sorted(set(wanted if wanted else (profile.districts or [])))
    if not districts:
        raise Refused("no districts are recorded against this officer's post; name them with --districts.")
    unknown = sorted(set(districts) - official_districts())
    if unknown:
        raise Refused("not districts the Government publishes: " + ", ".join(unknown)
                      + ". Use the spelling the sign-up form offers.")
    return districts


def _already_covered(db: Session, user_id: int, districts: list[str]) -> dict[str, str]:
    """District -> the real supervisor who already answers for it."""
    rows = db.execute(
        select(User, ExpertProfile).join(ExpertProfile, ExpertProfile.user_id == User.id)
        .where(ExpertProfile.supervisor.is_(True), ExpertProfile.verified.is_(True),
               User.is_demo.is_(False), User.id != user_id)
    ).all()
    covered: dict[str, str] = {}
    for u, p in rows:
        for d in p.districts or []:
            if d in districts and d not in covered:
                covered[d] = f"{u.name} <{u.email}>"
    return covered


def make_supervisor(db: Session, email: str, districts: list[str] | None = None, *,
                    apply: bool = False, operator: str | None = None) -> dict:
    """Appoint a verified supervisor for districts nobody supervises yet.

    Returns what was (or, without apply, would be) done. Raises Refused."""
    user, profile = _officer(db, email)
    districts = _districts(profile, districts)
    covered = _already_covered(db, user.id, districts)
    if covered:
        who = "; ".join(f"{d}: {s}" for d, s in sorted(covered.items()))
        raise Refused(f"these districts already have a supervisor ({who}). They verify new officers "
                      "from the console, where the district office can see it.")
    plan = {"user_id": user.id, "name": user.name, "email": user.email, "designation": profile.designation,
            "districts": districts, "reporting": profile.reporting_name and
            f"{profile.reporting_name}, {profile.reporting_designation} ({profile.reporting_contact})",
            "was": {"verified": profile.verified, "supervisor": profile.supervisor,
                    "districts": sorted(profile.districts or [])}}
    if not apply:
        return plan | {"applied": False}
    profile.districts, profile.verified, profile.supervisor = districts, True, True
    # Run from a shell, so nobody signed in acted; _officer refuses a demo
    # account, so the line is the real office's.
    office.record(db, actor=None, demo=False, action="appoint_supervisor", subject="officer",
                  subject_id=user.id,
                  detail={"name": user.name, "districts": districts, "via": "python -m app.admin",
                          "operator": operator or _operator(), "was": plan["was"]})
    db.commit()
    return plan | {"applied": True}


def close_officer(db: Session, email: str, *, apply: bool = False, operator: str | None = None) -> dict:
    """Close an officer's account for good. Raises Refused."""
    user, profile = _officer(db, email)
    plan = {"name": user.name, "email": user.email, "designation": profile.designation,
            "districts": sorted(profile.districts or [])}
    if not apply:
        return plan | {"applied": False}
    done = erasure.close_officer(db, user)
    # No name or address in the line: this is what they asked to have removed.
    office.record(db, actor=None, demo=False, action="close_officer", subject="officer", subject_id=user.id,
                  detail={"via": "python -m app.admin", "operator": operator or _operator(),
                          "released": done["cases_released"]})
    db.commit()
    return plan | {"applied": True, "released": done["cases_released"]}


def _operator() -> str:
    try:
        return f"{getpass.getuser()}@{socket.gethostname()}"
    except Exception:  # noqa: BLE001  a container user with no passwd entry
        return f"uid {getattr(__import__('os'), 'getuid', lambda: '?')()}@{socket.gethostname()}"


def vapid_key() -> str:
    """A new P-256 signing key, as one .env line."""
    from py_vapid import Vapid02  # noqa: PLC0415

    v = Vapid02()
    v.generate_keys()
    pem = v.private_pem().decode().strip().replace("\n", "\\n")
    return f'VAPID_PRIVATE_KEY="{pem}"'


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.admin", description=__doc__.split("\n", 1)[0])
    sub = ap.add_subparsers(dest="command", required=True)
    ms = sub.add_parser("make-supervisor", help="appoint the first supervisor of a district")
    ms.add_argument("--email", required=True, help="the officer's sign-in email")
    ms.add_argument("--districts", help="comma-separated; default: the districts on their sign-up form")
    ms.add_argument("--apply", action="store_true", help="write it (default: show it only)")
    co = sub.add_parser("close-officer", help="close an officer's account and remove their details")
    co.add_argument("--email", required=True, help="the officer's sign-in email")
    co.add_argument("--apply", action="store_true", help="do it, for good (default: show it only)")
    sub.add_parser("vapid-key", help="print a new Web Push signing key for .env")
    args = ap.parse_args(argv)

    if args.command == "vapid-key":
        print(vapid_key())
        return 0

    from app.db import SessionLocal  # noqa: PLC0415  only these commands need the database

    if args.command == "close-officer":
        with SessionLocal() as db:
            try:
                done = close_officer(db, args.email, apply=args.apply)
            except Refused as e:
                print(f"Refused: {e}", file=sys.stderr)
                return 1
        print(f"{done['name']} <{done['email']}>, {done['designation']}, {', '.join(done['districts'])}")
        print(f"Closed. Their details are removed; {done['released']} open case(s) went back to the queue."
              if done["applied"] else "Nothing was written. This cannot be undone: re-run with --apply to close it.")
        return 0

    wanted = [d.strip() for d in (args.districts or "").split(",") if d.strip()] or None
    with SessionLocal() as db:
        try:
            done = make_supervisor(db, args.email, wanted, apply=args.apply)
        except Refused as e:
            print(f"Refused: {e}", file=sys.stderr)
            return 1
    print(f"{done['name']} <{done['email']}>, {done['designation']}")
    print(f"  districts: {', '.join(done['districts'])}")
    print(f"  reporting officer: {done['reporting'] or 'not given'}")
    if done["applied"]:
        print("Appointed: verified, and a supervisor for these districts. Recorded in the office's log.")
    else:
        print("Nothing was written. Check the reporting officer above, then re-run with --apply.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
