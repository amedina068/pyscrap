import hashlib
import re

import pytest

from pyscrap import clock, db, keys


@pytest.fixture
def conn(database):
    conn = db.connect(database.path)
    yield conn
    conn.close()


def test_create_returns_the_key_once_and_list_has_no_hash(conn, frozen_clock):
    created = keys.create(conn, "crawler", quota=100, concurrency=2)
    assert re.fullmatch(r"psk_[A-Za-z0-9_-]{32}", created["key"])
    assert created["prefix"] == created["key"][:8]
    stored = conn.execute("SELECT hash FROM api_keys").fetchone()[0]
    assert stored == hashlib.sha256(created["key"].encode()).hexdigest()
    [listed] = keys.list_keys(conn)
    assert "hash" not in listed and "key" not in listed
    assert created["key"] not in str(listed) and stored not in str(listed)
    assert listed["prefix"] == created["prefix"] and listed["monthly_quota"] == 100


def test_revoke_by_id_or_prefix_sets_revoked_at(conn, frozen_clock):
    first = keys.create(conn, "a")
    second = keys.create(conn, "b")
    assert keys.revoke(conn, str(first["id"]))["revoked_at"] is None
    assert keys.revoke(conn, second["prefix"])["revoked_at"] is None
    assert keys.revoke(conn, str(first["id"]))["revoked_at"] == "2026-01-15T12:00:00Z"
    with pytest.raises(keys.UnknownKey):
        keys.revoke(conn, "psk_none")
    with pytest.raises(keys.UnknownKey):
        keys.revoke(conn, "99")


def test_find_reads_named_columns_and_the_usage_of_the_clock_month(conn, database, frozen_clock):
    created = keys.create(conn, "a", quota=5, concurrency=2)
    conn.execute("INSERT INTO key_usage VALUES (?, '2025-12', 9), (?, '2026-01', 3)", (1, 1))
    assert clock.month() == "2026-01"
    assert keys.find(conn, created["key"]) == keys.Key(created["id"], "a", 5, 2, 3)


def test_revoke_of_a_shared_prefix_revokes_no_key(conn, frozen_clock):
    for name in ("a", "b"):
        keys.create(conn, name)
    conn.execute("UPDATE api_keys SET prefix = 'psk_same'")
    with pytest.raises(keys.AmbiguousKey):
        keys.revoke(conn, "psk_same")
    assert [k["revoked_at"] for k in keys.list_keys(conn)] == [None, None]


@pytest.mark.parametrize("name", ["playground", "env:1", " playground ", " env:1"])
def test_create_refuses_a_name_that_the_log_uses(conn, name):
    with pytest.raises(keys.ReservedName):
        keys.create(conn, name)
    assert keys.list_keys(conn) == []
