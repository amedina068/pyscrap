import pytest
from fastapi.testclient import TestClient

from pyscrap.app import app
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
    with pytest.raises(ParamError, match="^The url parameter is required$"):
        parse_scrape_params({"render_js": "false"})
    with pytest.raises(ParamError, match="^extract_rules is not valid JSON: "):
        parse_scrape_params({"url": URL, "extract_rules": "{title"})


def test_values_and_defaults():
    p = parse_scrape_params({"url": URL, "country_code": "MX", "made_up": "1"})
    assert (p.render_js, p.forward_headers, p.block_resources) == (True, False, True)
    assert (p.wait_for, p.wait_ms, p.timeout, p.rules) == (None, 0, None, None)
    assert p.country_code == "mx"
    p = parse_scrape_params(
        {"url": URL, "render_js": "false", "wait": "99000", "timeout": "500", "wait_for": "#a"}
    )
    assert (p.render_js, p.wait_ms, p.timeout, p.wait_for) == (False, 35000, 0.5, "#a")
    assert parse_scrape_params({"url": URL, "extract_rules": '{"t": "h1"}'}).rules == {"t": "h1"}


def test_route_rejects_an_unsupported_param():
    with TestClient(app) as client:
        params = {"api_key": "test-key", "url": URL, "screenshot": "true"}
        response = client.get("/api/v1/", params=params)
    assert response.status_code == 400
    assert response.json() == {"message": "screenshot is not supported by this server"}


def test_an_unknown_flag_value_is_true():
    assert parse_scrape_params({"url": URL, "render_js": "xyz"}).render_js is True
