# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Agronomist / extension-officer queue: pre-packed case bundles, one-screen
decisions. Every verdict becomes a labelled field confirmation."""

from __future__ import annotations

import hmac
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy import case as when
from sqlalchemy.orm import Session, joinedload, selectinload

from app import auth, desk, office, redecide, services, talk
from app.db import get_db
from app.kb import KB, get_kb
from app.models import (Case, CaseMessage, CaseOpinion, Confirmation, ExpertProfile, Farm, LabReferral,
                        OfficerPushSubscription, Problem, User)
from app.routers.weather import _push_host_allowed
from app import clock

router = APIRouter(prefix="/api/cases", tags=["expert"],
                   dependencies=[Depends(auth.require("expert")), Depends(auth.require_verified)])


def _narrowed(q, district: str | None, crop: str | None, target: str | None, severity: str | None,
              overdue: bool, q_text: str | None):
    """The queue's own filters, for the list and for the count of what is new
    in it: counted without them, "3 new - show" opened a list with none."""
    if district:
        q = q.where(Farm.district == district)
    if crop:
        q = q.where(Farm.crop == crop)
    if severity:
        q = q.where(Problem.severity == severity)
    if target:
        q = q.where(Problem.target == target)
    if overdue:
        q = q.where(*_overdue())
    if q_text:
        like = f"%{q_text.strip()}%"
        q = q.where(or_(Farm.farmer_name.ilike(like), Farm.village.ilike(like), Farm.district.ilike(like)))
    return q


@router.get("")
def list_cases(status: Literal["open", "pending_lab", "resolved", "all"] = "open",
               scope: Literal["mine", "all", "unassigned"] = "all",
               district: str | None = None, crop: str | None = None, target: str | None = None,
               severity: str | None = None, overdue: bool = False, snoozed: bool = False,
               q_text: str | None = None,
               sort: Literal["oldest", "newest", "waiting"] = "oldest",
               limit: int = Query(300, ge=1, le=1000),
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
    q = _desk(select(Case), me, db, scope, answered=status == "resolved")
    if status != "all":
        q = q.where(Case.status == status)
    q = _narrowed(q, district, crop, target, severity, overdue, q_text)
    # A snoozed case is out of the way until its time comes, not gone.
    if status == "resolved":
        # A record of answers reads newest first, by when they were given; what
        # was set aside before it was answered is answered all the same.
        q = q.order_by(Case.resolved_at.desc().nulls_last(), Case.id.desc()).limit(limit)
    else:
        q = q.where(*_snoozed(snoozed))
        # A farmer waiting on a person comes before the office checking its own
        # model, whichever way the list is sorted. First among the farmers' cases,
        # the crop that is getting worse while it waits. Then one the deployed
        # model would now answer: a one-press confirm, so the farmer waiting on
        # it is not behind the cases that need real work.
        q = q.order_by((Case.reason == services.AI_AUDIT).asc(),
                       when(((Case.reason != services.AI_AUDIT) & talk.urgent(), 0), else_=1),
                       (Case.reason == redecide.NOW_CONFIDENT_REASON).desc(),
                       Case.created_at.asc() if sort in ("oldest", "waiting") else Case.created_at.desc())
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
    # What each answered case was answered with: the last verdict on it.
    done = [c.id for c in cases if c.status == "resolved"]
    verdicts: dict[int, Confirmation] = {}
    if done:
        for conf in db.scalars(select(Confirmation).where(Confirmation.case_id.in_(done))
                               .order_by(Confirmation.id)).all():
            verdicts[conf.case_id] = conf
    referrals = services.latest_referrals(db, [c.problem_id for c in cases if c.id in verdicts])
    marks = talk.row_marks(db, cases)
    out = []
    for c in cases:
        problem = problems.get(c.problem_id)
        if problem is None:
            continue
        farm: Farm = problem.farm
        last = services.model_read(problem.diagnoses)
        top = last.topk[0] if last and last.topk else None
        out.append(briefs[c.id] | marks[c.id] | {
            # Closed on the farmer's word that it is better, with no verdict.
            "closed_better": c.status == "resolved" and c.id not in verdicts and c.resolved_by is not None,
            "created_at": c.created_at.isoformat() if c.created_at else None,
            "farm_id": farm.id, "farmer_name": farm.farmer_name, "district": farm.district,
            "crop": farm.crop, "severity": problem.severity,
            "photo": services._image_url(last.image_path) if last else None,
            "model_top": services._pred_view(kb, services.gate.Prediction(top["target"], top["confidence"]), lang)
            if top else None,
            "is_stub": last.is_stub if last else None,
            "resolved_at": c.resolved_at.isoformat() if c.resolved_at else None,
            "verdict": _verdict_row(kb, verdicts.get(c.id), referrals.get(c.problem_id), lang),
        })
    return out


def _desk(q, me, db: Session, scope: str = "all", *, answered: bool = False):
    """Narrow a query over cases to the ones this account works.

    An officer sees the cases the system routed to them and the ones nobody
    holds yet: nobody covers that district, so they belong to whoever can take
    them rather than to nobody. A supervisor sees the whole queue, which is
    what `scope` is for; for everybody else it is their own desk whatever they
    ask for. Every count the console shows goes through here too, so the
    number on a badge is the number of rows behind it.

    `answered`: on an officer's own desk that means the verdicts they gave,
    wherever the case was routed. The few that say no more than whose desk they
    were on are found by the desk, if there is a verdict at all: a case the
    harvest closed was answered by nobody. Never by the name on the verdict: a
    name is a field anyone can edit on their own record, and matching on it
    would let an officer list a colleague's cases by taking their name."""
    q = q.join(Problem, Problem.id == Case.problem_id).join(Farm, Farm.id == Problem.farm_id)
    if me is not None:
        # Showcase data and real farmers' fields never appear in the same queue.
        q = q.where(Farm.is_demo.is_(me.is_demo))
    boss = me is None or services.is_supervisor(db, me)
    if answered and me is not None and (not boss or scope == "mine"):
        return q.where(or_(Case.resolved_by == me.id,
                           and_(Case.resolved_by.is_(None), Case.assigned_to == me.id,
                                select(Confirmation.id).where(Confirmation.case_id == Case.id).exists())))
    if not boss:
        return q.where(or_(Case.assigned_to == me.id, Case.assigned_to.is_(None)))
    if scope == "mine":
        return q.where(or_(Case.assigned_to == (me.id if me else None), Case.assigned_to.is_(None)))
    if scope == "unassigned":
        return q.where(Case.assigned_to.is_(None))
    return q


def _overdue() -> tuple:
    """Past the district's promise to a farmer. An audit of the model's own
    advice is not a farmer waiting, so it is never overdue in this sense."""
    return (Case.created_at < clock.now() - timedelta(hours=office.SLA_HOURS),
            Case.reason != services.AI_AUDIT)


def _snoozed(on: bool) -> tuple:
    # On the office clock, the one the snooze was stamped with (services.office_now).
    now = services.office_now()
    return ((Case.snoozed_until.is_not(None), Case.snoozed_until > now) if on
            else (or_(Case.snoozed_until.is_(None), Case.snoozed_until <= now),))


@router.get("/counts")
def counts(request: Request, scope: Literal["mine", "all", "unassigned"] = "all",
           db: Session = Depends(get_db)):
    """The numbers the console carries on its badges and tiles, counted over
    exactly the cases this account's queue would list.

    The badge used to read the whole state's open cases while an officer's
    queue listed their own desk, so it said twelve over three rows."""
    me = auth.current_user(request, db)

    def n(*where) -> int:
        q = _desk(select(func.count(Case.id)), me, db, scope).where(Case.status == "open", *where)
        return db.scalar(q) or 0

    return {
        "open": n(*_snoozed(False)),
        "overdue": n(*_overdue(), *_snoozed(False)),
        "overdue_snoozed": n(*_overdue(), *_snoozed(True)),
        "unassigned": n(Case.assigned_to.is_(None), *_snoozed(False)),
        "snoozed": n(*_snoozed(True)),
        "audits": n(Case.reason == services.AI_AUDIT, *_snoozed(False)),
        "mine": n(Case.assigned_to == (me.id if me else None)) if me else 0,
        "sla_hours": office.SLA_HOURS,
    }


def _verdict_row(kb: KB, conf: Confirmation | None, referral: LabReferral | None, lang: str) -> dict | None:
    """What a resolved case was answered with, for its row in the list. Once a
    laboratory has changed the label it is the laboratory's (services.verdict_by)."""
    if conf is None:
        return None
    label = conf.final_label
    name = services.verdict_name(label, lang) or (
        services._pred_view(kb, services.gate.Prediction(label, 1.0), lang)["name"] if label else None)
    # "Something else" says nothing on its own; the note that verdict requires
    # names what it was.
    note = next(iter((services.verdict_note(conf, referral) or "").strip().splitlines()), "")
    if label == services.OTHER_VERDICT and note:
        name = f"{name}: {note[:60]}{'…' if len(note) > 60 else ''}"
    return {"verdict": conf.verdict, "final_label": label, "name": name,
            "by": services.verdict_by(kb, conf, referral, lang),
            "referred_to_lab": conf.referred_to_lab}


def _case_for(request: Request, db: Session, case_id: int) -> Case:
    """The case, if this account is allowed to see it. A demo reviewer asking
    for a real farmer's case is told the same thing as for an id that does not
    exist — it is not theirs to know about."""
    case = db.get(Case, case_id)
    if case is None or not services.case_is_visible_to(db, case, auth.current_user(request, db)):
        raise HTTPException(404, "case not found")
    return case


def _case_to_read(request: Request, db: Session, case_id: int) -> tuple[Case, bool]:
    """The case, and whether this account may only look: a colleague asked for
    their opinion reads it and says what they think. Answering it, setting it
    aside, asking the farmer and moving it all go through _case_for."""
    case, me = db.get(Case, case_id), auth.current_user(request, db)
    if case is None:
        raise HTTPException(404, "case not found")
    if services.case_is_visible_to(db, case, me):
        return case, False
    if talk.advises(db, case.id, me):
        return case, True
    raise HTTPException(404, "case not found")


# --------------------------------------------------------------------------
# This officer's browsers: told when a case lands on the desk (app.desk)
# --------------------------------------------------------------------------

class PushKeys(BaseModel):
    p256dh: str = Field(min_length=20, max_length=200)
    auth: str = Field(min_length=8, max_length=100)


class PushIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=2000, pattern=r"^https://")
    keys: PushKeys


class EndpointIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=2000)


class UnsubscribeIn(EndpointIn):
    keys: PushKeys | None = None
    """The browser's own keys, sent so the same browser may turn off a
    subscription another officer left on it (a shared office computer)."""


def _me(request: Request, db: Session):
    me = auth.current_user(request, db)
    if me is None:
        raise HTTPException(401, "sign in first")
    return me


@router.post("/push/subscribe", status_code=201)
def push_subscribe(body: PushIn, request: Request, db: Session = Depends(get_db)):
    """Tell this browser when a case reaches my desk, moves to it, or is
    about to leave it. Only a browser's own push service is accepted, for the
    reason the farmers' route gives (routers.weather._push_host_allowed)."""
    me = _me(request, db)
    if not _push_host_allowed(body.endpoint):
        raise HTTPException(422, "that is not a push service this app sends to")
    s = db.scalar(select(OfficerPushSubscription).where(OfficerPushSubscription.endpoint == body.endpoint))
    if s is None:
        db.add(OfficerPushSubscription(user_id=me.id, endpoint=body.endpoint,
                                       p256dh=body.keys.p256dh, auth=body.keys.auth))
    else:
        # A shared office computer, signed into by the next officer: the
        # browser is theirs now, not the last person's. But only the browser
        # itself can say so (_same_browser): an endpoint alone is no secret,
        # and taking one over sent a colleague's case alerts to whoever asked.
        _yours(s, me, body.keys)
        s.user_id, s.p256dh, s.auth, s.failures = me.id, body.keys.p256dh, body.keys.auth, 0
    db.commit()
    return {"subscribed": True}


def _same_browser(s: OfficerPushSubscription, keys: PushKeys | None) -> bool:
    """Whether these are the keys this subscription was made with.

    A push endpoint travels: it is in the push service's logs, in a
    screenshot of devtools, in a support ticket. The keys the browser made
    it with are what only that browser holds."""
    return keys is not None and hmac.compare_digest(s.p256dh, keys.p256dh) \
        and hmac.compare_digest(s.auth, keys.auth)


def _yours(s: OfficerPushSubscription, me, keys: PushKeys | None) -> OfficerPushSubscription:
    """The subscription, if it is this officer's or this is the browser it
    was made in; otherwise not found, as the farmers' route answers
    (routers.weather._mine), so a guess learns nothing."""
    if s.user_id != me.id and not _same_browser(s, keys):
        raise HTTPException(404, "not found")
    return s


@router.post("/push/status")
def push_status(body: EndpointIn, request: Request, db: Session = Depends(get_db)):
    """Whether this browser hears about my cases: the server's answer, not
    the browser's guess (it only knows it holds a subscription)."""
    me = _me(request, db)
    on = db.scalar(select(OfficerPushSubscription.id).where(
        OfficerPushSubscription.endpoint == body.endpoint, OfficerPushSubscription.user_id == me.id))
    return {"on": on is not None}


@router.post("/push/unsubscribe")
def push_unsubscribe(body: UnsubscribeIn, request: Request, db: Session = Depends(get_db)):
    """This browser stops hearing about cases. The same rule as subscribing:
    the officer's own, or the browser it was made in."""
    me = _me(request, db)
    s = db.scalar(select(OfficerPushSubscription).where(OfficerPushSubscription.endpoint == body.endpoint))
    if s:
        db.delete(_yours(s, me, body.keys))
        db.commit()
    return {"subscribed": False}


@router.post("/push/test")
def push_test(request: Request, db: Session = Depends(get_db)):
    """A test notification to this officer's browsers."""
    me = _me(request, db)
    out = desk.push(db, me.id, {"title": "AnnRakshak", "body": "Notifications are on for your cases.",
                                "url": "/officer/queue", "tag": "test", "severity": "info"})
    db.commit()
    return out


@router.get("/questions")
def ready_questions(lang: str = "en", kb: KB = Depends(get_kb)):
    """What an officer can ask a farmer with one press, already written in every
    language the app speaks."""
    return talk.ready_questions(kb, lang)


@router.get("/{case_id}")
def get_case(case_id: int, request: Request, lang: str = "en",
             db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    case, advising = _case_to_read(request, db, case_id)
    me = auth.current_user(request, db)
    out = services.case_bundle(db, kb, case, lang, viewer=me) | {
        "advising": advising,
        # Whether a view is waited for from the one reading. A supervisor asked
        # for theirs can read the case anyway, and was shown nowhere to say it.
        "my_opinion_asked": talk.advises(db, case.id, me)}
    if advising:
        # The farmer is their colleague's to ring, and what other advisers said
        # would only colour what this one is about to say.
        out["farm"] |= {"phone": None, "phone_held": "not_yours"}
        out["opinions"] = [o for o in out["opinions"] if me and o["adviser_id"] == me.id]
        out["may_ask_colleague"] = False
    # After the page is made up, so what was new on it is still marked new once.
    talk.read(db, case, me)
    return out


# --------------------------------------------------------------------------
# The farmer: asked, rung, and heard from
# --------------------------------------------------------------------------

NoteLang = Literal["en", "hi", "mr", "bn", "ta", "te", "kn", "ml", "gu", "pa", "od"]


def _refused(exc: ValueError) -> HTTPException:
    """A refusal from app.talk: about something that has since moved on (409),
    or about what was sent (422)."""
    late = ("already" in str(exc) or "no longer" in str(exc) or "enough" in str(exc) or "no colleague" in str(exc))
    return HTTPException(409 if late else 422, str(exc))


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=80)
    """A ready question's key, "cue:<id>" for a field check, or "own"."""
    text: str | None = Field(default=None, max_length=300)
    lang: NoteLang | None = None


@router.post("/{case_id}/ask", status_code=201, dependencies=[Depends(auth.refuse_demo)])
def ask(case_id: int, body: AskIn, request: Request, lang: str = "en", db: Session = Depends(get_db),
        kb: KB = Depends(get_kb)):
    """Ask the farmer something and set the case down until they answer."""
    case, me = _case_for(request, db, case_id), auth.current_user(request, db)
    try:
        talk.ask(db, kb, case, me, key=body.question, text=body.text, lang=_writer_lang(db, me, body.lang))
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise _refused(exc) from exc
    return talk.for_officer(db, kb, case, lang)


@router.post("/{case_id}/ask/{question_id}/withdraw", dependencies=[Depends(auth.refuse_demo)])
def withdraw_question(case_id: int, question_id: int, request: Request, lang: str = "en",
                      db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    case = _case_for(request, db, case_id)
    m = db.get(CaseMessage, question_id)
    if m is None or m.case_id != case.id:
        raise HTTPException(404, "no such question on this case")
    try:
        talk.withdraw(db, m, auth.current_user(request, db))
    except ValueError as exc:
        raise _refused(exc) from exc
    return talk.for_officer(db, kb, case, lang)


@router.post("/{case_id}/close-better", dependencies=[Depends(auth.refuse_demo)])
def close_better(case_id: int, request: Request, db: Session = Depends(get_db)):
    """The farmer says the crop is better: close the case with no verdict."""
    case = _case_for(request, db, case_id)
    try:
        services.close_better(db, case, auth.current_user(request, db))
    except ValueError as exc:
        raise _refused(exc) from exc
    return services.case_brief(db, case)


class OpinionAskIn(BaseModel):
    note: str | None = Field(default=None, max_length=400)


@router.post("/{case_id}/opinion", status_code=201, dependencies=[Depends(auth.refuse_demo)])
def ask_opinion(case_id: int, body: OpinionAskIn, request: Request, lang: str = "en",
                db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """Ask a colleague what they see. The case stays on this desk."""
    case, me = _case_for(request, db, case_id), _me(request, db)
    try:
        talk.ask_colleague(db, kb, case, me, body.note)
    except ValueError as exc:
        raise _refused(exc) from exc
    return talk.opinions(db, kb, case, lang)


class OpinionIn(BaseModel):
    label: str = Field(min_length=2, max_length=60)
    note: str | None = Field(default=None, max_length=400)


@router.post("/{case_id}/opinion/{opinion_id}", dependencies=[Depends(auth.refuse_demo)])
def give_opinion(case_id: int, opinion_id: int, body: OpinionIn, request: Request, lang: str = "en",
                 db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """The colleague's answer. Theirs alone to give, whatever their rank."""
    me = _me(request, db)
    op = db.get(CaseOpinion, opinion_id)
    if op is None or op.case_id != case_id or op.asked_to != me.id:
        raise HTTPException(404, "no such question for you")
    try:
        talk.give_opinion(db, kb, op, me, label=body.label, reply=body.note)
    except ValueError as exc:
        raise _refused(exc) from exc
    return [o for o in talk.opinions(db, kb, db.get(Case, case_id), lang) if o["adviser_id"] == me.id]


class BulkIn(BaseModel):
    case_ids: list[int] = Field(min_length=1, max_length=200)
    to_user_id: int | None = None
    """None = give each case to whichever officer is freest at that moment."""


@router.post("/bulk/assign", dependencies=[Depends(auth.require_supervisor), Depends(auth.refuse_demo)])
def bulk_assign(body: BulkIn, request: Request, db: Session = Depends(get_db),
                kb: KB = Depends(get_kb)):
    """Move a selection of cases at once — a morning's triage in one press.

    The named officer is checked once, before anything moves: a roster gone
    stale in an open tab used to reach the database as a 500 halfway down the
    selection. A case that cannot go to them (across the demo line from them)
    is skipped and counted, not a reason to fail the rest."""
    me = auth.current_user(request, db)
    if body.to_user_id is not None:
        officer = db.get(User, body.to_user_id)
        profile = db.get(ExpertProfile, body.to_user_id) if officer else None
        if (officer is None or officer.role != "expert" or profile is None or not profile.verified
                or (me is not None and bool(officer.is_demo) != bool(me.is_demo))):
            raise HTTPException(400, "not a verified officer on this side of the office")
    moved, skipped = 0, 0
    for case_id in body.case_ids:
        case = db.get(Case, case_id)
        if case is None or case.status != "open" or not services.case_is_visible_to(db, case, me):
            skipped += 1
            continue
        try:
            services.reassign_case(db, case, body.to_user_id, kb=kb)
        except ValueError:
            skipped += 1
            continue
        moved += 1
    if moved:
        # The side the cases were visible from; with sign-in off (no `me`)
        # that is the real side, as it is for every list on that path.
        office.record(db, actor=me, demo=bool(me and me.is_demo), action="bulk_assign", subject="cases",
                      detail={"moved": moved, "to_user_id": body.to_user_id})
    db.commit()
    return {"moved": moved, "skipped": skipped}


SNOOZE_MAX_HOURS = 72
"""How long an officer may set a case aside on their own word. Set aside, a
case leaves the queue and the watch on overdue cases, so a month of it was the
24-hour promise to a farmer switched off by one person. A supervisor may give
it longer; a sample at a laboratory waits as "pending_lab", not as this."""


class SnoozeIn(BaseModel):
    hours: int = Field(default=24, ge=1, le=24 * 30)
    note: str | None = Field(default=None, max_length=200)


@router.post("/{case_id}/snooze", dependencies=[Depends(auth.refuse_demo)])
def snooze(case_id: int, body: SnoozeIn, request: Request, db: Session = Depends(get_db)):
    """Set a case aside — waiting on a lab, or on a better photo — and have it
    come back on its own rather than be forgotten at the bottom of a list."""
    case = _case_for(request, db, case_id)
    if case.status != "open":
        raise HTTPException(409, "this case is with a laboratory" if case.status == "pending_lab"
                            else "case is already resolved")
    me = auth.current_user(request, db)
    if body.hours > SNOOZE_MAX_HOURS and me is not None and not services.is_supervisor(db, me):
        raise HTTPException(403, f"a case can be set aside for {SNOOZE_MAX_HOURS} hours; "
                                 "longer needs a supervisor")
    # With its full time when it is back: the clock used to run on while the
    # case was away, so the next sweep handed it on the hour it returned.
    talk.set_down(case, services.office_now(), hours=body.hours)
    office.record(db, actor=auth.current_user(request, db), demo=office.case_is_demo(db, case),
                  action="snooze", subject="case",
                  subject_id=case.id, detail={"hours": body.hours, "note": body.note})
    db.commit()
    return services.case_brief(db, case) | {"snoozed_until": case.snoozed_until.isoformat()}


@router.post("/{case_id}/wake", dependencies=[Depends(auth.refuse_demo)])
def wake(case_id: int, request: Request, db: Session = Depends(get_db)):
    """Back into the queue now."""
    case = _case_for(request, db, case_id)
    if case.status == "resolved":
        raise HTTPException(409, "case is already resolved")
    if case.snoozed_until is not None:
        talk.bring_back(case)
        office.record(db, actor=auth.current_user(request, db), demo=office.case_is_demo(db, case),
                      action="wake", subject="case", subject_id=case.id, detail={})
    db.commit()
    return services.case_brief(db, case)


@router.get("/since/{case_id}")
def since(case_id: int, request: Request, scope: Literal["mine", "all", "unassigned"] = "all",
          district: str | None = None, crop: str | None = None, target: str | None = None,
          severity: str | None = None, overdue: bool = False, q_text: str | None = None,
          db: Session = Depends(get_db)):
    """How many cases have arrived since the one the screen last saw, so an open
    queue can say "three new" instead of quietly going stale.

    Counted over the same desk and under the same filters as the list. It counted the whole state, so
    an officer was told "three new — show" about cases routed to colleagues,
    pressed it, and nothing changed; thirty seconds later it said so again."""
    me = auth.current_user(request, db)
    q = _narrowed(_desk(select(func.count(Case.id)), me, db, scope), district, crop, target, severity,
                  overdue, q_text).where(
        Case.id > case_id, Case.status == "open", *_snoozed(False))
    return {"new_cases": db.scalar(q) or 0}


@router.post("/{case_id}/take", dependencies=[Depends(auth.refuse_demo)])
def take(case_id: int, request: Request, db: Session = Depends(get_db)):
    """Put a case on my own desk: one nobody holds, or one already mine (which
    starts my clock again). Every verified officer's to do — the queue shows
    them the unplaced cases precisely so that somebody takes them. Taking a
    colleague's case is moving their work, and stays a supervisor's call."""
    me = auth.current_user(request, db)
    if me is None:
        raise HTTPException(401, "sign in")
    case = _case_for(request, db, case_id)
    try:
        services.take_case(db, case, me)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409 if "already" in str(exc) else 400, str(exc)) from exc
    office.record(db, actor=me, action="take", subject="case", subject_id=case.id)
    db.commit()
    return services.case_brief(db, case)


class ReassignIn(BaseModel):
    to_user_id: int | None = None
    """None = let the router pick whoever is freest."""


@router.post("/{case_id}/reassign", dependencies=[Depends(auth.refuse_demo)])
def reassign(case_id: int, body: ReassignIn, request: Request, db: Session = Depends(get_db),
             kb: KB = Depends(get_kb)):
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
        picked = services.reassign_case(db, case, body.to_user_id, kb=kb)
    except ValueError:
        raise HTTPException(400, "not a verified officer on this side of the office") from None
    office.record(db, actor=auth.current_user(request, db), demo=office.case_is_demo(db, case),
                  action="reassign", subject="case",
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
    notes_lang: NoteLang | None = None
    """The language the note is written in, when the officer says. Only
    needed to tell Hindi from Marathi; every other script says it itself."""
    referred_to_lab: bool = False
    lab_id: str | None = Field(default=None, max_length=40)
    """Which plant clinic the sample goes to (kb/plant_clinics.json). Absent
    with referred_to_lab set, the district's own centre is used."""
    reasons: list[Literal["photo", "field_answer", "weather", "nearby", "farmer_call", "visit", "lab",
                          "experience"]] | None = Field(default=None, max_length=8)
    """What the verdict rests on (services.REASONS)."""


def _writer_lang(db: Session, me, asked: str | None) -> str | None:
    """Which Devanagari language an officer writes in: what they said, else
    the first of Hindi and Marathi among the languages on their post."""
    if asked:
        return asked
    profile = db.get(ExpertProfile, me.id) if me is not None else None
    return next((x for x in (profile.languages or []) if x in ("hi", "mr")), None) if profile else None


@router.post("/{case_id}/resolve", dependencies=[Depends(auth.refuse_demo)])
def resolve(case_id: int, body: ResolveIn, request: Request, db: Session = Depends(get_db),
            kb: KB = Depends(get_kb)):
    case = _case_for(request, db, case_id)
    verdict = body.model_dump()
    expert = auth.current_user(request, db)
    if expert is not None:  # signed in: the verdict carries who gave it, not a typed name
        verdict["expert_name"] = expert.name[:80]
    verdict["notes_lang"] = _writer_lang(db, expert, body.notes_lang)
    try:
        out = services.resolve_case(db, kb, case, expert=expert, **verdict)
    except ValueError as exc:
        raise HTTPException(409 if "already" in str(exc) else 422, str(exc)) from exc
    if out.get("lab_referral"):
        office.record(db, actor=expert, demo=office.case_is_demo(db, case),
                      action="refer_to_lab", subject="case", subject_id=case.id,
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
    notes_lang: NoteLang | None = None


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


@router.post("/{case_id}/referral/withdraw", dependencies=[Depends(auth.refuse_demo)])
def withdraw(case_id: int, body: WithdrawIn, request: Request, db: Session = Depends(get_db)):
    """No result is coming. The case goes back in this desk's queue, to be
    answered from what is known instead of waiting on a letter for ever."""
    case = _case_for(request, db, case_id)
    row = services.pending_referral(db, case.problem_id)
    if row is None or row.case_id != case.id:
        raise HTTPException(404, "no sample is out with a laboratory on this case")
    services.withdraw_referral(db, row, note=body.note)
    office.record(db, actor=auth.current_user(request, db), demo=office.case_is_demo(db, case),
                  action="lab_withdrawn", subject="case",
                  subject_id=case.id, detail={"lab_id": row.lab_id, "note": body.note})
    db.commit()
    return services.case_brief(db, case)


@router.post("/{case_id}/referral/result", dependencies=[Depends(auth.refuse_demo)])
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
                                         notes_lang=_writer_lang(db, me, body.notes_lang),
                                         officer_name=(me.name[:80] if me else "officer"))
    except ValueError as exc:
        raise HTTPException(409 if "already" in str(exc) else 422, str(exc)) from exc
    office.record(db, actor=me, demo=office.case_is_demo(db, case),
                  action="lab_result", subject="case", subject_id=case.id,
                  detail={"lab_id": row.lab_id, "label": body.result_label,
                          "label_changed": out["label_changed"]})
    db.commit()
    return out


class AmendIn(BaseModel):
    final_label: str
    notes: str | None = Field(default=None, max_length=2000)
    notes_lang: NoteLang | None = None
    referred_to_lab: bool = False
    lab_id: str | None = Field(default=None, max_length=40)
    """Which plant clinic, when the supervisor is the one sending the sample."""
    reason: str = Field(min_length=3, max_length=400)
    """Why it is being changed. Goes into the office's record beside the
    verdict as it stood."""


@router.post("/{case_id}/amend", dependencies=[Depends(auth.require_supervisor), Depends(auth.refuse_demo)])
def amend(case_id: int, body: AmendIn, request: Request, db: Session = Depends(get_db),
          kb: KB = Depends(get_kb)):
    """Change a verdict already given. A supervisor's decision, with a reason:
    the old verdict warned the neighbours and taught the prior, and both are
    taken back before the new one does the same."""
    me = auth.current_user(request, db)
    if me is None:
        raise HTTPException(401, "sign in")
    case = _case_for(request, db, case_id)
    try:
        return services.amend_case(db, kb, case, final_label=body.final_label, notes=body.notes,
                                   notes_lang=_writer_lang(db, me, body.notes_lang),
                                   referred_to_lab=body.referred_to_lab, lab_id=body.lab_id,
                                   reason=body.reason, by=me)
    except ValueError as exc:
        raise HTTPException(409 if "only a resolved" in str(exc) else 422, str(exc)) from exc
