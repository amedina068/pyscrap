"""The pyscrap command line. `pyscrap` with no subcommand runs `serve`.

With --json, a command prints one JSON object on stdout. Messages go to stderr.
Exit codes: 0 success or no change, 1 a check or action failed, 2 bad input, 3 conflict.
"""

import argparse
import json
import os
import sys
import tempfile
import time
from contextlib import suppress
from pathlib import Path

import uvicorn

from . import db, keyfile
from .config import settings


class BadInput(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):
        raise BadInput(message)


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print one JSON object on stdout")
    parser = _Parser(prog="pyscrap")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("serve", parents=[common], help="run the API server (the default)")
    return parser


def parse(argv: list[str]) -> argparse.Namespace:
    args = _parser().parse_args(argv)
    args.command = args.command or "serve"
    args.json = getattr(args, "json", False)
    return args


def error(code: str, message: str, fix: str = "") -> dict[str, str]:
    return {"code": code, "message": message, "fix": fix}


def emit(command: str, as_json: bool, data: dict, errors: list[dict], code: int = 1) -> int:
    """Print the result. Return 0 with no errors, else the given exit code."""
    if as_json:
        envelope = {"ok": not errors, "command": command, "schema": 1}
        print(json.dumps({**envelope, "data": data, "errors": errors}))
    for item in errors:
        print(f"✗ {item['message']}", file=sys.stderr)
        if item["fix"]:
            print(f"  Fix: {item['fix']}", file=sys.stderr)
    return code if errors else 0


def write_problem(data_dir: Path) -> dict[str, str] | None:
    try:
        with tempfile.TemporaryFile(dir=data_dir):
            return None
    except OSError as exc:
        uid = os.getuid()
        return error(
            "data_dir_not_writable",
            f"pyscrap cannot write to {data_dir}: {exc.strerror}.",
            f"Give user {uid} write access, for example: sudo chown -R {uid} {data_dir}",
        )


class _ReadyServer(uvicorn.Server):
    started_at = 0.0

    async def startup(self, sockets=None) -> None:
        await super().startup(sockets)
        print(f"✓ pyscrap is ready ({time.monotonic() - self.started_at:.1f}s)", file=sys.stderr)


def serve(args: argparse.Namespace) -> int:
    import logging

    from .app import boot

    started_at = time.monotonic()
    config = settings()
    with suppress(OSError):
        config.data_dir.mkdir(parents=True, exist_ok=True)
    if problem := write_problem(config.data_dir):
        return emit("serve", args.json, {}, [problem])
    try:
        boot(config)
    except (db.SchemaTooNewError, keyfile.KeyFileError) as exc:
        return emit("serve", args.json, {}, [error("boot_failed", str(exc))])

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # The access log is off because the query string holds the api_key.
    # pyscrap.app logs one line per request without the key.
    server = _ReadyServer(
        uvicorn.Config(
            "pyscrap.app:app",
            host=config.host,
            port=config.port,
            log_level="info",
            access_log=False,
            timeout_graceful_shutdown=15,
        )
    )
    server.started_at = started_at
    server.run()
    return 0


COMMANDS = {"serve": serve}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        args = parse(argv)
    except BadInput as exc:
        return emit(
            "", "--json" in argv, {}, [error("bad_input", str(exc), "Run pyscrap --help.")], 2
        )
    return COMMANDS[args.command](args)
