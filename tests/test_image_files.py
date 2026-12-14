"""Static checks of the container files. scripts/image-smoke.sh runs the image itself."""

import subprocess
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
