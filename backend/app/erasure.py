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
                     email and SMS we sent them and every reply, and every photograph they uploaded —
                     the files, not only the rows.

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

from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.config import UPLOAD_DIR
from app import devices
from app.models import (
    Advisory,
    Alert,
    Case,
    Diagnosis,
    EmailLog,
    ExpertProfile,
    Farm,
    FarmerProfile,
    FollowUp,
    LiveScan,
    Notice,
    Observation,
    OfficerAction,
    OfficerAdvisory,
    OtpChallenge,
    Problem,
    PushSubscription,
    SensorReading,
    SmsLog,
    SprayLog,
    TrapReading,
    User,
    KnownDevice,
    UserSession,
)


def _farms(db: Session, user: User) -> list[Farm]:
    return list(db.scalars(select(Farm).where(Farm.user_id == user.id)).all())


def _officer_section(db: Session, user: User) -> dict:
    """An officer's own record and the work it is attached to; {} for a farmer."""
    p = db.get(ExpertProfile, user.id)
    if user.role != "expert" or p is None:
        return {}
    return {
        "designation": p.designation, "department": p.department, "organisation": p.organisation,
        "employee_id": p.employee_id, "qualification": p.qualification,
        "qualification_other": p.qualification_other, "salutation": p.salutation,
        "speciality_other": p.speciality_other,
        "experience_years": p.experience_years, "districts": p.districts, "crops": p.crops,
        "office_address": p.office_address, "office_phone": p.office_phone,
        "reporting_officer": p.reporting_name, "verified": p.verified,
        "cases_assigned": len(db.scalars(select(Case.id).where(Case.assigned_to == user.id)).all()),
        "office_actions": len(db.scalars(select(OfficerAction.id).where(OfficerAction.actor_id == user.id)).all()),
        "advisories_issued": len(db.scalars(select(OfficerAdvisory.id).where(OfficerAdvisory.issued_by == user.id)).all()),
    }


def export_account(db: Session, user: User) -> dict:
    """Everything this account holds, in one readable file.

    Written for the farmer who asked for it rather than for a machine: the
    fields are the ones they gave or were shown, with the words they were
    shown them in."""
    profile = db.get(FarmerProfile, user.id)
    farms = _farms(db, user)
    farm_ids = [f.id for f in farms]
    problems = list(db.scalars(select(Problem).where(Problem.farm_id.in_(farm_ids))).all()) if farm_ids else []
    problem_ids = [p.id for p in problems]

    def rows(model, where):
        return list(db.scalars(select(model).where(where)).all()) if farm_ids else []

    return {
        "exported_at": datetime.now().isoformat(),
        "account": {"name": user.name, "phone": user.phone, "email": user.email,
                    "email_not_yet_confirmed": user.pending_email,
                    "role": user.role, "language": user.lang,
                    "joined": user.created_at.isoformat() if getattr(user, "created_at", None) else None},
        "profile": {"district": profile.district, "taluka": profile.taluka, "village": profile.village,
                    "total_land_acres": profile.total_land_acres,
                    "consent_given_at": profile.consent_at.isoformat() if profile.consent_at else None}
        if profile else None,
        "farms": [{"id": f.id, "crop": f.crop, "variety": f.variety, "area_acres": f.area_acres,
                   "sowing_date": f.sowing_date.isoformat() if f.sowing_date else None,
                   "district": f.district, "village": f.village,
                   "location": {"lat": f.lat, "lon": f.lon}} for f in farms],
        "problems": [{"id": p.id, "farm_id": p.farm_id, "target": p.target, "status": p.status,
                      "opened": p.opened_at.isoformat() if p.opened_at else None} for p in problems],
        "photographs": [{"problem_id": d.problem_id, "file": d.image_path,
                         "what_the_app_said": d.gate_outcome, "why": d.gate_reason}
                        for d in (db.scalars(select(Diagnosis)
                                             .where(Diagnosis.problem_id.in_(problem_ids))).all()
                                  if problem_ids else [])],
        "alerts": [{"target": a.target, "level": a.level, "issued_on": a.issued_on.isoformat(),
                    "what_you_found": a.outcome} for a in rows(Alert, Alert.farm_id.in_(farm_ids))],
        "sprays": [{"product": s.product, "at": s.sprayed_at.isoformat() if s.sprayed_at else None}
                   for s in rows(SprayLog, SprayLog.farm_id.in_(farm_ids))],
        "emails_we_sent": [{"kind": e.kind, "subject": e.subject,
                            "at": e.sent_at.isoformat() if e.sent_at else None}
                           for e in rows(EmailLog, EmailLog.farm_id.in_(farm_ids))],
        # An officer's record as they gave it at sign-up, and what they did.
        "officer": _officer_section(db, user),
        # An officer's browsers, as the app recognises them (app.devices): the
        # browser and dates, never the stored fingerprint hash.
        "devices": [{"browser": devices.describe(d.user_agent),
                     "first_seen": d.first_seen_at.isoformat() if d.first_seen_at else None,
                     "last_seen": d.last_seen_at.isoformat() if d.last_seen_at else None,
                     "trusted_for_one_tap_sign_in": bool(d.trusted_until)}
                    for d in db.scalars(select(KnownDevice).where(KnownDevice.user_id == user.id)).all()],
        # Both ways: what we texted them, and what they texted back.
        "sms": [{"direction": m.direction, "kind": m.kind, "text": m.body, "status": m.status,
                 "at": m.at.isoformat() if m.at else None}
                for m in rows(SmsLog, SmsLog.farm_id.in_(farm_ids))],
    }


ERASED_OFFICER = "(erased officer)"


def erase_officer(db: Session, user: User) -> dict:
    """Erase an officer: the person goes, the record of official acts stays.

    What goes: name, email, phone, the profile they signed up with (employee
    id, office, reporting officer), their sessions, browsers and codes. Their
    address is free again, so they can sign up afresh.

    What happens to their work: a case still waiting on their desk goes back to
    the district's queue — a farmer must not wait on an account that no longer
    exists — and they are dropped from every "passed over" list.

    What stays: the office's audit trail, the advisories they issued and the
    verdicts they gave. These are official acts that reached farmers, and a
    district has to be able to answer for them; each already carries the name
    frozen at the time. The DPDP Act keeps that open where a record must be
    kept. The account row stays too, as a nameless placeholder those records
    point to, so nothing that references it has to be rewritten or lost.

    Returns what was erased and what was kept, so the officer is told."""
    released = 0
    for case in db.scalars(select(Case).where(Case.assigned_to == user.id)).all():
        if case.status == "open":
            case.assigned_to = None
            case.assigned_at = None
            case.response_due_at = None
            released += 1
    for case in db.scalars(select(Case).where(Case.passed_over.is_not(None))).all():
        if user.id in (case.passed_over or []):
            case.passed_over = [x for x in case.passed_over if x != user.id]

    for model, where in (
        (UserSession, UserSession.user_id == user.id),
        (KnownDevice, KnownDevice.user_id == user.id),
        (OtpChallenge, OtpChallenge.destination.in_([x for x in (user.email, user.phone, user.pending_email) if x])),
    ):
        for row in db.scalars(select(model).where(where)).all():
            db.delete(row)
    profile = db.get(ExpertProfile, user.id)
    if profile is not None:
        db.delete(profile)

    kept = {
        "office_actions": len(db.scalars(select(OfficerAction.id).where(OfficerAction.actor_id == user.id)).all()),
        "advisories_issued": len(db.scalars(select(OfficerAdvisory.id).where(OfficerAdvisory.issued_by == user.id)).all()),
        "cases_answered": len(db.scalars(select(Case.id).where(
            or_(Case.resolved_by == user.id, Case.assigned_to == user.id), Case.status == "resolved")).all()),
    }
    user.name = ERASED_OFFICER
    user.email = user.phone = user.pending_email = None
    user.email_pref = user.sms_pref = "off"
    db.commit()
    return {"cases_released": released, "kept_as_official_record": kept}


def erase_account(db: Session, user: User) -> dict:
    """Erase the person. Keep the district's disease record, with nobody in it.

    Returns what was removed, so the farmer is told rather than reassured."""
    if user.role == "expert":
        return erase_officer(db, user)
    farms = _farms(db, user)
    farm_ids = [f.id for f in farms]
    problem_ids = list(db.scalars(select(Problem.id).where(Problem.farm_id.in_(farm_ids))).all()) \
        if farm_ids else []

    photos = 0
    if problem_ids:
        for d in db.scalars(select(Diagnosis).where(Diagnosis.problem_id.in_(problem_ids))).all():
            if d.image_path:
                path = UPLOAD_DIR / d.image_path
                path.unlink(missing_ok=True)          # the file, not only the row
                d.image_path = None
                photos += 1
            d.topk = []       # the model's ranked guesses about this field

    # Everything that is about the person or their doorstep rather than about a
    # disease in a district.
    for model, where in (
        (Observation, Observation.problem_id.in_(problem_ids) if problem_ids else None),
        (LiveScan, LiveScan.farm_id.in_(farm_ids) if farm_ids else None),
        (Notice, Notice.farm_id.in_(farm_ids) if farm_ids else None),
        (PushSubscription, PushSubscription.farm_id.in_(farm_ids) if farm_ids else None),
        (EmailLog, EmailLog.farm_id.in_(farm_ids) if farm_ids else None),
        # The texts we sent and the farmer's own replies to them.
        (SmsLog, SmsLog.farm_id.in_(farm_ids) if farm_ids else None),
        (SprayLog, SprayLog.farm_id.in_(farm_ids) if farm_ids else None),
        (SensorReading, SensorReading.farm_id.in_(farm_ids) if farm_ids else None),
        (TrapReading, TrapReading.farm_id.in_(farm_ids) if farm_ids else None),
        (FollowUp, FollowUp.problem_id.in_(problem_ids) if problem_ids else None),
        (Advisory, Advisory.problem_id.in_(problem_ids) if problem_ids else None),
        (UserSession, UserSession.user_id == user.id),
        (KnownDevice, KnownDevice.user_id == user.id),
        # A one-time code is keyed by where it was sent, not by who it was for.
        (OtpChallenge, OtpChallenge.destination.in_([x for x in (user.email, user.phone) if x])),
    ):
        if where is None:
            continue
        for row in db.scalars(select(model).where(where)).all():
            db.delete(row)

    # The farm itself stops being a place: the district stays, because that is
    # what a hotspot is counted in; the corner of the village does not.
    for farm in farms:
        farm.user_id = None
        farm.farmer_name = "(erased)"
        farm.phone = farm.email = farm.email_token = None
        farm.village = farm.taluka = None
        farm.lat, farm.lon = round(farm.lat, 1), round(farm.lon, 1)   # ~11 km: a district, not a doorstep

    # An open case cannot be worked on by an officer any more: there is nobody
    # to tell the answer to.
    if problem_ids:
        for case in db.scalars(select(Case).where(Case.problem_id.in_(problem_ids),
                                                  Case.status == "open")).all():
            case.status = "resolved"
            case.resolved_at = datetime.now()

    profile = db.get(FarmerProfile, user.id)
    if profile is not None:
        db.delete(profile)
    db.delete(user)
    db.commit()
    return {"farms": len(farms), "problems": len(problem_ids), "photographs": photos}
