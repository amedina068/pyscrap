# Install pyscrap: instructions for an AI agent

Do these steps in order. Each pyscrap command takes `--json` and prints one object: `{"ok", "command", "schema", "data", "errors": [{"code", "message", "fix"}]}`. The exit codes are `0` (success), `1` (failed), `2` (bad input) and `3` (conflict).

## Rules

- Never set the owner password. Give the setup URL to the human.
- Show an API key to the human one time. Do not write it to a file or a log.
- Do not publish port 8080 to the internet. Keep the `127.0.0.1` bind.
- If a command fails, read `errors[].fix` and do that fix before you try again.

## Steps

1. Run `docker info`. If it fails, ask the human to install or start Docker.
2. Run `uname -m`. If the result is not `x86_64`, stop. The image is for `linux/amd64` only.
3. Start the container. If port 8080 is in use, use `-p 127.0.0.1:<free port>:8080` and that port in each URL.

   ```sh
   docker run -d --name pyscrap -p 127.0.0.1:8080:8080 -v pyscrap:/data --shm-size=1g --restart unless-stopped --memory 3g --pids-limit 1024 --tmpfs /tmp:size=512m ghcr.io/amedina068/pyscrap
   ```

4. Poll `curl -fsS http://127.0.0.1:8080/health` every 2 s, for 60 s at most. If it fails, follow the `Fix:` line in `docker logs pyscrap`.
5. Run `docker exec pyscrap pyscrap install --json`. If `data.status` is `needs_setup`, give `data.setup_url` to the human. The URL is valid for 1 hour. If you changed the host port in step 3, replace `:8080` in the URL with that port. Do not run `install` or `setup-url` again after you give the URL to the human. Each run makes a new setup URL, and the older setup URL stops working.
6. If `data.status` is `exists`, an owner exists. Tell the human to log in at `http://localhost:<host port>/login`.
7. Run `docker exec pyscrap pyscrap key:create --name <client name> --json`. The key is in `data.key`. If the human asks for limits, add `--quota N` or `--concurrency N`.
8. Send a test request. The answer must be `200`. A `401` means that the key is wrong.

   ```sh
   curl -sS -o /dev/null -w '%{http_code}\n' "http://127.0.0.1:8080/api/v1/?api_key=<key>&url=https://example.com&render_js=false"
   ```

9. Run `docker exec pyscrap pyscrap doctor --json`. It launches both browsers, so it can take 2 minutes. Each value in `data.checks` must be `ok`.
10. Report the setup URL (or "an owner exists"), the key name, the test result and the doctor result to the human.

For access from other hosts, point the human to "Run on a server" in [README.md](README.md). If the human lost the password, run `docker exec pyscrap pyscrap owner:reset --json` only after the human agrees.
