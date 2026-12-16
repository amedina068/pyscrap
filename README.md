# pyscrap

[![ci](https://github.com/amedina068/pyscrap/actions/workflows/ci.yml/badge.svg)](https://github.com/amedina068/pyscrap/actions/workflows/ci.yml)

A self-hosted scraper API that accepts the ScrapingBee HTML API contract, with an admin for keys, quotas and proxies. It has best-effort browser challenge handling: if a site shows the Cloudflare "Just a moment..." page, pyscrap tries to pass it in a browser.

```sh
docker run -d --name pyscrap --restart unless-stopped -p 127.0.0.1:8080:8080 -v pyscrap:/data --shm-size=1g --memory 3g --pids-limit 1024 --tmpfs /tmp:size=512m ghcr.io/amedina068/pyscrap
docker logs pyscrap 2>&1 | tail -2
#   ✓ pyscrap is ready (3.1s)
#   → Open http://localhost:8080/setup?token=... (valid for 1 hour, until you set a password)
```

Open the setup URL. Set a password of 12 to 1024 characters that is not only spaces. Then create an API key on the Keys page. Send a request with the key:

```sh
curl "http://localhost:8080/api/v1/?api_key=YOUR_API_KEY&url=https://example.com"
```

Chromium needs more than the default 64 MB of `/dev/shm`, so keep `--shm-size=1g`. The memory, process and `/tmp` limits fit one Chromium and one Camoufox at the default concurrency. If you raise `PYSCRAP_BROWSER_CONCURRENCY`, raise `--memory` too. The image is for `linux/amd64` only. If you lose the setup URL, run `docker exec pyscrap pyscrap setup-url`. While no owner exists, pyscrap makes a new setup URL at each start and for each `install`, `setup-url` or `owner:reset`. The new URL replaces the older one, so the older setup URL stops working. After the setup, log in at `http://localhost:8080/login`. To install with an AI agent, give it [INSTALL.md](INSTALL.md).

pyscrap is not affiliated with ScrapingBee. pyscrap is compatible with the ScrapingBee HTML API for the parameters in the [Supported params](#supported-params) table.

### With Docker Compose or the install script

- `install.sh` runs the image with the same options and prints the setup URL. Run `./install.sh --dry-run` to see the commands.
- `docker compose -f docker-compose.image.yml up -d` runs the published image. Set `PYSCRAP_VERSION=0.1.0` to pin a release.
- `docker compose up -d` builds the image from this checkout and runs it.

All three bind to `127.0.0.1:8080` and set the same limits as the quick start.

## Migrate from ScrapingBee

Change the base URL from `https://app.scrapingbee.com/api/v1/` to `http://localhost:8080/api/v1/`, and use a pyscrap key. The official Python SDK has no base URL argument, so set the attribute after you create the client:

```python
client = ScrapingBeeClient(api_key="YOUR_API_KEY")
client.HTML_API_URL = "http://localhost:8080/api/v1/"
```

## What pyscrap is

A client of the ScrapingBee HTML API changes only the base URL and the key. The code of the client does not change. pyscrap fetches a page with a Chrome TLS fingerprint, or in Chromium when `render_js` is on. If the page shows a Cloudflare challenge, pyscrap opens it in Camoufox and keeps the clearance cookie. This challenge handling is best effort. Some challenges do not finish.

| Tool | What it gives |
|---|---|
| pyscrap | The ScrapingBee HTML API contract, browser challenge handling, and an admin for keys, quotas and proxies |
| Firecrawl | Its own API |
| FlareSolverr, Byparr | Cloudflare challenge handling only |
| Browserless | Headless browsers with its own REST API |

## Supported params

| Param | v0.1 |
|---|---|
| `api_key`, `url`, `render_js`, `wait`, `wait_for`, `extract_rules`, `forward_headers`, `block_resources`, `timeout` | Supported |
| `premium_proxy`, `country_code` | Select from the proxy pool. No effect when the pool is empty. |
| `screenshot`, `screenshot_full_page`, `screenshot_selector`, `js_scenario`, `json_response`, `session_id`, `own_proxy`, `stealth_proxy`, `ai_query`, `ai_extract_rules` | 400 when the value is not empty, `0`, `false`, `no` or `off` |
| `cookies`, `device`, `window_width`, `window_height`, `block_ads`, `return_page_source`, `transparent_status_code`, `custom_google`, and any other param | Ignored. No error. |

- `wait` and `timeout` take ASCII digits only. pyscrap ignores a value with other characters or with more than 9 digits.
- A flag with no value or an empty value gets its default. A flag is false for `0`, `false`, `no` and `off`. Every other value counts as true, for example `render_js=maybe`.
- An ignored param has no effect, so the page can differ from the ScrapingBee page.
- `render_js` and `block_resources` are on by default, as in ScrapingBee.
- `forward_headers` sends the `Spb-` headers only to the scheme, host and port of `url`. pyscrap does not forward `Host`, `Content-Length`, the hop-by-hop headers, or `Proxy-*` headers. With `render_js=false`, a redirect hop to the same origin also gets the headers. With `render_js=true`, a redirect hop gets no forwarded header, also on the same host. With `render_js=true`, pyscrap sends each request to that origin with curl, so its TLS fingerprint is not the one of Chromium. When Camoufox opens a Cloudflare challenge, it sends no forwarded header, and `block_resources` has no effect.
- `wait` and `timeout` are in milliseconds. pyscrap uses a `wait` of 35000 at most.
- A `timeout` below 1000 is ignored, and the default timeout applies. This includes `0`, a negative value and a value that is not a number. pyscrap never waits longer than `PYSCRAP_TIMEOUT`.
- A target answer has the header `Spb-resolved-url`, the final URL after the redirects. The header `Spb-initial-status-code` gives the status of the first answer, for example `302` for a redirect.
- The key can also come in an `Authorization: Bearer <key>` header. The `api_key` param wins.

## Status codes

Each error of pyscrap has the JSON body `{"message": "<text>"}` and the header `Spb-cost: 0`.

| Status | Body or cause |
|---|---|
| The status of the target | The target answered. A 4xx or 5xx of the target passes through. |
| 400 | A missing `url`, `extract_rules` that is not valid JSON, an unsupported param, `the host <host> is not a public address`, `only http and https URLs are allowed: <url>`, `The URL has a backslash, a space or a control character. Percent-encode it`, another URL that is not valid (`The URL has no host`, a bad port or a bad host), `wait_for '<selector>' is not a valid selector`, or `No proxy matches premium_proxy=<v> country_code=<cc>` |
| 400 after the target answered | An extract rule failed, or `extract_rules needs a text response, and the target sent binary data`. The request counts as usage. |
| 401 | `Invalid api_key`, or `Monthly API calls limit reached: <quota>`. A 401 can mean that the key reached its quota. |
| 429 | `Too many concurrent requests` |
| 404, 405 | A path or a method under `/api/` that pyscrap does not have, for example `POST /api/v1/` |
| 500 | `The target did not answer in <n> s`, `The target could not be read: <reason>`, `The Cloudflare challenge did not finish`, or `Cannot decrypt this proxy. Add it again.` |

If the request went through a proxy from the pool, a timeout or a read error names the proxy, for example `The target did not answer in 5 s through the proxy <label>`.

## Admin pages

After the setup, open `http://localhost:8080/login` and log in with the owner password. The admin app has these pages:

- **Keys**: create an API key, see its use this month, and revoke it. pyscrap shows a new key one time only.
- **Playground**: run one scrape from the browser, with no API key. It takes the same params as `/api/v1/`. It does not count as usage, and the log shows the key `playground`. The page shows the status, the `Spb-` headers, the body (cut at 2 MB) and the same request as a `curl` command.
- **Proxies**: add, test, edit, turn on or off, and delete the proxies of the pool.
- **Log**: one row for each scrape that pyscrap started, newest first, 50 rows for each page. You can filter by key, by host and by errors only (status 400 or more). The log keeps each row for the days in `PYSCRAP_LOG_RETENTION_DAYS` (14 by default).

"Log out on all devices" ends all the sessions of the owner. If you forget the password, read the [CLI](#cli) section.

## API keys and quotas

Create keys on the Keys page or with `pyscrap key:create --name <name> [--quota N] [--concurrency N]`. pyscrap stores only a hash of each key. A key can have a monthly quota (UTC months) and a limit of requests in flight (`max_concurrency`).

Usage counts only a request that the target answered, with any status. A key with a quota reserves one request before the fetch. If the target does not answer, pyscrap gives the request back. Thus parallel requests cannot go past the quota. A request in flight shows in the usage.

You can also set keys in the environment: `PYSCRAP_API_KEYS='["<a long random key>"]'`. Env keys have no quota and no concurrency limit. pyscrap does not hash env keys, so anyone who can read the environment can read them. Use long random values.

## Proxy pool

Add proxies on the Proxies page, with a country and a premium flag. pyscrap encrypts each proxy URL with a key in `/data/.secrets`.

- With no enabled proxy, pyscrap fetches direct. `premium_proxy` and `country_code` have no effect.
- With enabled proxies, `premium_proxy=true` selects a premium proxy, else a standard proxy. `country_code` selects the country. pyscrap uses the matches in turn.
- If no proxy matches, pyscrap returns 400. It never falls back to a direct fetch, because that shows the IP of your server.

A proxy URL must start with `http://` or `https://`. A user name needs a password of 8 or more characters. The URL must not have a path, a query, or a fragment. SOCKS proxies are not supported. `own_proxy` is not supported, so add your proxy to the pool.

pyscrap checks that the target name resolves to a public address. Without a proxy, a filter in pyscrap connects the browsers only to the checked address. A proxy from the pool replaces this filter, and the proxy resolves the name again. Thus split-horizon DNS and DNS rebinding are not covered through a proxy. A proxy inside a private network voids the guard for the names that it resolves. Add only proxies that you trust and that cannot reach your private network.

Without a proxy, the filter also closes a browser response after 50 MB. A request through a proxy from the pool does not go through the filter, so this byte cap does not apply. The 50 MB cap on the page HTML and the memory limit of the container still apply.

## Run on a server

The quick start binds to `127.0.0.1`. Do not publish port 8080 to the internet, because a stranger can open `/setup` before you.

1. Find the address of your reverse proxy, as the container sees it. For a proxy on the same host, this is usually the Docker gateway, for example `172.17.0.1`.
2. Start the container with the quick start command plus `-e FORWARDED_ALLOW_IPS=<that address>`. Keep `--shm-size=1g`.
3. Add `-e PYSCRAP_ALLOWED_HOSTS=<your domain>`, for example `scrape.example.com`. Without it, login and setup return 421.
4. Put an HTTPS reverse proxy (Caddy or nginx) in front of `127.0.0.1:8080`.
5. Open the setup URL with your HTTPS host in place of `http://localhost:8080`.
6. To stop the container, use `docker stop -t 30 pyscrap`. pyscrap needs up to 15 s to finish the open requests and write the log.

For nginx, use a server block like this one:

```nginx
server {
    listen 443 ssl;
    server_name scrape.example.com;
    # Add your ssl_certificate and ssl_certificate_key lines here.

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 150s;
    }
}
```

- `Host $host` is necessary. The admin app compares the Origin with the Host. Without this line, setup and login return 403.
- `proxy_read_timeout 150s` is longer than the 140 s scrape timeout. The nginx default of 60 s ends long scrapes with a 504.

For Caddy, `reverse_proxy 127.0.0.1:8080` in your site block is sufficient. Caddy passes the original Host and the forwarded headers, and it has no read timeout by default.

By default, pyscrap trusts no proxy headers. If you run pyscrap from source behind a reverse proxy on the same host, set `FORWARDED_ALLOW_IPS=127.0.0.1`.

Without `FORWARDED_ALLOW_IPS`, all clients have the IP of the reverse proxy. Then 5 failed logins from anyone lock out the owner for up to 15 minutes. Also, the session cookie loses the `Secure` flag, because pyscrap sees HTTP.

Do not set `FORWARDED_ALLOW_IPS=*`. With `*`, any client can send a false `X-Forwarded-For` header and get around the login limit.

## Settings

| Variable | Default | Effect |
|---|---|---|
| `PYSCRAP_API_KEYS` | `[]` | Env keys as a JSON list |
| `PYSCRAP_HOST`, `PYSCRAP_PORT` | `0.0.0.0`, `8080` in the image | The bind address |
| `PYSCRAP_DATA_DIR` | `/data` in the image | The database and the secrets |
| `PYSCRAP_TIMEOUT` | `140` | The default target timeout in seconds |
| `PYSCRAP_BROWSER_CONCURRENCY` | `3` | Chromium pages at one time |
| `PYSCRAP_STEALTH_CONCURRENCY` | `2` | Camoufox pages at one time |
| `PYSCRAP_HTTP_CONCURRENCY` | `16` | Plain HTTP requests at one time |
| `PYSCRAP_PER_HOST_INTERVAL` | `0.5` | The minimum seconds between two requests to one host |
| `PYSCRAP_LOG_RETENTION_DAYS` | `14` | The days that the request log keeps a row |
| `PYSCRAP_PROXY_CHECK_URL` | `https://api.ipify.org?format=json` | The URL of the proxy test |
| `PYSCRAP_CHROMIUM_PATH` | empty (the Playwright Chromium) | Another Chromium binary |
| `FORWARDED_ALLOW_IPS` | empty (trust no proxy) | The reverse proxies that pyscrap trusts |
| `PYSCRAP_ALLOWED_HOSTS` | empty (only IP addresses and `localhost`) | The host names that the admin app accepts, comma-separated. The case and the port have no effect. If you open pyscrap with a host name (a reverse proxy with a domain, or a tailnet name), add the name here. Without it, login, setup and each admin change return 421. This rule blocks DNS-rebinding pages. |

`PYSCRAP_ALLOW_PRIVATE` is for the tests only. It turns off the guard against private targets. Never set it on an instance.

## CLI

Run each command in the container with `docker exec pyscrap pyscrap <command>`. With `--json`, a command prints one JSON object on stdout. The exit codes are `0` (success), `1` (failed), `2` (bad input) and `3` (conflict).

`serve` (the default), `install`, `status`, `doctor [--fix]`, `setup-url`, `owner:reset`, `key:create`, `key:list`, `key:revoke <id or prefix>`.

- `install` prints a new setup URL while no owner exists. When an owner exists, it prints the login URL.
- `key:create` needs a name of 1 to 100 characters. `--quota` and `--concurrency` take a whole number of 1 or more.
- `key:revoke` takes the id or the 8-character prefix that `key:list` shows. It refuses a full key with the error code `full_key`, and revokes nothing.

If you forget the password, run `docker exec pyscrap pyscrap owner:reset`. It removes the owner, ends all sessions, and prints a new setup URL. The keys and the proxies stay.

## Upgrade

Back up the volume first. Add the same `-e` options that you used before. If you open pyscrap with a host name, add `-e PYSCRAP_ALLOWED_HOSTS=<that name>`. Without it, version 0.1.0 refuses login and setup with 421. pyscrap migrates the database when it starts, and an older version refuses a newer database.

Each release has an image tag with its version, for example `ghcr.io/amedina068/pyscrap:0.1.0`. To pin a release, use that tag in place of the image name below.

```sh
docker pull ghcr.io/amedina068/pyscrap
docker stop -t 30 pyscrap && docker rm pyscrap
docker run -d --name pyscrap --restart unless-stopped -p 127.0.0.1:8080:8080 -v pyscrap:/data --shm-size=1g --memory 3g --pids-limit 1024 --tmpfs /tmp:size=512m ghcr.io/amedina068/pyscrap
```

To roll back, stop and remove the container. Restore the backup of the volume (read [Backup](#backup)). Then run the command above with the tag of the older version. Without the backup, the older version refuses the migrated database.

## Backup

The volume holds the database and `/data/.secrets`. Back up both. Without `/data/.secrets`, pyscrap cannot decrypt the proxies, and you must add them again.

```sh
docker stop -t 30 pyscrap
docker run --rm -v pyscrap:/data -v "$PWD":/backup alpine tar czf /backup/pyscrap.tgz -C /data .
docker start pyscrap
```

To restore the backup, stop the container. Then replace the files of the volume with the files of the backup:

```sh
docker run --rm -v pyscrap:/data -v "$PWD":/backup alpine sh -c 'find /data -mindepth 1 -delete && tar xzf /backup/pyscrap.tgz -C /data'
```

## Run from source

Read [CONTRIBUTING.md](CONTRIBUTING.md). In short: `uv sync`, `uv run playwright install chromium`, `uv run camoufox fetch`, `(cd web && npm ci && npm run build)`, then `uv run pyscrap serve`.

## Responsible use

Use pyscrap for your own sites and for data that you have permission to access. Obey the terms of each target site and its `robots.txt`. pyscrap comes with no warranty. The maintainer does not handle abuse reports about the use of pyscrap by other people.

## License

pyscrap is licensed under the [AGPL-3.0](LICENSE). If you change pyscrap and let other people use it over a network, you must offer them the changed source. A program that only sends requests to the pyscrap API does not become AGPL.
