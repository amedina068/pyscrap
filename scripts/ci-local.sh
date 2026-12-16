#!/usr/bin/env bash
# The CI gate. CI runs this script, and developers run it before a push.
# The browser tests do not run here.
set -euo pipefail

cd "$(dirname "$0")/.."

# A missing tool stops the gate in CI. On a developer machine, it only gives a note.
missing() {
  echo "ci-local: $1 is missing, so the $2 checks did not run." >&2
  [[ "${CI:-}" != true ]]
}

# Check the lock first, because uv run can change it.
uv lock --check
uv run ruff check
uv run ruff format --check
uv run mypy
# Branch coverage of src/pyscrap without the browser tests. The floor is the measured value.
uv run pytest -q -m "not browser" -n auto --cov --cov-report=term:skip-covered --cov-fail-under=91

# The admin web app. If node is missing, the Python gate still runs.
if command -v npm >/dev/null; then
  (cd web && npm ci --no-audit --no-fund)
  # The admin web types must match the admin routes.
  scripts/api-types.sh
  if ! git diff --exit-code -- web/src/api-types.ts; then
    echo "ci-local: web/src/api-types.ts is old. Run scripts/api-types.sh and commit the file." >&2
    exit 1
  fi
  (cd web && npm run lint && npm test && npm run build)
  # A known advisory in a runtime dependency stops the gate. Dev-only advisories do not.
  (cd web && npm audit --omit=dev)
  # The admin JS must be less than 150 KB gzip in total.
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
  missing npm web
fi

# Without a binary, run the tool in its pinned container with no network.
in_container() {
  docker run --rm --network none -v "$PWD:/mnt:ro" -w /mnt "$@"
}
SHELLCHECK_IMAGE=koalaman/shellcheck:v0.11.0@sha256:61862eba1fcf09a484ebcc6feea46f1782532571a34ed51fedf90dd25f925a8d
ACTIONLINT_IMAGE=rhysd/actionlint:1.7.12@sha256:b1934ee5f1c509618f2508e6eb47ee0d3520686341fec936f3b79331f9315667

scripts=(install.sh scripts/*.sh)
if command -v shellcheck >/dev/null; then
  shellcheck "${scripts[@]}"
elif docker info >/dev/null 2>&1; then
  in_container "$SHELLCHECK_IMAGE" "${scripts[@]}"
else
  missing shellcheck shell
fi

# A mise shim with no version set is on the PATH but does not run, so try each one.
if actionlint -version >/dev/null 2>&1; then
  actionlint
elif mise exec actionlint@1.7.12 -- actionlint -version >/dev/null 2>&1; then
  mise exec actionlint@1.7.12 -- actionlint
elif docker info >/dev/null 2>&1; then
  in_container "$ACTIONLINT_IMAGE"
else
  missing actionlint workflow
fi
