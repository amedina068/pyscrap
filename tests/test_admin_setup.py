import json
import logging
import sqlite3
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

import pytest

from pyscrap import owner
from pyscrap.admin.setup import OWNER_EXISTS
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
    assert second.status_code == 409
    assert second.json()["field"] == "token"


def test_an_expired_old_or_empty_token_is_refused(app_client, frozen_clock):
    old = new_token()
    token = new_token()
    for given in (old, token[:-1]):
        refused = post(app_client, given)
        assert refused.status_code == 403
        assert refused.json() == {"message": owner.INVALID_LINK, "field": "token"}
    missing = post(app_client, "")
    assert missing.json() == {"message": owner.MISSING_LINK, "field": "token"}
    frozen_clock.advance(hours=1)
    assert post(app_client, token).status_code == 403
    assert app_client.get("/admin/api/setup/status").json() == {"needs_setup": True}
    for body in ("{}", "[]", '{"token": 1, "expires_at": "2099-01-01T00:00:00Z"}'):
        owner.token_path(settings().data_dir).write_text(body)
        assert post(app_client, "x").status_code == 403


def test_the_token_stays_out_of_the_logs(app_client, caplog):
    caplog.set_level(logging.DEBUG)
    token = new_token()
    assert app_client.get("/admin/api/setup/status", params={"token": token}).status_code == 200
    assert post(app_client, token).status_code == 204
    # The test client logs its own request URLs. Only the server logs count.
    server_logs = [r.getMessage() for r in caplog.records if r.name not in {"httpx", "httpx2"}]
    assert not any(token in line for line in server_logs)
    assert not owner.token_path(settings().data_dir).exists()
    conn = sqlite3.connect(settings().db_path)
    assert conn.execute("SELECT count(*) FROM request_log").fetchone()[0] == 0
    conn.close()


def test_a_password_under_12_chars_is_refused_with_422(app_client):
    token = new_token()
    short = post(app_client, token, "x" * 11)
    assert short.status_code == 422
    assert short.json() == {"message": owner.PASSWORD_LENGTH, "field": "password"}
    assert post(app_client, token, "x" * 1025).status_code == 422
    assert post(app_client, token, "x" * 12).status_code == 204


# Zero-width space, bidi mark, BOM, soft hyphen and no-break space (Cf, Cc and Zs).
INVISIBLE = ["\u200b" * 12, "\u200e\u202e\u2066" * 4, "\ufeff\u00ad\u00a0 \x00\x7f" * 2]


@pytest.mark.parametrize("blank", [" " * 12, "\t \n" * 4, "\u3000" * 12, *INVISIBLE])
def test_a_password_of_only_white_space_or_invisible_characters_is_refused(app_client, blank):
    refused = post(app_client, new_token(), blank)
    assert refused.status_code == 422
    assert refused.json() == {"message": owner.BLANK_PASSWORD, "field": "password"}
    assert app_client.get("/admin/api/setup/status").json() == {"needs_setup": True}


@pytest.mark.parametrize("blank", [" " * 12, "\u200b" * 12])
def test_an_owner_with_a_blank_password_can_still_log_in(app_client, blank):
    conn = sqlite3.connect(settings().db_path)
    with conn:
        owner.create(conn, owner.hash_password(blank))
    conn.close()
    login = app_client.post(
        "/admin/api/login", json={"password": blank}, headers={"origin": "http://testserver"}
    )
    assert login.status_code == 204


def test_a_password_with_one_visible_character_among_invisible_ones_is_accepted(app_client):
    assert post(app_client, new_token(), "\u200b" * 11 + "a").status_code == 204


def test_the_status_checks_the_token_before_the_form(app_client, frozen_clock):
    def status(token: str) -> dict:
        return app_client.get("/admin/api/setup/status", params={"token": token}).json()

    url_a, url_b = new_token(), new_token()
    invalid = {"needs_setup": True, "token_ok": False, "message": owner.INVALID_LINK}
    assert status(url_a) == invalid
    assert status(url_b) == {"needs_setup": True, "token_ok": True}
    assert status("") == {**invalid, "message": owner.MISSING_LINK}
    assert app_client.get("/admin/api/setup/status").json() == {"needs_setup": True}
    frozen_clock.advance(hours=1)
    assert status(url_b) == invalid
    url_c = new_token()
    assert post(app_client, url_c).status_code == 204
    assert status(url_c) == {"needs_setup": False, "token_ok": False, "message": OWNER_EXISTS}


def test_the_link_messages_name_the_command_for_a_new_link():
    for message in (owner.INVALID_LINK, owner.MISSING_LINK):
        assert "Run pyscrap setup-url on the server." in message
        assert "docker exec pyscrap pyscrap setup-url" in message
        assert "Restart the container" not in message
    assert owner.INVALID_LINK.startswith("This setup link is not valid.")


@pytest.mark.parametrize("origin", [None, "null", "https://example.com", "http://testserver:81"])
def test_a_post_without_the_same_origin_is_403(app_client, origin):
    refused = post(app_client, new_token(), origin=origin)
    message = (
        "The Origin did not match the Host (a reverse proxy must pass the original Host header)."
    )
    assert refused.json() == {"message": message, "field": ""}
    assert app_client.post("/admin/api/login", json={}).status_code == 403


def test_a_password_with_a_lone_surrogate_is_refused_with_422(app_client):
    # httpx json= cannot encode a lone surrogate. json.dumps sends it as the \ud800 escape.
    body = json.dumps({"token": new_token(), "password": "eleven char\ud800"})
    headers = {"origin": "http://testserver", "content-type": "application/json"}
    refused = app_client.post("/admin/api/setup", content=body, headers=headers)
    message = {"message": owner.SURROGATE_PASSWORD, "field": "password"}
    assert (refused.status_code, refused.json()) == (422, message)
    assert app_client.get("/admin/api/setup/status").json() == {"needs_setup": True}
