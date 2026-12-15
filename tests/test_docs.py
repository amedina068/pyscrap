"""Checks of the release docs against the code."""

import os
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
            rows[effect.split()[0].strip(".,")] = set(re.findall(r"`(\w+)`", names))
    return rows


def test_params_table_matches_the_code():
    rows = readme_params()
    assert rows["Supported"] == code_params() - POOL
    assert rows["Select"] == POOL
    assert rows["400"] == set(UNSUPPORTED)
    assert rows["Ignored"] and rows["Ignored"].isdisjoint(code_params() | set(UNSUPPORTED))


def test_every_docker_run_of_the_image_gives_the_browsers_shared_memory():
    runs = [line for line in README.splitlines() if line.startswith("docker run -d")]
    assert runs
    for line in runs:
        assert "--shm-size=1g" in line, line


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


@pytest.mark.skipif(os.environ.get("RELEASE") != "1", reason="the release checklist sets RELEASE=1")
def test_no_placeholder_is_left_for_the_release():
    for doc in [*ROOT.glob("*.md"), *(ROOT / ".github").rglob("*.md")]:
        assert "MAINTAINER-CONTACT" not in doc.read_text(), doc.name


@pytest.mark.parametrize("name", ["README.md", "CONTRIBUTING.md"])
def test_the_source_setup_builds_the_admin_app_before_serve(name):
    path = ROOT / name
    if not path.exists():
        pytest.skip("the docs are not in this tree")
    text = path.read_text()
    build = text.find("cd web && npm ci && npm run build")
    assert -1 < build < text.find("pyscrap serve"), name


def test_the_nginx_block_passes_the_host_and_outlasts_the_scrape_timeout():
    section = README.split("## Run on a server", 1)[1].split("\n## ", 1)[0]
    block = section.split("```nginx", 1)[1].split("```", 1)[0]
    for line in [
        "proxy_set_header Host $host;",
        "proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;",
        "proxy_set_header X-Forwarded-Proto $scheme;",
        "proxy_read_timeout 150s;",
    ]:
        assert line in block
    assert int(re.search(r"PYSCRAP_TIMEOUT` \| `(\d+)`", README)[1]) < 150
    assert "Caddy" in section and "reverse_proxy 127.0.0.1:8080" in section


def test_the_changelog_says_that_only_the_400_row_returns_400():
    line = next(
        x for x in (ROOT / "CHANGELOG.md").read_text().splitlines() if "**Scrape API**" in x
    )
    assert "Other ScrapingBee features return 400" not in line
    assert "README 400 row" in line and "Other params are ignored" in line
