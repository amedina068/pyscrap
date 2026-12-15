import json
import logging
import sqlite3
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

import pytest

from pyscrap import owner
from pyscrap.config import settings

PASSWORD = "twelve chars"


def new_token() -> str:
    return owner.new_token(settings().data_dir)


def post(client, token: str, password: str = PASSWORD, origin: str | None = "http://testserver"):
    headers = {"origin": origin} if origin else {}
    body = {"token": token, "password": password}
    return client.post("/admin/api/setup", json=body, headers=headers)


def test_status_needs_setup_until_the_owner_exists(app_client):
    assert app_client.get("/admin/api/setup/status").json() == {"needs_setup": True}
    assert post(app_client, new_token()).status_code == 204
    assert app_client.get("/admin/api/setup/status").json() == {"needs_setup": False}


def test_a_token_from_setup_url_in_a_second_process_works_at_once(app_client, tmp_path):
    main = "import sys; from pyscrap.cli import main; sys.exit(main())"
    argv = [sys.executable, "-c", main, "setup-url", "--json"]
    done = subprocess.run(argv, cwd=tmp_path, capture_output=True, text=True, check=True)
    url = json.loads(done.stdout)["data"]["setup_url"]
    token = parse_qs(urlsplit(url).query)["token"][0]
    assert post(app_client, token).status_code == 204
    second = post(app_client, token)
    assert second.status_code == 409 and second.json()["field"] == "token"


def test_an_expired_old_or_empty_token_is_refused(app_client, frozen_clock):
    old = new_token()
    token = new_token()
    for given in (old, "", token[:-1]):
        refused = post(app_client, given)
        assert refused.status_code == 403
        assert refused.json() == {"message": owner.INVALID_LINK, "field": "token"}
    frozen_clock.advance(hours=1)
    assert post(app_client, token).status_code == 403
    assert app_client.get("/admin/api/setup/status").json() == {"needs_setup": True}
    for body in ("{}", "[]", '{"token": 1, "expires_at": "2099-01-01T00:00:00Z"}'):
        owner.token_path(settings().data_dir).write_text(body)
        assert post(app_client, "x").status_code == 403


def test_the_token_stays_out_of_the_logs(app_client, caplog):
    caplog.set_level(logging.DEBUG)
    token = new_token()
    assert post(app_client, token).status_code == 204
    assert token not in caplog.text
    assert not owner.token_path(settings().data_dir).exists()
    conn = sqlite3.connect(settings().db_path)
    assert conn.execute("SELECT count(*) FROM request_log").fetchone()[0] == 0
    conn.close()


def test_a_password_under_12_chars_is_refused(app_client):
    token = new_token()
    short = post(app_client, token, "x" * 11)
    assert short.status_code == 400 and short.json()["field"] == "password"
    assert post(app_client, token, "x" * 1025).json()["field"] == "password"
    assert post(app_client, token, "x" * 12).status_code == 204


@pytest.mark.parametrize("origin", [None, "null", "https://example.com", "http://testserver:81"])
def test_a_post_without_the_same_origin_is_403(app_client, origin):
    refused = post(app_client, new_token(), origin=origin)
    message = (
        "The Origin did not match the Host (a reverse proxy must pass the original Host header)."
    )
    assert refused.json() == {"message": message, "field": ""}
    assert app_client.post("/admin/api/login", json={}).status_code == 403
