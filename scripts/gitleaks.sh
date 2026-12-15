#!/usr/bin/env bash
# Scan for secrets with gitleaks in its pinned container, with no network.
# Usage: scripts/gitleaks.sh [history]
#   No argument: scan the files of HEAD. CI runs this mode.
#   history: scan every commit of HEAD. A leak that a later commit removed still ships.
set -euo pipefail

cd "$(dirname "$0")/.."
IMAGE=ghcr.io/gitleaks/gitleaks:v8.28.0@sha256:cdbb7c955abce02001a9f6c9f602fb195b7fadc1e812065883f695d1eeaba854
run=(docker run --rm --network none --user "$(id -u):$(id -g)")

if [[ "${1:-}" == history ]]; then
  # A worktree keeps its commits in the common git folder, so mount it at the same path.
  common=$(cd "$(git rev-parse --git-common-dir)" && pwd)
  "${run[@]}" -v "$PWD:/repo:ro" -v "$common:$common:ro" "$IMAGE" git --log-opts=HEAD --redact --no-banner /repo
else
  git archive HEAD | "${run[@]}" -i --entrypoint sh "$IMAGE" \
    -c 'mkdir /tmp/tree && tar -x -C /tmp/tree && exec gitleaks dir --redact --no-banner /tmp/tree'
fi
