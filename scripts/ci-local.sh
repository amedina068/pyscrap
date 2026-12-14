#!/usr/bin/env bash
# The CI gate. CI runs this script, and developers run it before a push.
# The browser tests do not run here.
set -euo pipefail

cd "$(dirname "$0")/.."

# Check the lock first, because uv run can change it.
uv lock --check
uv run ruff check
uv run ruff format --check

# actionlint is optional. A missing tool does not fail the gate.
if actionlint --version >/dev/null 2>&1; then
  actionlint
elif mise exec actionlint@1.7.12 -- actionlint --version >/dev/null 2>&1; then
  mise exec actionlint@1.7.12 -- actionlint
else
  echo "actionlint not found, skipped" >&2
fi

uv run pytest -q -m "not browser"
