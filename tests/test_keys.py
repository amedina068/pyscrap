import hashlib
import re

import pytest

from pyscrap import db, keys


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
    assert keys.revoke(conn, "psk_none") is None
