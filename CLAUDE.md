# pyscrap: rules for coding agents

These rules record traps that cost time before. Read README.md and CONTRIBUTING.md first.

## Gates

- Run `./scripts/ci-local.sh` before each commit. It runs ruff with the rule set in `pyproject.toml`, mypy strict with the pydantic plugin, and pytest with a branch coverage floor.
- Do not lower the coverage floor or add a `noqa` to pass the gate. If a `noqa` is necessary, write the reason on the same line.
- If you change a browser path, also run `uv run pytest -q -m browser`.
- If you change SSRF or browser launch code, also run `scripts/image-smoke.sh`. The image Chromium is not your system Chromium.
- Give every pytest marker a CI job that selects it and fails on skip (`PYSCRAP_REQUIRE_BROWSERS=1`).
- Do not assert wall time over a browser launch. Warm the browser before the timed window starts.
- If a test mocks a cleanup or I/O step, also test a mock that fails.

## ScrapingBee compatibility

- Prove a compatibility claim with the official client in `tests/compat`, not with raw HTTP calls.
- Match the ScrapingBee status codes. For example, an unknown host gives 500, not 400.

## Browser SSRF

- The egress filter proxy (`egress.py`) is the SSRF boundary for both browsers. Page-level guards are a second layer only.
- Do not use PAC in Chromium. Chromium PAC sends loopback direct. Use a fixed `--proxy-server` with `<-loopback>`.
- Camoufox runs Playwright init scripts in an isolated world. Page-script guards do not protect it.
- Chromium switch names differ by build. Before you depend on a switch, search the shipped binary for its name.
- Check the target address where the fetch resolves it, then pin that address.

## SQLite

- Open the database once per app. Pass `app.state.db` into the request. Do not open a second connection from settings.
- Use the one transaction helper in `db.py`. Do not put BEGIN or COMMIT in a migration file.
- Stdlib SQLite has no `DELETE ... LIMIT`. Use `DELETE ... WHERE id IN (SELECT ... LIMIT n)`.
- Compare `sqlite_errorcode & 0xFF`. CPython gives the extended code.

## Async, deadlines, and shutdown

- Reserve a limit or a slot before the first `await`. Release it in the same scope.
- Read values that must agree, for example a password hash and the session epoch, in one `db.read`.
- A request timeout is one deadline. Every fallback step uses only the time that is left.
- Put each shutdown step in its own `try`. Test shutdown with a step that raises.

## Secrets and input

- Send every error and log text that can hold a URL through `redact()`. Test it with encoded separators and nested URLs.
- Do not log a traceback, for example with `log.exception`. Its text can hold a secret. Log the first line of the error through `redact()`.
- Compare secrets as bytes. `hmac.compare_digest` raises on a non-ASCII `str`.
- Put input rules in the domain function, for example `keys.create`, not in one of its callers.
- Put security headers in middleware. Set `forwarded_allow_ips` explicitly. Do not rely on a server default.

## Browsers and admin app

- Camoufox downloads itself when it is missing. Probe the install with `get_active_path()`, not with a launch.
- Each new process that launches Camoufox pays about 20 s for a GPU probe.
- Guard a double submit with a ref. TanStack Query `isPending` changes one render late.

## Public repo

- Do not cite plan, task, or bug ids in code comments. The planning files are not in the repo.
- Do not put private host names, IPs, emails, or deployment names in code, fixtures, or commits. Use `example.com`.
