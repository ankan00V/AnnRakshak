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
from collections import Counter
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.engine import labelcheck
from app.kb import KB, tr, trl
from app.models import (
    Advisory,
    Alert,
    Case,
    Confirmation,
    ExpertProfile,
    Farm,
    FollowUp,
    OfficerAction,
    OfficerAdvisory,
    Problem,
    SmsLog,
    User,
)

ADVISORY_REASON = {
    "advisory": {
        "en": "{officer} of the district agriculture office reports {name} building in {district}. Check your field.",
        "hi": "जिला कृषि कार्यालय के {officer} ने {district} में {name} बढ़ने की सूचना दी है। अपना खेत जाँचें।",
        "mr": "जिल्हा कृषी कार्यालयाचे {officer} यांनी {district} मध्ये {name} वाढत असल्याचे कळवले आहे. तुमचे शेत तपासा.",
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
from app import clock

MAX_FARMS_PER_ISSUE = 5000
"""A single advisory cannot quietly become a state-wide broadcast."""

MAX_OFFICE_ALERTS_PER_FARM_PER_DAY = 2
"""Advisories and inspection requests one farm hears from the office in a
day, across every desk and every problem. More than that and the farmer stops
reading them; a farm that has had its two is counted, not sent a third."""

LEVEL_EFFECT = {
    "high": "Pushed to phones and texted at once, emailed, and shown as high risk. Held until 6 am if sent "
            "after 9 pm.",
    "medium": "Pushed to phones at once and shown in the app. Not texted or emailed. Held until 6 am if sent "
              "after 9 pm.",
    "low": "Shown in the app and pushed to phones; not texted or emailed. Held until 6 am if sent after 9 pm.",
}
"""What each level does, said in the preview before the officer sends it. The
level used to default to high without saying so, and high is the one that
texts every farmer and lands in their inbox."""

AUDIENCES = ("all", "alerted", "nearby", "stage")
"""Who an advisory goes to:

  all      every field still growing this crop in the chosen districts;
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
    of all: this sends a message to a person.

    Only a crop still in the ground, whatever the audience. "Every rice farm
    in Bhandara" used to mean every rice field ever registered there, so a
    farmer whose rice came off a month ago was texted "check your field for
    blast today" — and learns to ignore the next one, which may be real. A
    field past its season is settled first (services.crop_standing), so one
    nobody has marked harvested is not counted as standing either."""
    q = select(Farm).where(Farm.crop == crop, Farm.is_demo.is_(demo), Farm.status == "growing")
    if districts:
        q = q.where(Farm.district.in_(districts))
    farms = list(db.scalars(q).all())
    if kb is not None:
        from app import services  # noqa: PLC0415

        farms = [f for f in farms if services.crop_standing(db, kb, f)]
    if audience == "all" or not target:
        return farms

    if audience == "alerted":
        alerted = {fid for (fid,) in db.execute(
            # Only fields still carrying this season's warning. An advisory
            # addressed to "everyone I warned" must not reach a farmer whose
            # crop came off before it was written.
            select(Alert.farm_id).join(Farm, Farm.id == Alert.farm_id)
            .where(Alert.target == target, Alert.outcome.is_(None),
                   Alert.season_no == Farm.season_no, Farm.status == "growing",
                   Alert.issued_on >= clock.today() - timedelta(days=14))
        ).all()}
        return [f for f in farms if f.id in alerted]

    if audience == "nearby":
        from app import services  # noqa: PLC0415

        origins = db.execute(
            select(Farm.lat, Farm.lon)
            .join(Problem, Problem.farm_id == Farm.id)
            .join(Confirmation, Confirmation.problem_id == Problem.id)
            .where(Confirmation.final_label == target, Farm.is_demo.is_(demo))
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
        return [f for f in farms if kb.stage_of(f, clock.today())[0] in stages]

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
    since = clock.today() - timedelta(days=days)
    alerted: Counter[str] = Counter()
    for target, _ in db.execute(
        # One farm counted once per problem however many alerts it carries, and
        # only this season's standing crop — the same window the outlook reads,
        # so a problem that is building shows the same number in the dropdown
        # as in the panel beside it.
        select(Alert.target, Alert.farm_id)
        .join(Farm, Farm.id == Alert.farm_id)
        .where(Alert.issued_on >= since, Farm.crop == crop, Farm.is_demo.is_(demo),
               Alert.season_no == Farm.season_no, Farm.status == "growing")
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


def preview(db: Session, kb: KB, *, target: str, crop: str, districts: list[str],
            kind: str, note: str | None, officer: str, demo: bool,
            audience: str = "all") -> dict:
    """What would be sent, to how many, in every language — before it is sent."""
    farms = farms_matching(db, crop=crop, districts=districts, demo=demo,
                           audience=audience, target=target, kb=kb)
    rule = kb.rules.get(target, {})
    names = kb.targets[target]["names"]
    where = ", ".join(districts) if districts else "your district"
    reason = {
        lang: tr(ADVISORY_REASON[kind], lang).format(
            officer=officer, name=tr(names, lang), district=where)
        # The leading space is ours, not the sentence's: the translation memory
        # is keyed by stripped English, so looking the note up with its space
        # attached missed every machine-translated language and left "Officer's
        # note:" in English in front of Tamil text.
        + (" " + tr({k: v.strip() for k, v in NOTE.items()}, lang).format(note=note) if note else "")
        for lang in LANGS
    }
    return {
        "target": target, "name": tr(names, "en"), "crop": crop, "kind": kind,
        "districts": districts, "farms": len(farms), "audience": audience,
        "over_limit": len(farms) > MAX_FARMS_PER_ISSUE,
        "reason": reason,
        # Resolved for every language the app speaks, not just the three the
        # rule file authors by hand. A farmer reading Tamil already received
        # Tamil — trl() falls back to the translation memory — but the officer
        # checking the wording before they sent it was shown three languages
        # and an empty list for the rest, which reads as a product that only
        # speaks three.
        "tasks": {lang: trl(rule.get("tasks"), lang) for lang in LANGS},
        "by_district": dict(sorted(_count_by_district(farms).items())),
        "level_effects": LEVEL_EFFECT,
    }


def _count_by_district(farms: list[Farm]) -> dict[str, int]:
    out: dict[str, int] = {}
    for f in farms:
        out[f.district] = out.get(f.district, 0) + 1
    return out


def issue(db: Session, kb: KB, *, target: str, crop: str, districts: list[str], kind: str,
          level: str, note: str | None, officer: User, demo: bool,
          audience: str = "all", today: date | None = None) -> dict:
    """Send it. One alert per farm, skipping any farm that already has this
    officer advisory today, so a double click does not double the message."""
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
    if demo and note:
        raise ValueError(DEMO_NOTE_REFUSED)
    if demo:
        forget_demo_advisories(db)
    today = today or clock.today()
    view = preview(db, kb, target=target, crop=crop, districts=districts, kind=kind,
                   note=note, officer=officer.name, demo=demo, audience=audience)
    if view["over_limit"]:
        raise ValueError(f"{view['farms']} farms is more than one advisory may reach")

    farms = farms_matching(db, crop=crop, districts=districts, demo=demo,
                           audience=audience, target=target, kb=kb)
    trigger = "officer" if kind == "advisory" else "inspection"
    already = {
        fid for (fid,) in db.execute(
            select(Alert.farm_id).where(
                Alert.target == target, Alert.trigger == trigger, Alert.issued_on == today,
                Alert.farm_id.in_([f.id for f in farms]))
        ).all()
    }
    row = OfficerAdvisory(
        issued_by=officer.id, issued_at=clock.now(), target=target, crop=crop,
        districts=districts, kind=kind, level=level, note=note, farms=0, is_demo=demo,
    )
    db.add(row)
    db.flush()

    # Several desks cover one district, and each may send a dozen advisories
    # an hour on different problems. Per target per day stops a double click;
    # this stops one farmer hearing from the office five times before lunch.
    busy = {
        fid for fid, n in db.execute(
            select(Alert.farm_id, func.count(Alert.id)).where(
                Alert.advisory_id.is_not(None), Alert.issued_on == today,
                Alert.farm_id.in_([f.id for f in farms]))
            .group_by(Alert.farm_id)).all()
        if n >= MAX_OFFICE_ALERTS_PER_FARM_PER_DAY
    }
    made: list[Alert] = []
    for farm in farms:
        if farm.id in already or farm.id in busy:
            continue
        a = Alert(farm_id=farm.id, target=target, trigger=trigger, level=level,
                  reason=view["reason"], tasks=rule["tasks"], issued_on=today,
                  advisory_id=row.id)
        db.add(a)
        made.append(a)
    sent = len(made)
    row.farms = sent
    db.flush()
    record(db, actor=officer, action=f"issue_{kind}", subject="advisory", subject_id=row.id,
           detail={"target": target, "districts": districts, "farms": sent})
    db.commit()
    return {"id": row.id, "sent": sent, "skipped": len(already & {f.id for f in farms}),
            "capped": len(busy - already), "alert_ids": [a.id for a in made],
            "districts": districts, "target": target, "kind": kind}


DEMO_NOTE_REFUSED = ("The shared demo sends the advice in the knowledge base's own words. Register as an "
                     "officer to add a note of your own.")


def forget_demo_advisories(db: Session, now: datetime | None = None) -> int:
    """Take down what the shared demo officer sent more than
    config.DEMO_ADVISORY_MINUTES ago, alerts and all; the number removed.

    Every visitor who presses "demo officer" is the same officer, sending to
    the same seeded fields, which every visitor who presses "demo farmer" then
    reads. What one sent stayed on those fields for good, for every judge after
    them. The demo is there to show an advisory going out, not to keep one."""
    from app import config  # noqa: PLC0415

    # issued_at is written on the app's clock (India's, naive), so the cutoff
    # is read on the same one: an aware UTC "now" against it kept every demo
    # advisory five and a half hours past its half hour.
    cutoff = (now or clock.now()) - timedelta(minutes=config.DEMO_ADVISORY_MINUTES)
    old = list(db.scalars(select(OfficerAdvisory.id).where(OfficerAdvisory.is_demo.is_(True),
                                                             OfficerAdvisory.issued_at < cutoff)))
    if not old:
        return 0
    db.query(Alert).filter(Alert.advisory_id.in_(old)).delete(synchronize_session=False)
    db.query(OfficerAdvisory).filter(OfficerAdvisory.id.in_(old)).delete(synchronize_session=False)
    db.commit()
    return len(old)


def history(db: Session, *, demo: bool, limit: int = 40) -> list[dict]:
    """What the office has issued, most recent first — and what came back.

    An advisory that nobody acts on is worth knowing about: the alerts it
    created carry the farmer's answer, so each row can say how many went and
    looked and how many found the thing. That is the only honest measure of
    whether sending it was worth anything."""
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
            "level": a.level, "note": a.note, "farms": a.farms,
            "inspected": inspected, "found": c.get("found", 0),
            "still_waiting": max(a.farms - inspected, 0),
        })
    return out


# --------------------------------------------------------------------------
# Officers waiting to be let in
# --------------------------------------------------------------------------

def pending_officers(db: Session, *, demo: bool) -> list[dict]:
    """Sign-ups the district office has not verified. Until it does, they review
    nothing and are handed no cases."""
    rows = db.execute(
        select(User, ExpertProfile)
        .join(ExpertProfile, ExpertProfile.user_id == User.id)
        .where(User.role == "expert", ExpertProfile.verified.is_(False), User.is_demo.is_(demo))
        .order_by(User.id.desc())
    ).all()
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


def case_is_demo(db: Session, case: Case) -> bool:
    """Which side of the demo line a case is on: its farm's."""
    return bool(db.scalar(select(Farm.is_demo).join(Problem, Problem.farm_id == Farm.id)
                          .where(Problem.id == case.problem_id)))


def record(db: Session, *, actor: User | None, action: str, subject: str | None = None,
           subject_id: int | None = None, detail: dict | None = None,
           demo: bool | None = None) -> None:
    """Write one line into the office's own record of who did what.

    Flushed with the change it describes, so an action and its audit line are
    the same transaction: there is no state where one exists without the other.

    The line goes on the actor's side of the demo line. When nobody signed in
    did it (a script, a re-read after a model ships) there is no actor to read
    that from, so the caller must say which side the thing it touched is on:
    `demo`. Defaulting a system line to the real side is how the demo story's
    made-up inspections once landed in every real supervisor's log."""
    if actor is not None:
        if demo is not None and demo != actor.is_demo:
            raise ValueError("an action is recorded on its actor's side of the demo line")
        demo = actor.is_demo
    elif demo is None:
        raise ValueError("a line with no actor must say whether it is on the demo line")
    db.add(OfficerAction(
        actor_id=actor.id if actor else None,
        actor_name=actor.name if actor else "system",
        action=action, subject=subject, subject_id=subject_id, detail=detail,
        at=clock.now(), is_demo=bool(demo),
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
    profile.verified = verified
    if not verified:
        profile.supervisor = False   # the badge goes, and the rank with it
    elif supervisor is not None:
        profile.supervisor = supervisor
    # With no verifier (a script letting someone in) the line goes on the
    # officer's own side: a demo officer's badge is the demo line's business.
    record(db, actor=by, demo=None if by else subject.is_demo,
           action="verify_officer" if verified else "unverify_officer",
           subject="officer", subject_id=user_id,
           detail={"name": subject.name if subject else None, "supervisor": profile.supervisor})
    db.commit()
    return {"user_id": user_id, "verified": verified, "supervisor": profile.supervisor}


# --------------------------------------------------------------------------
# What the model cannot name yet
# --------------------------------------------------------------------------

def gaps(db: Session, *, demo: bool, limit: int = 50) -> list[dict]:
    """Every case an officer closed as 'something else'. This is the training
    backlog, in the officers' own words: a problem seen in the field often
    enough here should become a class the model knows."""
    rows = db.execute(
        select(Confirmation, Farm.district, Farm.crop)
        .join(Problem, Problem.id == Confirmation.problem_id)
        .join(Farm, Farm.id == Problem.farm_id)
        .where(Confirmation.final_label == "other", Farm.is_demo.is_(demo))
        .order_by(Confirmation.id.desc()).limit(limit)
    ).all()
    return [{
        "id": c.id, "on": c.created_at.date().isoformat() if c.created_at else None,
        "district": district, "crop": crop, "model_label": c.model_label,
        "expert": c.expert_name, "note": c.notes, "referred_to_lab": c.referred_to_lab,
    } for c, district, crop in rows]


# --------------------------------------------------------------------------
# What to order, and when
# --------------------------------------------------------------------------

LEAD_DAYS = 45
"""NRRI Tricho-cards are reared to order. Ordering when the damage shows is
ordering six weeks late, which is why the outlook is a procurement screen."""


REGISTERED_HERE = {
    "en": "registered for this crop and problem",
    "hi": "इस फसल और समस्या के लिए पंजीकृत",
    "mr": "या पिकासाठी व समस्येसाठी नोंदणीकृत",
}
NOT_REGISTERED_HERE = {
    "en": "Not ordered: the CIB&RC register does not list it for this crop and problem, and the farmer's spray check would refuse it.",
    "hi": "मँगाया नहीं गया: CIB&RC रजिस्टर में यह इस फसल और समस्या के लिए नहीं है, और किसान की छिड़काव जाँच इसे मना करेगी।",
    "mr": "मागवले नाही: CIB&RC नोंदवहीत हे या पिकासाठी व समस्येसाठी नाही, आणि शेतकऱ्याची फवारणी तपासणी ते नाकारेल.",
}


def _biological_step(kb: KB, target: str, lang: str) -> str | None:
    """What the office would stock for this problem when the ICAR catalogue is
    silent, in `lang`.

    First the bio-pesticides and neem products CIB&RC registers for this crop
    and problem (the card's organic options): a thing to buy, with a
    registration behind it. Otherwise the biological rung of the advice
    ladder. Not every one of those is a thing to buy — brown planthopper's is
    "protect the spiders and mirid bugs already in the field" — so the screen
    labels it as the biological step rather than as stock, and the officer
    reads which it is."""
    adv = kb.advisories.get(target, {})
    products = list(dict.fromkeys(kb.pesticides[o["ingredient"]]["name"] for o in adv.get("organic") or []))
    if products:
        return f"{', '.join(products)} — {tr(REGISTERED_HERE, lang)}"
    for rung in (adv.get("ladder") or []):
        if rung.get("tier") == "biological":
            return tr(rung["action"], lang)
    return None


def indent(db: Session, kb: KB, *, demo: bool, days: int = 7, lang: str = "en") -> list[dict]:
    """One row per problem building: how many farms, in which districts, and the
    ICAR inputs to stock for it."""
    since = clock.today() - timedelta(days=days)
    farms = {f.id: f for f in db.scalars(select(Farm).where(Farm.is_demo.is_(demo))).all()}
    groups: dict[str, dict] = {}
    for a in db.scalars(select(Alert).where(Alert.issued_on >= since)).all():
        farm = farms.get(a.farm_id)
        if farm is None:
            continue
        g = groups.setdefault(a.target, {
            "target": a.target, "name": tr(kb.targets[a.target]["names"], lang),
            "crop": kb.targets[a.target]["crop"], "farm_ids": set(), "districts": set(),
            "high": 0, "acres": 0.0,
        })
        if farm.id not in g["farm_ids"]:
            g["acres"] += farm.area_acres or 0
        g["farm_ids"].add(farm.id)
        g["districts"].add(farm.district)
        g["high"] += a.level == "high"

    out = []
    for g in groups.values():
        techs = [x for x in kb.technologies_for(target=g["target"]) if x["type"] in ("biocontrol", "variety", "monitoring")]
        # A microbial pesticide the register does not carry for this crop and
        # problem is not stocked: the farmer's spray check would veto it.
        vetoed = {x["id"] for x in techs if (labelcheck.tech_verdict(kb, x, g["target"]) or {}).get("is_veto")}
        inputs = [kb.tech_view(x, lang) for x in techs if x["id"] not in vetoed]
        withheld = [{"input": x["short"], "why": tr(NOT_REGISTERED_HERE, lang)} for x in techs if x["id"] in vetoed]
        # The ICAR repository is a curated list and it reaches ten of our
        # forty-eight problems, so most rows had nothing in the column an
        # officer indents from — which reads as "nothing to stock" rather than
        # "nothing catalogued". The advice ladder already carries the
        # biological step for each problem, authored and translated and
        # already going to farmers; where the repository is silent, that is
        # what the office would be buying.
        bio = None if inputs else _biological_step(kb, g["target"], lang)
        out.append({
            "target": g["target"], "name": g["name"], "crop": g["crop"],
            "farms": len(g["farm_ids"]), "acres": round(g["acres"], 1),
            "districts": sorted(g["districts"]), "high": g["high"],
            "inputs": inputs, "biological": bio, "withheld": withheld,
            # Tricho-cards are quoted per acre; the rest is a count of farms to
            # supply. Both are a starting quantity for the office, not a bill.
            "suggested": [{"input": i["short"], "institute": _institute_name(i),
                           "quantity": (f"{round(g['acres'])} acre-set" + ("" if round(g["acres"]) == 1 else "s")) if "tricho" in i["short"].lower()
                           else f"{len(g['farm_ids'])} unit" + ("" if len(g["farm_ids"]) == 1 else "s"),
                           "order_by": (clock.today() + timedelta(days=LEAD_DAYS)).isoformat()
                           if "tricho" in i["short"].lower() else None}
                          for i in inputs],
        })
    return sorted(out, key=lambda r: (-r["high"], -r["farms"]))


def _institute_name(tech: dict) -> str | None:
    """tech_view carries the whole institute record; a plan only needs the name
    to print and to put in a CSV cell."""
    inst = tech.get("institute")
    if isinstance(inst, dict):
        return inst.get("name") or inst.get("id")
    return inst


FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
"""What a spreadsheet reads as the start of a formula when a cell begins with it."""


def _cell(value):
    """One value as a CSV cell a spreadsheet shows and does not run.

    Excel and LibreOffice evaluate a cell that starts with "=" (and "+", "-",
    "@", a tab or a carriage return) as a formula, quoted or not. These files
    carry text a farmer typed -- a field's district is free text -- and are
    opened by a district supervisor and filed upward, so one sign-up could put
    a live HYPERLINK, or a formula that reads the rest of the sheet out to a
    web address, in front of the office. A leading apostrophe is the
    spreadsheet's own "this is text" mark: the cell shows the same characters
    and nothing runs. Numbers are left alone, so a count is still a count."""
    if isinstance(value, str) and value.startswith(FORMULA_START):
        return "'" + value
    return value


class _Sheet:
    """csv.writer, with every cell passed through _cell. Both of the office's
    files are written through this, so a new column cannot forget it."""

    def __init__(self, buf: io.StringIO):
        self._w = csv.writer(buf)

    def writerow(self, row) -> None:
        self._w.writerow([_cell(v) for v in row])


def indent_csv(rows: list[dict]) -> str:
    """The same table as a file the office can attach to an indent."""
    buf = io.StringIO()
    w = _Sheet(buf)
    w.writerow(["Problem", "Crop", "Farms", "Acres", "Districts", "High alerts",
                "Input", "Institute", "Suggested quantity", "Order by"])
    for r in rows:
        if not r["suggested"]:
            # No catalogued product: carry the biological step across, so the
            # file an office attaches to an indent says what it is buying for.
            w.writerow([r["name"], r["crop"], r["farms"], r["acres"], "; ".join(r["districts"]),
                        r["high"], r.get("biological") or "", "", "", ""])
        for s in r["suggested"]:
            w.writerow([r["name"], r["crop"], r["farms"], r["acres"], "; ".join(r["districts"]),
                        r["high"], s["input"], s.get("institute") or "", s["quantity"],
                        s.get("order_by") or ""])
    return buf.getvalue()


# --------------------------------------------------------------------------
# Is it getting better or worse?
# --------------------------------------------------------------------------

def trends(db: Session, *, demo: bool, days: int = 14) -> dict:
    """A number without a direction is a poster. Daily counts for the fortnight,
    and this week against the one before it."""
    start = clock.today() - timedelta(days=days - 1)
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
        select(Alert.issued_on, func.count(Alert.id))
        .where(Alert.farm_id.in_(farm_ids), Alert.issued_on >= start).group_by(Alert.issued_on)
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
    from app import services  # noqa: PLC0415  (services imports office's siblings)

    rows = db.execute(
        select(User.id, User.name)
        .join(ExpertProfile, ExpertProfile.user_id == User.id)
        .where(User.role == "expert", ExpertProfile.verified.is_(True), User.is_demo.is_(demo))
    ).all()
    out = []
    for uid, name in rows:
        done = db.execute(
            select(Case.created_at, Case.resolved_at)
            .where(Case.assigned_to == uid, Case.status == "resolved",
                   Case.resolved_at.is_not(None), Case.created_at.is_not(None))
        ).all()
        hours = sorted((r.total_seconds() / 3600 for r in
                        ((resolved.replace(tzinfo=None) - created) for created, resolved in done)))
        verdicts = db.execute(
            select(Confirmation.verdict, func.count(Confirmation.id))
            .join(Case, Case.id == Confirmation.case_id)
            .where(Case.assigned_to == uid, services.judged(Confirmation.final_label))
            .group_by(Confirmation.verdict)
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
    w = _Sheet(buf)
    since = clock.today() - timedelta(days=7)
    farms = _farms_by_district(db, demo)
    w.writerow(["AnnRakshak — week to", clock.today().isoformat()])
    w.writerow([])
    w.writerow(["District", "Farms", "Open cases", "Resolved this week", "High alerts", "Inspected", "Found"])
    for district, ids in sorted(farms.items()):
        cases = db.execute(
            select(Case.status, Case.resolved_at).join(Problem, Problem.id == Case.problem_id)
            .where(Problem.farm_id.in_(ids))
        ).all()
        alerts = db.scalars(select(Alert).where(Alert.farm_id.in_(ids), Alert.issued_on >= since)).all()
        answered = [a for a in alerts if a.outcome in ("found", "nothing_found")]
        w.writerow([
            district, len(ids),
            sum(1 for s, _ in cases if s == "open"),
            sum(1 for s, r in cases if s == "resolved" and r and r.date() >= since),
            sum(1 for a in alerts if a.level == "high"),
            len(answered), sum(1 for a in answered if a.outcome == "found"),
        ])
    w.writerow([])
    w.writerow(["Problem", "Farms alerted", "Districts"])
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
        "farm": services.farm_view(kb, farm, lang),
        "open_problems": sum(1 for p in problems if p.status == "open"),
        "problems": [{"id": p.id, "target": p.target,
                      "name": tr(kb.targets[p.target]["names"], lang) if p.target in kb.targets else None,
                      "status": p.status, "severity": p.severity,
                      "opened": p.opened_at.date().isoformat() if p.opened_at else None}
                     for p in problems[:10]],
        "cases": [{"id": c.id, "status": c.status, "reason": c.reason, "target": target,
                   "assigned_to": c.assigned_to,
                   "created": c.created_at.isoformat() if c.created_at else None} for c, target in cases[:10]],
        "alerts": [{"id": a.id, "target": a.target,
                    "name": tr(kb.targets[a.target]["names"], lang) if a.target in kb.targets else a.target,
                    "level": a.level, "trigger": a.trigger, "issued_on": a.issued_on.isoformat(),
                    "outcome": a.outcome} for a in alerts],
        "inspection_rate": round(len(answered) / len(alerts), 2) if alerts else None,
        "found_rate": round(sum(1 for a in answered if a.outcome == "found") / len(answered), 2)
        if answered else None,
        "confirmations": [{"final_label": c.final_label, "verdict": c.verdict, "expert": c.expert_name,
                           "on": c.created_at.date().isoformat() if c.created_at else None,
                           "notes": c.notes} for c in confirmations],
    }


# --------------------------------------------------------------------------
# The worklist
# --------------------------------------------------------------------------

SLA_HOURS = 24
"""A farmer waiting longer than this for a person has waited too long."""


def worklist(db: Session, kb: KB, *, demo: bool, lang: str = "en") -> dict:
    """What needs a person today, in the order it should be dealt with."""
    now = clock.now()
    cases = db.execute(
        select(Case, Farm.district)
        .join(Problem, Problem.id == Case.problem_id)
        .join(Farm, Farm.id == Problem.farm_id)
        .where(Case.status == "open", Farm.is_demo.is_(demo))
    ).all()
    overdue = [
        {"id": c.id, "district": district,
         "hours": round((now - c.created_at).total_seconds() / 3600, 1)}
        for c, district in cases
        if c.created_at and (now - c.created_at) > timedelta(hours=SLA_HOURS)
    ]
    unrouted = [c.id for c, _ in cases if c.assigned_to is None]

    since = clock.today() - timedelta(days=7)
    building: dict[str, dict] = {}
    farm_ids = {f for (f,) in db.execute(
        select(Farm.id).where(Farm.is_demo.is_(demo))).all()}
    for a in db.scalars(select(Alert).where(
            Alert.issued_on >= since, Alert.level == "high", Alert.farm_id.in_(farm_ids))).all():
        g = building.setdefault(a.target, {"target": a.target,
                                           "name": tr(kb.targets[a.target]["names"], lang),
                                           "crop": kb.targets[a.target]["crop"], "farms": set()})
        g["farms"].add(a.farm_id)

    return {
        "overdue_cases": sorted(overdue, key=lambda r: -r["hours"])[:20],
        "overdue_count": len(overdue),
        "unrouted": unrouted,
        "pending_officers": len(pending_officers(db, demo=demo)),
        "building": sorted(
            [{"target": g["target"], "name": g["name"], "crop": g["crop"], "farms": len(g["farms"])}
             for g in building.values()], key=lambda r: -r["farms"])[:6],
        "unnamed_problems": db.scalar(
            select(func.count(Confirmation.id))
            .join(Problem, Problem.id == Confirmation.problem_id)
            .join(Farm, Farm.id == Problem.farm_id)
            .where(Confirmation.final_label == "other", Farm.is_demo.is_(demo))) or 0,
        "sla_hours": SLA_HOURS,
    }


# --------------------------------------------------------------------------
# Did the advice work: the day-four answers
# --------------------------------------------------------------------------

FOLLOWUP_SILENT_DAYS = 3
"""Days past due before an unanswered follow-up is put in front of the office.
The farmer was asked in the app, by push and by SMS; three days of silence
after that is a field somebody should ring."""


def followup_outcomes(db: Session, kb: KB, *, demo: bool, officer: User | None, days: int = 30,
                      today: date | None = None) -> dict:
    """What farmers said when asked whether the treatment worked, by problem.

    The only evidence that the advice this app gives does anything — "X of the
    blast advisories improved by day four" — was visible one case at a time,
    in the expert's bundle. Here it is in one table, with the fields that never
    answered listed so an extension officer can ring them.

    The counts are the office's, for anyone on this side of the demo line:
    they name nobody. The list of fields to ring names the farmer and the
    village, so it holds only the farms `officer` may open (auth.openable_farms):
    every one for a supervisor, the farms behind cases on their desk for
    anyone else."""
    today = today or clock.today()
    rows = db.execute(
        select(FollowUp, Problem.target, Farm)
        .join(Problem, Problem.id == FollowUp.problem_id)
        .join(Farm, Farm.id == Problem.farm_id)
        .where(Farm.is_demo.is_(demo), FollowUp.due_on <= today, FollowUp.due_on >= today - timedelta(days=days))
    ).all()
    by: dict[str, Counter] = {}
    silent = []
    for fu, target, farm in rows:
        key = target or "unknown"
        c = by.setdefault(key, Counter())
        c["due"] += 1
        if fu.response:
            c["answered"] += 1
            c[fu.response] += 1
        elif fu.due_on <= today - timedelta(days=FOLLOWUP_SILENT_DAYS):
            c["silent"] += 1
            silent.append({"farm_id": farm.id, "farmer": farm.farmer_name, "village": farm.village,
                           "district": farm.district, "target": key,
                           "name": tr(kb.targets[key]["names"], "en") if key in kb.targets else "Not named",
                           "due_on": fu.due_on.isoformat(), "days_overdue": (today - fu.due_on).days})
    targets = [{"target": t, "name": tr(kb.targets[t]["names"], "en") if t in kb.targets else "Not named",
                "due": c["due"], "answered": c["answered"], "improved": c["improved"],
                "no_change": c["no_change"], "got_worse": c["got_worse"], "silent": c["silent"]}
               for t, c in by.items()]
    targets.sort(key=lambda r: -r["due"])
    total = sum((Counter(by[t]) for t in by), Counter())
    if silent:
        from app import auth  # noqa: PLC0415  (auth imports the models this module does)

        may = set(db.scalars(select(Farm.id).where(Farm.id.in_({s["farm_id"] for s in silent}),
                                                   auth.openable_farms(db, officer))).all())
        silent = [s for s in silent if s["farm_id"] in may]
    return {"days": days, "silent_after_days": FOLLOWUP_SILENT_DAYS,
            "totals": {k: total[k] for k in ("due", "answered", "improved", "no_change", "got_worse", "silent")},
            "by_target": targets,
            "silent": sorted(silent, key=lambda r: -r["days_overdue"])[:20]}


# --------------------------------------------------------------------------
# Texts to farmers
# --------------------------------------------------------------------------

def sms_recent(db: Session, *, demo: bool, officer: User | None, limit: int = 20) -> list[dict]:
    """The latest SMS in and out for this side of the demo line: what a farmer
    on a basic phone was sent, and what they answered.

    With SMS_BACKEND=outbox nothing leaves the server, and this is where a
    warning, a verdict and a farmer's "3" can be seen to have happened. Numbers
    are masked in the table itself (sms.mask); a sign-in code never is stored.

    Only the farms `officer` may open (auth.openable_farms): this was every
    farmer's name, district and messages for any verified officer. And what a
    farmer wrote is never shown, only what it was read as ('understood'): a
    reply is free text, "3, my son is in hospital, the leaves are black", and
    the words that matter already went to the expert on the case."""
    from app import auth  # noqa: PLC0415  (auth imports the models this module does)
    from app.sms import parse_reply  # noqa: PLC0415

    rows = db.execute(
        select(SmsLog, Farm.farmer_name, Farm.district)
        .join(Farm, Farm.id == SmsLog.farm_id)
        .where(Farm.is_demo.is_(demo), SmsLog.kind != "otp", auth.openable_farms(db, officer))
        .order_by(SmsLog.id.desc()).limit(limit)
    ).all()

    def understood(r: SmsLog) -> str | None:
        if r.direction != "in":
            return None
        if r.kind == "answer":
            return parse_reply(r.body or "")[0]
        return r.status if r.kind == "switch" else None

    return [{"id": r.id, "at": r.at.isoformat(), "direction": r.direction, "kind": r.kind, "status": r.status,
             "number": r.number, "farmer": name, "district": district,
             "body": r.body if r.direction == "out" else None, "understood": understood(r)}
            for r, name, district in rows]
