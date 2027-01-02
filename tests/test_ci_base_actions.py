"""Exercise MCP admission without credentials, network or real dispatch."""

import json
from unittest.mock import patch

import pytest

from gway_repo import mcp_actions, mcp_read, mcp_stdio, mcp_workflows

REPO = "arthexis/ci-base"
FILE = "audit-triggers.yml"
WORKFLOW = {
    "id": 71,
    "path": ".github/workflows/" + FILE,
    "state": "active",
    "name": "Audit workflow triggers",
}
META = {"id": 1360205041, "full_name": REPO, "default_branch": "main"}
REF = {
    "ref": "refs/heads/main",
    "object": {"type": "commit", "sha": "7983b3304ceaaa8a9b177c560b9ca2bd6673b16a"},
}
ARGS = {"repository": REPO, "workflow_id": 71, "ref": "main"}


def call(operation, args):
    return mcp_stdio.respond(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "github_workflow_" + operation, "arguments": args},
        }
    )


def test_explicit_actions_only():
    assert REPO not in mcp_workflows._repositories()
    with pytest.raises(ValueError, match="repository_not_allowed"):
        mcp_workflows._allowed(REPO)
    with patch.object(
        mcp_read,
        "_get_authorized",
        side_effect=[
            {"workflow_runs": [], "total_count": 0},
            {"workflow_runs": [], "total_count": 0},
            {"id": 7},
            {"jobs": [], "total_count": 0},
        ],
    ) as read:
        for name in ("runs", "health", "status"):
            reply = call(
                name,
                {"repository": REPO, **({"run_id": 7} if name == "status" else {})},
            )
            result = json.loads(reply["result"]["content"][0]["text"])
            assert result["source"] == "github_live"
        assert all(
            c.args[0] == REPO and c.args[1].startswith("actions/")
            for c in read.call_args_list
        )
        assert read.call_count == 4


@pytest.fixture
def transport():
    with (
        patch.object(mcp_actions, "github_token", return_value="fixture") as token,
        patch.object(
            mcp_read, "_get_with_token", side_effect=[META, WORKFLOW, REF]
        ) as get,
        patch.object(mcp_actions, "build_opener") as opener,
    ):
        post = opener.return_value.open
        post.return_value.__enter__.return_value.getcode.return_value = 204
        yield token, get, post


def test_dispatch_exact_audit(transport):
    token, get, post = transport
    reply = call("dispatch", ARGS)
    result = json.loads(reply["result"]["content"][0]["text"])
    assert result["accepted"] and not result["execution_verified"]
    token.assert_called_once_with()
    assert [c.args for c in get.call_args_list] == [
        (REPO, path, None, "fixture")
        for path in ("", "actions/workflows/audit-triggers.yml", "git/ref/heads/main")
    ]
    post.assert_called_once()
    request = post.call_args.args[0]
    assert request.method == "POST"
    assert (
        request.full_url
        == "https://api.github.com/repos/arthexis/ci-base/actions/workflows/audit-triggers.yml/dispatches"
    )
    assert json.loads(request.data) == {"ref": "main", "inputs": {}}


@pytest.mark.parametrize(
    "change",
    [
        {"repository": "other/ci-base"},
        {"repository": "arthexis/ci-base-copy"},
        {"repository": "arthexis/CI-BASE"},
        {"ref": "refs/heads/main"},
        {"ref": "next"},
        {"inputs": {"deploy": "yes"}},
        {"workflow_id": True},
    ],
)
def test_reject_before_credentials(transport, change):
    token, get, post = transport
    assert "error" in call("dispatch", {**ARGS, **change})
    assert "error" in call("cancel", {"repository": REPO, "run_id": 42})
    token.assert_not_called()
    get.assert_not_called()
    post.assert_not_called()


@pytest.mark.parametrize(
    "index,change",
    [
        (0, {"id": 1}),
        (0, {"full_name": "other/ci-base"}),
        (0, {"default_branch": "dev"}),
        (1, {"id": 72}),
        (1, {"path": ".github/workflows/deploy.yml"}),
        (1, {"state": "disabled_manually"}),
        (2, {"ref": "refs/tags/main"}),
        (2, {"object": {"type": "commit", "sha": "a" * 40}}),
    ],
)
def test_mismatched_evidence(transport, index, change):
    _, get, post = transport
    evidence = [META, WORKFLOW, REF]
    evidence[index] = {**evidence[index], **change}
    get.side_effect = evidence
    assert "error" in call("dispatch", ARGS)
    post.assert_not_called()


def test_unavailable_and_unknown_never_retry(transport):
    _, get, post = transport
    get.side_effect = mcp_workflows.WorkflowError("github_http_403")
    assert "error" in call("dispatch", ARGS)
    post.assert_not_called()
    get.side_effect = [META, WORKFLOW, REF]
    post.side_effect = TimeoutError("private")
    reply = call("dispatch", ARGS)
    assert reply["result"]["isError"] is True and "private" not in str(reply)
    receipt = json.loads(reply["result"]["content"][0]["text"])
    assert receipt["outcome"] == "unknown"
    assert receipt["accepted"] is None
    assert receipt["execution_verified"] is False
    assert receipt["retry_automatically"] is False
    post.assert_called_once()


@pytest.mark.parametrize("repo", [REPO, "arthexis/ci-base-copy"])
@pytest.mark.parametrize("access", [True, False])
def test_listing_requires_owner_evidence_and_never_grants_mutation(repo, access):
    owner = {"login": "arthexis", "id": 780437}
    metadata = {
        **META,
        "full_name": repo,
        "id": META["id"] if repo == REPO else 100,
        "owner": owner,
        "permissions": {"admin": False, "pull": access},
        "archived": False,
        "private": False,
        "visibility": "public",
        "description": None,
    }
    with (
        patch(
            "gway_repo.repo_admin._credential", return_value=("gh", "fixture")
        ) as credential,
        patch(
            "gway_repo.repo_admin._api",
            side_effect=[
                owner,
                metadata,
                {"workflows": [WORKFLOW], "total_count": 1},
                metadata,
            ],
        ) as get,
        patch.object(mcp_actions, "github_token") as write_token,
        patch.object(
            mcp_actions, "_request", create=True, side_effect=AssertionError("fallback")
        ),
    ):
        result = call("list", {"repository": repo})["result"]
        credential.assert_called_once_with(no_refresh=True)
        value = json.loads(result["content"][0]["text"])
        if access:
            assert value["workflows"][0]["id"] == 71 and get.call_count == 4
        else:
            assert (
                value == {"error": "github_read_not_verified"} and get.call_count == 2
            )
        assert "error" in call("cancel", {"repository": repo, "run_id": 7})
        if repo != REPO:
            assert "error" in call("dispatch", {**ARGS, "repository": repo})
        write_token.assert_not_called()
