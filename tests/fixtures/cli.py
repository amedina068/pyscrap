import json

from pyscrap import cli


def run(capsys, *argv):
    """Run one command with --json. Return the exit code and the JSON object."""
    return cli.main([*argv, "--json"]), json.loads(capsys.readouterr().out)
