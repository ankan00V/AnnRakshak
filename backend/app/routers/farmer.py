# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Endpoints the farmer app calls. All text comes back in `lang`."""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from typing import Annotated, Literal

from fastapi.concurrency import run_in_threadpool
from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import AfterValidator, BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import auth, bodylimit, cache, clock, config, devices, geo, llm, names, polygons, services, talk, voice
from app.db import get_db
from app.limits import client_ip, limit
from app.engine import labelcheck, vision
from app.kb import KB, get_kb, tr
from app.models import Alert, CaseMessage, Farm, FarmDevice, FollowUp, Problem, SensorReading, TrapReading

# Every /farms/{farm_id}, /problems/{id}, /alerts/{id} and /followups/{id} URL is
# checked against the signed-in farmer (app.auth.guard); experts may open any farm.
log = logging.getLogger("annrakshak.farmer")
router = APIRouter(prefix="/api", tags=["farmer"], dependencies=[Depends(auth.require())])
Lang = Literal["en", "hi", "mr", "bn", "ta", "te", "kn", "ml", "gu", "pa"]  # Odia off for now: app/i18n.py
MAX_UPLOAD_BYTES = bodylimit.PHOTO_BYTES


def _farm(db: Session, farm_id: int) -> Farm:
    farm = db.get(Farm, farm_id)
    if farm is None:
        raise HTTPException(404, "farm not found")
    return farm


def _own_farm(db: Session, farm_id: int, request: Request, *, destructive: bool = False) -> Farm:
    """A farm the signed-in farmer may change. An officer may read a field
    (auth.can_open_farm) but may not sow or harvest on somebody's land.

    `destructive` asks for the stricter half of the rule: the shared demo
    fields may be worked, but only a field of one's own may be deleted."""
    farm = _farm(db, farm_id)
    me = auth.signed_in(request, db) if config.AUTH_ENFORCE else None
    if not auth.may_change_farm(me, farm, destructive=destructive):
        # A shared demo field says so, rather than pretending not to exist: the
        # visitor can see it perfectly well, and the honest answer is that it
        # is everybody's, so the app offers them one of their own instead.
        if auth.is_shared_demo(farm):
            raise HTTPException(403, {"code": "demo_read_only"})
        raise HTTPException(404, "farm not found")
    return farm


def _writable_farm(db: Session, farm_id: int, request: Request) -> Farm:
    """A farm this request may add to. Same rule as changing one."""
    return _own_farm(db, farm_id, request)


def _may_write(db: Session, farm: Farm | None, request: Request) -> None:
    """The ownership half of _own_farm, for a write reached through a row id.

    auth.guard() already runs on these routes, but it asks can_open_farm — who
    may *read* this field. Reading is not writing: an officer may open any farm
    in their district, and the shared demo fields may be opened by anyone at
    all. Answering a warning or a follow-up is the farmer's own act, and it
    changes what the next person sees."""
    if farm is None:
        return
    me = auth.signed_in(request, db) if config.AUTH_ENFORCE else None
    if not auth.may_change_farm(me, farm):
        if auth.is_shared_demo(farm):
            raise HTTPException(403, {"code": "demo_read_only"})
        raise HTTPException(404, "not found")


def _problem(db: Session, problem_id: int) -> Problem:
    p = db.get(Problem, problem_id)
    if p is None:
        raise HTTPException(404, "problem not found")
    return p


@router.get("/kb/crops")
def crops(lang: Lang = "en", kb: KB = Depends(get_kb)):
    return [
        {"id": cid, "name": tr(c["names"], lang), "photo_diagnosis": c["photo_diagnosis"],
         # > 0 means the crop is transplanted, so the form asks which date it is being given
         "nursery_days": c.get("nursery_days", 0),
         "stages": [{"key": s["key"], "name": tr(s["names"], lang), "das": s["das"]} for s in c["stages"]]}
        for cid, c in kb.crops.items()
    ]


@router.get("/kb/targets")
def targets(lang: Lang = "en", crop: str | None = None, kb: KB = Depends(get_kb)):
    return [kb.target_view(t, lang) for t, v in kb.targets.items() if crop is None or v["crop"] == crop]


_TARGET_ID = re.compile(r"^[a-z][a-z0-9_]{1,60}$")
_CLIENT_REF = re.compile(r"^[A-Za-z0-9-]{8,64}$")   # a UUID, or the outbox's fallback id


@router.get("/kb/photo/{target}")
def target_photo(target: str, kb: KB = Depends(get_kb)):
    """One real photograph of a problem, for the small picture beside a field
    check — so a farmer told to look for white stem borer sees what it looks
    like, not only its name. The ICAR field photographs the model was taught
    on; a problem without one is a 404, and the screen shows an icon instead.

    The photo is the one kb/reference_photos.json names, chosen only from sets
    whose licence lets the app show it (data/reference_photos.py); the ICAR set
    alone left 34 of 48 problems without one. The name is checked against the
    knowledge base before anything touches the disk, and the file must lie
    inside data/processed, so nothing else can ever be read."""
    if not _TARGET_ID.match(target) or target not in kb.targets or target not in kb.reference_photos:
        raise HTTPException(404, "no photo")
    from app.config import BACKEND_DIR  # noqa: PLC0415

    root = (BACKEND_DIR.parent / "data" / "processed").resolve()
    path = (root / kb.reference_photos[target]["path"]).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(404, "no photo")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


#: Where each mount's files actually live, so a sample can be checked before
#: it is offered (app.main mounts these same directories).
_SAMPLE_ROOTS = {
    "/samples/": "icar_640",
    "/samples-extra/": "extra_640",
    "/samples-more/": "more_640",
}

#: The dataset each sample came from, by the folder it sits in, named the way
#: data/DATASETS.md names it. The sample strip used to call every photo an
#: "ICAR test photo"; cotton and soybean have no ICAR photos at all, and most
#: rice and maize samples are from other sets too.
SAMPLE_SOURCES = {
    "icar_640": "ICAR",
    "crop_diseases": "Crop Diseases",
    "ccmt": "CCMT",
    "crops_mix": "Crops mix",
    "mh_soya": "MH-SoyaHealthVision",
    "cotton_orig": "Cotton leaves",
    "idadp": "IDADP",
    "soy_leaves": "Soybean leaves",
}


def _processed_root():
    from app.config import BACKEND_DIR  # noqa: PLC0415

    return BACKEND_DIR.parent / "data" / "processed"


def _sample_file(url: str):
    """The file on disk behind a sample URL, or None for anything that is not
    one: a URL from the request must not walk out of the sample folders."""
    for mount, folder in _SAMPLE_ROOTS.items():
        if url.startswith(mount):
            root = (_processed_root() / folder).resolve()
            path = (root / url[len(mount):]).resolve()
            return path if path.is_relative_to(root) else None
    return None


def _sample_name(kb: KB, cls: str, c2t: dict[str, str], lang: str) -> str:
    """A training class's name in the farmer's language, from the knowledge
    base. A class the model splits finer than the KB (leaf and neck blast)
    takes its target's name."""
    return services.name_of(kb, c2t.get(cls, cls), lang)


def sample_items(crop: str | None, per_class: int = 1) -> list[dict]:
    """Held-out TEST photos this machine can serve, the ones whose path through
    the gate is worth showing first (a question, an expert) at the front."""
    split = vision.ARTIFACTS / "split.json"
    if not split.exists():
        return []
    import json as _json  # noqa: PLC0415

    sp = _json.loads(split.read_text())
    test = sp.get("test", []) + sp.get("extra_test", [])
    # What the live pipeline does with each photo (ml/sample_outcomes.py), so a
    # presenter can pick the one that asks a question or goes to an expert.
    oc_file = vision.ARTIFACTS / "sample_outcomes.json"
    outcomes = _json.loads(oc_file.read_text())["samples"] if oc_file.exists() else {}
    seen: dict[str, int] = {}
    featured: list[dict] = []
    out = []
    n_escalate = 0
    for path in test:
        parts = path.split("/")
        cls, folder = parts[-2], parts[-3]
        if crop and not cls.startswith(crop + "_"):
            continue
        key = "/".join(parts[-2:])
        # Each processed set has its own mount (app.main): ICAR photos sit one
        # directory shallower, the extra and more sets under their source
        # folder. Every other set in the split has no mount and is not offered.
        mount = next((m for d, m in (("/extra_640/", "/samples-extra/"), ("/more_640/", "/samples-more/"))
                      if d in path), None)
        if mount:
            url = mount + "/".join(parts[-3:])
        elif folder == "icar_640":
            url = "/samples/" + key
        else:
            continue
        # The split is the model's record of what it was scored on; it is not a
        # promise that every one of those files is on this machine. Offering a
        # photograph we cannot serve puts broken frames on the one screen a
        # visitor is shown to learn what the app does.
        file = _sample_file(url)
        if file is None or not file.exists():
            continue
        item = {"url": url, "true_class": cls, "source": folder,
                "source_name": SAMPLE_SOURCES.get(folder, folder),
                "expected": outcomes.get(key, {}).get("outcome")}
        if item["expected"] == "clarify" or (item["expected"] == "escalate" and n_escalate < 2):
            n_escalate += item["expected"] == "escalate"
            featured.append(item)
        elif seen.get(cls, 0) < per_class:
            seen[cls] = seen.get(cls, 0) + 1
            out.append(item)
    featured.sort(key=lambda s: s["expected"] != "clarify")
    return featured + out


def _class_to_target() -> dict[str, str]:
    meta = vision.ARTIFACTS / "meta.json"
    if not meta.exists():
        return {}
    import json as _json  # noqa: PLC0415

    return _json.loads(meta.read_text()).get("class_to_target", {})


@router.get("/samples")
def samples(request: Request, crop: str | None = None, per_class: int = 1, lang: Lang = "en",
            db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """Held-out TEST images (never seen in training) for showing the app without
    a sick plant at hand. Empty when the dataset or split is not on this machine.

    Each carries the knowledge base's name for what is in it, in `lang`: the
    caption under a photo was the model's class id ("rice_brown_spot") with the
    underscores taken out, English on a Marathi screen and snake_case to a
    screen reader.

    Demo accounts only. A farmer who signed up for their own field is looking at
    their own crop, and a strip of somebody else's photos in the middle of that
    is not something they should have to tell apart from their own."""
    user = auth.current_user(request, db)
    if not (user and user.is_demo):
        return []
    c2t = _class_to_target()
    return [s | {"name": _sample_name(kb, s["true_class"], c2t, lang)} for s in sample_items(crop, per_class)]


@router.get("/farms/{farm_id}/example")
def example(farm_id: int, url: str, request: Request, lang: Lang = "en",
            db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """A sample photo checked on a demo field, saved nowhere
    (services.example_result).

    A shared demo field is read-only, so its Scan screen had sample photos that
    could only be looked at: the one thing the app is for could not be shown.
    Only a photo the sample strip offers for this crop is checked, so this is
    not a way to run the model on anything else."""
    user = auth.current_user(request, db)
    farm = _farm(db, farm_id)
    if not (user and user.is_demo and farm.is_demo):
        raise HTTPException(404, "no example here")
    # Every demo visitor is the one demo user, so the allowance is counted per
    # sign-in (or per address, with sign-in off) or one stall's visitors would
    # spend each other's. Counted before the sample list, which reads every
    # file of the crop on disk, so the limit also caps that.
    limit(f"example:{user.id}:{auth.session_key(request) or client_ip(request)}", 30, 60)
    item = next((s for s in sample_items(farm.crop, per_class=10_000) if s["url"] == url), None)
    if item is None:
        raise HTTPException(404, "not a sample photo")
    try:
        out = services.example_result(db, kb, farm, _sample_file(url).read_bytes(), url, lang)
    except vision.UnreadableImage as exc:
        raise HTTPException(422, "unreadable image") from exc
    c2t = _class_to_target()
    return out | {"example": {"url": url, "source_name": item["source_name"],
                              "true_name": _sample_name(kb, item["true_class"], c2t, lang)}}


@router.get("/farms/{farm_id}/example/answer")
def example_answer(farm_id: int, cue_id: str, answer: Literal["yes", "no", "unknown"], request: Request,
                   lang: Lang = "en", db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """The Doubt Doctor on an example: the answer it would lead to, recorded
    nowhere (services.example_answer)."""
    user = auth.current_user(request, db)
    farm = _farm(db, farm_id)
    if not (user and user.is_demo and farm.is_demo):
        raise HTTPException(404, "no example here")
    try:
        return services.example_answer(kb, farm, cue_id, answer, lang)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


class FarmIn(BaseModel):
    farmer_name: str = Field(min_length=1, max_length=120)
    # No phone. A field's phone is where its SMS alerts go and how a texted
    # reply ("3", STOP) finds the field, so it is only ever the number the
    # account has proved (User.phone) — never one typed here, which could be
    # anybody's.
    lang: Lang = "en"
    crop: str
    variety: str | None = Field(default=None, max_length=names.MAX_VARIETY)
    sowing_date: Annotated[date, AfterValidator(services.sowing_not_in_future)]
    date_basis: Literal["sown", "transplanted"] = "sown"
    """What sowing_date means. Rice is transplanted about three weeks after the
    nursery is sown, so a rice farm must say which date this is; for every other
    crop here there is only one date and it is the sowing."""
    state: str | None = Field(default=None, max_length=60)
    """Rice's nursery time differs by state (kb nursery_days_by_state). The form
    always sent it; without the field here it was dropped and every field
    added after sign-up had no state."""
    district: str
    village: str | None = Field(default=None, max_length=80)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    area_acres: float = Field(gt=0, le=1000)
    soil: str | None = Field(default=None, max_length=40)
    soil_ph: float | None = Field(default=None, ge=3, le=11)  # from the Soil Health Card, if the farmer has one
    soil_ph_on: date | None = None
    irrigation: Literal["rainfed", "canal", "borewell", "open_well", "farm_pond", "drip", "sprinkler"] | None = None


@router.get("/farms")
def list_farms(request: Request, lang: Lang = "en", limit: int = Query(200, ge=1, le=500),
               offset: int = Query(0, ge=0), db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """The farms the caller may open: a farmer's own (a demo farmer: the demo
    farms too), an officer's the ones auth.can_open_farm lets them open.

    In pages, oldest first. A farmer's own list is a handful of fields and
    fits in the first; an officer's can be every field in their district and
    must not be built, settled and serialised in one response."""
    ids = auth.farm_ids_for(db, auth.signed_in(request, db))
    q = select(Farm).order_by(Farm.id).limit(limit).offset(offset)
    if ids is not None:
        q = q.where(Farm.id.in_(ids))
    return services.farm_list_views(db, kb, list(db.scalars(q).all()), lang)


REFUSALS = {
    "too_many_fields": {
        "en": "This account already has {n} fields, the most it can hold. Remove a field you no longer "
              "farm, then add this one.",
        "hi": "इस खाते में पहले से {n} खेत हैं, इससे ज़्यादा नहीं जुड़ सकते। जिस खेत में अब खेती नहीं करते, "
              "उसे हटाएँ, फिर यह खेत जोड़ें।",
        "mr": "या खात्यात आधीच {n} शेते आहेत, यापेक्षा जास्त जोडता येत नाहीत. ज्या शेतात आता शेती करत "
              "नाही ते काढा, मग हे शेत जोडा."},
    "fields_today": {
        "en": "{n} fields have been added today, the most for one day. Please add this one tomorrow.",
        "hi": "आज {n} खेत जोड़े जा चुके हैं, एक दिन में इतने ही जुड़ सकते हैं। यह खेत कल जोड़ें।",
        "mr": "आज {n} शेते जोडली गेली आहेत, एका दिवसात एवढीच जोडता येतात. हे शेत उद्या जोडा."},
    "bad_district": {
        "en": "Please choose your district from the list, or type its name in letters.",
        "hi": "कृपया सूची से अपना ज़िला चुनें, या उसका नाम अक्षरों में लिखें।",
        "mr": "कृपया यादीतून तुमचा जिल्हा निवडा, किंवा त्याचे नाव अक्षरांत लिहा."},
    "bad_name": names.BAD_NAME,
    "bad_village": names.BAD_VILLAGE,
    "bad_variety": names.BAD_VARIETY,
}
"""What a farmer adding a field is told when it is refused. The add-field
screen shows a sentence the server wrote as it is (Onboard.tsx, refusal), so
it is written here in the farmer's own language, not in English."""


def _refuse(status: int, key: str, lang: str, headers: dict | None = None, **kw) -> HTTPException:
    return HTTPException(status, tr(REFUSALS[key], lang).format(**kw), headers=headers)


def _check_names(db: Session, user, body: FarmIn) -> None:
    """The farmer's name and the village are names (app.names), or what this
    account already goes by: the form fills both in from the account's other
    fields, and one saved before the rule must not stop the next field."""
    name, village = body.farmer_name.strip(), (body.village or "").strip()
    held = {user.name} if user else set()
    if user is not None:
        for row in db.execute(select(Farm.farmer_name, Farm.village).where(Farm.user_id == user.id)):
            held.update(row)
    if name not in held and not names.is_person(name):
        raise _refuse(422, "bad_name", body.lang)
    if village and village not in held and not names.is_village(village):
        raise _refuse(422, "bad_village", body.lang)


def _variety(text: str | None, lang: str) -> str | None:
    """The variety as it is saved: a variety's name (app.names) or nothing."""
    text = (text or "").strip()
    if text and not names.is_variety(text):
        raise _refuse(422, "bad_variety", lang)
    return text or None


def _room_for_another_field(db: Session, user, lang: str) -> None:
    """Refuse a field past the account's ceiling, or past a day's additions.

    Each field is a weather lookup on every sweep of the watcher, and the test
    email, summary, push and photo allowances are counted per field, so an
    account that could add fields without end could multiply every one of
    those by as many as it liked."""
    held = db.scalar(select(func.count(Farm.id)).where(Farm.user_id == user.id)) or 0
    if held >= config.MAX_FARMS_PER_ACCOUNT:
        raise _refuse(409, "too_many_fields", lang, n=config.MAX_FARMS_PER_ACCOUNT)
    try:
        limit(f"farm-add:user:{user.id}", config.FARMS_ADDED_PER_DAY, 86400)
    except HTTPException as exc:
        raise _refuse(429, "fields_today", lang, exc.headers, n=config.FARMS_ADDED_PER_DAY) from exc


@router.post("/farms", status_code=201)
def create_farm(body: FarmIn, request: Request, db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """Another field for the signed-in farmer (the first comes with sign-up)."""
    user = auth.signed_in(request, db)
    if user is not None and user.role != "farmer":
        raise HTTPException(403, "only farmers add farms")
    if user is not None and user.is_demo:
        # One account that every visitor shares: a field one of them added was
        # listed to all the others as their own, theirs to harvest or delete,
        # and counted against a ceiling and a day's allowance they all share.
        # The screen offers no such button on the demo; the door agrees.
        raise HTTPException(403, {"code": "demo_read_only"})
    if body.crop not in kb.crops:
        raise HTTPException(422, f"unsupported crop {body.crop}")
    # The district and the state are free text that reaches the office's CSVs
    # and every screen naming this field: the Government's spelling when they
    # are on its list, else a name. Checked before the day's allowance, so a
    # mistyped district costs none of it.
    place = geo.checked_district(body.state, body.district)
    if place is None:
        raise _refuse(422, "bad_district", body.lang)
    _check_names(db, user, body)
    checked = {"state": place[0], "district": place[1], "variety": _variety(body.variety, body.lang)}
    if user is not None:
        _room_for_another_field(db, user, body.lang)
    farm = Farm(**(body.model_dump() | checked), user_id=user.id if user else None)
    if user is not None:  # the account's proved contact details reach this field's alerts too
        farm.phone = user.phone
        farm.email = user.email
    db.add(farm)
    db.commit()
    return services.farm_view(kb, farm, body.lang)


class FarmPrefs(BaseModel):
    lang: Lang | None = None
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    confirm_far: bool = False
    """The farmer has seen that this spot is far from their district and says it
    is right; the district is then updated to match the spot."""


FAR_KM = 100
"""A phone fix further than this from the farm's district is more likely the
phone being somewhere else (a town, a relative's house, a demo laptop) than the
field — so it is not saved without the farmer confirming it."""


@router.patch("/farms/{farm_id}")
def update_farm(farm_id: int, body: FarmPrefs, request: Request, db: Session = Depends(get_db),
                kb: KB = Depends(get_kb)):
    """The farmer's preferred language (the app, the voice, notifications and
    emails all follow it), and the field's own spot once they allow location —
    everything from the weather to the outbreak radius is read there.

    Changing either of those is working somebody's field, so it takes the same
    rule as sowing and harvesting: an officer may read a farm, and still may
    not move it to another district or switch the language its owner is
    written to in."""
    farm = _own_farm(db, farm_id, request)
    if body.lang:
        farm.lang = body.lang
    if body.lat is not None and body.lon is not None:
        _set_spot(db, farm, body.lat, body.lon, body.confirm_far)
    db.commit()
    polygons.after_commit(db)
    return services.farm_view(kb, farm, body.lang or farm.lang)


def _set_spot(db: Session, farm: Farm, lat: float, lon: float, confirmed: bool) -> None:
    # Demo farms are shared showcase data: whoever opens one is not standing in
    # that field, so a phone's location never moves them.
    if farm.is_demo:
        raise HTTPException(409, {"code": "demo_farm"})
    # Counted by the farmer, not by the field: an account may hold many.
    asker = f"user:{farm.user_id}" if farm.user_id else f"farm:{farm.id}"
    home = geo.locate(farm.state, farm.district, asker=asker)
    km = services.haversine_km(lat, lon, home["lat"], home["lon"]) if home else 0.0
    if km > FAR_KM:
        if not confirmed:
            raise HTTPException(409, {"code": "far_from_district", "km": round(km), "district": farm.district})
        # Confirmed: the field really is here, so the district follows the spot
        # (rain normals, officers and nearby cases are all read by district).
        # Worth a moment's wait: without the name the field would move and its
        # district stay behind.
        where = geo.reverse(lat, lon, asker=asker, patient=True)
        if where and where.get("district"):
            farm.state, farm.district = where["state"] or farm.state, where["district"]
            farm.village, farm.taluka = where.get("village"), None
    farm.lat, farm.lon, farm.location_source = lat, lon, "gps"
    polygons.let_go(db, farm)  # the satellite field polygon is redrawn around the new spot


@router.get("/farms/{farm_id}")
def get_farm(farm_id: int, lang: Lang = "en", db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    return services.farm_view(kb, _farm(db, farm_id), lang)


@router.get("/farms/{farm_id}/home")
def home(farm_id: int, lang: Lang = "en", db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    farm = _farm(db, farm_id)
    services.expire_stale_alerts(db, [farm.id])
    window = services.weather_for(db, farm)
    # This season only. Everything below is what the crop in the ground needs
    # today; last season's warnings and questions are history, not business.
    alerts = db.scalars(
        select(Alert).where(Alert.farm_id == farm.id, Alert.season_no == farm.season_no)
        .order_by(Alert.issued_on.desc(), Alert.id.desc())
    ).all()
    problems = db.scalars(
        select(Problem).where(Problem.farm_id == farm.id, Problem.season_no == farm.season_no)
        .order_by(Problem.id.desc())
    ).all()[:8]
    due = db.scalars(
        select(FollowUp).join(Problem, FollowUp.problem_id == Problem.id)
        .where(Problem.farm_id == farm.id, Problem.season_no == farm.season_no,
               FollowUp.response.is_(None), FollowUp.due_on <= clock.today())
    ).all()
    # One card for a disease, however many photos of it the farmer took.
    due = [f for f, _ in services.ask_once(db, list(due))]
    # Each follow-up card names the problem it asks about; the problem may be
    # older than the eight listed below, so it is looked up on its own.
    asked = {v["id"]: v["name"] for v in services.problem_views(
        db, kb, [db.get(Problem, pid) for pid in {f.problem_id for f in due}], lang)}
    return {
        "farm": services.farm_view(kb, farm, lang),
        "weather": services.weather_summary(window),
        "rain_context": services.rain_context(kb, farm, lang),
        "alerts": [services.alert_view(kb, a, lang) for a in alerts if a.outcome in services.ALERT_OPEN],
        "problems": services.problem_views(db, kb, list(problems), lang),
        "followups_due": [
            {"id": f.id, "problem_id": f.problem_id, "due_on": f.due_on.isoformat(), "name": asked.get(f.problem_id)}
            for f in due
        ],
        # What an officer has asked and is waiting to hear.
        "questions": talk.for_farmer(db, kb, lang, talk.of_farm(farm)),
        "model": vision.model_status(),
    }


@router.post("/farms/{farm_id}/diagnose")
async def diagnose(
    farm_id: int,
    request: Request,
    image: UploadFile = File(...),
    lang: Lang = Form("en"),
    demo_scenario: str | None = Form(None),
    client_ref: str | None = Form(None),
    db: Session = Depends(get_db),
    kb: KB = Depends(get_kb),
):
    if client_ref is not None and not _CLIENT_REF.match(client_ref):
        raise HTTPException(422, "client_ref: 8–64 letters, digits or dashes")

    def before_upload() -> tuple[Farm, dict | None]:
        farm = _writable_farm(db, farm_id, request)
        if client_ref:
            seen = _photo_seen(db, kb, farm, client_ref, lang)
            if seen is not None:
                return farm, seen
        limit(f"diagnose:{farm_id}", 30, 60)
        return farm, None

    # Everything but reading the upload runs off the event loop: the model,
    # the re-encode and the database writes take from a tenth of a second to
    # two, and while they ran here every other request on the server waited —
    # the live walk's heartbeats and the officers' screens included.
    farm, seen = await run_in_threadpool(before_upload)
    if seen is not None:
        return seen
    data = await _read_capped(image)
    if not data:
        raise HTTPException(422, {"code": "image_empty", "message": "empty image"})

    def run() -> dict:
        try:
            return services.diagnose(db, kb, farm, data, lang, demo_scenario, client_ref=client_ref)
        except vision.UnreadableImage as exc:
            # A code as well as the sentence: the farmer reads it in their own
            # language (the app maps the code), an officer or a script reads this.
            raise HTTPException(422, {"code": "image_unreadable",
                                      "message": "could not read the image — try another photo"}) from exc
        except IntegrityError:
            # Two sends of one photo in flight together: both passed the look-up
            # above and the database let only one of them in. This is the other.
            db.rollback()
            again = _photo_seen(db, kb, farm, client_ref, lang) if client_ref else None
            if again is None:
                raise
            return again

    return await run_in_threadpool(run)


def _photo_seen(db: Session, kb: KB, farm: Farm, client_ref: str, lang: str) -> dict | None:
    """The answer already given for this photo, if the phone sent it before.

    A photo kept on the phone for lack of signal, or one whose upload timed out
    on a slow link, carries its own name from the first try on. If that send
    arrived and only the answer was lost, the phone sends it again: that is the
    same photo, and it gets the same answer — not a second problem, a second
    diagnosis, and a second case on an officer's desk."""
    seen = db.scalars(select(Problem).where(Problem.farm_id == farm.id, Problem.client_ref == client_ref)
                      .order_by(Problem.id).limit(1)).first()
    if seen is None:
        return None
    try:
        return services.result_view(db, kb, seen, lang)
    except ValueError:
        return None  # opened but never photographed: diagnose this one properly


class ClarifyIn(BaseModel):
    cue_id: str
    answer: Literal["yes", "no", "unknown"]
    lang: Lang = "en"


@router.post("/problems/{problem_id}/clarify")
def clarify(problem_id: int, body: ClarifyIn, request: Request, db: Session = Depends(get_db),
            kb: KB = Depends(get_kb)):
    problem = _problem(db, problem_id)
    _may_write(db, problem.farm, request)
    try:
        return services.answer_clarify(db, kb, problem, body.cue_id, body.answer, body.lang)
    except services.AnswerRefused as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/problems/{problem_id}/escalate")
def escalate(problem_id: int, request: Request, lang: Lang = "en", db: Session = Depends(get_db)):
    problem = _problem(db, problem_id)
    _may_write(db, problem.farm, request)
    case = services.escalate(db, problem, "FARMER_REQUEST")
    db.commit()
    return {"case": services.case_brief(db, case), "message": services.msg("FARMER_REQUEST", lang)}


@router.get("/problems/{problem_id}")
def get_problem(problem_id: int, lang: Lang = "en", db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    return services.problem_view(db, kb, _problem(db, problem_id), lang)


@router.post("/problems/{problem_id}/seen")
def problem_seen(problem_id: int, request: Request, db: Session = Depends(get_db)):
    """The farmer has this open, so what was sent about it has been read. Said by
    the farmer's own screen; an officer looking at the field reads nothing for
    them, and the shared demo fields belong to nobody."""
    problem = _problem(db, problem_id)
    me = auth.current_user(request, db)
    if not auth.may_change_farm(me, problem.farm):
        return {"seen": False}
    return {"seen": talk.seen(db, problem)}


@router.post("/problems/{problem_id}/questions/{question_id}/seen")
def question_seen(problem_id: int, question_id: int, request: Request, db: Session = Depends(get_db)):
    """The farmer has this question in front of them, on whichever screen shows
    it. Without this one read on the home page stood as "not opened yet".
    """
    problem = _problem(db, problem_id)
    m = db.get(CaseMessage, question_id)
    if m is None or m.problem_id != problem.id:
        raise HTTPException(404, "question not found")
    if not auth.may_change_farm(auth.current_user(request, db), problem.farm):
        return {"seen": False}
    return {"seen": talk.question_seen(db, m)}


@router.post("/problems/{problem_id}/questions/{question_id}")
async def answer_question(
    problem_id: int,
    question_id: int,
    request: Request,
    answer: str | None = Form(None, max_length=20),
    text: str | None = Form(None, max_length=2000),
    lang: Lang = Form("en"),
    image: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    kb: KB = Depends(get_kb),
):
    """The farmer's answer to what an officer asked: a tap, their own words, or
    a photo. It goes onto the same case, back to the same officer."""
    data = await _read_capped(image) if image is not None else None

    def save() -> dict:
        problem = _problem(db, problem_id)
        _may_write(db, problem.farm, request)
        m = db.get(CaseMessage, question_id)
        if m is None or m.problem_id != problem.id:
            raise HTTPException(404, "question not found")
        try:
            talk.answer(db, kb, m, choice=answer, text=text, image_bytes=data, lang=lang)
        except talk.AlreadyAnswered as exc:
            raise HTTPException(409, {"code": "question_closed", "message": str(exc)}) from exc
        except vision.UnreadableImage as exc:
            raise HTTPException(422, {"code": "image_unreadable",
                                      "message": "could not read the image — try another photo"}) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"id": m.id, "waiting": len(talk.for_farmer(db, kb, lang, CaseMessage.problem_id == problem.id))}

    return await run_in_threadpool(save)


class FollowUpIn(BaseModel):
    response: Literal["improved", "no_change", "got_worse"]
    lang: Lang = "en"


@router.get("/problems/{problem_id}/result")
def problem_result(problem_id: int, lang: Lang = "en", db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """The photo result screen again in `lang` — for a language switch on it."""
    try:
        return services.result_view(db, kb, _problem(db, problem_id), lang)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/followups/{followup_id}")
async def followup(
    followup_id: int,
    request: Request,
    response: Literal["improved", "no_change", "got_worse"] = Form(...),
    lang: Lang = Form("en"),
    treated: Literal["yes", "partly", "no"] | None = Form(None),
    note: str | None = Form(None),
    image: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    kb: KB = Depends(get_kb),
):
    """How the crop is doing since the last advice, and whether it was done.

    "It got worse" sends this to a human, so it carries what the farmer can
    give: a photograph where they can take one, and their own words either
    way. Without them the office opened a case with an empty frame and a line
    of generated text, which is not something anyone can act on."""
    data = await _read_capped(image) if image is not None else None

    def answer() -> dict:
        fu = db.get(FollowUp, followup_id)
        if fu is None:
            raise HTTPException(404, "follow-up not found")
        _may_write(db, db.get(Problem, fu.problem_id).farm if fu.problem_id else None, request)
        if fu.response is not None:
            raise HTTPException(409, "follow-up already answered")
        return services.respond_followup(db, kb, fu, response, lang, image_bytes=data, note=note, treated=treated)

    # The database work off the event loop: run here, every other request on
    # the server waited behind one farmer's answer (the photo of a "worse" one
    # included), which is how a tap came to take seconds.
    return await run_in_threadpool(answer)


@router.get("/farms/{farm_id}/alerts")
def alerts(farm_id: int, lang: Lang = "en", db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    farm = _farm(db, farm_id)
    services.expire_stale_alerts(db, [farm.id])
    # What is waiting for an answer, and what was answered. An alert nobody
    # answered in time closed as "expired" and is not the farmer's list any more.
    rows = db.scalars(
        select(Alert).where(Alert.farm_id == farm.id, Alert.season_no == farm.season_no,
                            or_(Alert.outcome.is_(None), Alert.outcome != services.ALERT_EXPIRED))
        .order_by(Alert.issued_on.desc(), Alert.id.desc())
    ).all()
    return [services.alert_view(kb, a, lang) for a in rows]


class AlertOutcomeIn(BaseModel):
    outcome: Literal["nothing_found", "found", "snoozed"]
    lang: Lang = "en"


@router.post("/alerts/{alert_id}/outcome")
async def alert_outcome(
    alert_id: int,
    request: Request,
    outcome: Literal["nothing_found", "found", "snoozed"] = Form(...),
    lang: Lang = Form("en"),
    note: str | None = Form(None),
    image: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    kb: KB = Depends(get_kb),
):
    """What the farmer found when they walked the field.

    "I found it" on an inspection-tier pest goes straight to an officer, so it
    takes the farmer's photograph and their words with it rather than arriving
    as an empty case."""
    data = await _read_capped(image) if image is not None else None

    def record() -> dict:
        alert = db.get(Alert, alert_id)
        if alert is None:
            raise HTTPException(404, "alert not found")
        _may_write(db, db.get(Farm, alert.farm_id), request)
        return services.record_alert_outcome(db, kb, alert, outcome, lang, image_bytes=data, note=note)

    return await run_in_threadpool(record)   # off the event loop, as the follow-up above


class HarvestIn(BaseModel):
    harvested_on: date | None = None
    note: str | None = Field(default=None, max_length=200)


@router.post("/farms/{farm_id}/harvest")
def harvest(farm_id: int, body: HarvestIn, request: Request, db: Session = Depends(get_db),
            kb: KB = Depends(get_kb), lang: Lang = "en"):
    """The season is over: the crop came off this field.

    The field stays on the farmer's list. What was growing becomes a season in
    its history, the risk engine stops warning about a crop that is no longer
    there, and the days-after-sowing stop running away."""
    farm = _own_farm(db, farm_id, request)
    if body.harvested_on and body.harvested_on > clock.today():
        raise HTTPException(422, "a harvest cannot be in the future")
    if body.harvested_on and body.harvested_on < farm.sowing_date:
        raise HTTPException(422, "a harvest cannot be before the sowing")
    services.close_season(db, farm, on=body.harvested_on, note=body.note)
    return services.farm_view(kb, farm, lang)


class SowIn(BaseModel):
    crop: str
    sowing_date: date
    date_basis: Literal["sown", "transplanted"] = "sown"
    variety: str | None = Field(default=None, max_length=80)


@router.post("/farms/{farm_id}/sow")
def sow(farm_id: int, body: SowIn, request: Request, db: Session = Depends(get_db),
        kb: KB = Depends(get_kb), lang: Lang = "en"):
    """The next season on the same field.

    This is why a farm row is the field and not the sowing: a farmer who grows
    rice again in June presses this, rather than registering the same plot a
    second time and watching their list fill up with copies of it."""
    farm = _own_farm(db, farm_id, request)
    variety = _variety(body.variety, lang)
    try:
        services.sow_again(db, kb, farm, crop=body.crop, sowing_date=body.sowing_date,
                           date_basis=body.date_basis, variety=variety)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return services.farm_view(kb, farm, lang)


@router.delete("/farms/{farm_id}", status_code=204)
def remove_farm(farm_id: int, request: Request, db: Session = Depends(get_db)):
    """Take a field off the farmer's list for good.

    A farmer who did not know about sowing again may have registered the same
    plot once per season; this is how those copies go away. It takes the
    field's whole history with it, which is why the app asks twice."""
    services.delete_farm(db, _own_farm(db, farm_id, request, destructive=True))
    return Response(status_code=204)


@router.post("/farms/{farm_id}/standing")
def standing(farm_id: int, request: Request, db: Session = Depends(get_db),
             kb: KB = Depends(get_kb), lang: Lang = "en"):
    """The crop is still in the field, past the day its calendar expected.

    A season end read off a crop calendar is a generalisation, and a field that
    really is still standing must not have its warnings switched off on the
    strength of one. This holds it open, and asks again in a month rather than
    for ever."""
    farm = _own_farm(db, farm_id, request)
    services.still_standing(db, kb, farm)
    return services.farm_view(kb, farm, lang)


# Each run may go to Open-Meteo for the field, which is rate-limited for the
# whole service; the app asks once after a farmer saves a reading.
RISK_RUNS_PER_HOUR = 12


@router.post("/farms/{farm_id}/risk/run")
def run_risk(farm_id: int, request: Request, db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """Score the field now and issue whatever warnings it earns.

    It writes: alerts on the farmer's screen, and a field gone quiet for the
    season. So it is the farmer's to ask, or a verified officer's whose field
    it is to open (the router's gate has already asked can_open_farm) — not
    the shared demo fields' visitors, who would change what the next judge
    walks into, nor anyone with only a farm id to read."""
    farm = _farm(db, farm_id)
    me = auth.signed_in(request, db) if config.AUTH_ENFORCE else None
    if me is not None and me.role == "expert":
        if auth.is_shared_demo(farm):
            raise HTTPException(403, {"code": "demo_read_only"})
    else:
        _may_write(db, farm, request)
    limit(f"risk:farm:{farm.id}", RISK_RUNS_PER_HOUR, 3600)
    return services.run_risk(db, kb, farm)


class TrapIn(BaseModel):
    target: str
    trap_type: Literal["pheromone", "light", "yellow_sticky"] = "pheromone"
    count: int = Field(ge=0, le=100000)
    traps: int = Field(default=1, ge=1, le=100)
    nights: int = Field(default=1, ge=1, le=14)
    recorded_on: date | None = None


@router.post("/farms/{farm_id}/traps", status_code=201)
def add_trap(farm_id: int, body: TrapIn, request: Request,
             db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    farm = _writable_farm(db, farm_id, request)
    if body.target not in kb.targets or kb.targets[body.target]["crop"] != farm.crop:
        raise HTTPException(422, f"{body.target} is not a {farm.crop} pest")
    today = clock.today()
    if body.recorded_on and body.recorded_on > today:
        raise HTTPException(422, "a trap count cannot be from the future")
    db.add(TrapReading(farm_id=farm.id, **body.model_dump(exclude={"recorded_on"}),
                       recorded_on=body.recorded_on or today))
    db.commit()
    return services.run_risk(db, kb, farm, today)


@router.get("/farms/{farm_id}/traps")
def list_traps(farm_id: int, db: Session = Depends(get_db)):
    farm = _farm(db, farm_id)
    rows = db.scalars(
        select(TrapReading).where(TrapReading.farm_id == farm.id, TrapReading.season_no == farm.season_no)
        .order_by(TrapReading.recorded_on.desc(), TrapReading.id.desc())
    ).all()
    return [{"id": r.id, "device_id": r.device_id, "target": r.target, "trap_type": r.trap_type, "count": r.count, "traps": r.traps,
             "nights": r.nights, "recorded_on": r.recorded_on.isoformat(),
             "per_trap_night": round(r.count / (r.traps * r.nights), 1)} for r in rows]


class SensorIn(BaseModel):
    on: date
    rh_max: float | None = Field(default=None, ge=0, le=100)
    t_min: float | None = Field(default=None, ge=-10, le=55)
    t_max: float | None = Field(default=None, ge=-10, le=55)
    rain_mm: float | None = Field(default=None, ge=0, le=1000)
    leaf_wetness_h: float | None = Field(default=None, ge=0, le=24)
    soil_ph: float | None = Field(default=None, ge=3, le=11)
    soil_moisture_pct: float | None = Field(default=None, ge=0, le=100)


# A farmer copying out a gauge's notebook: two months of days is more than
# anybody keeps, and a request is not a place to post a million of them.
MAX_SENSOR_READINGS = 62


@router.post("/farms/{farm_id}/sensor", status_code=201)
def add_sensor(farm_id: int, request: Request,
               readings: list[SensorIn] = Body(max_length=MAX_SENSOR_READINGS),
               db: Session = Depends(get_db)):
    """A reading the farmer types in, or a gauge read by hand.

    The same store as the device API (app/routers/device.py), so a field with a
    probe and a farmer who also writes down the rain gauge do not keep two
    different sets of numbers. The list is capped and written in one query:
    unbounded, it was one request per million rows, a SELECT each."""
    farm = _writable_farm(db, farm_id, request)
    try:
        stored = services.store_sensor_readings(db, farm, [r.model_dump(exclude_unset=True) for r in readings])
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    return {"stored": stored}


class DeviceIn(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    kind: Literal["trap", "sensor", "both"] = "sensor"


def _device_farm(db: Session, farm_id: int, request: Request) -> Farm:
    """A field whose devices this caller may see: the farmer's own, or one a
    verified officer may open. Adding one and stopping one ask for more
    (devices.may_add, devices.may_stop). The shared demo fields take no
    devices at all, like every other write to them."""
    farm = _farm(db, farm_id)
    me = auth.signed_in(request, db) if config.AUTH_ENFORCE else None
    if auth.is_shared_demo(farm):
        raise HTTPException(403, {"code": "demo_read_only"})
    if auth.may_change_farm(me, farm):
        return farm
    if me is not None and me.role == "expert" and auth.can_open_farm(me, farm, db):
        return farm
    if not config.AUTH_ENFORCE:
        return farm
    raise HTTPException(404, "farm not found")


@router.get("/farms/{farm_id}/devices")
def list_devices(farm_id: int, request: Request, db: Session = Depends(get_db)):
    """The traps and probes posting to this field, and which have gone quiet."""
    farm = _device_farm(db, farm_id, request)
    me = auth.signed_in(request, db) if config.AUTH_ENFORCE else None
    return [devices.owner_view(db, d, farm, me) for d in devices.list_for_farm(db, farm.id)]


@router.post("/farms/{farm_id}/devices", status_code=201)
def add_device(farm_id: int, body: DeviceIn, request: Request, db: Session = Depends(get_db)):
    """Make a credential for a device in this field.

    The token comes back once, in this answer, and is never stored or shown
    again — only its hash is kept. A lost token is revoked and replaced.

    An officer is often the one who hangs the pheromone trap and flashes the
    counter, and asking the farmer to read a token over the phone is how tokens
    end up in a WhatsApp group. So an officer may make one too, for a field
    whose case is on their desk or whose district they supervise, and it lasts
    as long as that does (app/devices.py)."""
    farm = _device_farm(db, farm_id, request)
    me = auth.signed_in(request, db) if config.AUTH_ENFORCE else None
    if not devices.may_add(me, farm, db):
        raise HTTPException(403, "take the case on this field first, then add its device")
    try:
        device, token = devices.mint(db, farm, label=body.label, kind=body.kind, by=me)
    except devices.DeviceError as exc:
        raise HTTPException(422, str(exc)) from exc
    return devices.owner_view(db, device, farm, me, token=token)


@router.post("/farms/{farm_id}/devices/{device_id}/revoke")
def revoke_device(farm_id: int, device_id: int, request: Request, db: Session = Depends(get_db)):
    """Stop a device posting — it was stolen, replaced, or is reading nonsense.
    What it already wrote stays: that is the field's record, not the device's."""
    farm = _device_farm(db, farm_id, request)
    device = db.get(FarmDevice, device_id)
    if device is None or device.farm_id != farm.id:
        raise HTTPException(404, "device not found")
    me = auth.signed_in(request, db) if config.AUTH_ENFORCE else None
    if not devices.may_stop(me, device, farm):
        raise HTTPException(403, "only the farmer, or the officer who added this device, can stop it")
    return devices.owner_view(db, devices.revoke(db, device, farm, by=me), farm, me)


@router.get("/farms/{farm_id}/sensor")
def list_sensor(farm_id: int, db: Session = Depends(get_db)):
    """The last week of the farmer's own readings, newest first, so what they
    typed is there to see the next time rather than vanishing into the risk
    engine."""
    farm = _farm(db, farm_id)
    since = clock.today() - timedelta(days=6)
    rows = db.scalars(select(SensorReading).where(SensorReading.farm_id == farm.id, SensorReading.on >= since)
                      .order_by(SensorReading.on.desc())).all()
    return [{"on": r.on.isoformat(), "rain_mm": r.rain_mm, "t_min": r.t_min, "t_max": r.t_max,
             "rh_max": r.rh_max} for r in rows]


class LabelCheckIn(BaseModel):
    farm_id: int
    product: str = Field(min_length=1, max_length=120)
    problem_id: int | None = None
    # The problem the farmer picked to check against: any one the app knows for
    # this field's crop, or "none" to check against the crop alone. Absent, the
    # field's latest diagnosis is used, as before.
    target: str | None = Field(default=None, max_length=60)
    lang: Lang = "en"


async def _read_capped(upload: UploadFile) -> bytes:
    """The photo's bytes, or a 413 the moment it passes MAX_UPLOAD_BYTES.

    The refusal carries a code so the farmer's screen can say it in their own
    language; the sentence beside it is for anyone reading the raw answer."""
    return await bodylimit.read_capped(
        upload, MAX_UPLOAD_BYTES,
        {"code": "image_too_large", "message": "image too large (max 12 MB)"})


def _label_target(db: Session, kb: KB, farm: Farm, problem_id: int | None, target: str | None = None) -> str | None:
    """The problem a spray is being checked against: the one the farmer picked,
    else the problem named, else the field's latest open diagnosis. A healthy
    result is no target at all.

    A farmer may want to check a bottle against something other than the last
    photo: a problem a neighbour has, or one the extension officer warned of.
    So any problem the app knows for this field's crop can be picked, and
    "none" checks the product against the crop alone. One for another crop is
    refused: the crop check and the problem check must agree on the field.

    The problem id arrives in the body, where the router's ownership check
    cannot see it — that check reads the URL. So it is checked here: naming
    somebody else's problem would otherwise answer which disease is on their
    field, which is the one thing a farmer's record is supposed to keep."""
    if target is not None:
        if target == "none":
            return None
        t = kb.targets.get(target)
        if t is None or t["crop"] != farm.crop:
            raise HTTPException(422, "that problem is not one of this crop's")
    elif problem_id is not None:
        problem = _problem(db, problem_id)
        if problem.farm_id != farm.id:
            raise HTTPException(404, "problem not found")
        target = problem.target
    else:
        latest = db.scalar(select(Problem).where(
            Problem.farm_id == farm.id, Problem.season_no == farm.season_no,
            Problem.status == "open", Problem.target.is_not(None)
        ).order_by(Problem.id.desc()))
        target = latest.target if latest else None
    return None if target and target.endswith("_healthy") else target


@router.post("/labelcheck")
def label_check(body: LabelCheckIn, request: Request, db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    # Reading the label of a bottle writes nothing: labelcheck.check is a
    # knowledge-base lookup with no database in it at all, and its sibling
    # /labelcheck/note has always taken the read gate. This one asked for write
    # permission, so the shared demo field refused it — and the screen, finding
    # the field read-only, hid the spray check altogether. A judge pressing
    # "Demo farmer" could not see the one feature whose whole point is that it
    # can only ever say no.
    farm = _farm(db, body.farm_id)
    auth.check_farm(auth.signed_in(request, db), farm, db)
    target = _label_target(db, kb, farm, body.problem_id, body.target)
    out = labelcheck.check(kb, body.product, farm.crop, target, body.lang) | {"target": target}
    # The verified verdict never waits on a model. When we hold no record of
    # what was typed, the app asks /labelcheck/note separately for the AI's
    # explanation of what it is — so a slow model delays one extra line, not
    # the answer the farmer came for.
    out["note_available"] = labelcheck.unrecognised(out) and llm.enabled()
    return out


NOTE_TIMEOUT_S = 25.0
"""The model took 5.6-9.1 s per note on a busy day (2.6 s median when first
measured), so the 10 s bar Krishi uses dropped some notes at random. This call
runs after the verdict is already on screen, so it can afford to wait."""
NOTE_CACHE_S = 24 * 3600


@router.post("/labelcheck/note")
def label_note(body: LabelCheckIn, request: Request, db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """What an unrecognised input actually is — "water is not a pesticide",
    "kerosene is a fuel and can harm the crop". It explains only:
    labelcheck.safe_suggestion drops any reply that names a chemical or carries
    a dose, and the verified refusal from /labelcheck is never replaced."""
    farm = _farm(db, body.farm_id)
    me = auth.signed_in(request, db)
    auth.check_farm(me, farm, db)
    target = _label_target(db, kb, farm, body.problem_id, body.target)
    if not labelcheck.unrecognised(labelcheck.check(kb, body.product, farm.crop, target, body.lang)):
        return {"suggestion": None}  # a product we know about gets the verified answer only
    limit(f"labelnote:{farm.id}", 30, 60)
    word = " ".join(body.product.lower().split())
    key = f"labelnote:{farm.crop}:{target}:{body.lang}:{word}"
    hit = cache.get_json(key)
    if hit is not None:
        return {"suggestion": hit or None}
    # Written in English — fast, and the only language the safety guard reads —
    # then translated (Bhashini) into the farmer's language. One English note
    # serves every language; a failed translation shows the English.
    en_key = f"labelnote:{farm.crop}:{target}:en:{word}"
    note = cache.get_json(en_key)
    if not note:
        problem = tr(kb.targets[target]["names"], "en") if target else "not diagnosed yet"
        for _ in range(2):  # one retry: an empty reply is usually a busy server, not a refusal
            note = labelcheck.safe_suggestion(kb, llm.suggest(
                body.product, tr(kb.crops[farm.crop]["names"], "en"), problem, "en",
                timeout=NOTE_TIMEOUT_S))
            if note:
                break
        if note:
            cache.set_json(en_key, note, NOTE_CACHE_S)
    if note and body.lang != "en":
        try:
            with voice.as_guest(voice.is_guest(me)):   # a demo visitor's comes out of the visitors' share
                note = voice.translate(note, "en", body.lang) or note
            cache.set_json(key, note, NOTE_CACHE_S)
        except Exception as e:  # noqa: BLE001 — English beats no note at all
            log.warning("AI note not translated to %s: %s", body.lang, e)
    return {"suggestion": note}
