"""No live credentials or GitHub writes."""

import json
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

import pytest

from gway_repo import mcp_create, mcp_diagnostics, mcp_stdio
from gway_repo.mcp_workflows import WorkflowError

REPO = "arthexis/sample"
USER = {"login": "arthexis", "id": 780437}
CHECK = {"repository": REPO, "check_run_id": 123}


def invoke(name, args):
    return mcp_stdio._invoke(name, args)


def response(status, data):
    result = MagicMock()
    result.__enter__.return_value.status = status
    result.__enter__.return_value.read.return_value = json.dumps(data).encode()
    return result


@pytest.mark.parametrize(
    "options,private",
    [({}, True), ({"visibility": "public", "auto_init": False}, False)],
)
def test_create_exact_target(options, private):
    with (
        patch.object(mcp_create, "github_token", return_value="secret"),
        patch.object(mcp_create, "build_opener") as builder,
    ):
        send = builder.return_value.open
        send.side_effect = [
            response(200, USER),
            response(
                201,
                {"id": 77, "full_name": REPO, "private": private, "ignored": "secret"},
            ),
        ]
        result = invoke("github_repo_create", {"repository": REPO, **options})
        assert result["status"] == "created"
        assert "secret" not in str(result)
        first, second = send.call_args_list
        assert first.args[0].full_url == "https://api.github.com/user"
        post = second.args[0]
        assert post.full_url == "https://api.github.com/user/repos"
        assert post.get_method() == "POST"
        assert json.loads(post.data) == {
            "name": "sample",
            "private": private,
            "auto_init": options.get("auto_init", True),
            "description": "",
        }
        assert second.kwargs["timeout"] == 10


@pytest.mark.parametrize(
    "change",
    [
        {"repository": "elsewhere/x"},
        {"repository": "arthexis/.."},
        {"repository": "arthexis/a/b"},
        {"visibility": "internal"},
        {"description": "bad\nline"},
        {"auto_init": 1},
        {"token": "secret"},
    ],
)
def test_bad_args_before_auth(change):
    with patch.object(mcp_create, "github_token") as token, pytest.raises(ValueError):
        invoke("github_repo_create", {"repository": REPO, **change})
    token.assert_not_called()


def test_wrong_account_never_posts():
    with (
        patch.object(mcp_create, "github_token", return_value="token"),
        patch.object(
            mcp_create, "_account_api", return_value={**USER, "id": 42}
        ) as api,
        pytest.raises(WorkflowError, match="owner_mismatch"),
    ):
        invoke("github_repo_create", {"repository": REPO})
    api.assert_called_once_with("token")


@pytest.mark.parametrize(
    "failure",
    [TimeoutError(), response(201, {}), HTTPError("url", 307, "private", {}, None)],
)
def test_unknown_create_outcome_never_retries(failure):
    with (
        patch.object(mcp_create, "github_token", return_value="token"),
        patch.object(mcp_create, "build_opener") as builder,
    ):
        builder.return_value.open.side_effect = [response(200, USER), failure]
        result = invoke("github_repo_create", {"repository": REPO})
        assert result["status"] == "unknown" and result["verify_before_retry"]
        assert builder.return_value.open.call_count == 2


def test_check_page_withheld_and_classified():
    check = {
        "id": 123,
        "output": {"annotations_count": 3},
        "app": {"slug": "github-actions"},
    }
    item = {
        "annotation_level": "failure",
        "path": "secret",
        "message": "The job was not started because recent account payments have failed or your spending limit needs to be increased. secret",
    }
    with patch.object(
        mcp_diagnostics, "_get_authorized", side_effect=[check, [item]]
    ) as get:
        data = invoke("github_check_annotations", {**CHECK, "page": 2, "limit": 1})
        get.assert_called_with(
            REPO, "check-runs/123/annotations", {"per_page": 1, "page": 2}
        )
        assert data["annotations"] == [
            {
                "index": 2,
                "level": "failure",
                "reported_reason_codes": ["account_payment_or_spending_limit"],
            }
        ]
        assert data["github_actions"] and data["pagination"]["has_more"]
        assert "secret" not in json.dumps(data)


@pytest.mark.parametrize(
    "change",
    [
        {"check_run_id": True},
        {"repository": "foreign/sample"},
        {"page": 0},
        {"limit": 51},
        {"url": "x"},
    ],
)
def test_bad_check_args(change):
    with (
        patch.object(mcp_diagnostics, "_get_authorized") as get,
        pytest.raises(ValueError),
    ):
        invoke("github_check_annotations", {**CHECK, **change})
    get.assert_not_called()


@pytest.mark.parametrize(
    "data", [[{"id": 1}], [{"id": 123, "output": {"annotations_count": 1}}, []]]
)
def test_incomplete_check_fails(data):
    with (
        patch.object(mcp_diagnostics, "_get_authorized", side_effect=data),
        pytest.raises(WorkflowError),
    ):
        invoke("github_check_annotations", CHECK)
