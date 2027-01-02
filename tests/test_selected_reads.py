"""Synthetic identity and access evidence through the MCP stdio entry point."""

import io
import json
import logging
from unittest.mock import Mock
from urllib.error import HTTPError

import pytest

from gway_repo import (
    mcp_actions,
    mcp_create,
    mcp_stdio,
    mcp_workflows,
    repo_admin,
    repo_operations,
)

REPO = "arthexis/explicit-example"
USER = {"login": "arthexis", "id": 780437}
DATA = {
    "full_name": REPO,
    "id": 91,
    "owner": USER,
    "permissions": {"pull": True, "admin": False},
    "private": True,
    "visibility": "private",
    "archived": False,
    "description": None,
    "default_branch": "main",
    "unused": "sensitive",
}
PAGE = {
    "total_count": 1,
    "workflows": [
        {
            "id": 21,
            "name": "CI",
            "state": "active",
            "path": ".github/workflows/ci.yml",
            "unused": "sensitive",
        }
    ],
}


@pytest.fixture
def api(monkeypatch):
    token = Mock(return_value=("gh", "sensitive"))
    monkeypatch.setattr(repo_admin, "_credential", token)
    monkeypatch.setattr(
        mcp_workflows,
        "github_token",
        Mock(side_effect=AssertionError("legacy fallback")),
    )
    monkeypatch.setattr(
        mcp_actions, "github_token", Mock(side_effect=AssertionError("write fallback"))
    )

    def setup(*responses):
        def response(value):
            if isinstance(value, int):
                return HTTPError("sensitive", value, "sensitive", {}, None)
            result = io.BytesIO(json.dumps(value).encode())
            result.status = 200
            return result

        opener = Mock()
        opener.open.side_effect = [response(x) for x in responses]
        monkeypatch.setattr(mcp_create, "build_opener", lambda handler: opener)
        return opener.open

    return setup


def call(name="workflow_list", args=None, error=False):
    req = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "github_" + name,
            "arguments": {"repository": REPO} if args is None else args,
        },
    }
    output = io.StringIO()
    mcp_stdio.serve(io.StringIO(json.dumps(req) + "\n"), output)
    assert "sensitive" not in output.getvalue()
    result = json.loads(output.getvalue())["result"]
    assert result.get("isError", False) is error
    return json.loads(result["content"][0]["text"])


def test_success(api, caplog):
    assert REPO not in mcp_workflows._repositories()
    caplog.set_level(logging.INFO, logger=repo_admin.__name__)
    get = api(USER, DATA, PAGE, DATA)
    result = call()
    assert result["workflows"][0]["id"] == 21
    repo_admin._credential.assert_called_once_with(no_refresh=True)
    requests = [c.args[0] for c in get.call_args_list]
    base = "/repos/" + REPO
    assert [r.full_url for r in requests] == [
        "https://api.github.com" + path
        for path in (
            "/user",
            base,
            base + "/actions/workflows?per_page=20&page=1",
            base,
        )
    ]
    assert all(
        r.method == "GET" and r.get_header("Authorization") == "Bearer sensitive"
        for r in requests
    )
    assert "repository_id=91" in caplog.text and "sensitive" not in caplog.text
    api(USER, DATA)
    assert call("repo_inspect")["id"] == 91
    api(USER, DATA)
    assert repo_operations.inspect_repo(REPO)["admin"] is False


@pytest.mark.parametrize(
    "repo",
    [
        "elsewhere/example",
        "arthexis/..",
        "arthexis/*",
        "arthexis/a/b",
        "arthexis/a%2Fb",
        "arthexis/a?ref=main",
        "Arthexis/example",
        None,
    ],
)
def test_invalid(api, repo):
    get = api()
    for name in ("workflow_list", "repo_inspect"):
        call(name, {"repository": repo}, True)
    get.assert_not_called()
    repo_admin._credential.assert_not_called()


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"ref": "main"},
        {"principal": "arthexis"},
        {"token": "sensitive"},
        {"limit": 51},
        {"page": False},
    ],
)
def test_bad_options(api, args):
    api()
    call(args={"repository": REPO, **args} if args else {}, error=True)
    repo_admin._credential.assert_not_called()


@pytest.mark.parametrize("code", [401, 403, 404, 429])
@pytest.mark.parametrize("index", range(4))
def test_denied_no_retry(api, index, code, caplog):
    caplog.set_level(logging.INFO, logger=repo_admin.__name__)
    get = api(*[USER, DATA, PAGE, DATA][:index], code)
    assert call(error=True) == {"error": f"github_http_{code}"}
    assert get.call_count == index + 1
    repo_admin._credential.assert_called_once_with(no_refresh=True)
    assert "outcome=denied" in caplog.text and "sensitive" not in caplog.text


@pytest.mark.parametrize(
    "responses",
    [
        [dict(USER, id=1)],
        [dict(USER, login="other")],
        [USER, dict(DATA, owner=dict(USER, id=2))],
        [USER, dict(DATA, full_name="arthexis/renamed")],
        [USER, dict(DATA, permissions={"admin": True})],
        [USER, dict(DATA, permissions={"pull": 1, "admin": True})],
        [USER, DATA, PAGE, dict(DATA, id=92)],
        [USER, DATA, PAGE, dict(DATA, permissions={"admin": True, "pull": False})],
        [USER, 302],
    ],
)
def test_identity_or_permission_drift(api, responses):
    get = api(*responses)
    assert "workflows" not in call(error=True)
    assert get.call_count == len(responses)


def test_no_grants(api):
    get = api()
    with pytest.raises(ValueError, match="repository_not_allowed"):
        mcp_actions.workflow_dispatch(
            {"repository": REPO, "workflow_id": 21, "ref": "main"}
        )
    with pytest.raises(ValueError, match="repository_not_allowed"):
        mcp_actions.workflow_cancel({"repository": REPO, "run_id": 21})
    with pytest.raises(ValueError, match="repository_not_allowed"):
        mcp_workflows.runs({"repository": REPO})
    with pytest.raises(mcp_workflows.WorkflowError, match="repository_not_admitted"):
        repo_admin.validate(
            "preview",
            {
                "repository": REPO,
                "action": "update",
                "expected_id": 91,
                "expected_version": "a" * 64,
                "description": "new",
            },
        )
    with pytest.raises(ValueError):
        mcp_create._api(
            "fake", "/repos/" + REPO, {"description": "new"}, workflow_page=(1, 10)
        )
    repo_admin._credential.assert_not_called()
    get.assert_not_called()


def test_inspection_requires_pull_even_on_inventory(api):
    known = "arthexis/gway-repo"
    api(USER, dict(DATA, full_name=known, permissions={"admin": True}))
    result = call("repo_inspect", {"repository": known}, True)
    assert result["reason_code"] == "repo.github_read_not_verified"


def test_missing_token_no_fallback(api):
    get = api()
    repo_admin._credential.return_value = ("none", None)
    assert call(error=True) == {"error": "github_not_configured"}
    get.assert_not_called()


def test_selected_local_cli(api, monkeypatch):
    from gway_repo import local_gh

    local = Mock(return_value="fixture")
    monkeypatch.setattr(local_gh, "credential", local)
    api(DATA)
    assert repo_operations.inspect_repo(REPO, local_gh=True)["id"] == 91
    local.assert_called_once_with()
    repo_admin._credential.assert_not_called()
