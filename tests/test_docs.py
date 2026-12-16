"""Checks of the release docs against the code."""

import os
import re
from pathlib import Path

import pytest
from conftest import TEST_KEY

from pyscrap import owner
from pyscrap.params import UNSUPPORTED, parse_scrape_params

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
    assert rows["Ignored"]
    assert rows["Ignored"].isdisjoint(code_params() | set(UNSUPPORTED))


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
    assert "Caddy" in section
    assert "reverse_proxy 127.0.0.1:8080" in section


def test_the_changelog_says_that_only_the_400_row_returns_400():
    line = next(
        x for x in (ROOT / "CHANGELOG.md").read_text().splitlines() if "**Scrape API**" in x
    )
    assert "Other ScrapingBee features return 400" not in line
    assert "README 400 row" in line
    assert "Other params are ignored" in line


def section(text: str, heading: str) -> str:
    return text.split(f"## {heading}", 1)[1].split("\n## ", 1)[0]


def status_row(status: int) -> str:
    rows = section(README, "Status codes").splitlines()
    return next(row for row in rows if row.startswith(f"| {status} |"))


BACKSLASH = "The URL has a backslash, a space or a control character. Percent-encode it"


@pytest.mark.parametrize(
    ("params", "status", "documented"),
    [
        ({"url": "ftp://example.com/"}, 400, "`only http and https URLs are allowed: <url>`"),
        ({"url": "http://a\\b.example.com/"}, 400, f"`{BACKSLASH}`"),
        (
            {"url": "http://127.0.0.1:1/", "render_js": "false"},
            500,
            "`The target could not be read: <reason>`",
        ),
    ],
)
def test_the_status_table_lists_the_errors_of_the_app(app_client, params, status, documented):
    answer = app_client.get("/api/v1/", params={"api_key": TEST_KEY, **params})
    assert answer.status_code == status
    assert answer.json()["message"].startswith(documented.strip("`").split(":")[0])
    assert documented in status_row(status)


def test_the_status_table_lists_the_json_errors_of_unknown_routes(app_client):
    assert app_client.get("/api/v2/").status_code == 404
    assert app_client.post("/api/v1/").status_code == 405
    assert "404, 405" in section(README, "Status codes")


def test_the_readme_describes_each_admin_page_and_the_login_url():
    labels = re.findall(r"label: '(\w+)'", (ROOT / "web/src/App.tsx").read_text())
    pages = section(README, "Admin pages")
    assert labels
    assert all(f"**{label}**" in pages for label in labels)
    assert "http://localhost:8080/login" in pages


def test_the_docs_give_the_password_rule_and_the_setup_url_rule():
    rule = f"{owner.MIN_PASSWORD} to {owner.MAX_PASSWORD} characters"
    assert rule in README
    assert "only spaces" in README
    install = (ROOT / "INSTALL.md").read_text()
    for text in (README, install):
        assert "older setup URL stops working" in text


def test_the_docs_give_the_timeout_rule_of_the_code():
    assert parse_scrape_params({"url": "https://example.com", "timeout": "999"}).timeout is None
    assert parse_scrape_params({"url": "https://example.com", "timeout": "1000"}).timeout == 1
    assert "A `timeout` below 1000 is ignored" in README


def test_a_server_behind_a_named_proxy_sets_the_allowed_hosts():
    assert "PYSCRAP_ALLOWED_HOSTS" in section(README, "Run on a server")
    assert "PYSCRAP_ALLOWED_HOSTS" in section(README, "Upgrade")


def test_the_docs_do_not_keep_the_old_forward_headers_redirect_limit():
    security = (ROOT / "SECURITY.md").read_text()
    assert "Chromium also sends the headers" not in README
    assert "after a redirect" not in security
    assert "a redirect hop gets no forwarded header" in README
