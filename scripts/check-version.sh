#!/usr/bin/env bash
# Check that a release tag matches the version in pyproject.toml.
# Usage: scripts/check-version.sh <tag>, for example scripts/check-version.sh v0.1.0
# When GITHUB_OUTPUT is set, the script writes version=<version> to it.
set -euo pipefail
cd "$(dirname "$0")/.."

tag=${1:?Usage: scripts/check-version.sh <tag>}
version=$(sed -n 's/^version = "\(.*\)"$/\1/p' pyproject.toml | head -n 1)
# In GitHub Actions, a branch can have a tag name. Only a tag can publish.
if [[ "${GITHUB_REF_TYPE:-tag}" != tag ]]; then
  echo "check-version: ✗ $tag is a branch, not a tag." >&2
  echo "  Fix: run the workflow on the tag v$version." >&2
  exit 1
fi
if [[ "$tag" != "v$version" ]]; then
  echo "check-version: ✗ The tag $tag does not match the pyproject version $version." >&2
  echo "  Fix: tag the release v$version, or change the version in pyproject.toml." >&2
  exit 1
fi
# A release must not ship the placeholder of the Code of Conduct contact.
placeholder=MAINTAINER-CONTACT
for doc in $(grep -l "$placeholder" ./*.md 2>/dev/null || true); do
  echo "check-version: ✗ ${doc#./} has the placeholder $placeholder." >&2
  echo "  Fix: write the maintainer contact in place of $placeholder, then tag again." >&2
  exit 1
done
echo "check-version: ✓ The tag $tag matches pyproject.toml." >&2
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  echo "version=$version" >>"$GITHUB_OUTPUT"
fi
