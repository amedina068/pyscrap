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

# The admin web app. If node is missing, the Python gate still runs.
if command -v npm >/dev/null; then
  (cd web && npm ci --no-audit --no-fund && npm run lint && npm test && npm run build)
  # PLAN 4.10: the admin JS must be less than 150 KB gzip in total.
  node - <<'JS'
const fs = require('node:fs')
const zlib = require('node:zlib')
const dir = 'src/pyscrap/static/assets'
const files = fs.readdirSync(dir).filter((name) => name.endsWith('.js'))
const bytes = files.reduce((sum, name) => sum + zlib.gzipSync(fs.readFileSync(`${dir}/${name}`)).length, 0)
console.log(`ci-local: the admin JS is ${(bytes / 1024).toFixed(1)} KB gzip (limit 150 KB).`)
if (bytes > 150 * 1024) {
  console.error('ci-local: the admin JS is larger than 150 KB gzip.')
  process.exit(1)
}
JS
else
  echo "ci-local: npm is not installed, so the web checks did not run." >&2
fi

# The shell scripts. Without the shellcheck binary, run it in its container.
scripts=(install.sh scripts/*.sh)
if command -v shellcheck >/dev/null; then
  shellcheck "${scripts[@]}"
elif docker info >/dev/null 2>&1; then
  docker run --rm -v "$PWD:/mnt:ro" -w /mnt koalaman/shellcheck:stable "${scripts[@]}"
else
  echo "ci-local: shellcheck and Docker are missing, so the shell checks did not run." >&2
fi

# The workflows. If actionlint is missing, the other checks still run.
# A mise shim with no version set is on the PATH but does not run, so try each one.
if actionlint -version >/dev/null 2>&1; then
  actionlint
elif mise exec actionlint@1.7.12 -- actionlint -version >/dev/null 2>&1; then
  mise exec actionlint@1.7.12 -- actionlint
else
  echo "ci-local: actionlint is not installed, so the workflow checks did not run." >&2
fi
