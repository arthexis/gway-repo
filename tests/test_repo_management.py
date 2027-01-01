"""No real transport authority, credentials, receipts, or GitHub calls."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, Mock
from urllib.error import HTTPError
from uuid import uuid4

import pytest

from gway_repo import mcp_create, mcp_stdio, repo_admin, repo_operations
from gway_repo.repo_execution import Admission, _execute
from gway_repo.repo_receipts import Receipts

REPO = "arthexis/gway-repo"
USER = {"login": "arthexis", "id": 780437}
DATA = {
    "id": 77,
    "owner": USER,
    "full_name": REPO,
    "permissions": {"admin": True, "pull": True},
    "description": "old",
    "private": True,
    "archived": False,
    "visibility": "private",
    "default_branch": "main",
    "untrusted": "secret",
}
CREATE = {"repository": REPO, "expected_state": "absent", "visibility": "private"}
STATE = repo_admin.state(REPO, DATA)
TARGET = {
    "repository": REPO,
    "expected_id": 77,
    "expected_version": STATE["state_version"],
}
UPDATE = {**TARGET, "description": ""}
PUBLIC = {**TARGET, "expected_visibility": "private", "visibility": "public"}
BINDING = {"operator": "test", "node": "offline"}


def http(code):
    return HTTPError("url", code, "secret", {}, None)


def response(data, status=200):
    result = MagicMock()
    result.__enter__.return_value.status = status
    result.__enter__.return_value.read.return_value = json.dumps(data).encode()
    return result


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(repo_admin, "_credential", Mock(return_value=("gh", "secret")))
    builder = Mock()
    monkeypatch.setattr(mcp_create, "build_opener", builder)
    return builder.return_value.open


def call(operation, args, error=False):
    reply = mcp_stdio.respond(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "github_repo_" + operation, "arguments": args},
        }
    )
    assert "secret" not in json.dumps(reply)
    assert reply["result"].get("isError", False) is error
    return json.loads(reply["result"]["content"][0]["text"])


def test_inspect_and_preview(offline):
    offline.side_effect = [response(USER), response(DATA)] * 2
    result = call("inspect", {"repository": REPO})
    assert result == {"status": "inspected", "verified": True, **STATE}
    plan = call("preview", {"action": "update", **UPDATE})
    assert plan["proposed"] == {"description": ""}
    assert plan["before"] == STATE
    assert "verified_operator_required" in plan["blockers"]
    assert not plan["changed"]
    assert all(c.args[0].get_method() == "GET" for c in offline.call_args_list)
    repo_admin._credential.assert_called_with(no_refresh=True)


@pytest.mark.parametrize("existing", [True, False])
def test_create_preview_without_adoption(offline, existing):
    offline.side_effect = [response(USER), response(DATA) if existing else http(404)]
    result = call("preview", {"action": "create", **CREATE, "auto_init": False})
    assert ("already_exists" if existing else "absence_unverified") in result[
        "blockers"
    ]
    assert result["before"] == ({"exists": True} if existing else None)
    assert result["proposed"]["auto_init"] is False
    assert offline.call_count == 2


@pytest.mark.parametrize(
    "bad",
    [
        {"id": True},
        {"owner": dict(USER, id=2)},
        {"full_name": "arthexis/other"},
        {"private": False},
        {"permissions": {}},
        {"archived": 1},
    ],
)
def test_bad_snapshot(offline, bad):
    offline.side_effect = [response(USER), response({**DATA, **bad})]
    assert call("inspect", {"repository": REPO}, True)["status"] in (
        "denied",
        "unavailable",
    )


@pytest.mark.parametrize(
    "failure",
    [
        http(307),
        http(401),
        http(403),
        http(404),
        http(429),
        http(500),
        TimeoutError("secret"),
        response([]),
        response("secret" * 50000),
    ],
)
def test_redacted_failures(offline, failure):
    offline.side_effect = [failure]
    result = call("inspect", {"repository": REPO}, True)
    assert result["reason_code"].startswith("repo.")
    assert offline.call_count == 1


@pytest.mark.parametrize(
    "args",
    [
        {
            "repository": "arthexis/not-admitted",
            "action": "update",
            **{k: v for k, v in UPDATE.items() if k != "repository"},
        },
        {"action": "update", **UPDATE, "expected_id": True},
        {"action": "update", **UPDATE, "visibility": "public"},
        {"action": "update", **UPDATE, "description": None},
        {"action": "create", **CREATE, "principal": "forged"},
        {"action": "create", **CREATE, "expected_id": 77},
        {"action": "visibility", **PUBLIC, "accept_consequences": True},
        {"action": "visibility", **PUBLIC, "expected_version": "bad"},
    ],
)
def test_bad_preview(offline, args):
    call("preview", args, True)
    offline.assert_not_called()


def test_public_preview(offline):
    offline.side_effect = [response(USER), response(DATA)]
    result = call("preview", {"action": "visibility", **PUBLIC})
    assert {
        "publication_disabled",
        "content_review_required",
        "transition_approval_required",
        "concurrency_control_required",
    } <= set(result["blockers"])
    assert result["consequences"]


def request(action, values, before=None):
    values = repo_admin.validate("preview", {"action": action, **values})
    expiry = int(time.time()) + 240
    plan = repo_admin.plan(values, before, expiry, BINDING)
    values.pop("action")
    if action == "visibility":
        values["accept_consequences"] = True
    return {
        **values,
        "request_id": str(uuid4()),
        "plan_digest": plan["plan_digest"],
        "expires_at": expiry,
    }


@pytest.mark.parametrize(
    "operation,args,reason",
    [
        ("create", request("create", CREATE), "verified_operator_required"),
        ("update", request("update", UPDATE, STATE), "verified_operator_required"),
        (
            "change_visibility",
            request("visibility", PUBLIC, STATE),
            "publication_disabled",
        ),
        ("create", {"repository": REPO}, "invalid_arguments"),
        (
            "create",
            {**request("create", CREATE), "visibility": "public"},
            "invalid_arguments",
        ),
        (
            "create",
            {**request("create", CREATE), "verified_principal": "spoof"},
            "invalid_arguments",
        ),
    ],
)
def test_no_real_admission(offline, operation, args, reason):
    result = call(operation, args, True)
    assert result["reason_code"] == "repo." + reason
    assert result == repo_operations.invoke(operation, args)
    offline.assert_not_called()
    repo_admin._credential.assert_not_called()


@pytest.fixture
def admitted(tmp_path):
    authority = Mock(spec=Admission)
    authority.principal = "test"
    authority.node = "offline"
    authority.permits.return_value = True
    authority.confirms_absence.return_value = True
    authority.consume_approval.return_value = True
    return authority, Receipts(tmp_path)


def test_create_then_verified_replay(offline, admitted):
    args = request("create", CREATE)
    result = dict(DATA, description=None)
    offline.side_effect = [
        response(USER),
        http(404),
        response(result, 201),
        response(result),
        response({"type": "file", "path": "README.md"}),
        response(USER),
        response(result),
        response(USER),
        response(dict(result, id=123)),
    ]
    assert _execute("create", args, *admitted)["status"] == "created"
    assert _execute("create", args, *admitted)["status"] == "already_created"
    assert _execute("create", args, *admitted)["status"] == "conflict"
    assert [c.args[0].get_method() for c in offline.call_args_list].count("POST") == 1


@pytest.mark.parametrize(
    "failure",
    [
        TimeoutError(),
        response({}, 201),
        http(307),
        http(500),
        response(dict(DATA, description=""), 201),
    ],
)
def test_unknown_create_outcome_never_retries(offline, admitted, tmp_path, failure):
    args = request("create", CREATE)
    offline.side_effect = [response(USER), http(404), failure, TimeoutError()]
    result = _execute("create", args, *admitted)
    assert (
        result["status"] == "unknown"
        and result["changed"] is None
        and result["verify_before_retry"]
    )
    offline.side_effect = [response(USER), response(USER)]
    for key in (args["request_id"], str(uuid4())):
        assert (
            _execute(
                "create", dict(args, request_id=key), admitted[0], Receipts(tmp_path)
            )["status"]
            == "unknown"
        )
    assert [c.args[0].get_method() for c in offline.call_args_list].count("POST") == 1


@pytest.mark.parametrize("existing", [True, False])
def test_create_conflict_or_ambiguous(offline, admitted, existing):
    admitted[0].confirms_absence.return_value = False
    offline.side_effect = [response(USER), response(DATA) if existing else http(404)]
    result = _execute("create", request("create", CREATE), *admitted)
    assert result["status"] == ("conflict" if existing else "denied")
    assert offline.call_count == 2


def test_rejected_422_no_adoption(offline, admitted):
    offline.side_effect = [response(USER), http(404), http(422)]
    result = _execute("create", request("create", CREATE), *admitted)
    assert result["reason_code"] == "repo.github_http_422"
    assert offline.call_count == 3


@pytest.mark.parametrize(
    "change",
    [
        {"expected_id": 12},
        {"expected_version": "a" * 64},
        {"description": "different"},
        {"expires_at": 1},
        {"plan_digest": "b" * 64},
    ],
)
def test_stale_or_tampered(offline, admitted, change):
    args = {**request("update", UPDATE, STATE), **change}
    offline.side_effect = [response(USER), response(DATA)]
    assert _execute("update", args, *admitted)["status"] == "conflict"
    assert all(c.args[0].get_method() == "GET" for c in offline.call_args_list)


@pytest.mark.parametrize("replacement", [False, True])
def test_update_only_description(offline, admitted, replacement):
    updated = dict(DATA, description=None)
    offline.side_effect = [
        response(USER),
        response(DATA),
        response(updated),
        response(dict(updated, id=88) if replacement else updated),
    ]
    result = _execute("update", request("update", UPDATE, STATE), *admitted)
    assert result["status"] == ("unknown" if replacement else "updated")
    patch = offline.call_args_list[2].args[0]
    assert patch.get_method() == "PATCH" and json.loads(patch.data) == {
        "description": ""
    }


@pytest.mark.parametrize("approved", [True, False])
def test_separate_visibility_approval(offline, admitted, approved):
    public = dict(DATA, private=False, visibility="public")
    before = repo_admin.state(REPO, public)
    values = dict(
        TARGET,
        expected_version=before["state_version"],
        expected_visibility="public",
        visibility="private",
    )
    args = request("visibility", values, before)
    admitted[0].consume_approval.return_value = approved
    offline.side_effect = [
        response(USER),
        response(public),
        response(DATA),
        response(DATA),
    ]
    result = _execute("change_visibility", args, *admitted)
    admitted[0].consume_approval.assert_called_once_with(
        args["plan_digest"], args["request_id"]
    )
    assert result["status"] == ("updated" if approved else "denied")
    if approved:
        assert json.loads(offline.call_args_list[2].args[0].data) == {"private": True}
    else:
        assert offline.call_count == 2


def test_public_never_enabled(offline, admitted):
    args = request("visibility", PUBLIC, STATE)
    assert (
        _execute("change_visibility", args, *admitted)["reason_code"]
        == "repo.publication_disabled"
    )
    offline.assert_not_called()


def test_concurrent_reservation(admitted):
    ledger = admitted[1]
    with ThreadPoolExecutor(2) as pool:
        statuses = list(
            pool.map(
                lambda key: ledger.lookup(key, REPO, "value", reserve=True)[0],
                ["first", "second"],
            )
        )
    assert sorted(statuses) == ["new", "pending"]


def test_cli_contract():
    assert repo_operations._arguments("preview", [REPO, "--no-auto-init"]) == {
        "repository": REPO,
        "auto_init": False,
    }
    assert repo_operations._arguments("update", ["--description="]) == {
        "description": ""
    }
    for bad in (
        [REPO, "--repository", REPO],
        ["--principal", "spoof"],
        ["--auto-init", "--no-auto-init"],
    ):
        with pytest.raises(ValueError):
            repo_operations._arguments("create", bad)
    for op in (repo_operations.inspect_repo, repo_operations.preview_repo):
        assert not op.__gway_mutates__
    for op in (
        repo_operations.create_repo,
        repo_operations.update_repo,
        repo_operations.change_visibility,
    ):
        assert op.__gway_mutates__


@pytest.mark.parametrize("branches", [[], [{"name": "main"}]])
def test_empty_creation_readback(offline, admitted, branches):
    args = request("create", dict(CREATE, auto_init=False))
    result = dict(DATA, description="")
    offline.side_effect = [
        response(USER),
        http(404),
        response(result, 201),
        response(result),
        response(branches),
    ]
    outcome = _execute("create", args, *admitted)
    assert outcome["status"] == ("unknown" if branches else "created")
    assert offline.call_args.args[0].full_url.endswith("/branches?per_page=1")


@pytest.mark.parametrize("reason", ["absent", "grant", "revoked", "operator", "node"])
def test_authority_and_recheck(offline, admitted, reason):
    authority, receipts = admitted
    if reason == "absent":
        authority = None
    elif reason == "grant":
        authority.permits.return_value = False
    elif reason == "revoked":
        authority.permits.side_effect = [True, False]
    elif reason == "operator":
        authority.principal = "different"
    else:
        authority.node = "different"
    offline.side_effect = [response(USER), response(DATA)]
    result = _execute("update", request("update", UPDATE, STATE), authority, receipts)
    assert result["status"] in ("denied", "conflict")
    assert all(c.args[0].get_method() == "GET" for c in offline.call_args_list)


def test_same_id_changed_payload(offline, admitted):
    args = request("update", UPDATE, STATE)
    updated = dict(DATA, description=None)
    offline.side_effect = [
        response(USER),
        response(DATA),
        response(updated),
        response(updated),
        response(USER),
    ]
    assert _execute("update", args, *admitted)["status"] == "updated"
    assert (
        _execute("update", dict(args, description="other"), *admitted)["status"]
        == "conflict"
    )
    assert [c.args[0].get_method() for c in offline.call_args_list].count("PATCH") == 1


def test_rejected_public_transport(offline):
    for path, body in (
        (
            "/user/repos",
            {"name": "x", "private": False, "description": "", "auto_init": True},
        ),
        ("/repos/" + REPO, {"private": False}),
        ("/repos/" + REPO, {"visibility": "public"}),
    ):
        with pytest.raises(ValueError):
            mcp_create._api("secret", path, body)
    offline.assert_not_called()


def test_receipts_require_private_directory(tmp_path):
    tmp_path.chmod(0o755)
    with pytest.raises(PermissionError):
        Receipts(tmp_path)


def test_read_pipe_only_binds_target(offline):
    offline.side_effect = [response(USER), response(DATA)]
    result = repo_operations.preview_repo(
        {"repository": REPO, "principal": "ignored", "description": "ignored"},
        action="update",
        expected_id="77",
        expected_version=STATE["state_version"],
        description="",
    )
    assert result["proposed"] == {"description": ""}
    assert "stale_state" not in result["blockers"]
    assert "verified_operator_required" in result["blockers"]


def test_read_pipe_rejects_conflicts(offline):
    with pytest.raises(SystemExit):
        repo_operations.inspect_repo({"repository": REPO}, repository="arthexis/gway")
    with pytest.raises(SystemExit):
        repo_operations.preview_repo(REPO, auto_init=True, no_auto_init=True)
    offline.assert_not_called()


def test_unadmitted_create_preview_cannot_discover_existence(offline, monkeypatch):
    monkeypatch.setattr(repo_admin.time, "time", lambda: 1900000000)
    values = dict(CREATE, action="create", repository="arthexis/proposed")
    replies = []
    for upstream in (
        response(dict(DATA, full_name="arthexis/private-name")),
        http(404),
    ):
        offline.side_effect = [response(USER), upstream]
        replies.append(call("preview", values))
        assert repo_operations.preview_repo(**values) == replies[-1]
        offline.assert_not_called()
        repo_admin._credential.assert_not_called()
    assert replies[0] == replies[1]
    result = replies[0]
    assert result["before"] is None
    assert "private-name" not in json.dumps(result)
    assert "repository_absence" in result["unknowns"]
    assert set(result["blockers"]) == {
        "verified_operator_required",
        "target_authority_required",
        "absence_unverified",
    }
    assert values["repository"] not in repo_admin._repositories()


@pytest.mark.parametrize("change", ["expiry", "revoked", "operator", "node"])
def test_recheck_after_approval(offline, admitted, monkeypatch, change):
    public = dict(DATA, private=False, visibility="public")
    before = repo_admin.state(REPO, public)
    values = dict(
        TARGET,
        expected_version=before["state_version"],
        expected_visibility="public",
        visibility="private",
    )
    args = request("visibility", values, before)
    clock = Mock(return_value=args["expires_at"] - 1)
    monkeypatch.setattr("gway_repo.repo_execution.time.time", clock)
    submit = Mock()
    monkeypatch.setattr("gway_repo.repo_execution.submit", submit)
    authority = admitted[0]

    def consume(plan_digest, request_id):
        if change == "expiry":
            clock.return_value = args["expires_at"]
        elif change == "revoked":
            authority.permits.return_value = False
        elif change == "operator":
            authority.principal = "changed"
        else:
            authority.node = "changed"
        return True

    authority.consume_approval.side_effect = consume
    offline.side_effect = [response(USER), response(public)]
    result = _execute("change_visibility", args, *admitted)
    authority.consume_approval.assert_called_once_with(
        args["plan_digest"], args["request_id"]
    )
    assert result["status"] == "denied"
    assert result["reason_code"] == "repo.admission_expired"
    submit.assert_not_called()
    assert offline.call_count == 2
