"""Checks of the release docs against the code."""

import re
from pathlib import Path

import pytest

from pyscrap.params import UNSUPPORTED

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text()
POOL = {"premium_proxy", "country_code"}


def code_params() -> set[str]:
    """Every query param that the scrape route reads."""
    text = (ROOT / "src/pyscrap/params.py").read_text()
    return set(re.findall(r'params(?:\.get\(|\[)"(\w+)"', text)) | {"api_key"}


def readme_params() -> dict[str, set[str]]:
    """The names in each row of the supported-params table, by the first word of the row."""
    section = README.split("## Supported params", 1)[1].split("\n## ", 1)[0]
    rows: dict[str, set[str]] = {}
    for line in section.splitlines():
        if line.startswith("| `"):
            names, effect = line.strip("|").split("|")[:2]
            rows[effect.split()[0]] = set(re.findall(r"`(\w+)`", names))
    return rows


def test_params_table_matches_the_code():
    rows = readme_params()
    assert rows["Supported"] == code_params() - POOL
    assert rows["Select"] == POOL
    assert rows["400"] == set(UNSUPPORTED)


def test_title_and_tagline_make_no_bypass_claim():
    title, tagline = [line for line in README.splitlines() if line and "badge" not in line][:2]
    assert "bypass" not in (title + tagline).lower()
    assert "best-effort browser challenge handling" in README
    assert "not affiliated with ScrapingBee" in README


@pytest.mark.skipif(not (ROOT / "CONTRIBUTING.md").exists(), reason="the docs are not in this tree")
def test_every_relative_link_in_the_docs_points_at_a_file():
    docs = [*ROOT.glob("*.md"), *(ROOT / ".github").rglob("*.md")]
    for doc in docs:
        for target in re.findall(r"\]\(([^)#\s]+)", doc.read_text()):
            if ":" not in target:
                assert (doc.parent / target).exists(), f"{doc.name} links to {target}"
