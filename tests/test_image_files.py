"""Static checks of the container files. scripts/image-smoke.sh runs the image itself."""

import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# The image test target copies tests/ without the Docker files.
pytestmark = pytest.mark.skipif(
    not (ROOT / "Dockerfile").exists(), reason="the Docker files are not in this tree"
)


def test_dockerfile_runs_the_cli_as_a_user_and_never_allows_private_targets():
    text = (ROOT / "Dockerfile").read_text()
    assert "PYSCRAP_ALLOW_PRIVATE" not in text
    assert 'CMD ["pyscrap"]' in text
    assert 'ENTRYPOINT ["/usr/bin/tini", "--"]' in text
    assert "USER pyscrap" in text
    assert 'org.opencontainers.image.licenses="AGPL-3.0-only"' in text
    assert "PYSCRAP_HOST=0.0.0.0" in text
    assert "PYSCRAP_DATA_DIR=/data" in text
    assert "HEALTHCHECK --start-period" in text


@pytest.mark.parametrize("name", ["docker-compose.yml", "docker-compose.image.yml"])
def test_compose_binds_to_localhost_and_waits_30s_on_stop(name):
    text = (ROOT / name).read_text()
    assert '"127.0.0.1:8080:8080"' in text
    assert '"8080:8080"' not in text
    assert "stop_grace_period: 30s" in text
    assert "shm_size: 1gb" in text
    assert "cap_drop: [ALL]" in text
    assert "no-new-privileges:true" in text


def test_install_dry_run_prints_the_localhost_bind():
    result = subprocess.run(
        [ROOT / "install.sh", "--dry-run", "--non-interactive"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "-p 127.0.0.1:8080:8080" in result.stdout
    assert "--shm-size=1g --cap-drop ALL --security-opt no-new-privileges" in result.stdout


VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]


def check_version(
    tag: str, output: Path, ref_type: str = "tag", contact: str = "conduct@example.com"
) -> subprocess.CompletedProcess:
    """Run check-version.sh in a copy of the tree, so the real CoC contact does not matter."""
    tree = output.parent / "tree"
    (tree / "scripts").mkdir(parents=True)
    shutil.copy2(ROOT / "scripts" / "check-version.sh", tree / "scripts")
    shutil.copy2(ROOT / "pyproject.toml", tree)
    (tree / "CODE_OF_CONDUCT.md").write_text(f"To report misconduct, write to {contact}.")
    script = tree / "scripts" / "check-version.sh"
    env = {"PATH": "/usr/bin:/bin", "GITHUB_OUTPUT": str(output), "GITHUB_REF_TYPE": ref_type}
    return subprocess.run([script, tag], capture_output=True, text=True, env=env, check=False)


def test_check_version_passes_the_pyproject_tag_and_writes_the_version(tmp_path):
    result = check_version(f"v{VERSION}", tmp_path / "output")
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "output").read_text() == f"version={VERSION}\n"


def test_check_version_fails_on_another_tag(tmp_path):
    major, minor, patch = VERSION.split(".")
    tag = f"v{major}.{minor}.{int(patch) + 1}"
    result = check_version(tag, tmp_path / "output")
    assert result.returncode == 1
    assert f"The tag {tag} does not match the pyproject version {VERSION}." in result.stderr
    assert not (tmp_path / "output").exists()


def test_check_version_fails_while_the_coc_contact_is_a_placeholder(tmp_path):
    result = check_version(f"v{VERSION}", tmp_path / "output", contact="MAINTAINER-CONTACT")
    assert result.returncode == 1
    assert "CODE_OF_CONDUCT.md has the placeholder MAINTAINER-CONTACT." in result.stderr
    assert "Fix: write the maintainer contact in place of MAINTAINER-CONTACT" in result.stderr
    assert not (tmp_path / "output").exists()


def test_check_version_fails_on_a_branch_with_a_tag_name(tmp_path):
    result = check_version(f"v{VERSION}", tmp_path / "output", ref_type="branch")
    assert result.returncode == 1
    assert f"v{VERSION} is a branch, not a tag." in result.stderr
    assert not (tmp_path / "output").exists()


def test_the_compat_smoke_runs_every_browser_test_and_fails_on_a_missing_browser():
    smoke = (ROOT / "scripts" / "image-smoke.sh").read_text()
    assert "-e PYSCRAP_REQUIRE_BROWSERS=1" in smoke
    assert "pytest -q -p no:cacheprovider -m browser tests" in smoke


def test_ci_local_fails_in_ci_when_npm_is_missing(tmp_path):
    # Stub the other tools, so that only npm is missing. Do not link /usr/bin, it has npm.
    for tool in ("uv", "shellcheck", "actionlint"):
        (tmp_path / tool).write_text("#!/bin/sh\nexit 0\n")
        (tmp_path / tool).chmod(0o755)
    for tool in ("bash", "dirname"):
        (tmp_path / tool).symlink_to(f"/usr/bin/{tool}")
    env = {"PATH": str(tmp_path), "CI": "true"}
    result = subprocess.run(
        [ROOT / "scripts" / "ci-local.sh"], capture_output=True, text=True, env=env, check=False
    )
    assert result.returncode == 1
    assert "npm is missing, so the web checks did not run." in result.stderr


def test_ci_pins_node_22_by_commit_sha():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert re.search(r"uses: actions/setup-node@[0-9a-f]{40} #", ci)
    assert "node-version: 22\n" in ci
