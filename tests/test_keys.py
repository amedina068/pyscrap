import hashlib
import re

import pytest

from pyscrap import clock, db, keys
from pyscrap.admin.auth import MAX_INT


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


RESERVED = "The log uses this name. Use another name."
HIDDEN = "Remove the control and invisible characters from the name."


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("", "Type a name."),
        ("   ", "Type a name."),
        ("x" * 101, "Use 100 characters or fewer."),
        ("a\nb", HIDDEN),
        ("99 psk_FAKE admin revoked=no\x1b[0m", HIDDEN),
        ("\u202eexe.png", HIDDEN),
        ("playground\u200b", HIDDEN),
        ("a\u2028b", HIDDEN),
        ("a\udcffb", HIDDEN),
        ("playground", RESERVED),
        (" playground ", RESERVED),
        ("Playground", RESERVED),
        ("PLAYGROUND", RESERVED),
        ("\uff30\uff4c\uff41\uff59ground", RESERVED),
        ("env:1", RESERVED),
        (" ENV:1", RESERVED),
    ],
)
def test_create_refuses_a_bad_name(conn, name, message):
    with pytest.raises(keys.KeyInputError) as raised:
        keys.create(conn, name)
    assert (str(raised.value), raised.value.field) == (message, "name")
    assert keys.list_keys(conn) == []


@pytest.mark.parametrize(
    ("quota", "concurrency", "field"),
    [
        (0, None, "monthly_quota"),
        (MAX_INT + 1, None, "monthly_quota"),
        (None, -1, "max_concurrency"),
        (None, 10**23, "max_concurrency"),
    ],
)
def test_create_refuses_a_limit_outside_1_to_max_int(conn, quota, concurrency, field):
    with pytest.raises(keys.KeyInputError) as raised:
        keys.create(conn, "a", quota, concurrency)
    assert (str(raised.value), raised.value.field) == (
        "Use a whole number above 0, or leave it empty.",
        field,
    )
    assert keys.list_keys(conn) == []


def test_create_strips_the_name_and_accepts_the_edges(conn):
    created = keys.create(conn, f" {'é' * 100} ", quota=MAX_INT, concurrency=1)
    assert (created["name"], created["monthly_quota"]) == ("é" * 100, MAX_INT)
