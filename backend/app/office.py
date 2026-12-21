"""What the district office does, as opposed to what it looks at.

Maharashtra has run pest surveillance this way since 2009-10 (CROPSAP, with
NCIPM): scouts sample fixed plots, the data is fed in, and then an officer
**issues a location-specific advisory** that reaches registered farmers. The
dashboard had the looking and not the doing; this module is the doing.

Four levers:

  * issue an advisory — tell every farm of one crop in chosen districts what is
    building and what to check, in their own language;
  * ask for an inspection — the same machinery, worded as a check rather than a
    warning, for a block a scout should walk;
  * verify an officer — until the district office says so, a sign-up reviews
    nothing and is handed no cases;
  * plan the indent — what to stock, from what is building, with the lead time
    an ICAR bio-input actually needs.

An advisory reaches farmers, so nothing here invents agronomy: the wording is
the knowledge base's own, the officer adds a note in their words, and every
issue is recorded against the name that issued it.
"""

from __future__ import annotations

import csv
import io
import math
from collections import Counter
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.kb import KB, tr, trl
from app.models import (
    Advisory,
    Alert,
    Case,
    Confirmation,
    ExpertProfile,
    Farm,
    OfficerAction,
    OfficerAdvisory,
    Problem,
    User,
)

# The headline an officer's advisory carries. It read "{officer} … reports
# {name} building in {district}", and the translation memory took "building"
# for the noun: a house. Every machine-translated language told farmers about
# a leaf-folder building in Bhandara. A verb that cannot be read as a thing,
# the instruction before anything long, and one district — the farmer's own —
# rather than every district the officer covers, which ran to 500 characters
# and pushed "check your field" out of the notification.
ADVISORY_REASON = {
    "advisory": {
        "en": "{officer}, district agriculture office: {name} is spreading in {district}. Check your field.",
        "hi": "{officer}, जिला कृषि कार्यालय: {district} में {name} फैल रहा है। अपना खेत जाँचें।",
        "mr": "{officer}, जिल्हा कृषी कार्यालय: {district} मध्ये {name} पसरत आहे. तुमचे शेत तपासा.",
    },
    "inspection": {
        "en": "{officer} has asked for this field to be checked for {name}.",
        "hi": "{officer} ने इस खेत में {name} की जाँच करने को कहा है।",
        "mr": "{officer} यांनी या शेतात {name} ची तपासणी करण्यास सांगितले आहे.",
    },
}

NOTE = {"en": "Officer's note: {note}", "hi": "अधिकारी की टिप्पणी: {note}",
        "mr": "अधिकाऱ्याची टिप्पणी: {note}"}

# Every language the app speaks, not the three this file used to carry. An
# advisory is the one message an officer writes to farmers directly, and it was
# reaching a Tamil or Bengali household in English while the rest of the app
# spoke to them in their own. The wording below is translated through the same
# memory as the knowledge base (translate_i18n.py reads this module).
from app.i18n import LANGS  # noqa: E402

OFFICE_TRIGGERS = ("officer", "inspection")
"""Alerts the office raised itself. They are the office speaking, not evidence
that something is building: counted as evidence, every broadcast made the
dashboards say the problem was growing, the indent ordered against the
officer's own message, and the next "already alerted" send went to everyone
the blunt one reached."""


def signal() -> tuple:
    """The alerts that are evidence something is building: raised by the risk
    engine (weather, crop stage, traps, a confirmed case nearby), this season,
    on a crop still in the ground, and not since checked and found clean.

    One definition, read by the outlook, the advisory dropdown and audience,
    the indent and Today, so one problem shows one number on every screen.
    The query must join Farm."""
    return (Alert.trigger.not_in(OFFICE_TRIGGERS), Alert.season_no == Farm.season_no,
            Farm.status == "growing",
            or_(Alert.outcome.is_(None), Alert.outcome.not_in(("nothing_found", "withdrawn"))))


NEARBY_DAYS = 45
"""How recent a confirmed case must be to make a farm "near a confirmed case".
Last year's outbreak is not this week's neighbour."""

MAX_FARMS_PER_ISSUE = 5000
"""A single advisory cannot quietly become a state-wide broadcast."""

AUDIENCES = ("all", "alerted", "nearby", "stage")
"""Who an advisory goes to:

  all      every farm of this crop in the chosen districts;
  alerted  only farms already carrying an open alert for this problem — the
           ones the risk engine has picked out, so the message lands where
           something is actually happening;
  nearby   farms within the spread radius of a case an expert has confirmed;
  stage    farms whose crop is at a stage this problem attacks.

"all" is the blunt instrument. The other three are why an officer would rather
send to two hundred farms than to four thousand."""


def farms_matching(db: Session, *, crop: str, districts: list[str], demo: bool,
                   audience: str = "all", target: str | None = None, kb: KB | None = None) -> list[Farm]:
    """Every farm the advisory would reach. Demo and real never mix, here least
    of all: this sends a message to a person."""
    # A crop in the ground, whatever the audience: a harvested or fallow
    # field has nothing to check, and counting it inflated every preview.
    q = select(Farm).where(Farm.crop == crop, Farm.is_demo.is_(demo), Farm.status == "growing")
    if districts:
        q = q.where(Farm.district.in_(districts))
    farms = list(db.scalars(q).all())
    if audience == "all" or not target:
        return farms

    if audience == "alerted":
        alerted = {fid for (fid,) in db.execute(
            # The risk engine's own warnings this season, the farms that
            # answered "found it" included — they are where the problem is,
            # and the sharpest audience used to leave exactly them out. Not
            # the office's earlier broadcasts: "everyone I warned" would
            # otherwise grow with every blunt send.
            select(Alert.farm_id).join(Farm, Farm.id == Alert.farm_id)
            .where(Alert.target == target, *signal(),
                   Alert.issued_on >= date.today() - timedelta(days=14))
        ).all()}
        return [f for f in farms if f.id in alerted]

    if audience == "nearby":
        from app import services  # noqa: PLC0415

        origins = db.execute(
            select(Farm.lat, Farm.lon)
            .join(Problem, Problem.farm_id == Farm.id)
            .join(Confirmation, Confirmation.problem_id == Problem.id)
            .where(Confirmation.final_label == target, Farm.is_demo.is_(demo),
                   # This season's confirmations, and recent ones: a case
                   # confirmed last year is history, not a neighbour.
                   Problem.season_no == Farm.season_no,
                   Confirmation.created_at >= datetime.now() - timedelta(days=NEARBY_DAYS))
        ).all()
        if not origins:
            return []
        return [f for f in farms
                if any(services.haversine_km(f.lat, f.lon, lat, lon) <= services.SPREAD_RADIUS_KM
                       for lat, lon in origins)]

    if audience == "stage" and kb is not None:
        stages = set(kb.rules.get(target, {}).get("stages") or [])
        if not stages:
            return farms
        return [f for f in farms if kb.stage_of(f, date.today())[0] in stages]

    return farms


def advisory_targets(db: Session, kb: KB, *, crop: str, demo: bool, lang: str = "en",
                    days: int = 7) -> list[dict]:
    """Every problem of this crop an advisory may be issued for, and how many
    farms the risk engine has already flagged for each.

    The officer's screen used to offer only the outlook's own rows — what the
    weather rules had raised in the last week — which left the one lever the
    office pulls useless in exactly the week it is most wanted. A scout walks a
    block and reports something no rule saw; the next district rings about an
    outbreak; a seasonal warning has to go out before the first case does. On a
    quiet week the dropdown was empty and there was nothing to send.

    The two conditions issue() enforces are the only ones applied here, so what
    an officer is offered is exactly what the office may send: the problem
    belongs to this crop, and the knowledge base authors inspection tasks for
    it. A target with no authored tasks is withheld rather than offered and then
    refused at the last step — an advisory with nothing to go and check is not
    an advisory.
    """
    since = date.today() - timedelta(days=days)
    alerted: Counter[str] = Counter()
    for target, _ in db.execute(
        # One farm counted once per problem however many alerts it carries, and
        # only this season's standing crop — the same window the outlook reads,
        # so a problem that is building shows the same number in the dropdown
        # as in the panel beside it.
        select(Alert.target, Alert.farm_id)
        .join(Farm, Farm.id == Alert.farm_id)
        .where(Alert.issued_on >= since, Farm.crop == crop, Farm.is_demo.is_(demo), *signal())
        .distinct()
    ).all():
        alerted[target] += 1
    rows = [
        {"target": tid, "name": tr(t["names"], lang), "crop": crop, "kind": t["kind"],
         "alerted": alerted.get(tid, 0)}
        for tid, t in kb.targets.items()
        if t["crop"] == crop and (kb.rules.get(tid, {}).get("tasks") or {}).get("en")
    ]
    # What is building first, then by name: fifteen problems is a list to read,
    # not one to search.
    return sorted(rows, key=lambda r: (-r["alerted"], r["name"]))


def _note_versions(note: str | None, source: str, readers: set[str]) -> tuple[dict[str, str], list[str]]:
    """The officer's note in every language the app speaks: translated for the
    languages its readers actually use, as written for the rest.

    It went into every language's sentence untranslated, so an English note
    sat inside a Marathi advisory and a Marathi one inside a Tamil household's.
    Translations come through the same cached layer as an expert's verdict
    note (services.translate_note); one that fails is not kept, so the next
    send tries again. Returns the versions and the languages that could not
    be translated, so the officer is told rather than left to find out."""
    from app import services  # noqa: PLC0415

    if not note:
        return {}, []
    out, missed = {}, []
    for lang in LANGS:
        if lang == source or lang not in readers:
            out[lang] = note
            continue
        text, done = services.translate_note(note, lang, source)
        out[lang] = text
        if not done:
            missed.append(lang)
    return out, missed


def _reason(kind: str, officer: str, names: dict, district: str, notes: dict[str, str]) -> dict:
    """The sentence each farm reads, in every language, for one district.

    The leading space before the note is ours, not the sentence's: the
    translation memory is keyed by stripped English, so looking the note up
    with its space attached missed every machine-translated language and left
    "Officer's note:" in English in front of Tamil text."""
    note_tmpl = {k: v.strip() for k, v in NOTE.items()}
    return {
        lang: tr(ADVISORY_REASON[kind], lang).format(officer=officer, name=tr(names, lang), district=district)
        + (" " + tr(note_tmpl, lang).format(note=notes[lang]) if notes else "")
        for lang in LANGS
    }


def preview(db: Session, kb: KB, *, target: str, crop: str, districts: list[str],
            kind: str, note: str | None, officer: str, demo: bool,
            audience: str = "all", note_lang: str | None = None) -> dict:
    """What would be sent, to how many, in every language — before it is sent.

    Each farm is told about its own district, so the sentence shown is the
    one the largest district in this send will read."""
    from app import services  # noqa: PLC0415

    farms = farms_matching(db, crop=crop, districts=districts, demo=demo,
                           audience=audience, target=target, kb=kb)
    rule = kb.rules.get(target, {})
    names = kb.targets[target]["names"]
    by_district = _count_by_district(farms)
    sample = (max(sorted(by_district), key=lambda d: by_district[d]) if by_district
              else districts[0] if districts else "")
    source = services.note_lang(note, note_lang) if note else "en"
    notes, missed = _note_versions(note, source, {f.lang or "en" for f in farms})
    return {
        "target": target, "name": tr(names, "en"), "crop": crop, "kind": kind,
        "districts": districts, "farms": len(farms), "audience": audience,
        "over_limit": len(farms) > MAX_FARMS_PER_ISSUE, "max_farms": MAX_FARMS_PER_ISSUE,
        "sample_district": sample,
        "reason": _reason(kind, officer, names, sample, notes),
        "note_lang": source if note else None,
        "note_untranslated": missed,
        # Resolved for every language the app speaks, not just the three the
        # rule file authors by hand. A farmer reading Tamil already received
        # Tamil — trl() falls back to the translation memory — but the officer
        # checking the wording before they sent it was shown three languages
        # and an empty list for the rest, which reads as a product that only
        # speaks three.
        "tasks": {lang: trl(rule.get("tasks"), lang) for lang in LANGS},
        "by_district": dict(sorted(by_district.items())),
    }


def _count_by_district(farms: list[Farm]) -> dict[str, int]:
    out: dict[str, int] = {}
    for f in farms:
        out[f.district] = out.get(f.district, 0) + 1
    return out


def issue(db: Session, kb: KB, *, target: str, crop: str, districts: list[str], kind: str,
          level: str, note: str | None, officer: User, demo: bool,
          audience: str = "all", today: date | None = None, note_lang: str | None = None) -> dict:
    """Send it. One alert per farm, skipping any farm that already has this
    officer advisory today, so a double click does not double the message."""
    from app import services  # noqa: PLC0415

    if kind not in ADVISORY_REASON:
        raise ValueError("kind must be 'advisory' or 'inspection'")
    if target not in kb.targets:
        raise ValueError(f"{target} is not a known target")
    if kb.targets[target]["crop"] != crop:
        raise ValueError(f"{target} is not a {crop} problem")
    rule = kb.rules.get(target, {})
    if not (rule.get("tasks") or {}).get("en"):
        raise ValueError("no inspection tasks are authored for this target")

    if audience not in AUDIENCES:
        raise ValueError("unknown audience")
    today = today or date.today()
    farms = farms_matching(db, crop=crop, districts=districts, demo=demo,
                           audience=audience, target=target, kb=kb)
    if len(farms) > MAX_FARMS_PER_ISSUE:
        raise ValueError(f"{len(farms)} farms is more than one advisory may reach")

    trigger = "officer" if kind == "advisory" else "inspection"
    already = {
        fid for (fid,) in db.execute(
            select(Alert.farm_id).where(
                Alert.target == target, Alert.trigger == trigger, Alert.issued_on == today,
                Alert.farm_id.in_([f.id for f in farms]))
        ).all()
    }
    todo = [f for f in farms if f.id not in already]
    if not todo:
        # Nothing went out, so nothing was issued: no row in the office's
        # history reading "0 farms · none checked yet".
        return {"id": None, "sent": 0, "skipped": len(farms), "districts": districts,
                "target": target, "kind": kind, "note_untranslated": []}

    source = services.note_lang(note, note_lang) if note else "en"
    notes, missed = _note_versions(note, source, {f.lang or "en" for f in todo})
    names = kb.targets[target]["names"]
    row = OfficerAdvisory(
        issued_by=officer.id, issued_at=datetime.now(UTC), target=target, crop=crop,
        districts=districts, kind=kind, level=level, note=note, farms=0, is_demo=demo,
    )
    db.add(row)
    db.flush()

    reasons: dict[str, dict] = {}
    for farm in todo:
        reason = reasons.get(farm.district)
        if reason is None:
            reason = reasons[farm.district] = _reason(kind, officer.name, names, farm.district, notes)
        db.add(Alert(farm_id=farm.id, target=target, trigger=trigger, level=level,
                     reason=reason, tasks=rule["tasks"], issued_on=today,
                     advisory_id=row.id))
    row.farms = len(todo)
    db.flush()
    record(db, actor=officer, action=f"issue_{kind}", subject="advisory", subject_id=row.id,
           detail={"target": target, "districts": districts, "farms": len(todo)})
    db.commit()
    return {"id": row.id, "sent": len(todo), "skipped": len(farms) - len(todo),
            "districts": districts, "target": target, "kind": kind, "note_untranslated": missed}


def history(db: Session, *, demo: bool, limit: int = 40, kb: KB | None = None, lang: str = "en") -> list[dict]:
    """What the office has issued, most recent first — and what came back.

    An advisory that nobody acts on is worth knowing about: the alerts it
    created carry the farmer's answer, so each row can say how many went and
    looked and how many found the thing. That is the only honest measure of
    whether sending it was worth anything.

    Each row names its problem in the reader's language when the knowledge
    base is at hand; the screen made a name out of the id ("Brown
    planthopper"), which no Marathi-reading officer could read."""
    rows = db.execute(
        select(OfficerAdvisory, User.name)
        .join(User, User.id == OfficerAdvisory.issued_by)
        .where(OfficerAdvisory.is_demo.is_(demo))
        .order_by(OfficerAdvisory.id.desc()).limit(limit)
    ).all()
    if not rows:
        return []

    # One query for every outcome behind these advisories, read through the
    # alerts the issue actually created.
    counts: dict[int, Counter] = {}
    for advisory_id, outcome, n in db.execute(
        select(Alert.advisory_id, Alert.outcome, func.count(Alert.id))
        .where(Alert.advisory_id.in_([a.id for a, _ in rows]))
        .group_by(Alert.advisory_id, Alert.outcome)
    ).all():
        counts.setdefault(advisory_id, Counter())[outcome] = n

    out = []
    for a, name in rows:
        c = counts.get(a.id, Counter())
        inspected = c.get("found", 0) + c.get("nothing_found", 0)
        out.append({
            "id": a.id, "issued_by": name, "issued_at": a.issued_at.isoformat() if a.issued_at else None,
            "target": a.target, "crop": a.crop, "districts": a.districts or [], "kind": a.kind,
            "name": (tr(kb.targets[a.target]["names"], lang) if kb is not None and a.target in kb.targets
                     else None),
            "level": a.level, "note": a.note, "farms": a.farms,
            "inspected": inspected, "found": c.get("found", 0),
            "still_waiting": max(a.farms - inspected, 0),
        })
    return out


# --------------------------------------------------------------------------
# Officers waiting to be let in
# --------------------------------------------------------------------------

def _within(profile: ExpertProfile, mine: set[str] | None) -> bool:
    """Whether a verifier covering `mine` may act on this officer: every
    district of theirs is one the verifier holds (set_verified's own rule).
    None is nobody to answer to — sign-in off, or the system itself."""
    if mine is None:
        return True
    theirs = set(profile.districts or [])
    return bool(theirs) and theirs <= mine


def districts_of(db: Session, user: User | None) -> set[str] | None:
    """The districts recorded against an officer's post; None for no account."""
    if user is None:
        return None
    profile = db.get(ExpertProfile, user.id)
    return set(profile.districts or []) if profile else set()


def pending_officers(db: Session, *, demo: bool, viewer: User | None = None) -> list[dict]:
    """Sign-ups the district office has not verified. Until it does, they review
    nothing and are handed no cases.

    Only the ones this viewer may actually decide on. The list was statewide
    while verifying is limited to the verifier's own districts, so a
    supervisor was shown strangers from across the state whose Verify button
    answered 403. A declined sign-up has had its answer and is not waiting."""
    mine = districts_of(db, viewer)
    rows = db.execute(
        select(User, ExpertProfile)
        .join(ExpertProfile, ExpertProfile.user_id == User.id)
        .where(User.role == "expert", ExpertProfile.verified.is_(False),
               ExpertProfile.declined_at.is_(None), User.is_demo.is_(demo))
        .order_by(User.id.desc())
    ).all()
    rows = [(u, p) for u, p in rows if _within(p, mine) and (viewer is None or u.id != viewer.id)]
    return [{
        "user_id": u.id, "name": u.name, "email": u.email, "phone": u.phone,
        "designation": p.designation, "organisation": p.organisation, "employee_id": p.employee_id,
        "qualification": p.qualification, "experience_years": p.experience_years,
        "districts": p.districts or [], "crops": p.crops or [],
        "joined": u.created_at.isoformat() if getattr(u, "created_at", None) else None,
        # What the sign-up now asks for, because a supervisor verifying a
        # stranger was being asked to decide from a name and an employee ID.
        # The reporting officer is the one that matters: it is a phone call.
        "department": p.department,
        "office": ", ".join(x for x in (p.office_address, p.block, p.pincode) if x) or None,
        "office_phone": p.office_phone,
        "joined_service_on": p.joined_service_on.isoformat() if p.joined_service_on else None,
        "posted_since": p.posted_since.isoformat() if p.posted_since else None,
        "reporting": {"name": p.reporting_name, "designation": p.reporting_designation,
                      "contact": p.reporting_contact} if p.reporting_name else None,
        "declared_at": p.declared_at.isoformat() if p.declared_at else None,
    } for u, p in rows]


def roster(db: Session, *, demo: bool, viewer: User | None = None,
           district: str | None = None) -> list[dict]:
    """The officers the office has let in, for the supervisor who answers for
    them: who holds the rank, and who may be taken off or promoted. Only those
    the viewer covers, the same line verifying takes."""
    mine = districts_of(db, viewer)
    rows = db.execute(
        select(User, ExpertProfile)
        .join(ExpertProfile, ExpertProfile.user_id == User.id)
        .where(User.role == "expert", ExpertProfile.verified.is_(True), User.is_demo.is_(demo))
        .order_by(User.name)
    ).all()
    return [{
        "user_id": u.id, "name": u.name, "email": u.email, "phone": u.phone,
        "designation": p.designation, "organisation": p.organisation,
        "districts": p.districts or [], "crops": p.crops or [], "specialities": p.specialities or [],
        "supervisor": bool(p.supervisor), "is_me": viewer is not None and u.id == viewer.id,
        "may_change": viewer is None or (u.id != viewer.id and _within(p, mine)),
    } for u, p in rows if (not district or district in (p.districts or []))]


def decline(db: Session, user_id: int, *, by: User | None, reason: str | None = None) -> dict:
    """Turn a sign-up down. It leaves the waiting list and stays out of it;
    the account is kept, with the reason, so the decision can be read back."""
    profile = db.get(ExpertProfile, user_id)
    subject = db.get(User, user_id)
    if profile is None or subject is None:
        raise ValueError("not an officer")
    if by is not None and by.id == user_id:
        raise ValueError("an officer cannot decide on their own account")
    if by is not None and subject.is_demo != by.is_demo:
        raise ValueError("not an officer")
    if profile.verified:
        raise ValueError("already verified: take the badge back instead")
    if not _within(profile, districts_of(db, by)):
        raise PermissionError("this officer works districts you do not cover")
    profile.declined_at = datetime.now()
    record(db, actor=by, action="decline_officer", subject="officer", subject_id=user_id,
           detail={"name": subject.name, "reason": reason})
    db.commit()
    return {"user_id": user_id, "declined": True}


def record(db: Session, *, actor: User | None, action: str, subject: str | None = None,
           subject_id: int | None = None, detail: dict | None = None) -> None:
    """Write one line into the office's own record of who did what.

    Flushed with the change it describes, so an action and its audit line are
    the same transaction: there is no state where one exists without the other."""
    db.add(OfficerAction(
        actor_id=actor.id if actor else None,
        actor_name=actor.name if actor else "system",
        action=action, subject=subject, subject_id=subject_id, detail=detail,
        at=datetime.now(UTC), is_demo=bool(actor and actor.is_demo),
    ))
    db.flush()


def actions(db: Session, *, demo: bool, limit: int = 60) -> list[dict]:
    """The office's record, most recent first."""
    rows = db.scalars(
        select(OfficerAction).where(OfficerAction.is_demo.is_(demo))
        .order_by(OfficerAction.id.desc()).limit(limit)
    ).all()
    return [{"id": a.id, "actor": a.actor_name, "action": a.action, "subject": a.subject,
             "subject_id": a.subject_id, "detail": a.detail or {},
             "at": a.at.isoformat() if a.at else None} for a in rows]


def set_verified(db: Session, user_id: int, verified: bool, *, supervisor: bool | None = None,
                 by: User | None = None) -> dict:
    """Let an officer in, or take the badge back — and say what rank they hold.

    Never yourself: an officer who can verify their own account has not been
    verified by anybody. Never across the demo line either — a showcase
    supervisor has no business over a real district's staff. And not into a
    district the verifier does not cover: a supervisor answers for the
    districts recorded against their own post, so letting a stranger into a
    district they have never worked is granting reach they do not hold
    themselves. The patch that covers an officer's advisories (_within_reach in
    routers/officials.py) takes the same line, for the same reason.

    `supervisor` is the rank, and this is where it is granted, because the
    sign-up form used to grant it to whoever chose the right designation out of
    a dropdown. Left as None it is not touched, so an ordinary verification
    neither promotes nor demotes anybody. Taking the badge back always takes
    the rank with it: otherwise an officer sent away and later let back in
    would pick the rank up again on the way, which nobody asked for and nobody
    would see happen.""" 
    profile = db.get(ExpertProfile, user_id)
    if profile is None:
        raise ValueError("not an officer")
    if by is not None and by.id == user_id:
        raise ValueError("an officer cannot verify their own account")
    subject = db.get(User, user_id)
    if by is not None and subject is not None and subject.is_demo != by.is_demo:
        raise ValueError("not an officer")   # same answer as an id that is not there
    if by is not None:
        boss = db.get(ExpertProfile, by.id)
        mine = set(boss.districts or []) if boss else set()
        theirs = set(profile.districts or [])
        # Every district of theirs, not merely one in common. A supervisor who
        # covers Bhandara admitting an officer whose post claims Bhandara,
        # Nagpur and Pune would be handing out reach into two districts they do
        # not hold themselves -- and if the rank goes with it, handing out the
        # power to admit others there too. Overlap is not authority.
        outside = sorted(theirs - mine)
        if outside or not theirs:
            raise PermissionError(
                "this officer works districts you do not cover: "
                + (", ".join(outside) or "none are recorded against their post"))
    was = (profile.verified, profile.supervisor)
    profile.verified = verified
    if verified:
        profile.declined_at = None   # let in after all: no longer a declined sign-up
    released = 0
    if not verified:
        profile.supervisor = False   # the badge goes, and the rank with it
        # And the cases they were holding go back to the open queue: an
        # officer who has left reviews nothing, so a farmer's photograph
        # waiting on their desk would wait until the clock ran out.
        for case in db.scalars(select(Case).where(Case.assigned_to == user_id, Case.status == "open")):
            case.assigned_to = None
            case.assigned_at = None
            released += 1
    elif supervisor is not None:
        profile.supervisor = supervisor
    # Saying which act it was, so the record reads as what happened: letting
    # someone in, taking the badge back, or changing the rank of an officer
    # already in.
    action = ("verify_officer" if verified and not was[0]
              else "unverify_officer" if not verified
              else "grant_supervisor" if profile.supervisor and not was[1]
              else "revoke_supervisor" if was[1] and not profile.supervisor
              else "verify_officer")
    record(db, actor=by, action=action,
           subject="officer", subject_id=user_id,
           detail={"name": subject.name if subject else None, "supervisor": profile.supervisor,
                   **({"released": released} if released else {})})
    db.commit()
    return {"user_id": user_id, "verified": verified, "supervisor": profile.supervisor,
            "released": released}


# --------------------------------------------------------------------------
# What the model cannot name yet
# --------------------------------------------------------------------------

def _unnamed(demo: bool):
    return (select(Confirmation, Farm.district, Farm.crop)
            .join(Problem, Problem.id == Confirmation.problem_id)
            .join(Farm, Farm.id == Problem.farm_id)
            .where(Confirmation.final_label == "other", Farm.is_demo.is_(demo)))


def gaps_total(db: Session, *, demo: bool) -> int:
    return db.scalar(select(func.count()).select_from(_unnamed(demo).subquery())) or 0


def gaps(db: Session, *, demo: bool, limit: int = 50) -> dict:
    """Every case an officer closed as 'something else'. This is the training
    backlog, in the officers' own words: a problem seen in the field often
    enough here should become a class the model knows.

    The newest `limit`, with the total beside them: the page's count stopped
    at fifty while Today's, counting all of them, went on past it."""
    rows = db.execute(_unnamed(demo).order_by(Confirmation.id.desc()).limit(limit)).all()
    return {"total": gaps_total(db, demo=demo), "rows": [{
        "id": c.id, "case_id": c.case_id, "on": c.created_at.date().isoformat() if c.created_at else None,
        "district": district, "crop": crop, "model_label": c.model_label,
        "expert": c.expert_name, "note": c.notes, "referred_to_lab": c.referred_to_lab,
    } for c, district, crop in rows]}


# --------------------------------------------------------------------------
# What to order, and when
# --------------------------------------------------------------------------

def _biological_step(kb: KB, target: str, lang: str, *, now: bool = True) -> str | None:
    """The biological rung of this problem's advice ladder, in `lang`.

    Not every one of them is a thing to buy — brown planthopper's is "protect
    the spiders and mirid bugs already in the field" — so the screen labels it
    as the biological step rather than as stock, and the officer reads which
    it is. `now` keeps to what can be done this season: brown spot's is a seed
    treatment for the next sowing, which was shown as this week's stock."""
    for rung in (kb.advisories.get(target, {}).get("ladder") or []):
        if rung.get("tier") == "biological" and (rung.get("when") == "next_season") != now:
            return tr(rung["action"], lang)
    return None


ACRES_PER_HA = 2.471


def _stock(tech: dict, hectares: float, today: date) -> dict:
    """How much of one input to order for this area, and when.

    A quantity only where the catalogue states a dose per hectare (the
    Tricho-card T.j: three cards a hectare, five releases); anything else is
    a rate for the officer to read, never a figure made up to fill the cell.
    "acre-sets" and "units" equal to the farm count were both of those.

    The lead time is the institute's own: cards reared to order arrive about
    that many days after the order, so the date shown is the arrival, and the
    instruction is to order now. Where the institute sets it only above a
    number of cards, it applies only above that number."""
    dose = tech.get("dose")
    amount = None
    if dose:
        amount = math.ceil(hectares * dose["amount"] * dose.get("releases", 1))
    lead, above = tech.get("lead_time_days"), tech.get("lead_time_above")
    if lead and (above is None or (amount is not None and amount > above)):
        arrives, when = (today + timedelta(days=lead)).isoformat(), "order_now"
    elif lead and amount is None:
        # Above a threshold we cannot count against: say the rule.
        arrives, when = (today + timedelta(days=lead)).isoformat(), "order_now_if_above"
    else:
        arrives, when = None, None
    return {
        "input": tech["short"], "institute": _institute_name(tech), "pack": tech.get("pack"),
        "amount": amount, "dose": dose, "hectares": round(hectares, 2),
        "quantity": (f"{amount} {tech.get('pack')}{'' if amount == 1 else 's'}" if amount is not None
                     else f"for {round(hectares, 1)} ha; dose not stated in the catalogue"),
        "order": when, "arrives_by": arrives, "lead_time_days": lead, "lead_time_above": above,
        "supply": tech.get("supply"),
    }


def indent(db: Session, kb: KB, *, demo: bool, days: int = 7, lang: str = "en",
           today: date | None = None) -> list[dict]:
    """One row per problem building: how many farms, in which districts, and the
    ICAR inputs to stock for it.

    Read from the same evidence as the outlook (signal()): the risk engine's
    alerts this season, on crops still standing, not since checked and found
    clean. It read every alert of the week, the office's own broadcasts and
    harvested fields included, so an advisory alone could put a hundred acres
    of a cut field on the indent."""
    today = today or date.today()
    since = today - timedelta(days=days)
    groups: dict[str, dict] = {}
    for a, farm in db.execute(
            select(Alert, Farm).join(Farm, Farm.id == Alert.farm_id)
            .where(Alert.issued_on >= since, Farm.is_demo.is_(demo), *signal())).all():
        if a.target not in kb.targets:
            continue
        g = groups.setdefault(a.target, {
            "target": a.target, "name": tr(kb.targets[a.target]["names"], lang),
            "crop": kb.targets[a.target]["crop"], "farms": {}, "districts": set(), "high": set(),
        })
        g["farms"][farm.id] = farm.area_acres or 0
        g["districts"].add(farm.district)
        if a.level == "high":
            g["high"].add(farm.id)   # farms at high risk, not alerts: one farm, one count

    out = []
    for g in groups.values():
        acres = sum(g["farms"].values())
        hectares = acres / ACRES_PER_HA
        techs = [x for x in kb.technologies_for(target=g["target"])
                 if x["type"] in ("biocontrol", "variety", "monitoring")]
        # What can be bought and used this season. A variety is next season's
        # seed, and a product the catalogue says is not yet on sale is not an
        # indent line.
        now = [kb.tech_view(x, lang) for x in techs
               if x["type"] != "variety" and x.get("purchasable", True)]
        later = [kb.tech_view(x, lang) for x in techs if x["type"] == "variety"]
        # The ICAR repository is a curated list and it reaches ten of our
        # forty-eight problems, so most rows had nothing in the column an
        # officer indents from — which reads as "nothing to stock" rather than
        # "nothing catalogued". The advice ladder already carries the
        # biological step for each problem, authored and translated and
        # already going to farmers; where the repository is silent, that is
        # what the office would be buying.
        bio = None if now else _biological_step(kb, g["target"], lang)
        out.append({
            "target": g["target"], "name": g["name"], "crop": g["crop"],
            "farms": len(g["farms"]), "acres": round(acres, 1), "hectares": round(hectares, 2),
            "districts": sorted(g["districts"]), "high": len(g["high"]),
            "inputs": now, "biological": bio,
            "suggested": [_stock(i, hectares, today) for i in now],
            # Next sowing's stock, kept apart so it is neither lost nor
            # ordered this week: resistant varieties, and seed treatments.
            "next_season": [{"input": v["short"], "institute": _institute_name(v), "kind": "variety"}
                            for v in later]
            + ([{"input": step, "institute": None, "kind": "seed_treatment"}]
               if (step := _biological_step(kb, g["target"], lang, now=False)) else []),
        })
    return sorted(out, key=lambda r: (-r["high"], -r["farms"]))


def _institute_name(tech: dict) -> str | None:
    """tech_view carries the whole institute record; a plan only needs the name
    to print and to put in a CSV cell."""
    inst = tech.get("institute")
    if isinstance(inst, dict):
        return inst.get("name") or inst.get("id")
    return inst


def indent_csv(rows: list[dict]) -> str:
    """The same table as a file the office can attach to an indent."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Problem", "Crop", "Farms", "Acres", "Hectares", "Districts", "Farms at high risk",
                "Input", "Institute", "Quantity", "When to order", "Arrives about"])

    def line(r: dict, item: str, inst: str, qty: str, when: str, arrives: str) -> None:
        w.writerow([r["name"], r["crop"], r["farms"], r["acres"], r["hectares"],
                    "; ".join(r["districts"]), r["high"], item, inst, qty, when, arrives])

    for r in rows:
        if not r["suggested"]:
            # No catalogued product: carry the biological step across, so the
            # file an office attaches to an indent says what it is buying for.
            line(r, r.get("biological") or "", "", "", "", "")
        for s in r["suggested"]:
            when = {"order_now": "Order now",
                    "order_now_if_above": f"Order now if more than {s.get('lead_time_above')} {s.get('pack') or 'unit'}s"}
            line(r, s["input"], s.get("institute") or "", s["quantity"], when.get(s.get("order") or "", ""),
                 s.get("arrives_by") or "")
        for n in r.get("next_season") or []:
            line(r, n["input"], n.get("institute") or "", "", "Next season", "")
    return buf.getvalue()


# --------------------------------------------------------------------------
# Is it getting better or worse?
# --------------------------------------------------------------------------

def trends(db: Session, *, demo: bool, days: int = 14) -> dict:
    """A number without a direction is a poster. Daily counts for the fortnight,
    and this week against the one before it."""
    start = date.today() - timedelta(days=days - 1)
    farm_ids = {f for (f,) in db.execute(select(Farm.id).where(Farm.is_demo.is_(demo))).all()}

    def blank() -> dict[str, int]:
        return {(start + timedelta(days=i)).isoformat(): 0 for i in range(days)}

    cases, alerts, verdicts = blank(), blank(), blank()
    for c, opened in db.execute(
        select(Case.id, Case.created_at).join(Problem, Problem.id == Case.problem_id)
        .where(Problem.farm_id.in_(farm_ids), Case.created_at.is_not(None))
    ).all():
        key = opened.date().isoformat()
        if key in cases:
            cases[key] += 1
    for issued, n in db.execute(
        # The risk engine's warnings: an office broadcast is the office
        # speaking, and counting it here made every advisory a rising trend.
        select(Alert.issued_on, func.count(Alert.id))
        .where(Alert.farm_id.in_(farm_ids), Alert.issued_on >= start,
               Alert.trigger.not_in(OFFICE_TRIGGERS)).group_by(Alert.issued_on)
    ).all():
        key = issued.isoformat()
        if key in alerts:
            alerts[key] = n
    for made, in db.execute(
        select(Confirmation.created_at).join(Problem, Problem.id == Confirmation.problem_id)
        .where(Problem.farm_id.in_(farm_ids), Confirmation.created_at.is_not(None))
    ).all():
        key = made.date().isoformat()
        if key in verdicts:
            verdicts[key] += 1

    def split(series: dict[str, int]) -> dict:
        values = list(series.values())
        half = len(values) // 2
        before, now = sum(values[:half]), sum(values[half:])
        return {"series": values, "this_week": now, "last_week": before,
                "change_pct": None if not before else round((now - before) / before * 100)}

    return {"from": start.isoformat(), "cases": split(cases), "alerts": split(alerts),
            "verdicts": split(verdicts)}


def performance(db: Session, *, demo: bool) -> list[dict]:
    """How each officer is actually doing: what they cleared, how long a case
    waited on their desk, and how often they agreed with the model.

    Agreement is not a score out of ten — an officer only sees what the gate was
    unsure about — but a desk that agrees with everything, or nothing, is worth
    a conversation."""
    rows = db.execute(
        select(User.id, User.name)
        .join(ExpertProfile, ExpertProfile.user_id == User.id)
        .where(User.role == "expert", ExpertProfile.verified.is_(True), User.is_demo.is_(demo))
    ).all()
    out = []
    # Credit for a verdict goes to whoever gave it. It went to whoever held the
    # case, and any officer may answer a case nobody holds, so a colleague's
    # work was counted on the wrong desk. Verdicts from before the officer's
    # account was recorded on them fall back to the holder.
    given_by = func.coalesce(Confirmation.expert_user_id, Case.assigned_to)
    for uid, name in rows:
        done = db.execute(
            select(Case.created_at, Case.resolved_at)
            .join(Confirmation, Confirmation.case_id == Case.id)
            .where(given_by == uid, Case.status == "resolved",
                   Case.resolved_at.is_not(None), Case.created_at.is_not(None))
        ).all()
        hours = sorted((r.total_seconds() / 3600 for r in
                        ((resolved.replace(tzinfo=None) - created) for created, resolved in done)))
        verdicts = db.execute(
            select(Confirmation.verdict, func.count(Confirmation.id))
            .join(Case, Case.id == Confirmation.case_id)
            .where(given_by == uid).group_by(Confirmation.verdict)
        ).all()
        counts = {v: n for v, n in verdicts}
        agreed, corrected = counts.get("confirmed", 0), counts.get("corrected", 0)
        out.append({
            "user_id": uid, "name": name, "resolved": len(done),
            "median_hours": round(hours[len(hours) // 2], 1) if hours else None,
            "agreed": agreed, "corrected": corrected,
            "agreement": round(agreed / (agreed + corrected), 2) if agreed + corrected else None,
        })
    return sorted(out, key=lambda r: -r["resolved"])


def weekly_report(db: Session, kb: KB, *, demo: bool) -> str:
    """The week, as a file the office can attach to what it files upward."""
    buf = io.StringIO()
    w = csv.writer(buf)
    since = date.today() - timedelta(days=7)
    farms = _farms_by_district(db, demo)
    w.writerow(["AnnRakshak — week to", date.today().isoformat()])
    w.writerow([])
    w.writerow(["District", "Farms", "Open cases", "Resolved this week", "High risk alerts", "Inspected", "Found"])
    for district, ids in sorted(farms.items()):
        cases = db.execute(
            select(Case.status, Case.resolved_at).join(Problem, Problem.id == Case.problem_id)
            .where(Problem.farm_id.in_(ids))
        ).all()
        alerts = db.scalars(select(Alert).where(Alert.farm_id.in_(ids), Alert.issued_on >= since,
                                                Alert.trigger.not_in(OFFICE_TRIGGERS))).all()
        answered = [a for a in alerts if a.outcome in ("found", "nothing_found")]
        w.writerow([
            district, len(ids),
            sum(1 for s, _ in cases if s == "open"),
            sum(1 for s, r in cases if s == "resolved" and r and r.date() >= since),
            sum(1 for a in alerts if a.level == "high"),
            len(answered), sum(1 for a in answered if a.outcome == "found"),
        ])
    w.writerow([])
    w.writerow(["Problem", "Farms at risk", "Districts"])
    for row in indent(db, kb, demo=demo):
        w.writerow([row["name"], row["farms"], "; ".join(row["districts"])])
    return buf.getvalue()


def _farms_by_district(db: Session, demo: bool) -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    for fid, district in db.execute(
            select(Farm.id, Farm.district).where(Farm.is_demo.is_(demo))).all():
        out.setdefault(district, []).append(fid)
    return out


# --------------------------------------------------------------------------
# One farm, everything the office knows about it
# --------------------------------------------------------------------------

def farm_dossier(db: Session, kb: KB, farm: Farm, lang: str = "en") -> dict:
    """What an officer needs before ringing a farmer or sending a scout: the
    field, what has been found on it, what it has been warned about, and
    whether anybody went and looked."""
    from app import services  # noqa: PLC0415  (services imports office's siblings)

    problems = db.scalars(
        select(Problem).where(Problem.farm_id == farm.id).order_by(Problem.id.desc())
    ).all()
    alerts = db.scalars(
        select(Alert).where(Alert.farm_id == farm.id).order_by(Alert.issued_on.desc(), Alert.id.desc())
    ).all()[:15]
    cases = db.execute(
        select(Case, Problem.target)
        .join(Problem, Problem.id == Case.problem_id)
        .where(Problem.farm_id == farm.id).order_by(Case.id.desc())
    ).all()
    confirmations = db.scalars(
        select(Confirmation).join(Problem, Problem.id == Confirmation.problem_id)
        .where(Problem.farm_id == farm.id).order_by(Confirmation.id.desc())
    ).all()[:10]
    answered = [a for a in alerts if a.outcome in ("found", "nothing_found")]
    return {
        # The number is what the dossier is for: ringing the farmer back before
        # sending a scout. The route only answers an officer who may open
        # this farm (auth.can_open_farm).
        "farm": services.farm_view(kb, farm, lang) | {"phone": services.farmer_phone(db, farm)},
        "open_problems": sum(1 for p in problems if p.status == "open"),
        "problems": [{"id": p.id, "target": p.target,
                      "name": tr(kb.targets[p.target]["names"], lang) if p.target in kb.targets else None,
                      "status": p.status, "severity": p.severity,
                      "opened": p.opened_at.date().isoformat() if p.opened_at else None}
                     for p in problems[:10]],
        "cases": [{"id": c.id, "status": c.status, "reason": c.reason, "target": target,
                   "name": tr(kb.targets[target]["names"], lang) if target in kb.targets else None,
                   "assigned_to": c.assigned_to,
                   "created": c.created_at.isoformat() if c.created_at else None} for c, target in cases[:10]],
        "alerts": [{"id": a.id, "target": a.target,
                    "name": tr(kb.targets[a.target]["names"], lang) if a.target in kb.targets else a.target,
                    "level": a.level, "trigger": a.trigger, "issued_on": a.issued_on.isoformat(),
                    "outcome": a.outcome} for a in alerts],
        "inspection_rate": round(len(answered) / len(alerts), 2) if alerts else None,
        "found_rate": round(sum(1 for a in answered if a.outcome == "found") / len(answered), 2)
        if answered else None,
        "confirmations": [{"case_id": c.case_id, "final_label": c.final_label,
                           "final_name": services.case_verdict(kb, c, lang)["final_name"],
                           "verdict": c.verdict, "expert": c.expert_name,
                           "on": c.created_at.date().isoformat() if c.created_at else None,
                           "amended": c.amended_at is not None,
                           "notes": c.notes} for c in confirmations],
    }


# --------------------------------------------------------------------------
# The worklist
# --------------------------------------------------------------------------

SLA_HOURS = 24
"""A farmer waiting longer than this for a person has waited too long."""


def worklist(db: Session, kb: KB, *, demo: bool, lang: str = "en", viewer: User | None = None) -> dict:
    """What needs a person today, in the order it should be dealt with.

    Counted over the cases this viewer's queue lists — their own desk and the
    unplaced, or everything for a supervisor — so a tile and the queue it
    links to agree, and an officer is not shown colleagues' case numbers.
    Overdue leaves out cases set aside (the queue's overdue view hides them
    too; they are counted on their own) and audits of the model's advice,
    which no farmer is waiting on."""
    from app import services  # noqa: PLC0415

    now = datetime.now()
    q = (select(Case, Farm.district)
         .join(Problem, Problem.id == Case.problem_id)
         .join(Farm, Farm.id == Problem.farm_id)
         .where(Case.status == "open", Farm.is_demo.is_(demo)))
    if viewer is not None and not services.is_supervisor(db, viewer):
        q = q.where(or_(Case.assigned_to == viewer.id, Case.assigned_to.is_(None)))
    cases = db.execute(q).all()

    def snoozed(c: Case) -> bool:
        return bool(c.snoozed_until and c.snoozed_until > now)

    late = [(c, district) for c, district in cases
            if c.created_at and (now - c.created_at) > timedelta(hours=SLA_HOURS)
            and c.reason != services.AI_AUDIT]
    overdue = [
        {"id": c.id, "district": district,
         "hours": round((now - c.created_at).total_seconds() / 3600, 1)}
        for c, district in late if not snoozed(c)
    ]
    unrouted = [c.id for c, _ in cases if c.assigned_to is None and not snoozed(c)]

    since = date.today() - timedelta(days=7)
    building: dict[str, dict] = {}
    for target, farm_id in db.execute(
            # The same evidence as the outlook and the indent (signal()), so
            # "building" on this page is the number on theirs.
            select(Alert.target, Alert.farm_id).join(Farm, Farm.id == Alert.farm_id)
            .where(Alert.issued_on >= since, Alert.level == "high", Farm.is_demo.is_(demo),
                   *signal())).all():
        if target not in kb.targets:
            continue
        g = building.setdefault(target, {"target": target,
                                         "name": tr(kb.targets[target]["names"], lang),
                                         "crop": kb.targets[target]["crop"], "farms": set()})
        g["farms"].add(farm_id)

    return {
        "overdue_cases": sorted(overdue, key=lambda r: -r["hours"])[:20],
        "overdue_count": len(overdue),
        "overdue_snoozed": sum(1 for c, _ in late if snoozed(c)),
        "open_count": sum(1 for c, _ in cases if not snoozed(c)),
        "unrouted": unrouted,
        "pending_officers": len(pending_officers(db, demo=demo, viewer=viewer)),
        "building": sorted(
            [{"target": g["target"], "name": g["name"], "crop": g["crop"], "farms": len(g["farms"])}
             for g in building.values()], key=lambda r: -r["farms"])[:6],
        "unnamed_problems": gaps_total(db, demo=demo),
        "sla_hours": SLA_HOURS,
    }
