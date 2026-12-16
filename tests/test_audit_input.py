"""Crafted input gets a ScrapingBee 400 or the documented ignore, never a 500."""

import pytest
from fastapi.testclient import TestClient

from pyscrap.app import create_app
from pyscrap.extract import RuleError, extract
from pyscrap.params import ParamError, parse_scrape_params

URL = "https://example.com/"
HTML = "<html><body><h1>Hi</h1></body></html>"


@pytest.mark.parametrize("value", ["²", "١٢٣٤", "9" * 5000, "9" * 400, " 1500", "+1500"])
def test_a_wait_or_timeout_that_is_not_ascii_digits_is_ignored(value):
    p = parse_scrape_params({"url": URL, "wait": value, "timeout": value})
    assert (p.wait_ms, p.timeout) == (0, None)


@pytest.mark.parametrize("rules", ["[" * 100_000, "1" * 5000, '{"t": ' * 100_000])
def test_extract_rules_that_json_cannot_read_are_a_param_error(rules):
    with pytest.raises(ParamError, match="^extract_rules is not valid JSON: "):
        parse_scrape_params({"url": URL, "extract_rules": rules})


@pytest.mark.parametrize(
    "rule",
    [
        {"selector": 5},
        {"selector": None},
        {"selector": ["h1"]},
        {"selector": "h1", "selector_type": 1},
        {"selector": "h1", "type": ["item"]},
    ],
)
def test_a_rule_field_that_is_not_a_string_is_a_rule_error(rule):
    with pytest.raises(RuleError, match="^rule 't' "):
        extract(HTML, {"t": rule})


def test_rules_nested_too_deep_are_a_rule_error():
    rules: dict = {"t": "h1"}
    for _ in range(2000):
        rules = {"t": {"selector": "body", "output": rules}}
    with pytest.raises(RuleError, match="^extract_rules is nested too deeply$"):
        extract(HTML, rules)


@pytest.mark.parametrize(
    "params, status",
    [
        ({"wait": "²", "timeout": "²"}, 200),
        ({"timeout": "9" * 400}, 200),
        ({"extract_rules": "[" * 20_000}, 400),
        ({"extract_rules": '{"t": {"selector": 5}}'}, 400),
    ],
)
def test_the_route_never_answers_500_for_crafted_params(target, params, status):
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        query = {"api_key": "test-key", "url": f"{target.url}/html", "render_js": "false"}
        response = client.get("/api/v1/", params={**query, **params})
    assert response.status_code == status
    if status == 400:
        assert set(response.json()) == {"message"}
