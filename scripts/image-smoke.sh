#!/usr/bin/env bash
# Build the pyscrap image and check that it works. CI and the merge gate run this script.
# Usage: scripts/image-smoke.sh [compat]
#   No argument: build the app image, run it, and check it.
#   compat: build the test target. Run the compat suite and every browser test in it.
# SMOKE_IMAGE=<image> checks that image and does not build one.
set -euo pipefail
cd "$(dirname "$0")/.."

IMAGE=${SMOKE_IMAGE:-pyscrap:smoke}
NAME=pyscrap-smoke-$$
KEY=smoke-key
FIXTURE_PORT=9000
MARKER=pyscrap-smoke-fixture
BASE=

log() { echo "image-smoke: $*" >&2; }

fail() {
  log "✗ $1"
  docker logs --tail 30 "$NAME" >&2 2>/dev/null || true
  exit 1
}

cleanup() { docker rm -f -v "$NAME" >/dev/null 2>&1 || true; }

compat() {
  docker build --platform linux/amd64 --target test -t pyscrap:smoke-test .
  docker run --rm --shm-size=1g pyscrap:smoke-test pytest -q -p no:cacheprovider tests/compat
  # PLAN section 6: the browser tests run in the image. A missing browser fails, not skips.
  docker run --rm --shm-size=1g -e PYSCRAP_REQUIRE_BROWSERS=1 pyscrap:smoke-test \
    pytest -q -p no:cacheprovider -m browser tests
}

start() {
  docker compose -f docker-compose.yml config -q
  docker compose -f docker-compose.image.yml config -q
  [[ -n "${SMOKE_IMAGE:-}" ]] || docker build --platform linux/amd64 -t "$IMAGE" .
  # Only this test container allows private targets, so that it can fetch the fixture page.
  docker run -d --name "$NAME" -p 127.0.0.1::8080 --shm-size=1g --cap-drop ALL \
    --security-opt no-new-privileges -e PYSCRAP_ALLOW_PRIVATE=true \
    -e "PYSCRAP_API_KEYS=[\"$KEY\"]" "$IMAGE" >/dev/null
  BASE="http://$(docker port "$NAME" 8080/tcp | head -n 1)"
}

wait_ready() {
  local started=$SECONDS
  until curl -fsS -o /dev/null "$BASE/health" 2>/dev/null \
    && grep -q "pyscrap is ready" <<<"$(docker logs "$NAME" 2>&1)"; do
    ((SECONDS - started < 60)) || fail "/health did not answer in 60 s."
    sleep 1
  done
  log "/health answered in $((SECONDS - started)) s."
  [[ "$(docker logs "$NAME" 2>&1 | tail -n 1)" == "→ Open "* ]] \
    || fail "The last log line is not the setup URL."
}

# Usage: has_header <url> <header line prefix>
has_header() {
  grep -qi "^$2" <<<"$(curl -fsS -o /dev/null -D - "$1")" || fail "$1 has no '$2' header."
}

check_static() {
  local asset
  has_header "$BASE/" "cache-control: no-cache"
  asset=$(curl -fsS "$BASE/" | grep -o '/assets/[^"]*\.js' | head -n 1 || true)
  [[ -n "$asset" ]] || fail "index.html links no /assets/*.js file."
  has_header "$BASE$asset" "cache-control: public, max-age=31536000, immutable"
}

check_scrape() {
  local body='' waited=0
  local fixture="http://127.0.0.1:$FIXTURE_PORT/"
  docker exec "$NAME" sh -c \
    "mkdir -p /tmp/fixture && echo '<p id=m>$MARKER</p>' >/tmp/fixture/index.html"
  docker exec -d "$NAME" python -m http.server "$FIXTURE_PORT" --bind 127.0.0.1 \
    --directory /tmp/fixture
  until docker exec "$NAME" python -c \
    "import urllib.request; urllib.request.urlopen('$fixture', timeout=1)" >/dev/null 2>&1; do
    ((++waited < 10)) || fail "The fixture server did not answer in 10 s."
    sleep 1
  done
  body=$(curl -sS --max-time 120 -G "$BASE/api/v1/" --data-urlencode "api_key=$KEY" \
    --data-urlencode "url=$fixture" || true)
  [[ "$body" == *"$MARKER"* ]] || fail "The scrape of the fixture page failed: ${body:0:200}"
}

check_doctor() {
  local out
  # Each CLI process launches both browsers, and Camoufox also probes the GPU. Allow 120 s.
  out=$(timeout 120 docker exec "$NAME" pyscrap doctor --json || true)
  [[ "$out" == '{"ok": true,'* ]] || fail "doctor --json failed: $out"
}

main() {
  trap cleanup EXIT
  case "${1:-}" in
    compat) compat; return ;;
    "") ;;
    *) echo "Usage: scripts/image-smoke.sh [compat]" >&2; exit 2 ;;
  esac
  start
  wait_ready
  check_static
  check_scrape
  check_doctor
  log "✓ all checks passed."
}

main "$@"
