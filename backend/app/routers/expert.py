"""Agronomist / extension-officer queue: pre-packed case bundles, one-screen
decisions. Every verdict becomes a labelled field confirmation."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app import auth, office, services
from app.db import get_db
from app.kb import KB, get_kb
from app.models import Case, Farm, LabReferral, Problem

router = APIRouter(prefix="/api/cases", tags=["expert"],
                   dependencies=[Depends(auth.require("expert")), Depends(auth.require_verified)])


@router.get("")
def list_cases(status: Literal["open", "pending_lab", "resolved", "all"] = "open",
               scope: Literal["mine", "all", "unassigned"] = "all",
               district: str | None = None, crop: str | None = None, target: str | None = None,
               severity: str | None = None, overdue: bool = False, snoozed: bool = False,
               q_text: str | None = None,
               sort: Literal["oldest", "newest", "waiting"] = "oldest",
               lang: str = "en",
               request: Request = None, db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """What this officer has to answer, narrowed the way they narrow it: one
    district, one crop, one problem, or only what has been waiting too long.

    An officer sees the cases the system routed to them. They are not shown
    their colleagues' — a case carries a farmer's name, their village and
    photographs of their field, and a district's staff have no reason to read
    one another's. A supervisor sees the whole queue, which is what `scope`
    is for; for everybody else it is their own desk whatever they ask for."""
    me = auth.current_user(request, db)
    boss = services.is_supervisor(db, me)
    q = (select(Case).join(Problem, Problem.id == Case.problem_id)
         .join(Farm, Farm.id == Problem.farm_id))
    if me is not None:
        # Showcase data and real farmers' fields never appear in the same queue.
        q = q.where(Farm.is_demo.is_(me.is_demo))
    if status != "all":
        q = q.where(Case.status == status)
    if not boss and me is not None:
        # Unplaced cases are included: nobody covers that district yet, so they
        # belong to whoever can take them rather than to nobody.
        q = q.where(or_(Case.assigned_to == me.id, Case.assigned_to.is_(None)))
    elif scope == "mine":
        q = q.where(or_(Case.assigned_to == (me.id if me else None), Case.assigned_to.is_(None)))
    elif scope == "unassigned":
        q = q.where(Case.assigned_to.is_(None))
    if district:
        q = q.where(Farm.district == district)
    if crop:
        q = q.where(Farm.crop == crop)
    if severity:
        q = q.where(Problem.severity == severity)
    if target:
        q = q.where(Problem.target == target)
    if overdue:
        q = q.where(Case.created_at < datetime.now() - timedelta(hours=office.SLA_HOURS))
    # A snoozed case is out of the way until its time comes, not gone.
    q = (q.where(Case.snoozed_until.is_not(None), Case.snoozed_until > datetime.now()) if snoozed
         else q.where(or_(Case.snoozed_until.is_(None), Case.snoozed_until <= datetime.now())))
    if q_text:
        like = f"%{q_text.strip()}%"
        q = q.where(or_(Farm.farmer_name.ilike(like), Farm.village.ilike(like), Farm.district.ilike(like)))
    q = q.order_by(Case.created_at.asc() if sort in ("oldest", "waiting") else Case.created_at.desc())
    cases = db.scalars(q).all()
    # One trip for the briefs, one for the problems and their farms and photos:
    # the queue is read over a remote database, so per-case queries show.
    briefs = services.case_briefs(db, cases)
    problems = {
        p.id: p for p in db.scalars(
            select(Problem)
            .where(Problem.id.in_([c.problem_id for c in cases]))
            .options(joinedload(Problem.farm), selectinload(Problem.diagnoses))
        ).unique().all()
    } if cases else {}
    out = []
    for c in cases:
        problem = problems.get(c.problem_id)
        if problem is None:
            continue
        farm: Farm = problem.farm
        last = problem.diagnoses[-1] if problem.diagnoses else None
        top = last.topk[0] if last and last.topk else None
        out.append(briefs[c.id] | {
            "created_at": c.created_at.isoformat() if c.created_at else None,
            "farm_id": farm.id, "farmer_name": farm.farmer_name, "district": farm.district,
            "crop": farm.crop, "severity": problem.severity,
            "photo": services._image_url(last.image_path) if last else None,
            "model_top": services._pred_view(kb, services.gate.Prediction(top["target"], top["confidence"]), lang)
            if top else None,
            "is_stub": last.is_stub if last else None,
        })
    return out


def _case_for(request: Request, db: Session, case_id: int) -> Case:
    """The case, if this account is allowed to see it. A demo reviewer asking
    for a real farmer's case is told the same thing as for an id that does not
    exist — it is not theirs to know about."""
    case = db.get(Case, case_id)
    if case is None or not services.case_is_visible_to(db, case, auth.current_user(request, db)):
        raise HTTPException(404, "case not found")
    return case


@router.get("/{case_id}")
def get_case(case_id: int, request: Request, lang: str = "en",
             db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    return services.case_bundle(db, kb, _case_for(request, db, case_id), lang)


class BulkIn(BaseModel):
    case_ids: list[int] = Field(min_length=1, max_length=200)
    to_user_id: int | None = None
    """None = give each case to whichever officer is freest at that moment."""


@router.post("/bulk/assign", dependencies=[Depends(auth.require_supervisor)])
def bulk_assign(body: BulkIn, request: Request, db: Session = Depends(get_db)):
    """Move a selection of cases at once — a morning's triage in one press."""
    me = auth.current_user(request, db)
    moved, skipped = 0, 0
    for case_id in body.case_ids:
        case = db.get(Case, case_id)
        if case is None or case.status != "open" or not services.case_is_visible_to(db, case, me):
            skipped += 1
            continue
        services.reassign_case(db, case, body.to_user_id)
        moved += 1
    if moved:
        office.record(db, actor=me, action="bulk_assign", subject="cases",
                      detail={"moved": moved, "to_user_id": body.to_user_id})
    db.commit()
    return {"moved": moved, "skipped": skipped}


class SnoozeIn(BaseModel):
    hours: int = Field(default=24, ge=1, le=24 * 30)
    note: str | None = Field(default=None, max_length=200)


@router.post("/{case_id}/snooze")
def snooze(case_id: int, body: SnoozeIn, request: Request, db: Session = Depends(get_db)):
    """Set a case aside — waiting on a lab, or on a better photo — and have it
    come back on its own rather than be forgotten at the bottom of a list."""
    case = _case_for(request, db, case_id)
    if case.status != "open":
        raise HTTPException(409, "this case is with a laboratory" if case.status == "pending_lab"
                            else "case is already resolved")
    case.snoozed_until = datetime.now() + timedelta(hours=body.hours)
    office.record(db, actor=auth.current_user(request, db), action="snooze", subject="case",
                  subject_id=case.id, detail={"hours": body.hours, "note": body.note})
    db.commit()
    return services.case_brief(db, case) | {"snoozed_until": case.snoozed_until.isoformat()}


@router.post("/{case_id}/wake")
def wake(case_id: int, request: Request, db: Session = Depends(get_db)):
    """Back into the queue now."""
    case = _case_for(request, db, case_id)
    case.snoozed_until = None
    db.commit()
    return services.case_brief(db, case)


@router.get("/since/{case_id}")
def since(case_id: int, request: Request, db: Session = Depends(get_db)):
    """How many cases have arrived since the one the screen last saw, so an open
    queue can say "three new" instead of quietly going stale."""
    me = auth.current_user(request, db)
    q = (select(func.count(Case.id)).join(Problem, Problem.id == Case.problem_id)
         .join(Farm, Farm.id == Problem.farm_id)
         .where(Case.id > case_id, Case.status == "open"))
    if me is not None:
        q = q.where(Farm.is_demo.is_(me.is_demo))
    return {"new_cases": db.scalar(q) or 0}


class ReassignIn(BaseModel):
    to_user_id: int | None = None
    """None = let the router pick whoever is freest."""


@router.post("/{case_id}/reassign")
def reassign(case_id: int, body: ReassignIn, request: Request, db: Session = Depends(get_db)):
    """Hand a case back: wrong speciality, or off for the day.

    An ordinary officer may give a case up but not give it to a person: the
    system routes it, which is what keeps "who is carrying what" out of the
    hands of whoever asks loudest. Naming the next holder is a supervisor's
    decision, and it is recorded as one."""
    me = auth.current_user(request, db)
    if body.to_user_id is not None and not services.is_supervisor(db, me):
        raise HTTPException(403, "the system routes cases; ask a supervisor to place one by name")
    case = _case_for(request, db, case_id)
    if case.status != "open":
        raise HTTPException(409, "case is already resolved")
    try:
        picked = services.reassign_case(db, case, body.to_user_id)
    except ValueError:
        raise HTTPException(400, "not an officer") from None
    office.record(db, actor=auth.current_user(request, db), action="reassign", subject="case",
                  subject_id=case.id, detail={"to_user_id": picked})
    db.commit()
    return services.case_brief(db, case) | {"assigned_to": picked}


@router.get("/officers/list", dependencies=[Depends(auth.require_supervisor)])
def officers(request: Request, district: str | None = None, db: Session = Depends(get_db)):
    """Who is carrying what — a supervisor's view, for placing a backlog.

    It was every officer's view, which made the district's staffing, each
    colleague's load and the names behind it readable by anyone who signed up
    and was verified."""
    me = auth.current_user(request, db)
    return services.workload(db, district, demo=bool(me and me.is_demo))


class ResolveIn(BaseModel):
    verdict: Literal["confirmed", "corrected"]
    final_label: str
    expert_name: str = Field(min_length=1, max_length=80)
    notes: str | None = Field(default=None, max_length=2000)
    referred_to_lab: bool = False
    lab_id: str | None = Field(default=None, max_length=40)
    """Which plant clinic the sample goes to (kb/plant_clinics.json). Absent
    with referred_to_lab set, the district's own centre is used."""


@router.post("/{case_id}/resolve")
def resolve(case_id: int, body: ResolveIn, request: Request, db: Session = Depends(get_db),
            kb: KB = Depends(get_kb)):
    case = _case_for(request, db, case_id)
    verdict = body.model_dump()
    expert = auth.current_user(request, db)
    if expert is not None:  # signed in: the verdict carries who gave it, not a typed name
        verdict["expert_name"] = expert.name[:80]
    try:
        out = services.resolve_case(db, kb, case, **verdict)
    except ValueError as exc:
        raise HTTPException(409 if "already" in str(exc) else 422, str(exc)) from exc
    if out.get("lab_referral"):
        office.record(db, actor=expert, action="refer_to_lab", subject="case", subject_id=case.id,
                      detail={"lab_id": out["lab_referral"]["lab"]["id"] if out["lab_referral"]["lab"] else None,
                              "label": out["final_label"]})
        db.commit()
    return out


@router.get("/labs/directory")
def labs(request: Request, district: str | None = None, crop: str | None = None, lang: str = "en",
         db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """The plant clinics a sample can go to, nearest first.

    Separate from the case bundle because an officer also looks this up
    without a case in front of them — a farmer rings and asks where to take a
    sample, and the answer is the same directory."""
    return [kb.lab_view(x, lang, district=district) for x in kb.labs_for(district, crop)]


class LabResultIn(BaseModel):
    result_label: str = Field(min_length=1, max_length=60)
    notes: str | None = Field(default=None, max_length=2000)


@router.get("/{case_id}/referral")
def referral(case_id: int, request: Request, lang: str = "en",
             db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """Where this case's sample went, and what came back."""
    case = _case_for(request, db, case_id)
    row = db.scalar(select(LabReferral).where(LabReferral.case_id == case.id)
                    .order_by(LabReferral.id.desc()))
    if row is None:
        raise HTTPException(404, "no lab referral on this case")
    problem = db.get(Problem, case.problem_id)
    return services.referral_view(kb, row, lang, district=problem.farm.district,
                                  target_kind=kb.targets.get(problem.target or "", {}).get("kind"))


class WithdrawIn(BaseModel):
    note: str | None = Field(default=None, max_length=500)


@router.post("/{case_id}/referral/withdraw")
def withdraw(case_id: int, body: WithdrawIn, request: Request, db: Session = Depends(get_db)):
    """No result is coming. The case goes back in this desk's queue, to be
    answered from what is known instead of waiting on a letter for ever."""
    case = _case_for(request, db, case_id)
    row = services.pending_referral(db, case.problem_id)
    if row is None or row.case_id != case.id:
        raise HTTPException(404, "no sample is out with a laboratory on this case")
    services.withdraw_referral(db, row, note=body.note)
    office.record(db, actor=auth.current_user(request, db), action="lab_withdrawn", subject="case",
                  subject_id=case.id, detail={"lab_id": row.lab_id, "note": body.note})
    db.commit()
    return services.case_brief(db, case)


@router.post("/{case_id}/referral/result")
def record_result(case_id: int, body: LabResultIn, request: Request,
                  db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """The clinic has answered. The verdict is amended if they disagree, the
    farmer is told, and a case that was waiting for this closes. One the farmer
    has since called worse stays open for the officer's answer."""
    case = _case_for(request, db, case_id)
    row = db.scalar(select(LabReferral).where(LabReferral.case_id == case.id,
                                              LabReferral.status == "pending"))
    if row is None:
        raise HTTPException(404, "no sample is out with a laboratory on this case")
    me = auth.current_user(request, db)
    try:
        out = services.record_lab_result(db, kb, row, result_label=body.result_label, notes=body.notes,
                                         officer_name=(me.name[:80] if me else "officer"))
    except ValueError as exc:
        raise HTTPException(409 if "already" in str(exc) else 422, str(exc)) from exc
    office.record(db, actor=me, action="lab_result", subject="case", subject_id=case.id,
                  detail={"lab_id": row.lab_id, "label": body.result_label,
                          "label_changed": out["label_changed"]})
    db.commit()
    return out
