"""The admin API: keys, proxies, log, and playground (PRD T-051 to T-054)."""

import hashlib

import pytest

from pyscrap import db, owner
from pyscrap.config import settings

ORIGIN = {"origin": "http://testserver"}


@pytest.fixture
def admin(app_client):
    """An app client with an owner and a session. Each request sends the Origin."""
    app_client.headers.update(ORIGIN)
    body = {"token": owner.new_token(settings().data_dir), "password": "twelve chars"}
    assert app_client.post("/admin/api/setup", json=body).status_code == 204
    return app_client


def test_keys_show_the_prefix_and_usage_never_the_hash(admin):
    new = {"name": "crawler", "monthly_quota": 100, "max_concurrency": 2}
    created = admin.post("/admin/api/keys", json=new)
    assert created.status_code == 201
    key, key_id = created.json()["key"], created.json()["id"]
    admin.portal.call(db.add_usage, admin.app.state.db, key_id)
    listed = admin.get("/admin/api/keys")
    assert key not in listed.text and hashlib.sha256(key.encode()).hexdigest() not in listed.text
    [row] = listed.json()
    assert (row["prefix"], row["used"], row["monthly_quota"], row["revoked_at"]) == (
        key[:8],
        1,
        100,
        None,
    )
    assert admin.post(f"/admin/api/keys/{key_id}/revoke").status_code == 204
    assert admin.get("/admin/api/keys").json()[0]["revoked_at"] is not None
    missing = admin.post("/admin/api/keys/99/revoke")
    assert (missing.status_code, missing.json()["message"]) == (404, "No key has the id 99.")
    assert admin.post("/admin/api/keys", json={"name": " "}).json()["field"] == "name"
