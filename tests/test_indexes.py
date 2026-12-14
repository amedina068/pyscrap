"""Query plans of the hot queries. The tables are empty and there is no ANALYZE.

Without sqlite_stat1 the planner does not use row counts, so these plans are
the plans at 300,000 or 7,000,000 log rows.
"""

import sqlite3
from datetime import UTC, datetime

import pytest

from pyscrap import db


@pytest.fixture
def conn(tmp_path):
    path = tmp_path / "pyscrap.db"
    db.migrate(path)
    conn = db.connect(path)
    yield conn
    conn.close()


def plan(conn, sql, *params):
    return " | ".join(row[3] for row in conn.execute(f"EXPLAIN QUERY PLAN {sql}", params))


def add_key(conn, hash_="h1"):
    return conn.execute(
        "INSERT INTO api_keys (name, prefix, hash, created_at) VALUES ('k', 'psk_abcd', ?, ?)",
        (hash_, "2026-12-14T07:00:00Z"),
    ).lastrowid


def test_auth_lookup_searches_the_hash_index(conn):
    found = plan(conn, "SELECT id, revoked_at FROM api_keys WHERE hash = ?", "h1")
    assert found.startswith("SEARCH api_keys USING INDEX"), found
    add_key(conn)
    with pytest.raises(sqlite3.IntegrityError):
        add_key(conn)


async def test_usage_upsert_counts_each_utc_month(conn, frozen_clock, tmp_path):
    key_id = add_key(conn)
    database = db.Database(tmp_path / "pyscrap.db")
    frozen_clock.at = datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)
    await db.add_usage(database, key_id)
    await db.add_usage(database, key_id)
    frozen_clock.advance(seconds=1)
    await db.add_usage(database, key_id)
    with pytest.raises(sqlite3.IntegrityError):  # foreign key: no such key
        await db.add_usage(database, key_id + 1)
    database.close()
    rows = conn.execute("SELECT month, count FROM key_usage ORDER BY month").fetchall()
    assert rows == [("2026-12", 2), ("2027-01", 1)]
