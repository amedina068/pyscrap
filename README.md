# pyscrap

pyscrap is a self-hosted scraper API. It accepts the ScrapingBee HTML API contract. A client of that API changes only the base URL and the key.

pyscrap is not affiliated with ScrapingBee.

> **Status:** work in progress toward v0.1. The install steps, the supported parameters, and the admin app come in later commits.

## Run from source

1. Install the dependencies: `uv sync`.
2. Install Camoufox: `uv run camoufox fetch`.
3. Install Chromium. The default path is `/usr/bin/chromium`. To use another binary, set `PYSCRAP_CHROMIUM_PATH`.
4. Put at least one key in `.env`: `PYSCRAP_API_KEYS=["<a long random key>"]`.
5. Start the service: `uv run pyscrap`.
6. Send a request: `curl "http://127.0.0.1:8790/api/v1/?api_key=<key>&url=https://example.com&render_js=false"`.

## Tests

Run `uv run pytest`.

## License

AGPL-3.0. See [LICENSE](LICENSE).
