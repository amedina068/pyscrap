import pytest
from fastapi.testclient import TestClient

from pyscrap import owner
from pyscrap.app import app
from pyscrap.config import settings
from pyscrap.params import UNSUPPORTED, ParamError, parse_scrape_params

URL = "https://example.com/"


@pytest.mark.parametrize("name", UNSUPPORTED)
@pytest.mark.parametrize("value", ["true", "1", "#main", '{"instructions": []}'])
def test_unsupported_param_with_a_truthy_value_fails(name, value):
    with pytest.raises(ParamError, match=f"^{name} is not supported by this server$"):
        parse_scrape_params({"url": URL, name: value})


@pytest.mark.parametrize("value", ["false", "False", "0", ""])
def test_unsupported_param_with_a_false_value_passes(value):
    assert parse_scrape_params({"url": URL, "screenshot": value}).url == URL


def test_missing_url_and_bad_rules_fail():
    with pytest.raises(ParamError, match=r"^The url parameter is required$"):
        parse_scrape_params({"render_js": "false"})
    with pytest.raises(ParamError, match=r"^extract_rules is not valid JSON: "):
        parse_scrape_params({"url": URL, "extract_rules": "{title"})


def test_values_and_defaults():
    p = parse_scrape_params({"url": URL, "country_code": "MX", "made_up": "1"})
    assert (p.render_js, p.forward_headers, p.block_resources) == (True, False, True)
    assert (p.wait_for, p.wait_ms, p.timeout, p.rules) == (None, 0, None, None)
    assert p.country_code == "mx"
    p = parse_scrape_params(
        {"url": URL, "render_js": "false", "wait": "99000", "timeout": "1500", "wait_for": "#a"}
    )
    assert (p.render_js, p.wait_ms, p.timeout, p.wait_for) == (False, 35000, 1.5, "#a")
    assert parse_scrape_params({"url": URL, "extract_rules": '{"t": "h1"}'}).rules == {"t": "h1"}


def test_route_rejects_an_unsupported_param():
    with TestClient(app) as client:
        params = {"api_key": "test-key", "url": URL, "screenshot": "true"}
        response = client.get("/api/v1/", params=params)
    assert response.status_code == 400
    assert response.json() == {"message": "screenshot is not supported by this server"}


def test_an_unknown_flag_value_is_true():
    assert parse_scrape_params({"url": URL, "render_js": "xyz"}).render_js is True


BAD_CHAR = "The URL has a backslash, a space or a control character. Percent-encode it"
PORT = "The URL has a port that is not valid. Use a port from 1 to 65535"
HOST = "The URL has a host that is not valid"


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("http://127.0.0.1:18084\\@example.com/", BAD_CHAR),
        ("http://169.254.169.254\\@example.com/latest/meta-data/", BAD_CHAR),
        ("http://exa mple.com/", BAD_CHAR),
        ("http://example.com/a\tb", BAD_CHAR),
        ("http://example.com/\x00", BAD_CHAR),
        ("http://example.com/\x85", BAD_CHAR),
        ("http://[zz]/", "The URL is not valid"),
        ("http://example.com:abc/", PORT),
        ("http://example.com:99999/", PORT),
        ("http://example.com:0/", PORT),
        ("https://", "The URL has no host"),
        ("http:///path", "The URL has no host"),
        ("http://exa%20mple.com/", HOST),
        ("http://%31%32%37.0.0.1/", HOST),
        ("http://127.0.0.1.:8080/", HOST),
        ("http://0x7f.1./", HOST),
        (f"http://{'a' * 300}.com/", HOST),
        ("http://" + "a" * 60 + ".a" * 100 + ".com/", HOST),
        (
            "example.com",
            "only http and https URLs are allowed: example.com. Add https:// to the URL",
        ),
        ("file:///etc/passwd", "only http and https URLs are allowed: file:///etc/passwd"),
        ("ftp://example.com/file", "only http and https URLs are allowed: ftp://example.com/file"),
    ],
)
def test_a_url_that_is_not_valid_fails(url, message):
    with pytest.raises(ParamError) as error:
        parse_scrape_params({"url": url})
    assert str(error.value) == message


@pytest.mark.parametrize(
    "url", ["http://example.com:8080/a?q=%20", "https://exämple.com/", "http://[2001:db8::1]/"]
)
def test_a_valid_url_passes(url):
    assert parse_scrape_params({"url": url}).url == url


@pytest.mark.parametrize("timeout", ["0", "999", "-1000", "abc", ""])
def test_a_timeout_below_one_second_is_ignored(timeout):
    assert parse_scrape_params({"url": URL, "timeout": timeout}).timeout is None


@pytest.mark.parametrize("render_js", ["true", "false"])
def test_the_route_refuses_a_backslash_url_before_the_fetch(target, render_js):
    port = target.url.rsplit(":", 1)[1]
    url = f"http://127.0.0.1:{port}\\@example.invalid/html"
    with TestClient(app) as client:
        params = {"api_key": "test-key", "url": url, "render_js": render_js}
        response = client.get("/api/v1/", params=params)
    assert (response.status_code, response.headers["spb-cost"]) == (400, "0")
    assert response.json() == {"message": BAD_CHAR}
    assert target.requests == []


def test_the_playground_refuses_a_url_that_is_not_valid(app_client):
    app_client.headers.update({"origin": "http://testserver"})
    body = {"token": owner.new_token(settings().data_dir), "password": "twelve chars"}
    assert app_client.post("/admin/api/setup", json=body).status_code == 204
    response = app_client.post("/admin/api/playground", json={"url": "http://[zz]/"})
    assert response.status_code == 400
    assert response.json()["message"] == "The URL is not valid"
