# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""ORM tables.

Two invariants live in the schema rather than in Python, because a Python guard
is the first thing skipped at 3 a.m. before a demo:

- an Alert cannot be stored without at least one inspection task;
- one weather/phenology alert per farm, target and day (the risk job is
  idempotent by constraint, not by a SELECT-then-INSERT race).
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    or_,
)
from sqlalchemy import event
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from app import clock
from app.db import Base

# Every "when" column below is stamped by the app (clock.now, India's wall
# clock), not by the database. server_default=func.now() was the database's
# clock, UTC on Neon and in SQLite, and the rest of the app reads these columns
# back against India's: a case opened at 10:00 in Pune was stored as 04:30 and
# looked five and a half hours old the moment it was made.

MODEL_VERSION_LEN = 255
"""How much room a model's name gets.

It was 80, and a name grows with every dataset folded in: v9 is
"icar+extra+more+paddy+asdid+local+cotton+thin-efficientnet_v2_s-warmstart-20261008",
82 characters. SQLite ignores a VARCHAR length and Postgres enforces it, so
the test suite passed while every photo upload against the real database
raised StringDataRightTruncation from the moment v9 deployed. Nothing was
written: no diagnosis carried the live model until this was widened."""

REASON_LEN = 80
"""How much room a gate or case reason gets.

The same vocabulary reaches both `diagnosis.gate_reason` and `case.reason`, so
they are sized together. It is a list that grows as the pipeline learns new
ways to decline: the longest is already ANSWER_DID_NOT_DISCRIMINATE at 27, and
gate_reason used to be 30. Two characters of headroom on a growing vocabulary
is the same bet that MODEL_VERSION_LEN lost."""

FIELD_NOTE_LEN = 500
"""How much room a farmer's own words get.

`observation.answer` began as a Doubt Doctor answer -- yes, no, unsure -- and
was sized VARCHAR(10) for exactly that. It then started carrying the note a
farmer types when they report a problem, which `services.attach_report`
truncates to 500 and the column still refused at 10. SQLite stores it anyway;
Postgres raises, which is how CI found it. The writer and the column are now
sized by the same number, and test_column_widths keeps them that way."""


class User(Base):
    """A person who signs in: a farmer or an expert (KVK scientist, agriculture
    officer, agronomist). Both give a mobile number. An officer also gives an
    email and their code goes there; a farmer's email is optional, and their
    code goes by SMS to the mobile number when SMS is configured (app/sms.py),
    else to the email (config.OTP_CHANNEL)."""

    __tablename__ = "app_user"

    id: Mapped[int] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(String(10))
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(16), unique=True)
    email: Mapped[str | None] = mapped_column(String(200), unique=True)
    pending_email: Mapped[str | None] = mapped_column(String(200))
    """An address typed but not yet proved — a farmer who signed up by SMS and
    added an email on the way. Nothing is sent to it and nobody signs in with
    it until a code sent there comes back (POST /api/auth/me/email/verify):
    otherwise anyone could put someone else's address on their account, block
    that person from signing up with it, and have the app write to a stranger."""
    pending_phone: Mapped[str | None] = mapped_column(String(16), index=True)
    """A mobile number typed but not yet proved, for the same reasons as
    pending_email. When the sign-in code went by email (SMS off, or the text
    did not go), nothing has shown that the person holds the number they typed.
    Kept here it is only a way to find the account at login; it blocks nobody
    else's sign-up, no SMS goes to it, and no field's alerts or SMS replies are
    tied to it. A code sent to it by SMS and typed back moves it to `phone`."""
    lang: Mapped[str] = mapped_column(String(2), default="en")
    is_demo: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime)
    email_pref: Mapped[str | None] = mapped_column(String(10))
    """Whether this person wants email at all: 'off', 'warnings' or 'all'.

    It lives on the account and not on the field because a farmer who says
    "stop emailing me" means it, and a per-field switch means saying it once
    per field and still hearing from the other three. Null is a farmer who has
    never been asked, and falls back to whatever their fields were set to."""
    sms_pref: Mapped[str | None] = mapped_column(String(10))
    """Whether this farmer wants alerts by SMS: 'warnings' or 'off'.

    On the account for the same reason as email_pref. Null means never asked,
    and then the answer depends on who they are: a farmer with no email has no
    other way to hear from us when the app is closed, so SMS is on; one who
    gave an email already has a channel, and an SMS nobody asked for costs
    them an interruption and us money (notify.sms_pref_for)."""

    __table_args__ = (CheckConstraint("role IN ('farmer', 'expert')", name="ck_user_role"),)


class FarmerProfile(Base):
    __tablename__ = "farmer_profile"

    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id"), primary_key=True)
    state: Mapped[str | None] = mapped_column(String(60))
    district: Mapped[str] = mapped_column(String(60))
    taluka: Mapped[str | None] = mapped_column(String(80))
    village: Mapped[str | None] = mapped_column(String(80))
    total_land_acres: Mapped[float | None] = mapped_column(Float)
    has_smartphone_data: Mapped[bool] = mapped_column(default=True)
    consent_at: Mapped[datetime] = mapped_column(DateTime)
    """When the farmer agreed to how their data is used (required)."""


class ExpertProfile(Base):
    __tablename__ = "expert_profile"

    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id"), primary_key=True)
    salutation: Mapped[str | None] = mapped_column(String(10))
    """Shri, Smt., Dr., Prof. ...: how the officer is addressed. An id from
    SALUTATIONS in routers/auth.py; null on accounts made before it was asked."""
    designation: Mapped[str] = mapped_column(String(30))
    organisation: Mapped[str] = mapped_column(String(160))
    employee_id: Mapped[str] = mapped_column(String(60))
    qualification: Mapped[str] = mapped_column(String(20))
    qualification_other: Mapped[str | None] = mapped_column(String(120))
    """The degree in the officer's own words, when none on the list is theirs."""
    experience_years: Mapped[int] = mapped_column(Integer)
    districts: Mapped[list] = mapped_column(JSON)
    crops: Mapped[list] = mapped_column(JSON)
    specialities: Mapped[list] = mapped_column(JSON)
    speciality_other: Mapped[str | None] = mapped_column(String(120))
    """A speciality in the officer's own words, beside "other" in the list."""
    languages: Mapped[list] = mapped_column(JSON)
    verified: Mapped[bool] = mapped_column(default=False)
    """Checked by the district office before this officer reviews anything.
    Unverified is not 'limited access': it is no access to a farmer's case."""
    supervisor: Mapped[bool] = mapped_column(default=False)
    """May verify officers, route a backlog and move other people's cases.
    A reviewer verifying themselves is how a queue becomes nobody's."""
    declined_at: Mapped[datetime | None] = mapped_column(DateTime)
    """When the district office turned this sign-up down. Unverified is not
    the same as declined: without this a fake sign-up sat in the waiting list
    for ever, because the only answer the office could give was yes."""

    # --- what the district office needs to verify a stranger ---------------
    # Sign-up used to ask for a name, a post and an employee ID, and a
    # supervisor was then expected to decide from that whether this person may
    # read farmers' cases. These are the fields a state agriculture department
    # or KVK portal asks for, and they are here for one reason: so verification
    # is a check rather than a guess.
    department: Mapped[str | None] = mapped_column(String(30))
    """Which service they belong to — state department, ICAR, a university, a
    KVK, ATMA, or none of those."""
    office_address: Mapped[str | None] = mapped_column(String(240))
    block: Mapped[str | None] = mapped_column(String(80))
    """The taluka or block the office sits in."""
    state: Mapped[str | None] = mapped_column(String(60))
    pincode: Mapped[str | None] = mapped_column(String(6))
    office_phone: Mapped[str | None] = mapped_column(String(20))
    """The office line. A number that answers when the mobile does not, and the
    one a district office can ring to check that this person works there."""
    joined_service_on: Mapped[date | None] = mapped_column(Date)
    posted_since: Mapped[date | None] = mapped_column(Date)
    reporting_name: Mapped[str | None] = mapped_column(String(120))
    reporting_designation: Mapped[str | None] = mapped_column(String(60))
    reporting_contact: Mapped[str | None] = mapped_column(String(120))
    """Who to ring. This is what actually verifies an officer: a supervisor
    calls the reporting officer named here."""
    declared_at: Mapped[datetime | None] = mapped_column(DateTime)
    """When they put their name to the undertaking — that the details are true
    and that farmers' data is handled under the office's rules."""


class OtpChallenge(Base):
    """One one-time code. `channel` is how it actually went — 'sms' to a mobile
    number or 'email' to an address — and `destination` is the number or the
    address, so a code that fell back from SMS to email says so. Only a salted
    hash of the code is kept."""

    __tablename__ = "otp_challenge"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(40), unique=True)
    channel: Mapped[str] = mapped_column(String(8))
    destination: Mapped[str] = mapped_column(String(200))
    purpose: Mapped[str] = mapped_column(String(8))
    role: Mapped[str] = mapped_column(String(10))
    code_hash: Mapped[str] = mapped_column(String(64))
    salt: Mapped[str] = mapped_column(String(32))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime)
    # Hash of the token in the httponly cookie of the device that asked for this
    # code: only that device is handed the challenge again (auth.pending_otp).
    holder_hash: Mapped[str | None] = mapped_column(String(64))
    # Hash of the address that asked: wrong codes are counted per device, and a
    # device that clears its cookies is still asking from the same place.
    asked_from: Mapped[str | None] = mapped_column(String(64))
    # OwnBrowser.token_hash of the browser that asked, when the account had
    # signed in on it before. Such a browser is not counted by its address, so
    # without this its wrong codes were forgotten with its holder cookie.
    known_hash: Mapped[str | None] = mapped_column(String(64))


class UserSession(Base):
    __tablename__ = "user_session"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)
    user_agent: Mapped[str | None] = mapped_column(String(200))
    via: Mapped[str | None] = mapped_column(String(10))
    """How it began: 'code' (a one-time code), 'device' (one tap on a trusted
    browser) or 'demo'. A one-tap session may not trust a browser again."""


class KnownDevice(Base):
    """A browser an officer has signed in from, or a farmer chose to trust, kept as a keyed hash of its
    FingerprintJS visitor id (app.browsers), never the id itself. A sign-in
    from one the account has not used before emails the officer."""
    __tablename__ = "known_device"
    __table_args__ = (UniqueConstraint("user_id", "device_hash", name="uq_known_device"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id"), index=True)
    device_hash: Mapped[str] = mapped_column(String(64))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime)
    user_agent: Mapped[str | None] = mapped_column(String(200))
    trust_token_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    """SHA-256 of the secret in the officer's "trust this device" cookie."""
    trusted_until: Mapped[datetime | None] = mapped_column(DateTime)


class OwnBrowser(Base):
    """A browser that has signed in to this account before, known by a cookie.

    Wrong sign-in codes from many places slow down new codes for a number
    (auth.issue_otp), and anyone who knows the number can type them. The
    browser its owner already signed in on is exempt from that slowdown, so a
    few rotating addresses cannot keep a farmer out of their own account for
    hours. Only the hash of the browser's cookie is kept; it lets nobody in --
    the code is still needed -- it only says "this one is the owner's".

    Not KnownDevice, which is a browser known by its fingerprint and may, once
    trusted, sign in with one tap (app.browsers)."""

    __tablename__ = "own_browser"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    last_used_at: Mapped[datetime] = mapped_column(DateTime)


ERASED_NAME = "(erased)"
"""Farm.farmer_name once the farmer has erased their account (erasure.py)."""


class PolygonToDelete(Base):
    """A field polygon that no field uses any more and that is still at the
    satellite provider (app.polygons). About no one: whose it was is not kept."""

    __tablename__ = "polygon_to_delete"

    id: Mapped[int] = mapped_column(primary_key=True)
    polygon_id: Mapped[str] = mapped_column(String(40))
    tries: Mapped[int] = mapped_column(default=0)
    next_try: Mapped[datetime] = mapped_column(DateTime, default=clock.now, index=True)


class Farm(Base):
    __tablename__ = "farm"

    id: Mapped[int] = mapped_column(primary_key=True)
    farmer_name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(20))
    lang: Mapped[str] = mapped_column(String(2), default="en")
    crop: Mapped[str] = mapped_column(String(20))
    variety: Mapped[str | None] = mapped_column(String(80))
    sowing_date: Mapped[date] = mapped_column(Date)
    date_basis: Mapped[str] = mapped_column(String(20), default="sown")
    """What sowing_date is: 'sown' (seed in the ground, or in the nursery bed) or
    'transplanted'. Only rice can be either, and the two are three weeks apart —
    a whole growth stage — so the farmer is asked which one it is."""
    state: Mapped[str | None] = mapped_column(String(60))
    """Any state or union territory: the app is not one state's app."""
    district: Mapped[str] = mapped_column(String(60))
    village: Mapped[str | None] = mapped_column(String(80))
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    area_acres: Mapped[float] = mapped_column(Float, default=1.0)
    soil: Mapped[str | None] = mapped_column(String(40))
    soil_ph: Mapped[float | None] = mapped_column(Float)  # from the farmer's Soil Health Card
    soil_ph_on: Mapped[date | None] = mapped_column(Date)
    email: Mapped[str | None] = mapped_column(String(200))
    email_pref: Mapped[str] = mapped_column(String(10), default="warnings")
    """Which emails: 'warnings' (right away) + daily summary, 'all', 'digest' (summary only) or 'off'."""
    email_token: Mapped[str | None] = mapped_column(String(40))
    sms_pref: Mapped[str | None] = mapped_column(String(10))
    """'warnings' or 'off' for a field with no account behind it; a farmer's
    own choice lives on their account (User.sms_pref) and wins."""
    agro_polygon_id: Mapped[str | None] = mapped_column(String(40))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"), index=True)
    """The farmer who owns this farm; None for seeded demo farms."""
    irrigation: Mapped[str | None] = mapped_column(String(20))
    """rainfed | canal | borewell | open_well | farm_pond | drip | sprinkler"""
    irrigated_on: Mapped[date | None] = mapped_column(Date)
    """The last day the farmer said they watered it; the water balance counts from there."""
    location_source: Mapped[str] = mapped_column(String(10), default="district")
    """'gps' when the farmer stood in the field and allowed location, else
    'district' — the district headquarters, which the weather, the spray window
    and the 5 km outbreak radius all have to make do with until they do."""
    taluka: Mapped[str | None] = mapped_column(String(80))
    """This farm's field polygon at AgroMonitoring (satellite NDVI and soil)."""
    """Secret for the one-click unsubscribe link; never shown in the app."""
    is_demo: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)

    status: Mapped[str] = mapped_column(String(10), default="growing", index=True)
    """'growing', 'dormant' or 'fallow'. A farm row is the field, not the sowing.

    It used to be both, so a farmer who finished a season had nothing to do
    with the row: the days after sowing went on counting, the crop stage ran
    off the end of the calendar, and the only way to sow again was to register
    the same field a second time. A profile filled up with clones of one plot.
    Now the season closes, the row stays, and sowing again starts a new season
    on the same field.

    'dormant' is the state that needs nobody. A field passes its crop's season
    end and the farmer never presses anything — which is the ordinary case, not
    the exception — so the field settles here on its own: the days stop, the
    risk engine lets it alone, and it stops counting as a growing field in a
    district's totals. It is not a claim that the crop came off, because nobody
    has said so; it is the field saying it has gone quiet and wants an answer.
    The farmer gives one by recording the harvest, or by saying the crop is
    still standing, which puts it back to 'growing' for a while."""
    harvested_on: Mapped[date | None] = mapped_column(Date)
    """When the standing crop was taken off. None until a farmer says."""
    season_no: Mapped[int] = mapped_column(default=1, index=True)
    """Which season this field is on, counting from one.

    A season is a scope, not a date range, because every farmer-facing read is
    a query and a query cannot filter on a feeling. Alerts, problems, trap
    counts and advisories all carry the number of the season they belong to,
    so closing one and sowing again leaves the new crop genuinely clean instead
    of wearing the last one's warnings. The rows stay — they are the field's
    history — they simply stop being this season's business."""
    harvest_seen_on: Mapped[date | None] = mapped_column(Date)
    """The day the satellite watched this field's canopy collapse.

    Stronger than any prediction — it is an observation, not an estimate — so
    it is kept rather than recomputed, and every read agrees with the sweep
    that saw it. Still not a harvest record: only the farmer can say that."""
    season_check_on: Mapped[date | None] = mapped_column(Date)
    """The day the farmer last said the crop was still standing.

    A season end read off a crop calendar is a generalisation, and some fields
    genuinely run past it. Without this, stopping the clock at that day would
    quietly stop disease warnings on a standing crop — trading one silent wrong
    answer for a worse one. Saying so holds the field open from that day, and
    it asks again rather than staying open for ever."""

    problems: Mapped[list[Problem]] = relationship(back_populates="farm")
    seasons: Mapped[list["Season"]] = relationship(back_populates="farm")


class Season(Base):
    """A crop cycle that has finished on a field.

    The standing crop lives on the farm row itself (crop, sowing_date), because
    everything in the app asks the farm what is growing. A closed season is
    copied here, so a field carries its own history: what it grew, when it went
    in and when it came off."""

    __tablename__ = "season"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farm.id"), index=True)
    season_no: Mapped[int] = mapped_column(default=1)
    crop: Mapped[str] = mapped_column(String(20))
    variety: Mapped[str | None] = mapped_column(String(80))
    sowing_date: Mapped[date] = mapped_column(Date)
    date_basis: Mapped[str] = mapped_column(String(20), default="sown")
    harvested_on: Mapped[date] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(200))
    """The farmer's own word on how it went, if they gave one."""
    created_at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)

    farm: Mapped[Farm] = relationship(back_populates="seasons")


class Problem(Base):
    """One thing going wrong on one farm, from first photo to resolution."""

    __tablename__ = "problem"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farm.id"), index=True)
    season_no: Mapped[int] = mapped_column(default=1, index=True)
    target: Mapped[str | None] = mapped_column(String(60))
    """Current best label. Null while nobody — model or human — has settled it."""
    status: Mapped[str] = mapped_column(String(20), default="open")
    severity: Mapped[str] = mapped_column(String(10), default="medium")
    opened_at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime)
    client_ref: Mapped[str | None] = mapped_column(String(64), index=True)
    """The phone's own name for the photo that opened this, when it was kept
    for lack of signal and sent later (src/lib/outbox.ts). A send that reached
    us but whose answer was lost on the way back is sent again with the same
    name, and gets this problem back instead of a second one."""

    __table_args__ = (
        # One photo, one problem. The look-up before an insert is not enough on
        # its own: two sends of the same photo in flight together both find
        # nothing and both insert. NULLs never collide, so photos taken with
        # signal (no reference) are unaffected.
        Index("uq_problem_farm_client_ref", "farm_id", "client_ref", unique=True),
    )

    farm: Mapped[Farm] = relationship(back_populates="problems")
    diagnoses: Mapped[list[Diagnosis]] = relationship(order_by="Diagnosis.id")
    observations: Mapped[list[Observation]] = relationship(order_by="Observation.id")


class Diagnosis(Base):
    __tablename__ = "diagnosis"

    id: Mapped[int] = mapped_column(primary_key=True)
    problem_id: Mapped[int] = mapped_column(ForeignKey("problem.id"))
    image_path: Mapped[str | None] = mapped_column(String(255), index=True)
    """Indexed: /media/{name} looks a photograph up by it on every image shown."""
    topk: Mapped[list] = mapped_column(JSON)
    gate_outcome: Mapped[str] = mapped_column(String(10))
    gate_reason: Mapped[str] = mapped_column(String(REASON_LEN))
    confidence: Mapped[float] = mapped_column(Float)
    model_version: Mapped[str] = mapped_column(String(MODEL_VERSION_LEN))
    is_stub: Mapped[bool] = mapped_column(default=True)
    heatmap: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)


class Observation(Base):
    """A farmer's field answer. Doubt Doctor answers land here and travel into
    the expert's case bundle — without that the question is theatre."""

    __tablename__ = "observation"

    id: Mapped[int] = mapped_column(primary_key=True)
    problem_id: Mapped[int] = mapped_column(ForeignKey("problem.id"))
    kind: Mapped[str] = mapped_column(String(20))
    cue_id: Mapped[str | None] = mapped_column(String(60))
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(String(FIELD_NOTE_LEN))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)


class Advisory(Base):
    __tablename__ = "advisory"

    id: Mapped[int] = mapped_column(primary_key=True)
    problem_id: Mapped[int] = mapped_column(ForeignKey("problem.id"))
    target: Mapped[str] = mapped_column(String(60))
    source: Mapped[str] = mapped_column(String(20))
    """'model' when the gate advised, 'doubt_doctor' when a cue resolved it,
    'expert' when an agronomist confirmed or corrected."""
    created_at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)


class FollowUp(Base):
    __tablename__ = "followup"

    id: Mapped[int] = mapped_column(primary_key=True)
    problem_id: Mapped[int] = mapped_column(ForeignKey("problem.id"))
    due_on: Mapped[date] = mapped_column(Date)
    response: Mapped[str | None] = mapped_column(String(20))
    responded_at: Mapped[datetime | None] = mapped_column(DateTime)
    #: When the farmer was reminded it was due. Without this the watcher, which
    #: runs every half hour, would ask them the same question all day.
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime)
    treated: Mapped[str | None] = mapped_column(String(10))
    """Whether the farmer did what was advised: yes, partly or no. "The same"
    from a field nobody has treated yet says nothing about the advice, and was
    counted as the advice failing. NULL is an answer given without it (a text
    message, or before it was asked)."""
    recorded_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    """The officer who wrote the answer down after ringing the farmer; NULL is
    the farmer's own tap or text."""


class Case(Base):
    """An escalation waiting for a human expert."""

    __tablename__ = "case"

    id: Mapped[int] = mapped_column(primary_key=True)
    problem_id: Mapped[int] = mapped_column(ForeignKey("problem.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    reason: Mapped[str] = mapped_column(String(REASON_LEN))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime)
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"), index=True)
    """The officer who gave the verdict. Not always the one it was routed to: an
    unassigned case is answered by whoever takes it. Null on cases resolved
    before this was kept (see expert.list_cases for how those are found)."""
    assigned_to: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"), index=True)
    """The officer this case was routed to (app.engine.assign). None when the
    district has no verified officer yet: the case stays in everyone's queue
    rather than waiting for a name."""
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime)
    snoozed_until: Mapped[datetime | None] = mapped_column(DateTime)
    """Set aside until a time — waiting on a lab, or on the farmer sending a
    better photo. Out of the queue, never out of the record: it comes back."""
    response_due_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    """When the officer holding this has to have answered by. Past it the case
    moves to the next eligible desk on its own (services.sweep_overdue_cases):
    a farmer waiting on a photograph of their dying crop is not a queue
    position, and nobody should have to ask an office to chase it."""
    warned_at: Mapped[datetime | None] = mapped_column(DateTime)
    """When the holder was told the case is about to move on, for the deadline
    then standing; a new deadline gets a new warning."""
    handovers: Mapped[int] = mapped_column(Integer, default=0)
    """How many desks it has already passed. Capped, so a case that nobody is
    answering stops circulating and is put in front of a supervisor instead."""
    passed_over: Mapped[list | None] = mapped_column(JSON)
    """The officers who held it and let the clock run out. They are not offered
    it again while anyone else is eligible."""
    model_note: Mapped[dict | None] = mapped_column(JSON)
    """How the model now deployed reads this case's photo, when that differs in
    time from the reading that opened it (app.redecide): outcome, reason,
    target, confidence and the two model versions.

    Kept on the case and not as another Diagnosis row on purpose. A Diagnosis
    is what the farmer was told: the farmer's own screens read the newest one,
    and the office's counts count them. A re-read nobody has looked at yet is a
    suggestion to the officer, and only the officer's verdict reaches the
    farmer."""
    news_kind: Mapped[str | None] = mapped_column(String(20))
    """The last thing the farmer did about this case while it was open: said it
    got worse, better or the same, or answered the officer's question
    (app.talk.NEWS). A case used to look the same to its officer whatever the
    farmer did after it was opened."""
    news_at: Mapped[datetime | None] = mapped_column(DateTime)
    news_seen_at: Mapped[datetime | None] = mapped_column(DateTime)
    """When the officer holding it last opened it. News after this is unread."""


class CaseMessage(Base):
    """One thing an officer asked a farmer about an open case, and the answer.

    The only thing an officer could send a farmer was a verdict. Not knowing
    whether the leaves were dry or the field had been sprayed, they guessed, or
    closed the case with "send another photo" and never saw the photo that came
    back beside the case it was for. A question leaves the case open, waiting on
    the farmer rather than on the desk, and its answer brings it back
    (app.talk)."""

    __tablename__ = "case_message"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("case.id"), index=True)
    problem_id: Mapped[int] = mapped_column(ForeignKey("problem.id"), index=True)
    question_key: Mapped[str] = mapped_column(String(80))
    """A ready question (app.talk.READY), "cue:<id>" for one of the knowledge
    base's field checks, or "own" for the officer's own words."""
    text: Mapped[str | None] = mapped_column(String(300))
    """The officer's own words, for "own" only: the others are written in every
    language already."""
    text_lang: Mapped[str | None] = mapped_column(String(2))
    text_i18n: Mapped[dict | None] = mapped_column(JSON)
    asked_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    asked_name: Mapped[str] = mapped_column(String(80))
    asked_at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)
    seen_at: Mapped[datetime | None] = mapped_column(DateTime)
    """When the farmer first had it on their screen."""
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime)
    """Taken back, or overtaken by the verdict."""
    answer: Mapped[str | None] = mapped_column(String(20))
    """The choice they pressed (app.talk.CHOICES), "photo", or "words"."""
    answer_text: Mapped[str | None] = mapped_column(String(500))
    answer_lang: Mapped[str | None] = mapped_column(String(2))
    image_path: Mapped[str | None] = mapped_column(String(300))
    reading: Mapped[dict | None] = mapped_column(JSON)
    """What the model makes of a photo sent in answer. Here and not a Diagnosis
    row of its own, for the reason Case.model_note is not: the farmer is told
    nothing by it."""
    answered_at: Mapped[datetime | None] = mapped_column(DateTime)


class CaseOpinion(Base):
    """One officer asking another what they see, on a case that stays theirs.

    The adviser reads the case and says what they think. It reaches the officer
    who asked and nobody else: the verdict, and the name on it, stay with them."""

    __tablename__ = "case_opinion"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("case.id"), index=True)
    asked_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    asked_name: Mapped[str] = mapped_column(String(80))
    asked_to: Mapped[int] = mapped_column(ForeignKey("app_user.id"), index=True)
    adviser_name: Mapped[str] = mapped_column(String(80))
    note: Mapped[str | None] = mapped_column(String(400))
    asked_at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)
    label: Mapped[str | None] = mapped_column(String(60))
    """What they think it is: a target, or a verdict outside the list."""
    reply: Mapped[str | None] = mapped_column(String(400))
    answered_at: Mapped[datetime | None] = mapped_column(DateTime)


class FarmerContact(Base):
    """A call to a farmer, or a visit to their field.

    The console could show the number and nothing after it: whether anybody had
    rung, whether the farmer picked up, and what they said were known to the one
    officer who dialled."""

    __tablename__ = "farmer_contact"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farm.id"), index=True)
    case_id: Mapped[int | None] = mapped_column(ForeignKey("case.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))
    outcome: Mapped[str] = mapped_column(String(12))
    note: Mapped[str | None] = mapped_column(String(400))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    actor_name: Mapped[str] = mapped_column(String(80))
    at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)

    __table_args__ = (
        CheckConstraint("kind IN ('call', 'visit')", name="ck_farmer_contact_kind"),
        CheckConstraint("outcome IN ('reached', 'no_answer')", name="ck_farmer_contact_outcome"),
    )


class OfficerAction(Base):
    """Who did what, in an office where the doing reaches farmers.

    Verifying a colleague, moving somebody else's cases and sending an advisory
    are all decisions a district has to be able to answer for afterwards."""

    __tablename__ = "officer_action"

    id: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    actor_name: Mapped[str] = mapped_column(String(80))
    """Frozen: the record must still read correctly if the account is renamed."""
    action: Mapped[str] = mapped_column(String(40), index=True)
    subject: Mapped[str | None] = mapped_column(String(40))
    subject_id: Mapped[int | None] = mapped_column(Integer)
    detail: Mapped[dict | None] = mapped_column(JSON)
    at: Mapped[datetime] = mapped_column(DateTime, default=clock.now, index=True)
    is_demo: Mapped[bool] = mapped_column(default=False)


class OfficerAdvisory(Base):
    """One thing the district office sent out, and who sent it.

    An advisory reaches farmers' phones, so it is not enough that the alerts
    exist: the office needs a record of what was issued, to whom and by whom."""

    __tablename__ = "officer_advisory"

    id: Mapped[int] = mapped_column(primary_key=True)
    issued_by: Mapped[int] = mapped_column(ForeignKey("app_user.id"))
    issued_at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)
    target: Mapped[str] = mapped_column(String(60))
    crop: Mapped[str] = mapped_column(String(30))
    districts: Mapped[list] = mapped_column(JSON)
    kind: Mapped[str] = mapped_column(String(20))
    """'advisory' — this is building, check your field; 'inspection' — go and look."""
    level: Mapped[str] = mapped_column(String(10))
    note: Mapped[str | None] = mapped_column(Text)
    farms: Mapped[int] = mapped_column(Integer, default=0)
    is_demo: Mapped[bool] = mapped_column(default=False)


class Confirmation(Base):
    """An expert's verdict. The labelled record that 'learns from field
    confirmations' reads — hotspots, the local prior and field accuracy."""

    __tablename__ = "confirmation"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int | None] = mapped_column(ForeignKey("case.id"))
    problem_id: Mapped[int] = mapped_column(ForeignKey("problem.id"))
    verdict: Mapped[str] = mapped_column(String(20))
    model_label: Mapped[str | None] = mapped_column(String(60))
    """What the model predicted, frozen at confirm time. A correction overwrites
    Problem.target, so the model's guess is unrecoverable afterwards."""
    final_label: Mapped[str] = mapped_column(String(60))
    officer_label: Mapped[str | None] = mapped_column(String(60))
    """What the officer had said, kept when a laboratory result changed
    final_label. While it is set, the label is the laboratory's: expert_name and
    notes belong to the verdict that was overruled, and must not be shown as if
    the officer had found, or advised on, what the laboratory did."""
    expert_name: Mapped[str] = mapped_column(String(80))
    expert_user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    """The account that gave the verdict. The name above is frozen for the
    farmer; this is what the office's own figures count by. They used to count
    the case's holder, and any officer may answer a case nobody holds, so a
    verdict was credited to whoever the case happened to sit with."""
    notes: Mapped[str | None] = mapped_column(Text)
    notes_lang: Mapped[str | None] = mapped_column(String(2))
    """The language the officer wrote the note in. It was assumed to be
    English, so a note typed in Marathi went to the translator as English and
    came back as nonsense."""
    notes_i18n: Mapped[dict | None] = mapped_column(JSON)
    """The note already translated, by language: the farmer's own at the
    moment of the verdict, others as they are first asked for. Translated once
    and kept, not once per screen a farmer opens."""
    referred_to_lab: Mapped[bool] = mapped_column(default=False)
    taught_prior: Mapped[bool | None] = mapped_column()
    """Whether label_prior learns from this verdict. False for a verdict
    on a demo farm and for a request for a new photo. NULL only on verdicts from
    before the column, which the boot (db._unlearn_demo_verdicts) settles."""
    created_at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)
    amended_at: Mapped[datetime | None] = mapped_column(DateTime)
    """When a supervisor last changed this verdict. What it said before, who
    changed it and why are in the office's record (OfficerAction)."""
    reasons: Mapped[list | None] = mapped_column(JSON)
    """What the officer went by (services.REASONS): the photo, the farmer's
    answers, a visit. A verdict that overrules the model with no reason on it
    cannot be learned from, or explained to the farmer who asks."""
    told_at: Mapped[datetime | None] = mapped_column(DateTime)
    """When the farmer was last sent this verdict. NULL on verdicts from before
    it was kept, whose silence therefore means nothing."""
    seen_at: Mapped[datetime | None] = mapped_column(DateTime)
    """When the farmer opened it in the app, as it was last sent."""

    __table_args__ = (
        CheckConstraint("verdict IN ('confirmed', 'corrected')", name="ck_confirmation_verdict"),
        # One verdict per case. Two officers pressing "send" on the same case
        # used to file two, each bumping the label prior, warning the
        # neighbours and notifying the farmer again.
        Index("uq_confirmation_case", "case_id", unique=True),
    )


class LabReferral(Base):
    """A sample on its way to a plant clinic, and what the clinic said.

    `Confirmation.referred_to_lab` was the whole of this: a tick that closed the
    case and showed the farmer a pill reading "Sent to a laboratory" — no lab,
    no address, nothing to carry, and no way for a result to come back and
    correct the label. A referral is a thing that happens over a fortnight, so
    it is a row with a state: the case waits in `pending_lab` while this is
    `pending`, and recording the result closes both.
    """

    __tablename__ = "lab_referral"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("case.id"), index=True)
    problem_id: Mapped[int] = mapped_column(ForeignKey("problem.id"), index=True)
    confirmation_id: Mapped[int | None] = mapped_column(ForeignKey("confirmation.id"))
    """The verdict this amends when the result arrives."""
    lab_id: Mapped[str] = mapped_column(String(40))
    """Which clinic, by its id in kb/plant_clinics.json. The name, address and
    telephone are not copied here: the directory is the one place they live, so
    a corrected telephone number corrects every referral ever made."""
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    """pending | result_recorded | cancelled."""
    referred_by: Mapped[str] = mapped_column(String(80))
    """Frozen, like OfficerAction.actor_name: the record must still read
    correctly if the officer's account is renamed."""
    referred_at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)
    result_label: Mapped[str | None] = mapped_column(String(60))
    """What the clinic found: a knowledge-base target, or one of the two
    sentinels an expert may also give ('healthy', 'other')."""
    result_notes: Mapped[str | None] = mapped_column(Text)
    notes_lang: Mapped[str | None] = mapped_column(String(5))
    """The language result_notes is written in (services.note_lang), so it is
    translated for the farmer from what it is rather than from English."""
    result_by: Mapped[str | None] = mapped_column(String(80))
    result_at: Mapped[datetime | None] = mapped_column(DateTime)

    __table_args__ = (
        CheckConstraint("status IN ('pending', 'result_recorded', 'cancelled')",
                        name="ck_lab_referral_status"),
    )


class Alert(Base):
    __tablename__ = "alert"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farm.id"), index=True)
    season_no: Mapped[int] = mapped_column(default=1, index=True)
    target: Mapped[str] = mapped_column(String(60), index=True)
    trigger: Mapped[str] = mapped_column(String(40))
    level: Mapped[str] = mapped_column(String(10))
    reason: Mapped[dict] = mapped_column(JSON)
    """Per-language sentence saying WHY, frozen at issue time."""
    tasks: Mapped[dict] = mapped_column(JSON)
    """Per-language list of 'go look here' tasks."""
    issued_on: Mapped[date] = mapped_column(Date, index=True)
    outcome: Mapped[str | None] = mapped_column(String(20))
    outcome_at: Mapped[datetime | None] = mapped_column(DateTime)
    source_case_id: Mapped[int | None] = mapped_column(ForeignKey("case.id"))
    problem_id: Mapped[int | None] = mapped_column(ForeignKey("problem.id"))
    """The problem a "found it" opened, when it opened one. Asked again — a
    double tap, a retry on a slow line — the answer is read back from here
    instead of opening a second problem and a second case for one finding."""
    advisory_id: Mapped[int | None] = mapped_column(ForeignKey("officer_advisory.id"), index=True)
    """The officer advisory that raised this alert, when one did. Outcomes are
    read back through this: matching on (target, trigger, day) looked right and
    broke silently once the issuing timestamp and the issue date fell on
    different sides of midnight UTC."""
    notified_at: Mapped[datetime | None] = mapped_column(DateTime)
    """When the phone / in-app notification for this alert went out."""
    emailed_at: Mapped[datetime | None] = mapped_column(DateTime)
    still_on: Mapped[date | None] = mapped_column(Date)
    """The last day the risk engine found the weather this alert is about still
    going on (services._keep_open). It stays on the farmer's list that long."""

    @staticmethod
    def live_since(day: date):
        """SQL: raised on or since `day`, or raised before it and still going on."""
        return or_(Alert.issued_on >= day, Alert.still_on >= day)

    __table_args__ = (
        # COALESCE: a missing 'en' yields NULL, and a CHECK on NULL passes.
        # JSON syntax differs per database, so each gets its own spelling.
        CheckConstraint(
            "COALESCE(json_array_length(json_extract(tasks, '$.en')), 0) > 0",
            name="ck_alert_has_task",
        ).ddl_if(dialect="sqlite"),
        CheckConstraint(
            "COALESCE(json_array_length(tasks -> 'en'), 0) > 0",
            name="ck_alert_has_task",
        ).ddl_if(dialect="postgresql"),
        UniqueConstraint("farm_id", "target", "trigger", "issued_on", name="uq_alert_daily"),
    )


class TrapReading(Base):
    """Pheromone / light / sticky trap count — the PS's pest-trap input."""

    __tablename__ = "trap_reading"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farm.id"))
    season_no: Mapped[int] = mapped_column(default=1, index=True)
    target: Mapped[str] = mapped_column(String(60))
    trap_type: Mapped[str] = mapped_column(String(20))
    count: Mapped[int] = mapped_column(Integer)
    traps: Mapped[int] = mapped_column(Integer, default=1)
    nights: Mapped[int] = mapped_column(Integer, default=1)
    recorded_on: Mapped[date] = mapped_column(Date)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("farm_device.id"))
    """Which device counted it; null for one typed in by hand. A field may hold
    several traps, and two of them reporting the same number for the same night
    are two readings, not one sent twice."""
    created_at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)

    __table_args__ = (
        CheckConstraint("count >= 0 AND traps > 0 AND nights > 0", name="ck_trap_positive"),
    )


class FarmDevice(Base):
    """A trap counter or sensor that posts to this farm by itself.

    The PS asks for pest-trap and sensor integration, and until this existed
    the only way in was the farmer's browser session: a probe in a field would
    have had to hold a cookie that lasts a day, re-enter a one-time code every
    morning, and — because one account has one live session — log the farmer's
    own phone out each time it did. So a device gets its own credential, tied
    to one farm, doing nothing but writing readings.

    Only the hash of the token is kept, as for a sign-in session: a database
    that leaks must not hand anybody the keys to a district's traps. The token
    is shown once, when it is made, and never again.
    """

    __tablename__ = "farm_device"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farm.id"), index=True)
    label: Mapped[str] = mapped_column(String(60))
    """What it is, in the owner's words: "pheromone trap, north corner"."""
    kind: Mapped[str] = mapped_column(String(10))
    """trap | sensor | both — what this credential is allowed to write."""
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    token_prefix: Mapped[str] = mapped_column(String(12))
    """The first characters of the token, so the owner can tell two devices
    apart in a list without the token itself being stored anywhere."""
    created_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime)
    """When it last posted. A field device that has gone quiet is the thing its
    owner most needs to see, and nothing else would show it."""
    readings: Mapped[int] = mapped_column(Integer, default=0)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)
    """Revoked, not deleted: the readings it wrote are still the field's record."""

    __table_args__ = (
        CheckConstraint("kind IN ('trap', 'sensor', 'both')", name="ck_farm_device_kind"),
    )


class SensorReading(Base):
    """A daily summary from an in-field sensor. When present it overrides the
    regional forecast for that farm and day — the canopy is what the fungus
    feels, not the district."""

    __tablename__ = "sensor_reading"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farm.id"))
    season_no: Mapped[int] = mapped_column(default=1, index=True)
    on: Mapped[date] = mapped_column(Date)
    rh_max: Mapped[float | None] = mapped_column(Float)
    t_min: Mapped[float | None] = mapped_column(Float)
    t_max: Mapped[float | None] = mapped_column(Float)
    rain_mm: Mapped[float | None] = mapped_column(Float)
    leaf_wetness_h: Mapped[float | None] = mapped_column(Float)
    soil_ph: Mapped[float | None] = mapped_column(Float)
    soil_moisture_pct: Mapped[float | None] = mapped_column(Float)

    __table_args__ = (UniqueConstraint("farm_id", "on", name="uq_sensor_daily"),)


class LabelPrior(Base):
    __tablename__ = "label_prior"

    district: Mapped[str] = mapped_column(String(60), primary_key=True)
    crop: Mapped[str] = mapped_column(String(20), primary_key=True)
    target: Mapped[str] = mapped_column(String(60), primary_key=True)
    confirmed: Mapped[int] = mapped_column(Integer, default=0)
    corrected: Mapped[int] = mapped_column(Integer, default=0)


class LiveScan(Base):
    """One guided live walk. Frames are never stored; only the summary and the
    few evidence frames attached to problems it opened."""

    __tablename__ = "live_scan"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farm.id"))
    season_no: Mapped[int] = mapped_column(default=1, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)
    lat: Mapped[float | None] = mapped_column(Float)
    lon: Mapped[float | None] = mapped_column(Float)
    location_source: Mapped[str] = mapped_column(String(10), default="farm")
    frames: Mapped[int] = mapped_column(default=0)
    good_frames: Mapped[int] = mapped_column(default=0)
    classified_views: Mapped[int] = mapped_column(default=0)
    verdict: Mapped[str] = mapped_column(String(20))
    findings: Mapped[dict] = mapped_column(JSON)
    context: Mapped[dict] = mapped_column(JSON)
    problem_ids: Mapped[list] = mapped_column(JSON, default=list)
    model_version: Mapped[str] = mapped_column(String(MODEL_VERSION_LEN))


class Notice(Base):
    """A weather advisory issued to one farm (app.engine.agromet). The text is
    rendered from the KB when read, in whoever's language is asking; only the
    numbers are frozen. One per farm and dedupe key — the watcher can run every
    half hour without repeating itself."""

    __tablename__ = "notice"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farm.id"))
    season_no: Mapped[int] = mapped_column(default=1, index=True)
    rule: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(10))
    category: Mapped[str] = mapped_column(String(20))
    dedupe_key: Mapped[str] = mapped_column(String(80))
    values: Mapped[dict] = mapped_column(JSON)
    valid_until: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    read_at: Mapped[datetime | None] = mapped_column(DateTime)
    pushed_at: Mapped[datetime | None] = mapped_column(DateTime)
    emailed_at: Mapped[datetime | None] = mapped_column(DateTime)

    __table_args__ = (
        UniqueConstraint("farm_id", "dedupe_key", name="uq_notice_key"),
        CheckConstraint("severity IN ('warning', 'advice', 'info')", name="ck_notice_severity"),
    )


class OfficerPushSubscription(Base):
    """A browser's Web Push endpoint for an officer: a case has landed on their
    desk, or is about to leave it. Separate from the farmers' table, whose
    rows belong to a field."""

    __tablename__ = "officer_push_subscription"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"), index=True)
    endpoint: Mapped[str] = mapped_column(Text, unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    failures: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)


class PushSubscription(Base):
    """A browser's Web Push endpoint (the PWA on the farmer's phone)."""

    __tablename__ = "push_subscription"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farm.id"))
    """The field it was turned on from. Hears about that field only when
    there is no account behind it (a field from before sign-in)."""
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"), index=True)
    """The farmer whose phone it is. Set, the phone hears about every field
    they own: one phone, one farmer, every plot (notify.subscriptions)."""
    endpoint: Mapped[str] = mapped_column(Text, unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)
    last_ok_at: Mapped[datetime | None] = mapped_column(DateTime)
    failures: Mapped[int] = mapped_column(Integer, default=0)


class SprayLog(Base):
    """'I sprayed just now' — lets the watcher warn when rain follows."""

    __tablename__ = "spray_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farm.id"))
    season_no: Mapped[int] = mapped_column(default=1, index=True)
    product: Mapped[str | None] = mapped_column(String(120))
    sprayed_at: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=clock.now)


class EmailLog(Base):
    """Every email attempt: the daily summary is idempotent per farm and day by
    constraint, and the per-day cap counts these rows."""

    __tablename__ = "email_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farm.id"))
    kind: Mapped[str] = mapped_column(String(10))  # alert | digest | test
    dedupe_key: Mapped[str] = mapped_column(String(80))
    to_addr: Mapped[str] = mapped_column(String(200))
    subject: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(10))  # sent | outbox | failed
    error: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime] = mapped_column(DateTime)

    __table_args__ = (UniqueConstraint("farm_id", "dedupe_key", name="uq_email_key"),)


class SmsLog(Base):
    """Every SMS in or out.

    Three jobs. It is the dedupe: an alert is sent once per field and moment,
    because a delivered message holds its key (unique per field), and the
    watcher runs every half hour. It is the cap: the per-day limit counts these
    rows. And it is the record an office needs when a farmer says "I never got
    the code".

    The number is kept masked. Nothing reads a full number back from here —
    replies are matched against the field's own phone — so storing it would
    only make this table a list of farmers' phone numbers. A sign-in code is
    never stored, not even its text."""

    __tablename__ = "sms_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int | None] = mapped_column(ForeignKey("farm.id", ondelete="CASCADE"), index=True)
    """Null for a sign-in code and for a reply from a number we do not know.

    The log goes with the field (ON DELETE CASCADE): a farmer who removes a
    field was refused with a foreign-key error once one SMS had been sent
    about it, and what the messages said is theirs, not the district's."""
    direction: Mapped[str] = mapped_column(String(3))  # out | in
    kind: Mapped[str] = mapped_column(String(10))
    """otp | warning | verdict | followup | reply (ours), or answer | switch |
    unknown | unparsed (theirs)."""
    ref: Mapped[str | None] = mapped_column(String(80), index=True)
    """What the message was about (notice:12, verdict:40:rice_blast,
    followup:7) — on every attempt, so failed tries can be counted."""
    dedupe_key: Mapped[str | None] = mapped_column(String(80))
    """`ref` again, but only on a message that went: the unique constraint is
    what stops a second one."""
    number: Mapped[str] = mapped_column(String(20))
    """Masked: +91 ••••••1234."""
    body: Mapped[str | None] = mapped_column(String(400))
    status: Mapped[str] = mapped_column(String(10))
    """sent | outbox | failed | limited, or for a reply in: matched | unknown | unparsed."""
    error: Mapped[str | None] = mapped_column(String(200))
    provider_ref: Mapped[str | None] = mapped_column(String(60), index=True)
    """The provider's own id for the message (MSG91's request id). Its delivery
    report names it, and a message the operator dropped is then 'failed' and
    tried again, instead of 'sent' for ever."""
    at: Mapped[datetime] = mapped_column(DateTime, index=True)

    __table_args__ = (UniqueConstraint("farm_id", "dedupe_key", name="uq_sms_key"),)


class SatRain(Base):
    """Rain rate at one spot from one satellite image (app.mosdac). Keyed by the
    spot, not the farm: farms within ~1 km share a read, and a farm that moves
    simply reads a different spot."""

    __tablename__ = "sat_rain"
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset: Mapped[str] = mapped_column(String(40))
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    slot: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    """The image's time (UTC)."""
    mm_h: Mapped[float] = mapped_column(Float)

    __table_args__ = (UniqueConstraint("dataset", "lat", "lon", "slot", name="uq_sat_rain"),)


# --------------------------------------------------------------------------
# The season boundary
# --------------------------------------------------------------------------

#: Everything that belongs to one crop cycle rather than to the field itself.
SEASON_SCOPED = (Alert, Problem, TrapReading, SensorReading, LiveScan, SprayLog, Notice)


@event.listens_for(Session, "before_flush")
def _stamp_season(session: Session, flush_context, instances) -> None:
    """Give every new season-scoped row the season its field is on.

    Deliberately here and not at the eleven places these rows are created. A
    rule that has to be remembered eleven times is a rule that gets forgotten
    the twelfth, and a forgotten one does not fail loudly — it quietly leaks
    last season's warnings into a farmer's new crop, which is the bug this
    whole scope exists to kill. Anything added later is stamped too, without
    its author having to know this exists.
    """
    for obj in session.new:
        if isinstance(obj, SEASON_SCOPED) and getattr(obj, "season_no", None) in (None, 0):
            farm = session.get(Farm, obj.farm_id) if obj.farm_id else None
            if farm is not None:
                obj.season_no = farm.season_no
