"""A database that has been upgraded for a year looks like one made today.

The indexes a column grew after its table existed used to be listed by hand,
and the list fell thirteen behind the models: the overdue sweep, the season's
alerts and the resent-photo lookup all ran as full scans on the long-lived
database while every fresh test database had the index. And two containers
booting together both ran the migrations at once.
"""

from __future__ import annotations

import threading
import time

import pytest
from sqlalchemy import inspect, text

from app import models  # noqa: F401  registers the tables
from app.db import MIGRATION_LOCK, Base, engine, init_db


def _declared() -> dict[str, set[str]]:
    return {t.name: {ix.name for ix in t.indexes} for t in Base.metadata.sorted_tables if t.indexes}


def _present() -> dict[str, set[str]]:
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
