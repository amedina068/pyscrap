"""Static checks of the container files. scripts/image-smoke.sh runs the image itself."""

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
    assert "USER pyscrap" in text
    assert 'org.opencontainers.image.licenses="AGPL-3.0-only"' in text
    assert "PYSCRAP_HOST=0.0.0.0" in text
    assert "PYSCRAP_DATA_DIR=/data" in text
    assert "HEALTHCHECK --start-period" in text
