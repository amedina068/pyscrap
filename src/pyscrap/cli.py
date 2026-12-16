"""The pyscrap command line. `pyscrap` with no subcommand runs `serve`.

With --json, a command prints one JSON object on stdout. Messages go to stderr.
Exit codes: 0 success or no change, 1 a check or action failed, 2 bad input, 3 conflict.
"""

import argparse
import asyncio
import errno
import json
import os
import re
import socket
import sqlite3
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import NoReturn

import uvicorn
from pydantic import ValidationError
from pydantic_settings import SettingsError

from . import clock, db, keyfile, keys, owner
from .config import Settings, settings


class BadInput(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise BadInput(message)


def _whole_number(value: str) -> int:
    """Read an int. keys.create checks the range."""
    try:
        return int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"Use a whole number, not {value!r}.") from None


SETTINGS_HELP = "Settings come from PYSCRAP_* environment variables. See README.md, Settings."
EXIT_CODES = "Exit codes: 0 success, 1 failed, 2 bad input, 3 conflict."


def _parser() -> argparse.ArgumentParser:
    common = _Parser(add_help=False)
    common.add_argument("--json", action="store_true", help="print one JSON object on stdout")
    parser = _Parser(prog="pyscrap", epilog=f"{SETTINGS_HELP} {EXIT_CODES}")
    commands = parser.add_subparsers(dest="command")

    def add(name: str, summary: str) -> argparse.ArgumentParser:
        return commands.add_parser(
            name, parents=[common], help=summary, description=summary, epilog=SETTINGS_HELP
        )

    add("serve", "run the API server (the default)")
    add("status", "show the state of this install")
    doctor = add("doctor", "check this install")
    doctor.add_argument("--fix", action="store_true", help="create the data dir and secrets")
    create = add("key:create", "create an API key")
    create.add_argument("--name", required=True, help="a label for the key, 1 to 100 characters")
    create.add_argument("--quota", type=_whole_number, help="requests in one UTC month")
    create.add_argument("--concurrency", type=_whole_number, help="requests in flight at one time")
    add("key:list", "list the API keys")
    revoke = add("key:revoke", "revoke an API key")
    revoke.add_argument("ref", help="the id or the 8-character prefix of the key")
    add("setup-url", "print a new setup URL")
    add("install", "prepare this install for an owner")
    add("owner:reset", "remove the owner, end the sessions")
    return parser


def parse(argv: list[str]) -> argparse.Namespace:
    args = _parser().parse_args(argv)
    args.command = args.command or "serve"
    args.json = getattr(args, "json", False)
    return args


def error(code: str, message: str, fix: str = "") -> dict[str, str]:
    return {"code": code, "message": message, "fix": fix}


def emit(
    command: str,
    data: Mapping[str, object],
    errors: list[dict[str, str]],
    code: int = 1,
    text: str = "",
    *,
    as_json: bool,
) -> int:
    """Print the result. Return 0 with no errors, else the given exit code."""
    if as_json:
        envelope = {"ok": not errors, "command": command, "schema": 1}
        print(json.dumps({**envelope, "data": data, "errors": errors}))
    elif text:
        print(text)
    for item in errors:
        print(f"✗ {item['message']}", file=sys.stderr)
        if item["fix"]:
            print(f"  Fix: {item['fix']}", file=sys.stderr)
    return code if errors else 0


def write_problem(data_dir: Path) -> dict[str, str] | None:
    """Test a write in the data dir, or in its nearest parent when the data dir is missing."""
    folder = next(path for path in (data_dir, *data_dir.parents) if path.exists())
    try:
        with tempfile.TemporaryFile(dir=folder):
            return None
    except OSError as exc:
        uid = os.getuid()
        fix = f"Give user {uid} write access, for example: sudo chown -R {uid} {folder}"
        if folder != data_dir:
            # Create only the data dir. A chown of the parent can change /home/<user> or /.
            fix = f"Create the data dir for user {uid}: sudo install -d -m 700 -o {uid} {data_dir}"
        if exc.errno == errno.EROFS:
            fix = f"Mount {folder} read-write."
        return error(
            "data_dir_not_writable", f"pyscrap cannot write to {folder}: {exc.strerror}.", fix
        )


class _ReadyServer(uvicorn.Server):
    started_at = 0.0
    failed = False

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets)
        database = db.Database(settings().db_path)
        try:
            url = await database.write(new_setup_url)
        except (OSError, sqlite3.Error) as exc:
            print(f"✗ pyscrap cannot write the setup token: {exc}", file=sys.stderr)
            self.should_exit = self.failed = True
            return
        finally:
            database.close()
        print(f"✓ pyscrap is ready ({time.monotonic() - self.started_at:.1f}s)", file=sys.stderr)
        # The setup line is the last startup line. No other line prints the token.
        if url:
            print(owner.setup_line(url), file=sys.stderr)


def boot_problem(config: Settings) -> dict[str, str] | None:
    """Run the boot steps of serve. Return the first problem, or None."""
    from .app import boot

    with suppress(OSError):
        config.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    if problem := write_problem(config.data_dir):
        return problem
    try:
        boot(config)
    except (db.SchemaTooNewError, keyfile.KeyFileError) as exc:
        return error("boot_failed", str(exc))  # The message holds the fix.
    except sqlite3.Error as exc:
        fix = "Run pyscrap doctor to check the data dir and the database."
        return error("boot_failed", str(exc), fix)
    except OSError as exc:
        uid = os.getuid()
        fix = f"Give user {uid} access, for example: sudo chown -R {uid} {config.data_dir}"
        return error("boot_failed", str(exc), fix)
    return None


# An env key on a 0.0.0.0 bind needs this length, or serve prints a warning.
MIN_PUBLIC_KEY_LEN = 24


def serve(args: argparse.Namespace) -> int:
    import logging

    started_at = time.monotonic()
    config = settings()
    if problem := boot_problem(config):
        return emit("serve", {}, [problem], as_json=args.json)
    # A warning, not a refusal, because an existing caller can use a short key.
    weak = [f"env:{n}" for n, key in enumerate(config.api_keys, 1) if len(key) < MIN_PUBLIC_KEY_LEN]
    if config.host == "0.0.0.0" and weak:  # noqa: S104 (a compare, not a bind)
        print(
            "! pyscrap listens on 0.0.0.0, and these env keys have fewer than"
            f" {MIN_PUBLIC_KEY_LEN} chars: {', '.join(weak)}. Use longer keys.",
            file=sys.stderr,
        )

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # The access log is off because the query string holds the api_key.
    # pyscrap.scrape logs one line per request without the key.
    server = _ReadyServer(
        uvicorn.Config(
            "pyscrap.app:app",
            host=config.host,
            port=config.port,
            log_level="info",
            access_log=False,
            timeout_graceful_shutdown=15,
            # uvicorn trusts loopback by default. Then a local client can change its IP
            # with X-Forwarded-For on each try and get around the login limiter.
            forwarded_allow_ips=config.forwarded_allow_ips,
        )
    )
    server.started_at = started_at
    # uvicorn shuts down on Ctrl+C, then raises the signal again. uvicorn.run catches it too.
    with suppress(KeyboardInterrupt):
        server.run()
    return 1 if server.failed else 0


def read_db(path: Path) -> dict[str, int | bool]:
    """Read the counts. Open the file read-write, so that a missing file is an error."""
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=rw", uri=True)
    try:

        def one(sql: str) -> int:
            value: int = conn.execute(sql).fetchone()[0]
            return value

        return {
            "schema_version": one("PRAGMA user_version"),
            "owner_exists": bool(one("SELECT count(*) FROM owner")),
            "key_count": one("SELECT count(*) FROM api_keys WHERE revoked_at IS NULL"),
            "proxy_count": one("SELECT count(*) FROM proxies"),
        }
    finally:
        conn.close()


def db_problem(path: Path) -> tuple[dict[str, int | bool], dict[str, str] | None]:
    try:
        return read_db(path), None
    except sqlite3.Error as exc:
        fix = "Run pyscrap serve one time. It creates the database."
        return {}, error("database", f"pyscrap cannot read {path}: {exc}.", fix)


async def _playwright_chromium() -> str:
    # The sync API prints a pending-task warning when it stops at once.
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        return pw.chromium.executable_path


def chromium_present(config: Settings) -> bool:
    return Path(config.chromium_path or asyncio.run(_playwright_chromium())).exists()


def camoufox_present() -> bool:
    from camoufox.multiversion import get_active_path

    return get_active_path() is not None


def status(args: argparse.Namespace) -> int:
    config = settings()
    counts, problem = db_problem(config.db_path)
    browsers = {"chromium": chromium_present(config), "camoufox": camoufox_present()}
    data: dict[str, object] = {"version": version("pyscrap"), "data_dir": str(config.data_dir)}
    data |= {"database_ok": problem is None, **counts, "browsers": browsers}
    lines = [f"{name}: {value}" for name, value in data.items() if name != "browsers"]
    lines += [f"{name}: {'ready' if ok else 'not installed'}" for name, ok in browsers.items()]
    return emit(
        "status", data, [problem] if problem else [], text="\n".join(lines), as_json=args.json
    )


async def _launch_chromium(config: Settings) -> None:
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        await (await pw.chromium.launch(executable_path=config.chromium_path or None)).close()


async def _launch_camoufox(_config: Settings) -> None:
    # Check first. AsyncCamoufox downloads the browser when it is missing.
    if not camoufox_present():
        raise RuntimeError("Camoufox is not installed")
    from camoufox.async_api import AsyncCamoufox

    # camoufox ships no type hints.
    async with AsyncCamoufox(headless=True, i_know_what_im_doing=True):  # type: ignore[no-untyped-call]
        pass


LAUNCHERS = {
    "chromium": (_launch_chromium, "uv run playwright install chromium"),
    "camoufox": (_launch_camoufox, "uv run camoufox fetch"),
}


def launch_problem(name: str, config: Settings) -> dict[str, str] | None:
    launch, fix = LAUNCHERS[name]
    if name == "chromium" and config.chromium_path:
        fix = f"Set PYSCRAP_CHROMIUM_PATH={config.chromium_path} to a Chromium binary, or unset it."
    try:
        asyncio.run(asyncio.wait_for(launch(config), 60))
    except Exception as exc:  # noqa: BLE001 (doctor reports each launch failure as a check)
        reason = (str(exc) or type(exc).__name__).splitlines()[0]
        return error(name, f"{name} did not launch: {reason}", fix)
    return None


# A clock before the first release of pyscrap is wrong.
EARLIEST = datetime(2026, 1, 1, tzinfo=UTC)
SET_TIME = "Set the system time, for example: sudo timedatectl set-ntp true"


def doctor(args: argparse.Namespace) -> int:
    config = settings()
    errors: list[dict[str, str]] = []
    if args.fix:
        try:
            config.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            keyfile.load_secret_key(config.data_dir)
        except (OSError, keyfile.KeyFileError) as exc:
            fix = "Correct the cause in the message, then run pyscrap doctor --fix again."
            errors.append(error("fix_failed", str(exc), fix))
    missing = error("data_dir", f"{config.data_dir} does not exist.", "Run pyscrap doctor --fix.")
    late = error("clock", f"The system clock shows {clock.iso(clock.now())}.", SET_TIME)
    found = {
        "data_dir": None if config.data_dir.is_dir() else missing,
        "write_access": write_problem(config.data_dir),
        **{name: launch_problem(name, config) for name in LAUNCHERS},
        "database": db_problem(config.db_path)[1],
        "clock": None if clock.now() >= EARLIEST else late,
    }
    errors += [problem for problem in found.values() if problem]
    checks = {name: "fail" if problem else "ok" for name, problem in found.items()}
    text = "\n".join(f"{result:4} {name}" for name, result in checks.items())
    return emit("doctor", {"checks": checks}, errors, text=text, as_json=args.json)


class BootFailed(Exception):
    """A boot step failed. `problem` is the error to print."""

    def __init__(self, problem: dict[str, str]) -> None:
        super().__init__(problem["message"])
        self.problem = problem


def in_db[T](fn: Callable[[sqlite3.Connection], T]) -> T:
    """Boot, then run fn(conn) in one BEGIN IMMEDIATE transaction.

    Raise BootFailed when a boot step fails.
    """
    if problem := boot_problem(settings()):
        raise BootFailed(problem)
    database = db.Database(settings().db_path)
    try:
        return asyncio.run(database.write(fn))
    finally:
        database.close()


FLAGS = {"monthly_quota": "--quota", "max_concurrency": "--concurrency"}


def _input_problem(exc: keys.KeyInputError) -> dict[str, str]:
    """Put the keys.create text in terminal words. The web form text says "leave it empty"."""
    if exc.field not in FLAGS:
        fix = "Use a name such as crawler: pyscrap key:create --name crawler"
        return error("bad_input", f"--name: {exc}", fix)
    flag = FLAGS[exc.field]
    message = f"{flag} must be a whole number from 1 to {keys.MAX_INT}."
    return error("bad_input", message, f"Use a whole number above 0, or leave out {flag}.")


def key_create(args: argparse.Namespace) -> int:
    try:
        key = in_db(lambda conn: keys.create(conn, args.name, args.quota, args.concurrency))
    except keys.KeyInputError as exc:
        return emit(args.command, {}, [_input_problem(exc)], 2, as_json=args.json)
    except BootFailed as exc:
        return emit(args.command, {}, [exc.problem], as_json=args.json)
    print("Copy the key now. pyscrap shows it only one time.", file=sys.stderr)
    return emit(args.command, key, [], text=key["key"], as_json=args.json)


def _one_line(name: str) -> str:
    """Escape each control or invisible character. An old name can hold one."""
    return "".join(f"\\u{ord(char):04x}" if keys.hidden(char) else char for char in name)


def key_list(args: argparse.Namespace) -> int:
    try:
        found = in_db(keys.list_keys)
    except BootFailed as exc:
        return emit(args.command, {"keys": []}, [exc.problem], as_json=args.json)
    rows = [
        f"{k['id']} {k['prefix']} {_one_line(k['name'])} revoked={k['revoked_at'] or 'no'}"
        for k in found
    ]
    return emit(args.command, {"keys": found}, [], text="\n".join(rows), as_json=args.json)


def key_revoke(args: argparse.Namespace) -> int:
    see = "Run pyscrap key:list to see the ids and prefixes."
    if args.ref.startswith("psk_") and len(args.ref) > 8:
        # Only 8 chars, so that the full key does not go to a log or a terminal history.
        fix = f"Use its id or its 8-character prefix: {args.ref[:8]}."
        return emit(
            args.command, {}, [error("full_key", "This is a full key.", fix)], 2, as_json=args.json
        )
    try:
        key = in_db(lambda conn: keys.revoke(conn, args.ref))
    except keys.UnknownKey:
        problem = error("unknown_key", f"No key has the id or prefix {args.ref[:8]}.", see)
        return emit(args.command, {}, [problem], 2, as_json=args.json)
    except keys.AmbiguousKey:
        message = f"More than one key has the prefix {args.ref}. Revoke the key by its id."
        return emit(args.command, {}, [error("ambiguous_key", message, see)], 2, as_json=args.json)
    except BootFailed as exc:
        return emit(args.command, {}, [exc.problem], as_json=args.json)
    if key["revoked_at"]:
        message = f"Key {key['id']} was already revoked at {key['revoked_at']}."
        fix = "No action is necessary. The key stays revoked."
        return emit(
            args.command, key, [error("already_revoked", message, fix)], 3, as_json=args.json
        )
    text = f"Revoked key {key['id']} ({_one_line(key['name'])})."
    return emit(args.command, key, [], text=text, as_json=args.json)


def new_setup_url(conn: sqlite3.Connection) -> str | None:
    """Write a new setup token while no owner exists. Return its URL, or None."""
    if owner.exists(conn):
        return None
    return owner.setup_url(settings(), owner.new_token(settings().data_dir))


def setup_url(args: argparse.Namespace) -> int:
    try:
        url = in_db(new_setup_url)
    except BootFailed as exc:
        return emit(args.command, {}, [exc.problem], as_json=args.json)
    if url is None:
        fix = "Run pyscrap owner:reset to remove the owner."
        problem = error("owner_exists", "This instance already has an owner.", fix)
        return emit(args.command, {}, [problem], 3, as_json=args.json)
    return emit(args.command, {"setup_url": url}, [], text=url, as_json=args.json)


def install(args: argparse.Namespace) -> int:
    """Boot the data dir. Without an owner, print a new setup URL. Running it again is safe."""
    try:
        url = in_db(new_setup_url)
    except BootFailed as exc:
        return emit(args.command, {}, [exc.problem], as_json=args.json)
    if url is None:
        # The same host and port as the setup URL.
        login = owner.setup_url(settings(), "").removesuffix("/setup?token=") + "/login"
        text = f"An owner exists. Log in at {login}."
        return emit(args.command, {"status": "exists"}, [], text=text, as_json=args.json)
    data = {"status": "needs_setup", "setup_url": url}
    return emit(args.command, data, [], text=owner.setup_line(url), as_json=args.json)


def owner_reset(args: argparse.Namespace) -> int:
    def reset(conn: sqlite3.Connection) -> str:
        owner.reset(conn)
        return owner.setup_url(settings(), owner.new_token(settings().data_dir))

    try:
        url = in_db(reset)
    except BootFailed as exc:
        return emit(args.command, {}, [exc.problem], as_json=args.json)
    return emit(args.command, {"setup_url": url}, [], text=owner.setup_line(url), as_json=args.json)


COMMANDS = {
    "serve": serve,
    "status": status,
    "doctor": doctor,
    "key:create": key_create,
    "key:list": key_list,
    "key:revoke": key_revoke,
    "setup-url": setup_url,
    "install": install,
    "owner:reset": owner_reset,
}


def setting_problems(exc: ValidationError | SettingsError) -> list[dict[str, str]]:
    """Name the variable of each bad setting. Do not show the value, because it can be a key."""
    fix = "See the Settings table in README.md."
    if isinstance(exc, SettingsError):
        # pydantic-settings parses only the list settings as JSON.
        field = re.search(r'field "(\w+)"', str(exc))
        name = f"PYSCRAP_{field[1].upper()}" if field else "A PYSCRAP_ variable"
        return [error("bad_setting", f'{name}: Use a JSON list, for example ["<key>"].', fix)]
    return [
        error("bad_setting", f"PYSCRAP_{str(item['loc'][0]).upper()}: {item['msg']}.", fix)
        for item in exc.errors()
    ]


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        args = parse(argv)
    except BadInput as exc:
        command = next((arg for arg in argv if arg in COMMANDS), "")
        fix = f"Run pyscrap {command} --help." if command else "Run pyscrap --help."
        return emit(command, {}, [error("bad_input", str(exc), fix)], 2, as_json="--json" in argv)
    try:
        settings()
    except (ValidationError, SettingsError) as exc:
        return emit(args.command, {}, setting_problems(exc), 2, as_json=args.json)
    return COMMANDS[args.command](args)
