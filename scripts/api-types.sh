#!/usr/bin/env bash
# Write web/src/api-types.ts from the schema of the admin API routes.
# Run it after a change to an admin route. The CI gate fails when the file is old.
# It needs the web packages: run npm ci in web first.
set -euo pipefail

cd "$(dirname "$0")/.."
schema=$(mktemp --suffix=.json)
trap 'rm -f "$schema"' EXIT
uv run --frozen python -c 'import json; from pyscrap.admin.routers import openapi; print(json.dumps(openapi()))' >"$schema"
options=(--root-types --root-types-no-schema-prefix --export-type)
# ESLint checks the code that people write, not this output.
{
  echo '/* eslint-disable -- scripts/api-types.sh writes this file. */'
  (cd web && npx --no-install openapi-typescript "$schema" "${options[@]}")
} >web/src/api-types.ts.tmp
mv web/src/api-types.ts.tmp web/src/api-types.ts
