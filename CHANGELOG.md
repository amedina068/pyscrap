# Changelog

All notable changes to this project are in this file. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.1] - 2026-12-24

### Security

- `extract_rules` refuses an XPath that uses the EXSLT `re:` or `set:` functions, with 400. Before, a crafted regex in an XPath used the CPU for minutes and stopped the server. Upgrade if you give API keys to other people.

## [0.1.0] - 2026-12-16

### Added

- **Scrape API** at `/api/v1/` with the ScrapingBee HTML API contract for the params in the README table. Only the params in the README 400 row return 400. Other params are ignored.
- **API keys** in SQLite, with an optional monthly quota and an optional limit of requests in flight.
- **Request log** with one row for each scrape and a retention setting.
- **Proxy pool** with a country, a premium flag, a connection test and URLs encrypted at rest.
- **Admin app** with setup, login, keys, playground, proxies and the request log.
- **CLI** with `--json`: `serve`, `install`, `status`, `doctor`, `setup-url`, `owner:reset`, `key:create`, `key:list` and `key:revoke`.
- **Image** for `linux/amd64` with Chromium and Camoufox, one `/data` volume and port 8080.
- **SSRF filter** for all browser traffic, and `Content-Security-Policy: sandbox` on the scrape responses.
- **CI gate** in `scripts/ci-local.sh`: ruff with an extended rule set, mypy in strict mode, a branch coverage floor of 91 percent, `npm audit`, and admin API types that come from the server schema.

### Security

- `forward_headers` with `render_js=true` no longer sends the headers to a redirect host. pyscrap no longer forwards routing or framing headers.
- Admin writes now refuse a Host that is not an IP address, `localhost` or a name in the new `PYSCRAP_ALLOWED_HOSTS` (421). Installs reached by a host name must set it. The login lockout 429 now sends `Retry-After`.
- The scrape API refuses a URL with a backslash, a space or a control character, and a URL with no host or a bad port, before the fetch (400).
- Each fetch path stops at 50 MB: the plain HTTP path, the egress proxy of the browsers, and the page that Chromium or Camoufox returns. A request through a pool proxy skips the egress byte cap, but the page cap and the container memory limit still apply.
- `extract_rules` runs outside the event loop, and the request ends at its deadline. A slow XPath no longer stops the server.
- Each wait of a request ends at its deadline: the turn of the host, the HTTP, browser and stealth slots, the challenge lock and the DNS check.
- An admin API body over 64 KB gets 413 (4 MB for the playground). The setup token has a limit of 128 characters.
- The owner password hash uses scrypt with N=2^17. A good login replaces an older hash.
- A key with a quota reserves one request before the fetch, so parallel requests cannot go past the quota.
- The kept Cloudflare cookies go only to their own domain.
- An error text names a pool proxy by its label, not by its host and port.
- The compose files and `install.sh` give the container a 3 GB memory limit, a 1024 process limit and a 512 MB tmpfs on `/tmp`. The image build checks the Camoufox build and its sha256.

### Upgrade

- The default port is now 8080. To keep an old port, set `PYSCRAP_PORT`.
- `PYSCRAP_CHROMIUM_PATH` is now empty by default, which means the Playwright Chromium. To keep a system Chromium, set the path.
- Env keys in `PYSCRAP_API_KEYS` keep working, with no quota.
- `PYSCRAP_DATA_DIR` holds the new database. Its default is `./data`, relative to the working directory. For a source install, set an absolute path.
- A source install that uses the default Chromium must run `uv run playwright install chromium` one time.
- If you open pyscrap with a host name, for example behind a reverse proxy with a domain, set `PYSCRAP_ALLOWED_HOSTS` to that name. Without it, login and setup return 421.
- A `timeout` below 1000 ms is now ignored, and the default timeout applies.
- pyscrap refuses a setting out of range when it starts, and prints the variable with a fix (exit 2). Examples are a concurrency below 1, a port above 65535 and a timeout of 0.
- `wait` and `timeout` take ASCII digits only. pyscrap ignores a value with other characters or with more than 9 digits.

[Unreleased]: https://github.com/amedina068/pyscrap/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/amedina068/pyscrap/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/amedina068/pyscrap/releases/tag/v0.1.0
