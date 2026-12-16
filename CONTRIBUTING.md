# Contributing to pyscrap

pyscrap is Python 3.13 with FastAPI, Playwright (Chromium), Camoufox and SQLite. The admin app in `web/` is Vite, React and TypeScript.

## Local setup

1. Install [uv](https://docs.astral.sh/uv/) and Node 22.
2. Install the Python dependencies: `uv sync`.
3. Install Chromium: `uv run playwright install chromium`.
4. Install Camoufox: `uv run camoufox fetch`.
5. Build the admin app: `(cd web && npm ci && npm run build)`. Without the build, the setup URL returns 404.
6. Start the API: `uv run pyscrap serve`. Open the setup URL from the last log line.
7. To change the admin app, run `npm run dev` in `web/`. Vite sends the API calls to `http://127.0.0.1:8080`.
8. If the API runs on another address, set `PYSCRAP_API`, for example `PYSCRAP_API=http://127.0.0.1:8790 npm run dev`.

The project pins `playwright==1.62.*` and `camoufox==0.5.9`. A new browser build can change the challenge handling and the proxy behavior. Dependabot does not propose minor or major updates of these two. Update them by hand, and run the browser tests and the compat suite.

## Tests

- Run `scripts/ci-local.sh` before each push. CI runs the same script. The script runs these checks:
  - The lock check: `uv lock --check`.
  - `ruff check` with the rule set in `pyproject.toml`, and `ruff format --check`. The rule set includes pycodestyle, Pyflakes, isort, pyupgrade, bugbear, pydocstyle, flake8-bandit (S), Pylint (PL), Ruff (RUF) and the other families in `select`.
  - mypy in strict mode with the pydantic plugin on `src/`.
  - pytest without browsers, in parallel with `-n auto`. The run fails when the branch coverage of `src/pyscrap` is less than the floor in the script.
  - The web checks and `npm audit --omit=dev`.
  - shellcheck and actionlint.
- If a line needs a `noqa`, name the rule and write the reason on the same line.
- CI also runs `scripts/gitleaks.sh history`. It scans each commit for secrets in a container, so it needs Docker. Run it before you push a branch with new commits.
- If you change an admin API route, run `scripts/api-types.sh` and commit `web/src/api-types.ts`. The gate fails when the file is old.
- Run the browser tests with `uv run pytest -m browser`. They skip when Chromium or Camoufox is missing.
- The compat suite in `tests/compat/` uses the official ScrapingBee Python client. Each change to the scrape API must keep it green.
- `scripts/image-smoke.sh` builds the image and checks it. `scripts/image-smoke.sh compat` runs the full compat suite in the image.
- Before a release, run `RELEASE=1 uv run pytest tests/test_docs.py`. It fails while a doc has a placeholder.
- Write the failing test first, then the fix. Use `example.com` and synthetic data in fixtures.
- Keep a change small. Do not add a feature, a setting or an abstraction that no caller needs.
- Never log an API key, a proxy password, a session cookie or a setup token.

## Fast loop

The full gate takes 1 to 2 minutes. While you change the code, use these shorter steps:

1. Lint and format: `uv run ruff check --fix && uv run ruff format`.
2. Check the types: `uv run mypy`.
3. Run the tests without browsers: `uv run pytest -q -m "not browser" -n auto`.
4. Run one test: `uv run pytest -q tests/test_cli.py::test_no_subcommand_runs_serve`.

Run `scripts/ci-local.sh` one time before you push.

## Writing style

Write docs, comments longer than one line, log lines, error messages and UI text in Simple English (ASD-STE100):

- Procedures: the imperative, 20 words or fewer per sentence, one instruction per sentence.
- Descriptions: 25 words or fewer per sentence, one topic per paragraph.
- Put the condition before the command: "If the build fails, read the log."
- Use active voice. Use `can`, `will` and `must`. Do not use other modal verbs, semicolons or contractions.

## Pull requests

- Use a Conventional Commits title, for example `fix: keep the slot after a timeout`.
- Describe the change, the reason, and the tests that you ran.
- One change per pull request.
- Report a security problem in private. Read [SECURITY.md](SECURITY.md).
