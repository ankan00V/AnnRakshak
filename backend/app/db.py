# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from sqlalchemy import Connection, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import DATA_DIR, DB_URL

log = logging.getLogger("annrakshak.db")

class Base(DeclarativeBase):
    pass


def normalise_url(url: str) -> str:
    """postgres:// and postgresql:// (as Neon and Heroku print them) -> the psycopg 3 driver."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def make_engine(url: str = DB_URL):
    url = normalise_url(url)
    if url.startswith("sqlite"):
        if url.startswith("sqlite:///"):
            DATA_DIR.mkdir(parents=True, exist_ok=True)
        # One writer at a time: the others wait for it, rather than fail after
        # the driver's five seconds (one_at_a_time queues requests on purpose).
        engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 20})

        @event.listens_for(engine, "connect")
        def _fk_on(dbapi_conn, _):
            # SQLite ignores FOREIGN KEY and CHECK-backed invariants unless asked.
            dbapi_conn.execute("PRAGMA foreign_keys=ON")

        return engine
    # Postgres (Neon). The pooled endpoint is PgBouncer in transaction mode, which
    # breaks server-side prepared statements; Neon also suspends idle compute, so
    # connections are checked before use and recycled.
    return create_engine(url, pool_pre_ping=True, pool_recycle=300, pool_size=5, max_overflow=10,
                         connect_args={"prepare_threshold": None, "connect_timeout": 15})


engine = make_engine()
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


_lent: ContextVar[Session | None] = ContextVar("lent", default=None)


@contextmanager
def lending(db: Session) -> Iterator[None]:
    """While open, let_go() hands this session's connection back to the pool.

    For a request that reads, asks an outside service for seconds, and reads
    again (Krishi, Darpan). The pool holds fifteen connections; fifteen farmers
    waiting on a slow model held all of them, and the photo diagnosis, the
    officer's queue and the home screen stopped with it."""
    token = _lent.set(db)
    try:
        yield
    finally:
        _lent.reset(token)


def let_go() -> None:
    """About to wait on the network: give the connection back meanwhile. The
    session takes one again at its next query, and what it has read stays
    usable (expire_on_commit is off). Not with something unwritten in it: that
    is for whoever is writing to commit."""
    db = _lent.get()
    if db is not None and not (db.new or db.dirty or db.deleted):
        db.commit()


def one_at_a_time(db: Session, what: str) -> None:
    """Wait for, and then hold, the turn named `what` until this transaction ends.

    For a decision read from several rows and then written as one: two requests
    that both read before either has written both decide as if they were alone.
    Rows cannot be locked for it when the row that matters is the one not yet
    written. Taking the same turn twice in one transaction is taking it once.

    The caller must not go out to the network while holding it, and must read
    what it decides on after taking it. On Postgres the turn is an advisory
    lock named by a hash of `what`; two names that share a hash only wait for
    each other. SQLite has one writer at a time and no named locks, so there
    the turn is the write lock itself: a transaction that has already written
    holds it."""
    from sqlalchemy import text  # noqa: PLC0415

    db.flush()
    conn = db.connection()
    if conn.dialect.name == "postgresql":
        key = int.from_bytes(hashlib.sha256(what.encode()).digest()[:8], "big", signed=True)
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": key})
    elif not conn.connection.driver_connection.in_transaction:
        conn.execute(text("BEGIN IMMEDIATE"))


# Columns added after the first release. create_all() does not alter existing
# tables, so add any that an older database lacks (SQLite ADD COLUMN is cheap).
ADDED_COLUMNS = {
    "farm": {"soil_ph": "FLOAT", "soil_ph_on": "DATE", "email": "VARCHAR(200)",
             "email_pref": "VARCHAR(10) DEFAULT 'warnings'", "email_token": "VARCHAR(40)",
             "agro_polygon_id": "VARCHAR(40)", "user_id": "INTEGER REFERENCES app_user(id)",
             "irrigation": "VARCHAR(20)", "location_source": "VARCHAR(10)", "state": "VARCHAR(60)", "taluka": "VARCHAR(80)",
             "date_basis": "VARCHAR(12) DEFAULT 'sown'",
             "status": "VARCHAR(10) DEFAULT 'growing'", "harvested_on": "DATE",
             "season_check_on": "DATE", "harvest_seen_on": "DATE",
             "season_no": "INTEGER DEFAULT 1", "sms_pref": "VARCHAR(10)", "irrigated_on": "DATE"},
    "alert": {"season_no": "INTEGER DEFAULT 1", "notified_at": "DATETIME", "emailed_at": "DATETIME",
              "still_on": "DATE", "advisory_id": "INTEGER REFERENCES officer_advisory(id)",
              "problem_id": "INTEGER REFERENCES problem(id)"},
    "case": {"assigned_to": "INTEGER REFERENCES app_user(id)", "assigned_at": "DATETIME",
             "snoozed_until": "DATETIME", "response_due_at": "DATETIME",
             "handovers": "INTEGER DEFAULT 0", "passed_over": "JSON",
             "model_note": "JSON", "warned_at": "DATETIME",
             "resolved_by": "INTEGER REFERENCES app_user(id)",
             "news_kind": "VARCHAR(20)", "news_at": "DATETIME", "news_seen_at": "DATETIME"},
    "problem": {"season_no": "INTEGER DEFAULT 1", "client_ref": "VARCHAR(64)"},
    "confirmation": {"taught_prior": "BOOLEAN", "expert_user_id": "INTEGER REFERENCES app_user(id)",
                     "notes_lang": "VARCHAR(2)", "notes_i18n": "JSON", "amended_at": "DATETIME",
                     "officer_label": "VARCHAR(60)", "reasons": "JSON", "told_at": "DATETIME",
                     "seen_at": "DATETIME"},
    "followup": {"reminded_at": "DATETIME", "treated": "VARCHAR(10)",
                 "recorded_by": "INTEGER REFERENCES app_user(id)"},
    "trap_reading": {"season_no": "INTEGER DEFAULT 1", "device_id": "INTEGER REFERENCES farm_device(id)"},
    "live_scan": {"season_no": "INTEGER DEFAULT 1"},
    "spray_log": {"season_no": "INTEGER DEFAULT 1"},
    "notice": {"season_no": "INTEGER DEFAULT 1"},
    "season": {"season_no": "INTEGER DEFAULT 1"},
    # sms_pref has no default on purpose: null is "never asked", and what that
    # means depends on whether the farmer gave an email (notify.sms_pref_for).
    "app_user": {"email_pref": "VARCHAR(10)", "sms_pref": "VARCHAR(10)", "pending_email": "VARCHAR(200)",
                 "pending_phone": "VARCHAR(16)"},
    "farmer_profile": {"state": "VARCHAR(60)"},
    "expert_profile": {"supervisor": "BOOLEAN DEFAULT FALSE",
                       "department": "VARCHAR(30)", "office_address": "VARCHAR(240)",
                       "block": "VARCHAR(80)", "state": "VARCHAR(60)", "pincode": "VARCHAR(6)",
                       "office_phone": "VARCHAR(20)", "joined_service_on": "DATE",
                       "posted_since": "DATE", "reporting_name": "VARCHAR(120)",
                       "reporting_designation": "VARCHAR(60)", "reporting_contact": "VARCHAR(120)",
                       "declared_at": "DATETIME", "declined_at": "DATETIME", "salutation": "VARCHAR(10)",
                       "qualification_other": "VARCHAR(120)", "speciality_other": "VARCHAR(120)"},
    "sensor_reading": {"season_no": "INTEGER DEFAULT 1", "soil_ph": "FLOAT", "soil_moisture_pct": "FLOAT"},
    "otp_challenge": {"holder_hash": "VARCHAR(64)", "asked_from": "VARCHAR(64)", "known_hash": "VARCHAR(64)"},
    "push_subscription": {"user_id": "INTEGER REFERENCES app_user(id)"},
    "sms_log": {"provider_ref": "VARCHAR(60)"},
    # One-tap sign-in on a trusted browser (app.browsers).
    "known_device": {"trust_token_hash": "VARCHAR(64)", "trusted_until": "DATETIME"},
    "user_session": {"via": "VARCHAR(10)"},
}


# Columns that outgrew their original width. create_all() never alters an
# existing column, and SQLite does not enforce a VARCHAR length at all, so a
# column too narrow for real data fails only against Postgres, in production.
WIDENED_COLUMNS = {
    "diagnosis": {"model_version": 255, "gate_reason": 80},
    "live_scan": {"model_version": 255},
    "case": {"reason": 80},
    "farm": {"date_basis": 20},
    "alert": {"trigger": 40},
    "observation": {"answer": 500},
}


def _widen_columns(bind, insp) -> None:
    """Grow any column that is narrower than the model now asks for.

    Postgres only: SQLite stores a string whatever the declared length says,
    and cannot ALTER a column type in place. Widening never loses data, and
    the check makes it a no-op once applied."""
    from sqlalchemy import text  # noqa: PLC0415

    if bind.dialect.name != "postgresql":
        return
    with _transaction(bind) as conn:
        for table, cols in WIDENED_COLUMNS.items():
            have = {c["name"]: c for c in insp.get_columns(table)}
            for col, want in cols.items():
                now = getattr(have.get(col, {}).get("type"), "length", None)
                if now is not None and now < want:
                    conn.execute(text(f'ALTER TABLE "{table}" ALTER COLUMN {col} TYPE VARCHAR({want})'))


def _add_indexes(bind) -> list[str]:
    """Create every index the models declare that the database lacks.

    create_all() builds a table's indexes with the table. A column that grew an
    index later, because the query that reads it turned out to be on a hot
    path, got none on a database that already existed, and nothing said so: it
    stayed correct and got slower every season. This list used to be written
    by hand and had fallen thirteen indexes behind the models (the overdue
    sweep's response_due_at, the season-scoped home and alert queries, the
    client_ref lookup that makes a resent photo idempotent), so it is now read
    from the models themselves: a fresh database and a migrated one end up
    with the same indexes, whoever adds the next one.

    Runs after the columns are added, since an index on a column the database
    does not have yet cannot be built. Returns the names it created."""
    from sqlalchemy import inspect  # noqa: PLC0415

    made = []
    with _transaction(bind) as conn:
        insp = inspect(conn)
        tables = set(insp.get_table_names())
        for table in Base.metadata.sorted_tables:
            if table.name not in tables:
                continue
            have = {ix["name"] for ix in insp.get_indexes(table.name)}
            for index in sorted(table.indexes, key=lambda ix: ix.name or ""):
                # A guarded unique index is _add_unique_indexes' to build: it
                # checks for the duplicates it forbids first, where a plain
                # CREATE would fail the whole boot on them.
                if index.name in have or index.name in UNIQUE_INDEXES:
                    continue
                index.create(bind=conn, checkfirst=True)
                made.append(index.name)
    if made:
        log.info("added %d index(es) a newer release declares: %s", len(made), ", ".join(made))
    return made


MIGRATION_LOCK = 0x616E6E72
"""pg_advisory_xact_lock key ('annr'): one migration at a time across containers."""

MIGRATION_LOCK_WAIT = "120s"
"""How long a booting container waits for another's migration before it gives up.

A migration here is a few ALTERs and indexes and takes seconds. A wait longer
than this means something is holding the lock that is not migrating, and the
boot should say so rather than sit unready with nothing in the log."""


class MigrationLockTimeout(RuntimeError):
    """Another connection held the migration lock for longer than MIGRATION_LOCK_WAIT."""


@contextmanager
def _transaction(bind) -> Iterator[Connection]:
    """The connection a migration step works on.

    Inside init_db that is the migration's own connection, already in the
    transaction that holds the lock: a step that opened its own would run on
    another pooled connection, outside the lock and outside the transaction.
    Called on its own (a test, a one-off repair) it is a transaction of its own."""
    if isinstance(bind, Connection):
        yield bind
        return
    with bind.begin() as conn:
        yield conn


def _take_migration_lock(conn: Connection) -> None:
    """Hold the database's migration lock until this transaction ends.

    Two containers starting together each ran create_all and the ALTERs at the
    same moment: both saw a column missing, both added it, and the loser died
    on DuplicateColumn (or on a duplicate type for a table both created), so a
    rolling deploy could crash-loop. The lock makes the second wait for the
    first and then find nothing left to do, since every step is a no-op once
    applied.

    It is a transaction lock, not a session lock, because production reaches
    Postgres through a pooler in transaction mode (PgBouncer, Supabase's
    port 6543). Such a pooler hands the server connection to somebody else at
    every commit. A session lock taken there stayed on whichever backend the
    pooler had lent, the unlock ran on another backend and did nothing, and
    every later boot that landed elsewhere waited on it forever, unready, with
    nothing in the log. A transaction lock lives exactly as long as the one
    transaction that does the whole migration, and Postgres lets it go at
    commit, at rollback, or when a killed container's connection drops.

    The wait has a deadline (MIGRATION_LOCK_WAIT), so a boot that cannot get
    the lock stops with a message instead of hanging. The same timeout bounds
    each ALTER's wait for its table: an ALTER queued behind a long query would
    otherwise hold up every query to that table behind it."""
    from sqlalchemy import text  # noqa: PLC0415
    from sqlalchemy.exc import OperationalError  # noqa: PLC0415

    conn.execute(text("SELECT set_config('lock_timeout', :wait, true)"), {"wait": MIGRATION_LOCK_WAIT})
    try:
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": MIGRATION_LOCK})
    except OperationalError as e:
        if getattr(e.orig, "sqlstate", None) != "55P03":  # lock_not_available
            raise
        raise MigrationLockTimeout(
            f"another connection has held the migration lock for {MIGRATION_LOCK_WAIT}. If no other "
            "container is starting, an older release may have left a session lock behind on a pooled "
            "connection; find it with SELECT pid FROM pg_locks WHERE locktype = 'advisory' AND "
            f"objid = {MIGRATION_LOCK}, and end it with pg_terminate_backend(pid)") from e


UNIQUE_INDEXES = {
    # One verdict per case: two officers sending at once used to file two.
    "uq_confirmation_case": ("confirmation", "case_id"),
}


def _add_unique_indexes(bind) -> None:
    """Create a unique index a table gained after it was first created.

    Unlike a plain index this can fail on a database that already holds the
    duplicates it forbids, and a boot that fails on that is worse than one
    that runs without the guard. So the duplicates are counted first; if
    there are any the index is left off and the log says so, for a person to
    settle — which of two verdicts stands is not a migration's decision."""
    from sqlalchemy import inspect, text  # noqa: PLC0415

    with _transaction(bind) as conn:
        insp = inspect(conn)
        for name, (table, col) in UNIQUE_INDEXES.items():
            if table not in insp.get_table_names():
                continue
            if any(ix["name"] == name for ix in insp.get_indexes(table)):
                continue
            dupes = conn.scalar(text(
                f'SELECT COUNT(*) FROM (SELECT {col} FROM "{table}" WHERE {col} IS NOT NULL '
                f'GROUP BY {col} HAVING COUNT(*) > 1) d'))
            if dupes:
                log.warning("%s not created: %s values of %s.%s appear more than once", name, dupes, table, col)
                continue
            conn.execute(text(f'CREATE UNIQUE INDEX IF NOT EXISTS {name} ON "{table}" ({col})'))


def _unique_photo_refs(bind) -> None:
    """Make (farm, client_ref) unique on a database made before it was.

    The phone names a photo before its first send, and a send that timed out
    after the server had it is sent again under that name. The look-up that
    answers the repeat could be raced by two sends in flight, so the database
    now refuses the second insert (models.Problem.__table_args__). An older
    database may hold the duplicates that race produced; the earliest problem
    keeps the name and the later copies give it up — the rows stay, only the
    phone's label goes. Unlike UNIQUE_INDEXES nothing here needs a person to
    settle: a label is not a verdict. Runs before _add_indexes, which would
    otherwise try the index first and fail the boot on those duplicates.
    Safe to repeat: once the index exists this does nothing."""
    from sqlalchemy import inspect, text  # noqa: PLC0415

    name = "uq_problem_farm_client_ref"
    with _transaction(bind) as conn:
        insp = inspect(conn)
        if "problem" not in insp.get_table_names() or any(ix["name"] == name for ix in insp.get_indexes("problem")):
            return
        conn.execute(text(
            "UPDATE problem SET client_ref = NULL WHERE client_ref IS NOT NULL AND id NOT IN ("
            "  SELECT MIN(id) FROM problem WHERE client_ref IS NOT NULL GROUP BY farm_id, client_ref"
            ")"
        ))
        conn.execute(text(f"CREATE UNIQUE INDEX IF NOT EXISTS {name} ON problem (farm_id, client_ref)"))


def init_db(bind=None) -> None:
    """Bring the database up to the models, in one transaction under one lock.

    Postgres DDL is transactional, so the tables, columns, indexes and
    backfills all commit together or not at all: a boot that fails half way
    leaves the database as it found it. SQLite is one file on one machine and
    needs no lock."""
    from app import models  # noqa: F401  registers the tables

    eng = bind or engine
    with eng.begin() as conn:
        if conn.dialect.name == "postgresql":
            _take_migration_lock(conn)
        _migrate(conn)


def _migrate(conn: Connection) -> None:
    """Bring the database up to the models. Every step is safe to repeat."""
    from sqlalchemy import inspect, text  # noqa: PLC0415

    marks = _take_out_cookie_marks(conn)
    Base.metadata.create_all(bind=conn)
    _put_back_cookie_marks(conn, marks)
    insp = inspect(conn)
    for table, cols in ADDED_COLUMNS.items():
        have = {c["name"] for c in insp.get_columns(table)}
        for col, typ in cols.items():
            if conn.dialect.name == "postgresql":
                typ = typ.replace("DATETIME", "TIMESTAMP")
            if col not in have:
                # `case` is a reserved SQL keyword; quote the table name.
                conn.execute(text(f"ALTER TABLE \"{table}\" ADD COLUMN {col} {typ}"))
    # Who answered was kept on the verdict before it was kept on the case. Not
    # an amended one: that carries the supervisor who amended it.
    conn.execute(text("""UPDATE "case" SET resolved_by = (
        SELECT max(expert_user_id) FROM confirmation WHERE confirmation.case_id = "case".id AND amended_at IS NULL)
        WHERE resolved_by IS NULL AND status = 'resolved' AND EXISTS (
        SELECT 1 FROM confirmation WHERE confirmation.case_id = "case".id AND expert_user_id IS NOT NULL
        AND amended_at IS NULL)"""))
    _widen_columns(conn, insp)
    _unique_photo_refs(conn)
    _add_indexes(conn)
    _add_unique_indexes(conn)
    _backfill_expert_ranks(conn)
    _dedupe_open_followups(conn)
    _unlearn_demo_verdicts(conn)
    _forget_unproved_contacts(conn)
    _drop_demo_advisories(conn)


def _take_out_cookie_marks(bind) -> list:
    """Read and remove the first `known_device`, which held cookie marks.

    Two features grew up apart and both named their table known_device: the
    cookie marks of a browser that has signed in before (now own_browser), and
    the browsers known by fingerprint that may sign in with one tap. They share
    no column but the owner, so the old table is told by its token_hash, and
    adding columns to it could not turn it into the other."""
    from sqlalchemy import inspect, text  # noqa: PLC0415

    insp = inspect(bind)
    if not insp.has_table("known_device"):
        return []
    have = {c["name"] for c in insp.get_columns("known_device")}
    if "token_hash" not in have or "device_hash" in have:
        return []
    rows = bind.execute(text("SELECT user_id, token_hash, created_at, last_used_at FROM known_device")).all()
    bind.execute(text("DROP TABLE known_device"))   # its index names are wanted by the new one
    return rows


def _put_back_cookie_marks(bind, rows: list) -> None:
    from sqlalchemy import text  # noqa: PLC0415

    there = set(bind.scalars(text("SELECT token_hash FROM own_browser"))) if rows else set()
    for r in rows:
        if r.token_hash not in there:
            bind.execute(text("INSERT INTO own_browser (user_id, token_hash, created_at, last_used_at)"
                              " VALUES (:user_id, :token_hash, :created_at, :last_used_at)"), dict(r._mapping))


def _forget_unproved_contacts(bind) -> None:
    """Take off every field the addresses nobody proved.

    A field's email could be typed freely (PUT /farms/{id}/contact) and a
    field's phone given in POST /farms, and both were then used: warnings
    and summaries were mailed, SMS alerts sent, and texted replies read
    against the number. Now a field only ever carries its owner's proved
    email and phone. This clears what the old behaviour left behind — a
    field whose address is not its owner's — so nothing more goes to it.
    A field with no owner has nobody who proved anything.

    Safe to repeat: once every field matches its owner, it matches nothing.
    """
    from sqlalchemy import text  # noqa: PLC0415

    owner = "SELECT {col} FROM app_user u WHERE u.id = farm.user_id"
    with _transaction(bind) as conn:
        for col in ("email", "phone"):
            conn.execute(text(
                f"UPDATE farm SET {col} = NULL WHERE {col} IS NOT NULL AND NOT is_demo AND ("
                f"  user_id IS NULL OR {col} <> COALESCE(({owner.format(col='u.' + col)}), ''))"))


# Designation ids that were in use before the sign-up form fixed the vocabulary.
RENAMED_DESIGNATIONS = {"agriculture_officer": "agri_officer", "agronomist": "private_agronomist"}
SALUTATIONS = {"shri": "Shri", "smt": "Smt.", "kumari": "Kumari", "dr": "Dr.", "prof": "Prof.",
               "er": "Er.", "mr": "Mr.", "mrs": "Mrs.", "ms": "Ms."}
"""How an officer is addressed. Government letters in India use Shri / Smt. /
Kumari; Dr. and Prof. are how KVK and university scientists are known."""

SUPERVISOR_DESIGNATIONS = ("agri_officer", "kvk_scientist")
"""The posts that carry a supervisor's authority: the Agriculture Officer of a
taluka or district, and the KVK scientist who heads the subject-matter team.
Verifying a colleague, routing a backlog and moving another officer's cases are
theirs. Everyone else advises."""


def _drop_demo_advisories(bind) -> None:
    """Take down what the shared demo officer sent while it still could.

    Every visitor who pressed "demo officer" was that one officer, and its
    advisories went onto the seeded demo fields every visitor then reads, so a
    stranger's advisory sat on the next judge's farmer screen. The demo
    officer can no longer send (routers/officials.issue_advisory); this clears
    what it sent before, alerts and all. Only the demo accounts ever wrote an
    advisory marked is_demo, and nothing is seeded that way, so nothing an
    office issued to a real farmer is touched.

    Safe to repeat: once they are gone it matches nothing.
    """
    from sqlalchemy import text  # noqa: PLC0415

    with _transaction(bind) as conn:
        conn.execute(text("DELETE FROM alert WHERE advisory_id IN (SELECT id FROM officer_advisory WHERE is_demo)"))
        conn.execute(text("DELETE FROM officer_advisory WHERE is_demo"))


def _dedupe_open_followups(bind) -> None:
    """Leave one unanswered follow-up per problem.

    Scheduling one used to be unconditional, so a problem advised more than
    once — a second opinion, a re-decide after a new model ships, the same
    photograph sent twice — collected a follow-up per advice. They came due
    on the same day and asked the same question about the same disease, so
    the home screen stacked identical cards and answering one left the rest.
    `services._schedule_followup` now returns the open one instead of adding
    another; this clears what the old behaviour left behind.

    The earliest is the one kept, because it carries the due date the farmer
    was actually promised. Answered follow-ups are never touched: they are
    the record of what was asked and what came back, and a problem is
    expected to have many of them over a season.

    Safe to repeat — once each problem has one, it matches nothing.
    """
    from sqlalchemy import text  # noqa: PLC0415

    with _transaction(bind) as conn:
        conn.execute(text(
            "DELETE FROM followup WHERE response IS NULL AND id NOT IN ("
            "  SELECT MIN(id) FROM followup WHERE response IS NULL GROUP BY problem_id"
            ")"
        ))


def _unlearn_demo_verdicts(bind) -> None:
    """Take the verdicts given on demo farms back out of the district prior.

    resolve_case used to teach the prior from every verdict, including the
    ones judges and visitors gave on the shared demo farms. Those farms sit in
    real districts and the prior is keyed by district, so a walkthrough in
    Bhandara moved what every real farmer there was diagnosed with.

    This subtracts exactly what the old code added for each demo verdict, and
    touches nothing else. It deliberately does not count the prior again from
    scratch: a field's crop changes every season and its district can be
    corrected, and neither is kept against the verdict, so a recount would file
    a real expert's word from an earlier season under the wrong crop and drop
    it, and the prior real farmers are diagnosed with would shrink at every
    deploy.

    Each verdict carries `taught_prior`. resolve_case sets it now, so only rows
    from before the column (NULL) can still hold a demo verdict's counts. A row
    is claimed by flipping its NULL to FALSE before anything is subtracted, and
    only the worker whose update changed it subtracts, so two workers booting
    together never take one verdict out twice. Safe to repeat: once every demo
    verdict is claimed, it matches nothing.
    """
    from sqlalchemy import text  # noqa: PLC0415

    from app.services import HEALTHY_VERDICT, NEW_PHOTO_VERDICT, OTHER_VERDICT  # noqa: PLC0415

    with _transaction(bind) as conn:
        legacy = conn.execute(text(
            "SELECT c.id, c.model_label, c.final_label, f.district, "
            "       COALESCE(s.crop, f.crop) AS crop "
            "FROM confirmation c JOIN problem p ON p.id = c.problem_id "
            "JOIN farm f ON f.id = p.farm_id "
            # The crop the verdict was given for: an earlier season's, if the
            # field has been sown again since, else the one standing now.
            "LEFT JOIN season s ON s.farm_id = f.id AND s.season_no = p.season_no "
            "  AND p.season_no <> f.season_no "
            "WHERE f.is_demo AND c.taught_prior IS NULL")).all()
        for row in legacy:
            claimed = conn.execute(text(
                "UPDATE confirmation SET taught_prior = FALSE "
                "WHERE id = :id AND taught_prior IS NULL"), {"id": row.id}).rowcount
            # A request for a new photo never taught the prior, under any rule.
            if not claimed or row.final_label == NEW_PHOTO_VERDICT:
                continue
            # What the old resolve_case added: one confirmation for the label the
            # expert gave unless it was a sentinel, and one correction against the
            # model's label when the expert disagreed with it.
            taught = []
            if row.final_label not in (HEALTHY_VERDICT, OTHER_VERDICT):
                taught.append((row.final_label, "confirmed"))
            if row.model_label and row.model_label != row.final_label:
                taught.append((row.model_label, "corrected"))
            for target, field in taught:
                conn.execute(text(
                    f"UPDATE label_prior SET {field} = CASE WHEN {field} > 0 THEN {field} - 1 ELSE 0 END "
                    "WHERE district = :d AND crop = :c AND target = :t"),
                    {"d": row.district, "c": row.crop, "t": target})
        conn.execute(text("DELETE FROM label_prior WHERE confirmed = 0 AND corrected = 0"))


def _backfill_expert_ranks(bind) -> None:
    """Give older databases the designation ids and the supervisor rank.

    Both columns arrived after the demo districts were seeded, so in a database
    made before them every profile kept `supervisor`'s `DEFAULT FALSE` and a
    designation id the sign-up vocabulary no longer lists. The effect was not
    cosmetic: with no supervisor anywhere, nobody could route a backlog, verify
    a colleague or move another desk's cases, and a designation outside the
    vocabulary rendered as a blank label.

    Renaming is safe to repeat. Granting the rank is not, because a district
    office may since have demoted somebody on purpose, so it runs only while
    the database holds no supervisor at all -- precisely the broken state.

    Verified profiles only, and that is the whole of what keeps this honest now
    that sign-up no longer writes the rank. This runs on every boot, and the
    designation it reads is a word the account typed about itself: without the
    clause, signing up as an Agriculture officer and waiting for the next
    restart would be a way to be promoted by the schema.
    """
    from sqlalchemy import text  # noqa: PLC0415

    with _transaction(bind) as conn:
        for old, new in RENAMED_DESIGNATIONS.items():
            conn.execute(text("UPDATE expert_profile SET designation = :new WHERE designation = :old"),
                         {"new": new, "old": old})
        if conn.scalar(text("SELECT 1 FROM expert_profile WHERE supervisor LIMIT 1")):
            return
        posts = ", ".join(f":d{i}" for i in range(len(SUPERVISOR_DESIGNATIONS)))
        conn.execute(
            text(f"UPDATE expert_profile SET supervisor = TRUE "
                 f"WHERE verified AND designation IN ({posts})"),
            {f"d{i}": d for i, d in enumerate(SUPERVISOR_DESIGNATIONS)},
        )
