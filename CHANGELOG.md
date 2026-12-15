# Changelog

All notable changes to this project are in this file. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-12-14

### Added

- **Scrape API** at `/api/v1/` with the ScrapingBee HTML API contract for the params in the README table. Only the params in the README 400 row return 400. Other params are ignored.
- **API keys** in SQLite, with an optional monthly quota and an optional limit of requests in flight.
- **Request log** with one row for each scrape and a retention setting.
- **Proxy pool** with a country, a premium flag, a connection test and URLs encrypted at rest.
- **Admin app** with setup, login, keys, playground, proxies and the request log.
- **CLI** with `--json`: `serve`, `install`, `status`, `doctor`, `setup-url`, `owner:reset`, `key:create`, `key:list` and `key:revoke`.
- **Image** for `linux/amd64` with Chromium and Camoufox, one `/data` volume and port 8080.
- **SSRF filter** for all browser traffic, and `Content-Security-Policy: sandbox` on the scrape responses.

### Security

- `forward_headers` with `render_js=true` no longer sends the headers to a redirect host. pyscrap no longer forwards routing or framing headers.
- Admin writes now refuse a Host that is not an IP address, `localhost` or a name in the new `PYSCRAP_ALLOWED_HOSTS` (421). Installs reached by a host name must set it. The login lockout 429 now sends `Retry-After`.
- The scrape API refuses a URL with a backslash, a space or a control character, and a URL with no host or a bad port, before the fetch (400).

### Upgrade

- The default port is now 8080. To keep an old port, set `PYSCRAP_PORT`.
- `PYSCRAP_CHROMIUM_PATH` is now empty by default, which means the Playwright Chromium. To keep a system Chromium, set the path.
- Env keys in `PYSCRAP_API_KEYS` keep working, with no quota.
- `PYSCRAP_DATA_DIR` holds the new database. Its default is `./data`, relative to the working directory. For a source install, set an absolute path.
- A source install that uses the default Chromium must run `uv run playwright install chromium` one time.
- If you open pyscrap with a host name, for example behind a reverse proxy with a domain, set `PYSCRAP_ALLOWED_HOSTS` to that name. Without it, login and setup return 421.
- A `timeout` below 1000 ms is now ignored, and the default timeout applies.

[Unreleased]: https://github.com/amedina068/pyscrap/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/amedina068/pyscrap/releases/tag/v0.1.0
