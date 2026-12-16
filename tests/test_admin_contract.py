"""The admin API schema. scripts/api-types.sh makes the web app types from it."""

from pathlib import Path

from pyscrap.admin import routers


def _answer(operation: dict) -> dict | None:
    [(status, answer)] = [(s, a) for s, a in operation["responses"].items() if s.startswith("2")]
    return None if status == "204" else answer["content"]["application/json"]["schema"]


def test_each_json_answer_is_a_named_schema_and_the_others_are_204():
    paths = routers.openapi()["paths"]
    answers = {(m, path): _answer(op) for path, item in paths.items() for m, op in item.items()}
    assert len(answers) == 16
    no_body = sorted(f"{m} {path}" for (m, path), answer in answers.items() if answer is None)
    assert no_body == [
        "delete /admin/api/proxies/{proxy_id}",
        "get /admin/api/session",
        "post /admin/api/keys/{key_id}/revoke",
        "post /admin/api/login",
        "post /admin/api/logout",
        "post /admin/api/setup",
    ]
    for answer in filter(None, answers.values()):
        item = answer.get("items", answer)
        assert "$ref" in item or item == {"type": "string"}, answer


def test_the_new_key_answer_has_the_key_and_no_usage():
    schema = routers.openapi()
    ref = _answer(schema["paths"]["/admin/api/keys"]["post"])["$ref"]
    fields = schema["components"]["schemas"][ref.rsplit("/", 1)[1]]["properties"]
    assert "key" in fields
    assert "used" not in fields


def test_the_setup_status_leaves_out_the_token_fields_without_a_token(app_client):
    app_client.headers.update({"origin": "http://testserver"})
    assert app_client.get("/admin/api/setup/status").content == b'{"needs_setup":true}'


def test_the_gate_fails_when_the_web_types_are_old():
    gate = (Path(__file__).parents[1] / "scripts" / "ci-local.sh").read_text()
    assert "scripts/api-types.sh\n" in gate
    assert "git diff --exit-code -- web/src/api-types.ts" in gate
