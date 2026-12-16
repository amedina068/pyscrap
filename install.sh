#!/usr/bin/env bash
# Install pyscrap with Docker: run the image on 127.0.0.1:8080 and print the setup URL.
# Usage: install.sh [--non-interactive] [--dry-run]
# PYSCRAP_VERSION pins a release, for example PYSCRAP_VERSION=0.1.0. The default is latest.
set -euo pipefail

NAME=pyscrap
IMAGE="ghcr.io/amedina068/pyscrap:${PYSCRAP_VERSION:-latest}"
HEALTH_TIMEOUT=90
INTERACTIVE=1
DRY_RUN=0

usage() {
  echo "Usage: install.sh [--non-interactive] [--dry-run]"
  echo "  --non-interactive  do not ask before a step"
  echo "  --dry-run          print the commands, do not run them"
}

fail() {
  echo "✗ $1" >&2
  [[ -n "${2:-}" ]] && echo "  Fix: $2" >&2
  exit 1
}

parse_args() {
  while (($#)); do
    case "$1" in
      --non-interactive) INTERACTIVE=0 ;;
      --dry-run) DRY_RUN=1 ;;
      -h | --help) usage; exit 0 ;;
      *) usage >&2; exit 2 ;;
    esac
    shift
  done
}

# Print the command. Run it only when this is not a dry run. Its output is not needed.
run() {
  echo "+ $*"
  ((DRY_RUN)) || "$@" >/dev/null
}

confirm() {
  ((INTERACTIVE && !DRY_RUN)) || return 0
  local answer
  { : </dev/tty; } 2>/dev/null || fail "No terminal can answer the questions." \
    "Run: install.sh --non-interactive"
  read -r -p "$1 [Y/n] " answer </dev/tty
  [[ -z "$answer" || "$answer" =~ ^[Yy] ]] || fail "Stopped by the user."
}

check_docker() {
  if ! command -v docker >/dev/null; then
    ((DRY_RUN)) && { echo "! Docker is not installed." >&2; return 0; }
    fail "Docker is not installed." "Install Docker from https://docs.docker.com/engine/install/"
  fi
  if ! docker info >/dev/null 2>&1; then
    ((DRY_RUN)) && { echo "! Docker does not answer." >&2; return 0; }
    fail "Docker does not answer." "Start Docker, or add your user to the docker group."
  fi
}

container_exists() {
  ((DRY_RUN)) && return 1
  docker container inspect "$NAME" >/dev/null 2>&1
}

start_container() {
  if container_exists; then
    local image
    image=$(docker inspect -f '{{.Config.Image}}' "$NAME")
    if [[ "$image" != "$IMAGE" ]]; then
      echo "! The container $NAME uses $image, not $IMAGE." >&2
      echo "  To change the image: docker rm -f $NAME, then run install.sh again." >&2
      echo "  The volume pyscrap keeps the data." >&2
    fi
    confirm "A container named $NAME exists. Start it?"
    run docker start "$NAME"
    return
  fi
  confirm "Run $IMAGE on http://127.0.0.1:8080?"
  run docker run -d --name "$NAME" --restart unless-stopped --stop-timeout 30 \
    -p 127.0.0.1:8080:8080 -v pyscrap:/data \
    --shm-size=1g --cap-drop ALL --security-opt no-new-privileges \
    --memory 3g --pids-limit 1024 --tmpfs /tmp:size=512m "$IMAGE"
}

# Fail at once with the last log lines when the container does not run.
stopped_early() {
  [[ "$(docker inspect -f '{{.State.Status}}' "$NAME")" == running ]] && return 0
  docker logs --tail 20 "$NAME" >&2
  fail "The container $NAME stopped. Its last log lines are above."
}

# The lines that this start of the container printed.
start_logs() {
  docker logs --since "$(docker inspect -f '{{.State.StartedAt}}' "$NAME")" "$NAME" 2>&1
}

wait_for_health() {
  ((DRY_RUN)) && { echo "+ wait for /health and the ready line"; return 0; }
  local waited=0
  until stopped_early && docker exec "$NAME" python -c \
    "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=2)" \
    >/dev/null 2>&1 && grep -q "pyscrap is ready" <<<"$(start_logs)"; do
    ((waited < HEALTH_TIMEOUT)) || fail "pyscrap did not start in ${HEALTH_TIMEOUT}s." \
      "Read the log: docker logs $NAME"
    sleep 2
    waited=$((waited + 2))
  done
}

print_url() {
  ((DRY_RUN)) && return 0
  local line
  line=$(start_logs | grep "→ Open" | tail -n 1 || true)
  if [[ -n "$line" ]]; then
    echo "$line"
  else
    echo "pyscrap runs. An owner exists, so open http://localhost:8080 and log in."
  fi
}

main() {
  parse_args "$@"
  check_docker
  start_container
  wait_for_health
  print_url
}

main "$@"
