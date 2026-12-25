# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""A database that has been upgraded for a year looks like one made today.

The indexes a column grew after its table existed used to be listed by hand,
and the list fell thirteen behind the models: the overdue sweep, the season's
alerts and the resent-photo lookup all ran as full scans on the long-lived
database while every fresh test database had the index. And two containers
booting together both ran the migrations at once. Then the lock that
serialised them was a session lock, which a transaction-mode pooler (how
production reaches Postgres) leaks onto whichever backend it lent: the next
boot waited on it forever.
"""

from __future__ import annotations

import threading
import time

import pytest
from sqlalchemy import event, inspect, text

from app import db as dbmod
from app import models  # noqa: F401  registers the tables
from app.db import MIGRATION_LOCK, Base, MigrationLockTimeout, engine, init_db


def _declared() -> dict[str, set[str]]:
    return {t.name: {ix.name for ix in t.indexes} for t in Base.metadata.sorted_tables if t.indexes}


def _present() -> dict[str, set[str]]:
    # Through new connections. SQLite compiles `PRAGMA index_list(t)` against
    # the schema it sees, pysqlite keeps the compiled statement, and a pooled
    # connection that asked while `t` was dropped keeps answering "no indexes"
    # after another connection has made it again: the migration's indexes
    # would be there and this would not see them.
    engine.dispose()
    insp = inspect(engine)
    return {t: {ix["name"] for ix in insp.get_indexes(t)} for t in _declared()}


@pytest.fixture()
def fresh():
    Base.metadata.drop_all(bind=engine)
    init_db()
    yield


def test_every_index_the_models_declare_reaches_an_upgraded_database(fresh):
    """Take them all away, as an older release left the tables, and boot."""
    with engine.begin() as conn:
        for names in _declared().values():
            for name in names:
                conn.execute(text(f"DROP INDEX {name}"))
    assert all(not (_present()[t] & names) for t, names in _declared().items())

    init_db()

    for table, names in _declared().items():
        assert names <= _present()[table], f"{table} is missing {sorted(names - _present()[table])}"


def test_the_indexes_the_review_found_missing_are_among_them():
    """The ones whose absence was measured, named so a model change that drops
    one has to say so here."""
    declared = set().union(*_declared().values())
    assert {"ix_case_response_due_at", "ix_case_assigned_to", "ix_problem_client_ref",
            "ix_farm_status", "ix_alert_season_no", "ix_alert_advisory_id"} <= declared


def test_booting_twice_adds_nothing(fresh):
    before = _present()
    init_db()
    assert _present() == before


def test_the_whole_migration_is_one_transaction_on_one_connection(fresh):
    """What lets the lock work through a transaction-mode pooler.

    Such a pooler lends a server connection for one transaction at a time.
    Every statement of a boot's migration has to travel in the transaction
    that holds the lock, or it runs on a backend that does not hold it; and
    a commit part way would hand the lock's backend to somebody else."""
    seen: list[tuple[str, object]] = []

    def on_execute(conn, _cursor, statement, *_):
        seen.append(("sql", id(conn.connection.dbapi_connection)))

    def on_commit(conn):
        seen.append(("commit", id(conn.connection.dbapi_connection)))

    event.listen(engine, "before_cursor_execute", on_execute)
    event.listen(engine, "commit", on_commit)
    try:
        init_db()
    finally:
        event.remove(engine, "before_cursor_execute", on_execute)
        event.remove(engine, "commit", on_commit)

    assert seen, "the migration ran no statements"
    assert len({who for _, who in seen}) == 1, "a migration step ran on another pooled connection"
    assert [kind for kind, _ in seen].count("commit") == 1, "the migration committed part way"
    assert seen[-1][0] == "commit"


postgres_only = pytest.mark.skipif(engine.dialect.name != "postgresql",
                                   reason="advisory locks are Postgres's; run with ANNRAKSHAK_TEST_DB_URL")


@postgres_only
def test_a_second_container_waits_for_the_first_to_finish_migrating(fresh):
    """Hold the lock as a booting container would; the next boot waits for it."""
    done = threading.Event()
    with engine.connect() as holder:
        holder.execute(text("SELECT pg_advisory_lock(:k)"), {"k": MIGRATION_LOCK})
        t = threading.Thread(target=lambda: (init_db(), done.set()))
        t.start()
        time.sleep(0.6)
        assert not done.is_set(), "a boot migrated while another held the lock"
        holder.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": MIGRATION_LOCK})
        holder.commit()
    t.join(20)
    assert done.is_set()


@postgres_only
def test_containers_booting_together_onto_an_empty_database_all_start():
    """The rolling deploy: create_all and the ALTERs racing each other used to
    crash-loop the loser on a duplicate table or column."""
    Base.metadata.drop_all(bind=engine)
    errors: list[BaseException] = []

    def boot():
        try:
            init_db()
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=boot) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert errors == []
    assert all(names <= _present()[t] for t, names in _declared().items())


def _lock_holders(conn) -> list[int]:
    return list(conn.scalars(text(
        "SELECT pid FROM pg_locks WHERE locktype = 'advisory' AND objid::bigint = :k AND granted"),
        {"k": MIGRATION_LOCK}))


@postgres_only
def test_the_lock_is_held_by_the_migrating_connection_and_let_go_at_commit(fresh, monkeypatch):
    """No unlock is sent, because through a pooler it would reach another
    backend and do nothing. Postgres lets go of the lock when the migration's
    own transaction commits."""
    migrate, during = dbmod._migrate, {}

    def watched(conn):
        with engine.connect() as other:
            during["holders"] = _lock_holders(other)
        during["migrator"] = conn.scalar(text("SELECT pg_backend_pid()"))
        migrate(conn)

    sent: list[str] = []

    def on_execute(_conn, _cursor, statement, *_):
        sent.append(statement)

    monkeypatch.setattr(dbmod, "_migrate", watched)
    event.listen(engine, "before_cursor_execute", on_execute)
    try:
        init_db()
    finally:
        event.remove(engine, "before_cursor_execute", on_execute)

    assert during["holders"] == [during["migrator"]], "the lock sat on a connection that was not migrating"
    assert not any("advisory_unlock" in s for s in sent)
    with engine.connect() as conn:
        assert _lock_holders(conn) == [], "the lock outlived the migration"


@postgres_only
def test_a_boot_that_cannot_get_the_lock_stops_and_says_so(fresh, monkeypatch):
    """A lock left behind (an older release's session lock on a pooled
    backend) used to keep the next boot waiting for ever, unready, with
    nothing in the log."""
    monkeypatch.setattr(dbmod, "MIGRATION_LOCK_WAIT", "300ms")
    with engine.connect() as holder:
        holder.execute(text("SELECT pg_advisory_lock(:k)"), {"k": MIGRATION_LOCK})
        holder.commit()
        try:
            started = time.monotonic()
            with pytest.raises(MigrationLockTimeout, match="pg_terminate_backend"):
                init_db()
            assert time.monotonic() - started < 10
        finally:
            holder.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": MIGRATION_LOCK})
            holder.commit()
    init_db()  # and once it is gone, the next boot goes through


def test_the_first_known_device_table_becomes_own_browser(tmp_path):
    """Two features once shared the name known_device. A database made with the
    cookie marks in it keeps them, in own_browser, and gets the table one-tap
    sign-in needs: left as it was, trusting a phone answered 500."""
    from sqlalchemy import inspect, text

    from app.db import init_db, make_engine

    eng = make_engine(f"sqlite:///{tmp_path / 'old.db'}")
    init_db(eng)
    with eng.begin() as conn:
        conn.execute(text("DROP TABLE known_device"))
        conn.execute(text("DROP TABLE own_browser"))
        conn.execute(text("CREATE TABLE known_device (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES "
                          "app_user (id), token_hash VARCHAR(64) NOT NULL UNIQUE, created_at DATETIME NOT NULL, "
                          "last_used_at DATETIME NOT NULL)"))
        conn.execute(text("CREATE INDEX ix_known_device_user_id ON known_device (user_id)"))
        conn.execute(text("INSERT INTO app_user (id, role, name, lang, email_pref, sms_pref, is_demo, created_at) "
                          "VALUES (7, 'farmer', 'Asha', 'mr', 'all', 'all', 0, '2026-12-01 09:00:00')"))
        conn.execute(text("INSERT INTO known_device VALUES (1, 7, 'mark', '2026-12-01 09:00:00', '2026-12-20 09:00:00')"))
    for _ in range(2):   # and again: a second start changes nothing
        init_db(eng)
        with eng.connect() as conn:
            assert conn.execute(text("SELECT user_id, token_hash, last_used_at FROM own_browser")).all() \
                == [(7, "mark", "2026-12-20 09:00:00")]
            assert conn.scalar(text("SELECT count(*) FROM known_device")) == 0
        assert "device_hash" in {c["name"] for c in inspect(eng).get_columns("known_device")}
