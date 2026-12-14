"""The recorded caller shapes cover every supported param."""

import json
from pathlib import Path

import pytest

from .compat_check import check, expand, scrape

SHAPES = Path(__file__).parent / "shapes"
GOLDEN = json.loads((Path(__file__).parent / "golden" / "shapes.json").read_text())
SUPPORTED = {
    "api_key",
    "url",
    "render_js",
    "wait",
    "wait_for",
    "extract_rules",
    "forward_headers",
    "block_resources",
    "timeout",
}


def load_shapes() -> list[dict]:
    shapes = []
    for name in ("client_a.json", "client_b.json"):
        shapes += json.loads((SHAPES / name).read_text())["shapes"]
    return shapes


def test_shapes_cover_every_supported_param():
    seen = {param for shape in load_shapes() for param in shape["params"]}
    assert SUPPORTED <= seen, f"params with no shape: {sorted(SUPPORTED - seen)}"


def test_shapes_point_at_the_fixture_server():
    for shape in load_shapes():
        assert shape["params"]["url"].startswith("{target}/"), shape["name"]
        assert shape["params"]["api_key"] == "{api_key}", shape["name"]


def run_shape(shape, live_server, target, api_key) -> None:
    subs = {"target": target.url, "api_key": api_key}
    response = scrape(live_server, expand(shape["params"], subs), shape.get("headers"))
    check(response, expand(GOLDEN[shape["name"]], subs), target)


@pytest.mark.parametrize(
    "shape",
    [s for s in load_shapes() if s["params"]["render_js"] == "false"],
    ids=lambda s: s["name"],
)
def test_plain_shape(shape, live_server, target, api_key):
    run_shape(shape, live_server, target, api_key)
