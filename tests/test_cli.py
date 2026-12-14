import json

import pytest

from pyscrap import cli


def test_no_subcommand_runs_serve():
    assert cli.parse([]).command == "serve"


@pytest.mark.parametrize("argv", [["nope"], ["status", "--bad"]])
def test_bad_input_exits_2_with_one_json_object(argv, capsys):
    assert cli.main([*argv, "--json"]) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and out["schema"] == 1 and out["data"] == {}
    assert out["errors"][0]["code"] == "bad_input"
