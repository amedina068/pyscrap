"""The pyscrap command line. `pyscrap` with no subcommand runs `serve`.

With --json, a command prints one JSON object on stdout. Messages go to stderr.
Exit codes: 0 success or no change, 1 a check or action failed, 2 bad input, 3 conflict.
"""

import argparse
import json
import sys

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


def serve(args: argparse.Namespace) -> int:
    import logging

    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # The access log is off because the query string holds the api_key.
    # pyscrap.app logs one line per request without the key.
    uvicorn.run(
        "pyscrap.app:app",
        host=settings().host,
        port=settings().port,
        log_level="info",
        access_log=False,
    )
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
