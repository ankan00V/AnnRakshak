# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""What a farmer may take away, and what they may have erased.

A farmer gave this app their name, their phone number, the corner of the
village their field sits in, and photographs of their crop. India's Digital
Personal Data Protection Act gives them the right to see all of it and the
right to have it erased, and an app that asks for consent at sign-up and
offers no way out of it is not keeping the bargain it made.

Erasure here means two different things, deliberately:

  The person goes.   Name, phone, email, village, the field's coordinates, the
                     sessions, the push subscriptions, the record of every
                     email and SMS we sent them and every reply, their season
                     history and its notes, what an expert wrote about their
                     field, and every photograph they uploaded — the files, not
                     only the rows, and the copies the training export made.

  The disease stays. A confirmed case of bacterial blight in Bhandara in
                     September is a public-health fact about a district, not a
                     fact about a person. The case keeps its crop, its date and
                     its district; it loses the farm, the name and the picture.
                     That is the anonymisation the Act contemplates, and it is
                     why the surveillance map does not develop holes every time
                     somebody leaves.

Both are offered to the farmer in their own account, and both are logged.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Iterable

from sqlalchemy import and_, func, null, or_, select
from sqlalchemy.orm import Session

from app import browsers, config, office, polygons, services
from app.models import (
    ERASED_NAME,
    Advisory,
    Alert,
    Case,
    CaseMessage,
    CaseOpinion,
    Confirmation,
    Diagnosis,
    EmailLog,
    ExpertProfile,
    Farm,
    FarmDevice,
    FarmerContact,
    FarmerProfile,
    FollowUp,
    KnownDevice,
    LabReferral,
    LiveScan,
    Notice,
    Observation,
    OfficerAction,
    OfficerAdvisory,
    OfficerPushSubscription,
    OtpChallenge,
    OwnBrowser,
    Problem,
    PushSubscription,
    Season,
    SensorReading,
    SmsLog,
    SprayLog,
    TrapReading,
    User,
    UserSession,
)
from app import clock


def _farms(db: Session, user: User) -> list[Farm]:
    return list(db.scalars(select(Farm).where(Farm.user_id == user.id)).all())


_EXPORTED = re.compile(r"^c\d+_d(\d+)\.jpg$")
"""How ml/export_confirmed.py names a copy: c<confirmation id>_d<diagnosis id>."""


def photos_of(db: Session, problem_ids: list[int]) -> list[tuple[int, str | None]]:
    """(diagnosis id, file name) for every reading of these problems — what
    forget_photos needs, read before the rows that name the files go."""
    if not problem_ids:
        return []
    return [(d_id, path) for d_id, path in db.execute(
        select(Diagnosis.id, Diagnosis.image_path).where(Diagnosis.problem_id.in_(problem_ids))).all()]


def forget_photos(photos: Iterable[tuple[int, str | None]]) -> int:
    """Remove these photographs from disk: the upload, and every copy of it the
    training export took. Returns how many distinct uploads went.

    Call it after the commit that removed or cleared the rows. The other order
    can lose a file whose row a failed commit then keeps, which is a broken
    picture on a farmer's screen; this order at worst leaves a file nothing
    points at, and only until the next erase.

    The training copies are the farmer's photographs too. Without this an
    expert-confirmed photo outlived the account that sent it, in
    data/processed/confirmed, beside a manifest naming its district."""
    photos = list(photos)
    names = {name for _, name in photos if name}
    for name in names:
        (config.UPLOAD_DIR / name).unlink(missing_ok=True)
    _drop_training_copies({d_id for d_id, _ in photos})
    return len(names)


def _drop_training_copies(diagnosis_ids: set[int]) -> None:
    """Delete exported copies of these diagnoses' photos, and their manifest rows."""
    folder = config.CONFIRMED_EXPORT_DIR
    if not diagnosis_ids or not folder.is_dir():
        return
    dropped: set[str] = set()
    for path in folder.glob("*/*.jpg"):
        m = _EXPORTED.match(path.name)
        if m and int(m.group(1)) in diagnosis_ids:
            path.unlink(missing_ok=True)
            dropped.add(path.name)
    manifest = config.CONFIRMED_MANIFEST
    if not dropped or not manifest.is_file():
        return
    with manifest.open(newline="") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames or ["path"]
        keep = [row for row in reader if (row.get("path") or "").rsplit("/", 1)[-1] not in dropped]
    with manifest.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(keep)


EXPORTED = {
    # table -> the section of export_account that holds its rows
    "app_user": "account",
    "farmer_profile": "profile",
    "expert_profile": "officer_profile",
    "farm": "farms",
    "season": "seasons",
    "problem": "problems",
    "diagnosis": "photographs",
    "observation": "answers",
    "advisory": "advice",
    "case": "expert_reviews",
    "confirmation": "expert_reviews",
    "case_message": "expert_questions",
    "case_opinion": "second_opinions",
    "farmer_contact": "calls_and_visits",
    "followup": "followups",
    "live_scan": "live_walks",
    "trap_reading": "trap_readings",
    "sensor_reading": "sensor_readings",
    "farm_device": "field_devices",
    "lab_referral": "laboratory_samples",
    "alert": "alerts",
    "notice": "weather_notices",
    "spray_log": "sprays",
    "email_log": "emails_we_sent",
    "sms_log": "sms",
    "push_subscription": "devices",
    "officer_push_subscription": "devices",
    "user_session": "sign_ins",
    "own_browser": "sign_ins",
    "known_device": "known_browsers",
    "officer_action": "officer_actions",
    "officer_advisory": "officer_advisories",
}
"""Every table that holds something about a person, and where in their copy it
is. tests/test_report.py walks the schema and fails on a table that points at a
person, a field or a problem and is in neither this nor NOT_EXPORTED: a table
added next month is not left out of "everything we hold" by forgetting."""

NOT_EXPORTED = {
    "otp_challenge": "a sign-in code, held for minutes, stored only as a salted hash",
    "label_prior": "counts per district and crop, about no one",
    "sat_rain": "satellite rainfall over a grid, about no one",
}


KEPT_ON_ERASURE = {
    "farm": "emptied of its owner, contacts, village, variety and soil, its position rounded to about 11 km",
    "problem": "what was found, in which district and season",
    "diagnosis": "the outcome alone: the photograph, the heat map and the model's reading of it are cleared",
    "case": "that a person was asked, and when",
    "confirmation": "the expert's verdict, without their notes on this field",
    "lab_referral": "the laboratory's finding, without its notes",
    "alert": "that a field in this district was warned, and what was found",
}
"""What erase_account leaves of a farmer's fields: the district's disease
record, with nobody in it. tests/test_forgetting.py fills every table that
points at a field and fails on one that is still there and not named here."""

KEPT_WORDS = {
    "farm.farmer_name": "(erased), in place of the name",
    "farm.lang": "one of the app's languages",
    "farm.crop": "the crop, which a district's figures are counted by",
    "farm.date_basis": "sown or transplanted",
    "farm.state": "what a hotspot is counted in",
    "farm.district": "what a hotspot is counted in",
    "farm.email_pref": "off",
    "farm.sms_pref": "off",
    "farm.location_source": "gps or district",
    "farm.status": "growing, dormant or fallow",
    "problem.target": "what was found: an id of the knowledge base",
    "problem.status": "one of a few states",
    "problem.severity": "low, medium or high",
    "diagnosis.gate_outcome": "what the photo check decided",
    "diagnosis.gate_reason": "the code of why",
    "diagnosis.model_version": "which model",
    "case.status": "one of a few states",
    "case.reason": "the code of why a person was asked",
    "case.passed_over": "ids of officers",
    "case.model_note": "a later model's reading: codes, labels and versions",
    "case.news_kind": "one of a few codes",
    "confirmation.verdict": "confirmed or corrected",
    "confirmation.model_label": "an id of the knowledge base",
    "confirmation.final_label": "an id of the knowledge base",
    "confirmation.officer_label": "an id of the knowledge base",
    "confirmation.reasons": "codes the officer ticked",
    "confirmation.expert_name": "the officer who answered",
    "lab_referral.lab_id": "which clinic",
    "lab_referral.status": "one of a few states",
    "lab_referral.referred_by": "the officer who sent it",
    "lab_referral.result_label": "an id of the knowledge base",
    "lab_referral.result_by": "the officer who recorded it",
    "alert.target": "an id of the knowledge base",
    "alert.trigger": "what kind of warning",
    "alert.level": "low, medium or high",
    "alert.reason": "the app's own sentence, from the weather or a case nearby",
    "alert.tasks": "the knowledge base's own list of what to look at",
    "alert.outcome": "one of a few answers",
    "officer_action.actor_name": "the officer who did it",
    "officer_action.action": "what was done",
    "officer_action.subject": "what kind of thing it was done to",
}
"""Every column of words left on a kept row, and why it says nothing about the
farmer. tests/test_forgetting.py writes a mark into each one, erases the
farmer, and fails on a mark left anywhere else: keeping a row (KEPT_ON_ERASURE)
is not leave to keep all that is written in it. officer_action.detail is not
here: it is kept without its sentences (office.forget_words)."""

OFFICERS_ONLY = {
    "expert_profile.user_id": "an officer's own record",
    "officer_action.actor_id": "the office's log of what officers did",
    "officer_advisory.issued_by": "what the office sent out",
    "case.assigned_to": "the desk a case is on",
    "case.resolved_by": "the officer who gave the verdict",
    "confirmation.expert_user_id": "who gave the verdict",
    "followup.recorded_by": "who wrote the answer down after a call",
    "case_message.asked_by": "who asked",
    "case_opinion.asked_by": "who asked a colleague",
    "case_opinion.asked_to": "the colleague who was asked",
    "farmer_contact.actor_id": "who rang or visited",
}
"""Columns that name an officer and never a farmer. An officer's account goes
its own way (close_officer: the verdicts are the district's record), so
erase_account has nothing to do for them; every other column that names a person must be clear once it has run."""


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def _rows(db: Session, model, where) -> list:
    return list(db.scalars(select(model).where(where).order_by(model.id)).all()) if where is not None else []


def export_account(db: Session, user: User) -> dict:
    """Everything this account holds, in one readable file.

    Written for the farmer who asked for it rather than for a machine: the
    fields are the ones they gave or were shown, with the words they were
    shown them in. "Everything" is meant: their own notes and answers, what
    an expert said about their field, where they stood on a live walk, their
    trap counts and every sign-in, not only the account and the alerts.
    EXPORTED says where each table went."""
    profile = db.get(FarmerProfile, user.id)
    officer = db.get(ExpertProfile, user.id)
    farms = _farms(db, user)
    farm_ids = [f.id for f in farms]
    problems = _rows(db, Problem, Problem.farm_id.in_(farm_ids) if farm_ids else None)
    problem_ids = [p.id for p in problems]
    by_farm = (lambda model: model.farm_id.in_(farm_ids)) if farm_ids else (lambda model: None)
    by_problem = (lambda model: model.problem_id.in_(problem_ids)) if problem_ids else (lambda model: None)
    crop_of = {p.id: f.crop for f in farms for p in problems if p.farm_id == f.id}
    confirmations = {c.case_id: c for c in _rows(db, Confirmation, by_problem(Confirmation))}
    # Why each went to an expert in the words the farmer was shown, not the
    # officer's later note on it (services.opened_reason). Imported here:
    # services imports this module.
    from app.services import opened_reason

    return {
        "exported_at": clock.now().isoformat(),
        "account": {"name": user.name, "phone": user.phone, "pending_phone": user.pending_phone,
                    "email": user.email, "email_not_yet_confirmed": user.pending_email,
                    "role": user.role, "language": user.lang,
                    "joined": _iso(getattr(user, "created_at", None)), "last_sign_in": _iso(user.last_login_at),
                    "email_pref": user.email_pref, "sms_pref": user.sms_pref},
        "profile": {"state": profile.state, "district": profile.district, "taluka": profile.taluka,
                    "village": profile.village, "total_land_acres": profile.total_land_acres,
                    "has_smartphone_data": profile.has_smartphone_data,
                    "consent_given_at": _iso(profile.consent_at)}
        if profile else None,
        "officer_profile": {k: (_iso(v) if hasattr(v, "isoformat") else v) for k, v in (
            ("salutation", officer.salutation), ("designation", officer.designation), ("department", officer.department),
            ("organisation", officer.organisation), ("employee_id", officer.employee_id),
            ("qualification", officer.qualification), ("qualification_other", officer.qualification_other),
            ("speciality_other", officer.speciality_other), ("experience_years", officer.experience_years),
            ("districts", officer.districts), ("crops", officer.crops), ("specialities", officer.specialities),
            ("languages", officer.languages), ("verified", officer.verified), ("supervisor", officer.supervisor),
            ("office_address", officer.office_address), ("block", officer.block), ("state", officer.state),
            ("pincode", officer.pincode), ("office_phone", officer.office_phone),
            ("joined_service_on", officer.joined_service_on), ("posted_since", officer.posted_since),
            ("reporting_name", officer.reporting_name), ("reporting_designation", officer.reporting_designation),
            ("reporting_contact", officer.reporting_contact), ("declared_at", officer.declared_at))}
        if officer else None,
        "farms": [{"id": f.id, "crop": f.crop, "variety": f.variety, "area_acres": f.area_acres,
                   "sowing_date": _iso(f.sowing_date), "date_basis": f.date_basis,
                   "state": f.state, "district": f.district, "taluka": f.taluka, "village": f.village,
                   "location": {"lat": f.lat, "lon": f.lon}, "location_source": f.location_source,
                   "irrigation": f.irrigation, "irrigated_on": _iso(f.irrigated_on), "soil": f.soil, "soil_ph": f.soil_ph,
                   "soil_ph_on": _iso(f.soil_ph_on), "phone": f.phone, "email": f.email,
                   "email_pref": f.email_pref, "sms_pref": f.sms_pref, "status": f.status,
                   "harvested_on": _iso(f.harvested_on), "season_no": f.season_no,
                   "added": _iso(f.created_at)} for f in farms],
        # Which crop they grew each year, and the note they wrote at harvest.
        "seasons": [{"farm_id": s.farm_id, "season_no": s.season_no, "crop": s.crop, "variety": s.variety,
                     "sowing_date": _iso(s.sowing_date), "harvested_on": _iso(s.harvested_on), "note": s.note}
                    for s in _rows(db, Season, by_farm(Season))],
        "problems": [{"id": p.id, "farm_id": p.farm_id, "crop": crop_of.get(p.id), "target": p.target,
                      "status": p.status, "severity": p.severity, "opened": _iso(p.opened_at),
                      "resolved": _iso(p.resolved_at)} for p in problems],
        "photographs": [{"problem_id": d.problem_id, "file": d.image_path, "taken": _iso(d.created_at),
                         "crop": crop_of.get(d.problem_id),
                         "what_the_app_said": d.gate_outcome, "why": d.gate_reason,
                         "what_it_saw": (d.topk[0]["target"] if d.topk else None),
                         "confidence": (d.topk[0].get("confidence") if d.topk else None)}
                        for d in _rows(db, Diagnosis, by_problem(Diagnosis))],
        # Doubt Doctor answers and what the farmer wrote in their own words.
        "answers": [{"problem_id": o.problem_id, "kind": o.kind, "question": o.question, "answer": o.answer,
                     "at": _iso(o.created_at)} for o in _rows(db, Observation, by_problem(Observation))],
        "advice": [{"problem_id": a.problem_id, "target": a.target, "crop": crop_of.get(a.problem_id),
                    "from": a.source, "at": _iso(a.created_at)}
                   for a in _rows(db, Advisory, by_problem(Advisory))],
        # Every time a person was asked to look, and what they said.
        "expert_reviews": [
            {"problem_id": c.problem_id, "crop": crop_of.get(c.problem_id), "why": opened_reason(db, c), "status": c.status,
             "opened": _iso(c.created_at), "answered": _iso(c.resolved_at),
             "verdict": conf.verdict if conf else None, "final_label": conf.final_label if conf else None,
             "expert": conf.expert_name if conf else None, "notes": conf.notes if conf else None,
             "referred_to_lab": conf.referred_to_lab if conf else None}
            for c in _rows(db, Case, by_problem(Case)) for conf in [confirmations.get(c.id)]],
        # What an officer asked them, and what they answered.
        "expert_questions": [
            {"problem_id": m.problem_id, "question": m.question_key, "in_their_words": m.text, "asked_by": m.asked_name,
             "asked": _iso(m.asked_at), "you_saw_it": _iso(m.seen_at), "answer": m.answer, "your_words": m.answer_text,
             "photo": m.image_path, "answered": _iso(m.answered_at)}
            for m in _rows(db, CaseMessage, by_problem(CaseMessage))],
        # What one officer asked another about their field.
        "second_opinions": [
            {"asked_by": o.asked_name, "asked_of": o.adviser_name, "asked": _iso(o.asked_at), "note": o.note,
             "label": o.label, "reply": o.reply, "answered": _iso(o.answered_at)}
            for o in _rows(db, CaseOpinion, CaseOpinion.case_id.in_(
                select(Case.id).where(Case.problem_id.in_(problem_ids))) if problem_ids else None)],
        "calls_and_visits": [{"kind": c.kind, "outcome": c.outcome, "note": c.note, "by": c.actor_name, "at": _iso(c.at)}
                             for c in _rows(db, FarmerContact, by_farm(FarmerContact))],
        "followups": [{"problem_id": f.problem_id, "due_on": _iso(f.due_on), "response": f.response,
                       "treated": f.treated, "answered": _iso(f.responded_at)} for f in _rows(db, FollowUp, by_problem(FollowUp))],
        # Where they stood when they walked their field with the camera on.
        "live_walks": [{"farm_id": w.farm_id, "started": _iso(w.started_at),
                        "location": {"lat": w.lat, "lon": w.lon}, "location_source": w.location_source,
                        "frames": w.frames, "verdict": w.verdict,
                        "crop": next((f.crop for f in farms if f.id == w.farm_id), None),
                        "found": [x.get("target") for x in (w.findings or {}).get("seen", []) if x.get("target")],
                        "possible": [x.get("target") for x in (w.findings or {}).get("possible", [])
                                     if x.get("target")]}
                       for w in _rows(db, LiveScan, by_farm(LiveScan))],
        "trap_readings": [{"target": t.target, "trap_type": t.trap_type, "count": t.count, "traps": t.traps,
                           "nights": t.nights, "recorded_on": _iso(t.recorded_on)}
                          for t in _rows(db, TrapReading, by_farm(TrapReading))],
        "sensor_readings": [{"on": _iso(r.on), "rh_max": r.rh_max, "t_min": r.t_min, "t_max": r.t_max,
                             "rain_mm": r.rain_mm, "leaf_wetness_h": r.leaf_wetness_h, "soil_ph": r.soil_ph,
                             "soil_moisture_pct": r.soil_moisture_pct}
                            for r in _rows(db, SensorReading, by_farm(SensorReading))],
        # Samples sent to a plant clinic, and what the clinic wrote back.
        "laboratory_samples": [{"problem_id": r.problem_id, "laboratory": r.lab_id, "status": r.status,
                                "result": r.result_label, "notes": r.result_notes,
                                "sent": _iso(r.referred_at), "answered": _iso(r.result_at)}
                               for r in _rows(db, LabReferral, by_problem(LabReferral))],
        # Not the key, which is not kept: what is posting to the field, and since when.
        "field_devices": [{"farm_id": d.farm_id, "name": d.label, "sends": d.kind, "readings": d.readings,
                           "stopped": d.revoked_at is not None, "added": _iso(d.created_at),
                           "last_reading": _iso(d.last_seen_at)}
                          for d in _rows(db, FarmDevice, by_farm(FarmDevice))],
        "alerts": [{"target": a.target, "level": a.level, "issued_on": _iso(a.issued_on),
                    "what_you_found": a.outcome} for a in _rows(db, Alert, by_farm(Alert))],
        "weather_notices": [{"rule": n.rule, "severity": n.severity, "category": n.category,
                             "values": n.values, "key": n.dedupe_key, "valid_until": _iso(n.valid_until),
                             "crop": next((f.crop for f in farms if f.id == n.farm_id), None),
                             "sent": _iso(n.created_at), "read": _iso(n.read_at)}
                            for n in _rows(db, Notice, by_farm(Notice))],
        "sprays": [{"product": s.product, "at": _iso(s.sprayed_at)} for s in _rows(db, SprayLog, by_farm(SprayLog))],
        "emails_we_sent": [{"kind": e.kind, "subject": e.subject, "to": e.to_addr, "status": e.status,
                            "at": _iso(e.sent_at)} for e in _rows(db, EmailLog, by_farm(EmailLog))],
        # Both ways: what we texted them, and what they texted back.
        "sms": [{"direction": m.direction, "kind": m.kind, "text": m.body, "status": m.status,
                 "at": _iso(m.at)} for m in _rows(db, SmsLog, by_farm(SmsLog))],
        # The phones that get their warnings: when each was added and last
        # reached. The push address itself is a key to that phone, not
        # something a person can read.
        "devices": [{"added": _iso(p.created_at), "last_reached": _iso(p.last_ok_at)}
                    for p in _rows(db, PushSubscription, by_farm(PushSubscription))]
        # And an officer's browsers, told when a case lands on their desk.
        + [{"added": _iso(p.created_at), "last_reached": None}
           for p in _rows(db, OfficerPushSubscription, OfficerPushSubscription.user_id == user.id)],
        "sign_ins": [{"started": _iso(x.created_at), "last_seen": _iso(x.last_seen_at),
                      "ended": _iso(x.revoked_at), "device": x.user_agent}
                     for x in _rows(db, UserSession, UserSession.user_id == user.id)]
        # The browsers remembered as theirs (auth.known_device): when each was
        # first and last used to sign in. The cookie's hash is a key, not
        # something a person can read, so it stays out, as the push address does.
        + [{"started": _iso(k.created_at), "last_seen": _iso(k.last_used_at), "ended": None,
            "device": None, "remembered_browser": True}
           for k in _rows(db, OwnBrowser, OwnBrowser.user_id == user.id)],
        # The browsers recognised by their fingerprint (app.browsers): an
        # officer's, and any a farmer chose to trust. Never the stored hash.
        "known_browsers": [{"browser": browsers.describe(k.user_agent), "first_seen": _iso(k.first_seen_at),
                            "last_seen": _iso(k.last_seen_at), "one_tap_until": _iso(k.trusted_until)}
                           for k in _rows(db, KnownDevice, KnownDevice.user_id == user.id)],
        # An officer's own work, which is about them as much as the fields.
        "officer_actions": [{"action": a.action, "subject": a.subject, "subject_id": a.subject_id,
                             "at": _iso(a.at)} for a in _rows(db, OfficerAction, OfficerAction.actor_id == user.id)],
        "officer_advisories": [{"target": a.target, "crop": a.crop, "districts": a.districts, "level": a.level,
                                "note": a.note, "at": _iso(a.issued_at)}
                               for a in _rows(db, OfficerAdvisory, OfficerAdvisory.issued_by == user.id)],
    }


def close_officer(db: Session, user: User, *, itself: bool = False) -> dict:
    """Erase an officer: the person goes, the record of official acts stays.

    What goes: name, email, phone, everything they gave at sign-up (post,
    employee id, office, referee), their sign-ins, browsers and devices. Their
    address is free again, so they can sign up afresh.

    What happens to their work: a case still waiting on their desk goes back to
    the queue, since a farmer must not wait on an account that no longer exists,
    and they are dropped from every "passed over" list.

    What stays: the verdicts they gave, the advisories they issued and the
    office's audit trail, with the name each was recorded with. These are
    official acts that reached farmers, and a district has to be able to answer
    for them. The account row stays too, as a nameless placeholder they point to.

    `itself`: the officer asked for it from their own record, rather than the
    office from a shell (app.admin, which writes its own line). Commits, and
    returns what was erased and what was kept, so the officer is told."""
    if user.role != "expert":
        raise ValueError("close_officer closes an officer's account")
    # The badge goes first: their open cases, their trap keys and any one-tap
    # way back in go with it (office.set_verified).
    released = (office.set_verified(db, user.id, False, log=False)["released"]
                if db.get(ExpertProfile, user.id) is not None else 0)
    for case in db.scalars(select(Case).where(Case.passed_over.is_not(None))).all():
        if user.id in (case.passed_over or []):
            case.passed_over = [x for x in case.passed_over if x != user.id]
    gone_to = [x for x in (user.email, user.phone, user.pending_email, user.pending_phone) if x]
    for model, where in (
        (UserSession, UserSession.user_id == user.id),
        (OwnBrowser, OwnBrowser.user_id == user.id),
        (KnownDevice, KnownDevice.user_id == user.id),
        (OfficerPushSubscription, OfficerPushSubscription.user_id == user.id),
        (OtpChallenge, OtpChallenge.destination.in_(gone_to)),
    ):
        for row in db.scalars(select(model).where(where)).all():
            db.delete(row)
    profile = db.get(ExpertProfile, user.id)
    if profile is not None:
        db.delete(profile)

    def count(model, *where) -> int:
        return db.scalar(select(func.count(model.id)).where(*where)) or 0

    kept = {
        "office_actions": count(OfficerAction, OfficerAction.actor_id == user.id),
        "advisories_issued": count(OfficerAdvisory, OfficerAdvisory.issued_by == user.id),
        # The verdicts they gave, as "Resolved by me" lists them (routers/expert.py _desk).
        "cases_answered": count(Case, Case.status == "resolved", or_(
            Case.resolved_by == user.id,
            and_(Case.resolved_by.is_(None), Case.assigned_to == user.id,
                 select(Confirmation.id).where(Confirmation.case_id == Case.id).exists()))),
    }
    if itself:
        # Without a name or an address: this is what they asked to have removed.
        office.record(db, actor=None, demo=bool(user.is_demo), action="close_officer", subject="officer",
                      subject_id=user.id, detail={"via": "their own record", "released": released})
    user.name = ERASED_NAME
    user.email = user.phone = user.pending_email = user.pending_phone = None
    user.email_pref = user.sms_pref = "off"
    db.commit()
    return {"cases_released": released, "kept_as_official_record": kept}


def erase_account(db: Session, user: User) -> dict:
    """Erase the person. Keep the district's disease record, with nobody in it.

    Returns what was removed, so the farmer is told rather than reassured.
    A farmer's account only: an officer's leaves their official acts behind it
    (close_officer)."""
    if user.role != "farmer":
        raise ValueError("erase_account erases a farmer's account")
    farms = _farms(db, user)
    farm_ids = [f.id for f in farms]
    problem_ids = list(db.scalars(select(Problem.id).where(Problem.farm_id.in_(farm_ids))).all()) \
        if farm_ids else []

    photos = photos_of(db, problem_ids)   # read now: the paths are cleared below
    if problem_ids:
        for d in db.scalars(select(Diagnosis).where(Diagnosis.problem_id.in_(problem_ids))).all():
            d.image_path = None
            d.topk = []       # the model's ranked guesses about this field
            d.heatmap = null()   # and where on their leaf it looked
        for p in db.scalars(select(Problem).where(Problem.id.in_(problem_ids))).all():
            p.client_ref = None   # the phone's own name for the photo
        # The verdict is the district's record; what the expert wrote about
        # this farmer's field, in their own words, is not.
        for c in db.scalars(select(Confirmation).where(Confirmation.problem_id.in_(problem_ids))).all():
            c.notes = c.notes_lang = None
            # Nor is its copy in each language it was translated into. SQL's
            # NULL: a plain None is saved as the JSON word "null".
            c.notes_i18n = null()
    office.forget_words(db, farm_ids=farm_ids, problem_ids=problem_ids)

    # Everything that is about the person or their doorstep rather than about a
    # disease in a district.
    for model, where in (
        (Observation, Observation.problem_id.in_(problem_ids) if problem_ids else None),
        # What was asked about their field and what they answered, every call
        # and visit, and what officers said to each other about it.
        (CaseMessage, CaseMessage.problem_id.in_(problem_ids) if problem_ids else None),
        (CaseOpinion, CaseOpinion.case_id.in_(select(Case.id).where(Case.problem_id.in_(problem_ids)))
         if problem_ids else None),
        (FarmerContact, FarmerContact.farm_id.in_(farm_ids) if farm_ids else None),
        (LiveScan, LiveScan.farm_id.in_(farm_ids) if farm_ids else None),
        (Notice, Notice.farm_id.in_(farm_ids) if farm_ids else None),
        # The person's phones, by field and by account: a phone registered by
        # this farmer hears about all their fields, whichever one it is on.
        (PushSubscription, or_(PushSubscription.user_id == user.id,
                               *([PushSubscription.farm_id.in_(farm_ids)] if farm_ids else []))),
        (EmailLog, EmailLog.farm_id.in_(farm_ids) if farm_ids else None),
        # The texts we sent and the farmer's own replies to them.
        (SmsLog, SmsLog.farm_id.in_(farm_ids) if farm_ids else None),
        (SprayLog, SprayLog.farm_id.in_(farm_ids) if farm_ids else None),
        # Before the devices: a count says which trap sent it.
        (TrapReading, TrapReading.farm_id.in_(farm_ids) if farm_ids else None),
        # Which crop they grew each year and the note they wrote at harvest:
        # a history of one field, which the rounded coordinates below would
        # still tie to a family.
        (Season, Season.farm_id.in_(farm_ids) if farm_ids else None),
        # A device key outlives a session by design, so erasure has to take it:
        # a probe left holding a live token would go on writing readings into
        # the record of a person who asked to be forgotten.
        (FarmDevice, FarmDevice.farm_id.in_(farm_ids) if farm_ids else None),
        (SensorReading, SensorReading.farm_id.in_(farm_ids) if farm_ids else None),
        (FollowUp, FollowUp.problem_id.in_(problem_ids) if problem_ids else None),
        (Advisory, Advisory.problem_id.in_(problem_ids) if problem_ids else None),
        (UserSession, UserSession.user_id == user.id),
        (OwnBrowser, OwnBrowser.user_id == user.id),
        (KnownDevice, KnownDevice.user_id == user.id),
        # An officer's browsers, told when a case lands on their desk.
        (OfficerPushSubscription, OfficerPushSubscription.user_id == user.id),
        # A one-time code is keyed by where it was sent, not by who it was for.
        (OtpChallenge, OtpChallenge.destination.in_([x for x in (user.email, user.phone, user.pending_email,
                                                                    user.pending_phone) if x])),
    ):
        if where is None:
            continue
        for row in db.scalars(select(model).where(where)).all():
            db.delete(row)

    # The farm itself stops being a place: the district stays, because that is
    # what a hotspot is counted in; the corner of the village does not.
    for farm in farms:
        farm.user_id = None
        farm.farmer_name = ERASED_NAME
        farm.phone = farm.email = farm.email_token = None
        farm.email_pref = farm.sms_pref = "off"   # nobody is left to write to
        # What they told us about this one plot: a variety and a soil card
        # reading point at a family in a village as well as a name does.
        farm.variety = farm.soil = farm.soil_ph = farm.soil_ph_on = farm.irrigation = farm.irrigated_on = None
        polygons.let_go(db, farm)
        farm.village = farm.taluka = None
        farm.lat, farm.lon = round(farm.lat, 1), round(farm.lon, 1)   # ~11 km: a district, not a doorstep

    # An open case cannot be worked on by an officer any more: there is nobody
    # to tell the answer to.
    if problem_ids:
        for case in db.scalars(select(Case).where(Case.problem_id.in_(problem_ids),
                                                  Case.status.in_(("open", "pending_lab")))).all():
            case.status = "resolved"
            case.resolved_at = clock.now()
        # Nor is there anybody left to carry a sample. What came back from one
        # stays, like the verdict it checked: it is the district's record. The
        # laboratory's words about this farmer's field go, like the expert's.
        services.withdraw_referrals(db, problem_ids)
        for r in db.scalars(select(LabReferral).where(LabReferral.problem_id.in_(problem_ids))).all():
            r.result_notes = r.notes_lang = None

    # The keys on this farmer's own fields went above. One they made on a field
    # that is somebody else's now goes on counting; only who set it up goes.
    for device in db.scalars(select(FarmDevice).where(FarmDevice.created_by == user.id)).all():
        device.created_by = None

    profile = db.get(FarmerProfile, user.id)
    if profile is not None:
        db.delete(profile)
    db.delete(user)
    db.commit()
    gone = forget_photos(photos)   # the files, not only the rows
    polygons.after_commit(db)      # the exact square around each field, at the satellite provider
    return {"farms": len(farms), "problems": len(problem_ids), "photographs": gone}
