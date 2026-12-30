"""Read-only workflow diagnostics survive the stdio boundary without secrets."""

import json
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError

from gway_repo import mcp_stdio, mcp_workflows

REPO = "arthexis/gway-remote"


def call(name="github_workflow_runs", **arguments):
    return mcp_stdio.respond(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": name, "arguments": {"repository": REPO, **arguments}},
        }
    )


def tool_error(response):
    assert response["id"] == 5
    result = response["result"]
    assert result["isError"] is True
    return json.loads(result["content"][0]["text"])["error"]


def test_catalog_matches_workflow_bounds():
    declarations = {t["name"]: t["inputSchema"]["properties"] for t in mcp_stdio.TOOLS}
    assert declarations["github_workflow_runs"]["limit"]["maximum"] == 20
    assert declarations["github_workflow_runs"]["page"]["maximum"] == 50
    assert declarations["github_workflow_health"]["limit"]["maximum"] == 20
    assert declarations["github_workflow_list"]["limit"]["maximum"] == 50
    assert declarations["github_workflow_errors"]["limit"]["maximum"] == 30


def test_invalid_calls_never_query_github():
    with patch.object(mcp_workflows, "github_token") as token:
        for args in (
            {"limit": 100},
            {"limit": True},
            {"page": 51},
            {"status": "bad-private-value"},
            {"repository": "outside/private"},
        ):
            code = tool_error(call(**args))
            assert code in {
                "invalid_number",
                "invalid_filter",
                "repository_not_allowed",
            }
        token.assert_not_called()


def test_github_http_errors_distinguishable_without_leaking_response():
    for status in (401, 403, 404, 429):
        with (
            patch.object(mcp_workflows, "github_token", return_value="private-token"),
            patch.object(
                mcp_workflows,
                "urlopen",
                side_effect=HTTPError(
                    "private-url",
                    status,
                    "private-message",
                    {},
                    BytesIO(b"private-body"),
                ),
            ) as http,
        ):
            response = call(limit=5)
            assert tool_error(response) == f"github_http_{status}"
            assert "private" not in json.dumps(response)
            http.assert_called_once()
            assert http.call_args.args[0].method == "GET"


def test_success_shape_unchanged_and_no_retries():
    with patch.object(
        mcp_workflows, "_request", return_value={"total_count": 0, "workflow_runs": []}
    ) as http:
        response = call(limit=20, page=50)
        assert response["result"].get("isError") is not True
        value = json.loads(response["result"]["content"][0]["text"])
        assert value["runs"] == []
        assert value["source"] == "github_live"
        assert value["pagination"]["has_more"] is False
        http.assert_called_once()


def test_unexpected_errors_are_sanitized_and_writes_unchanged():
    with patch.object(mcp_stdio, "_invoke", side_effect=RuntimeError("private")):
        assert tool_error(call()) == "repository_operation_unavailable"
        response = call("github_workflow_dispatch")
        assert response["error"]["code"] == -32000
        assert "private" not in json.dumps(response)
