#!/usr/bin/env bash
# The CI gate. CI runs this script, and developers run it before a push.
# The browser tests do not run here.
set -euo pipefail

cd "$(dirname "$0")/.."

# Check the lock first, because uv run can change it.
uv lock --check
uv run ruff check
uv run ruff format --check
uv run pytest -q -m "not browser"
