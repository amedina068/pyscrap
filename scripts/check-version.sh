#!/usr/bin/env bash
# Check that a release tag matches the version in pyproject.toml.
# Usage: scripts/check-version.sh <tag>, for example scripts/check-version.sh v0.1.0
# When GITHUB_OUTPUT is set, the script writes version=<version> to it.
set -euo pipefail
cd "$(dirname "$0")/.."

tag=${1:?Usage: scripts/check-version.sh <tag>}
version=$(sed -n 's/^version = "\(.*\)"$/\1/p' pyproject.toml | head -n 1)
if [[ "$tag" != "v$version" ]]; then
  echo "check-version: ✗ The tag $tag does not match the pyproject version $version." >&2
  echo "  Fix: tag the release v$version, or change the version in pyproject.toml." >&2
  exit 1
fi
echo "check-version: ✓ The tag $tag matches pyproject.toml." >&2
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  echo "version=$version" >>"$GITHUB_OUTPUT"
fi
