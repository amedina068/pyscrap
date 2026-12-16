"""Parse and check the query params of one scrape request.

The scrape route and the playground both use parse_scrape_params().
Unknown params are ignored.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .guard import url_problem

# This server does not support these ScrapingBee params.
UNSUPPORTED = (
    "screenshot",
    "screenshot_full_page",
    "screenshot_selector",
    "js_scenario",
    "json_response",
    "session_id",
    "own_proxy",
    "stealth_proxy",
    "ai_query",
    "ai_extract_rules",
)


class ParamError(Exception):
    """A param is missing or not valid. The API answers 400 with this message."""


@dataclass(frozen=True)
class ScrapeParams:
    url: str
    rules: Any
    render_js: bool
    forward_headers: bool
    block_resources: bool
    wait_for: str | None
    wait_ms: int
    # The timeout of the caller in seconds, or None.
    timeout: float | None
    country_code: str
    premium_proxy: bool = False


# A flag or a denylisted param with one of these values is off.
FALSY = ("", "0", "false", "no", "off")


def _flag(value: str | None, *, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() not in FALSY


def _number(value: str) -> int | None:
    """Return the value as a whole number, or None. Only ASCII digits count, up to 9 of them."""
    return int(value) if value.isascii() and value.isdigit() and len(value) <= 9 else None


def parse_scrape_params(params: Mapping[str, str]) -> ScrapeParams:
    """Return the checked params, or raise ParamError."""
    for name in UNSUPPORTED:
        if params.get(name, "").strip().lower() not in FALSY:
            raise ParamError(f"{name} is not supported by this server")

    url = params.get("url")
    if not url:
        raise ParamError("The url parameter is required")
    if problem := url_problem(url):
        raise ParamError(problem)

    rules = None
    if params.get("extract_rules"):
        try:
            rules = json.loads(params["extract_rules"])
        except (ValueError, RecursionError) as exc:
            raise ParamError(f"extract_rules is not valid JSON: {exc}") from exc

    wait = _number(params.get("wait", ""))
    timeout = _number(params.get("timeout", ""))
    return ScrapeParams(
        url=url,
        rules=rules,
        # ScrapingBee renders JavaScript by default. Clients depend on that default.
        render_js=_flag(params.get("render_js"), default=True),
        forward_headers=_flag(params.get("forward_headers"), default=False),
        block_resources=_flag(params.get("block_resources"), default=True),
        wait_for=params.get("wait_for") or None,
        wait_ms=min(wait, 35000) if wait is not None else 0,
        # A timeout below 1000 ms is ignored, so the default timeout applies.
        timeout=timeout / 1000 if timeout is not None and timeout >= 1000 else None,
        country_code=params.get("country_code", "").lower(),
        premium_proxy=_flag(params.get("premium_proxy"), default=False),
    )
