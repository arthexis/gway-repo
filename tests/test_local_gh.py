"""Exercise local CLI admission without authenticating or contacting GitHub."""

import io
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from gway_repo import local_gh, mcp_create, mcp_stdio, repo_admin, repo_operations
from gway_repo.repo_contract import EXECUTION

REPO = "arthexis/gway-repo"
USER = {"login": "arthexis", "id": 780437}
DATA = {
    "id": 74,
    "owner": USER,
    "full_name": REPO,
    "permissions": {"admin": True},
    "description": "previous",
    "private": True,
    "archived": False,
    "visibility": "private",
    "default_branch": "main",
}
VALUES = {
    "repository": REPO,
    "description": "proposed",
    "expected_id": 74,
    "expected_version": repo_admin.state(REPO, DATA)["state_version"],
}


@pytest.fixture
def local(tmp_path, monkeypatch):
    for name in ("GH_TOKEN", "GITHUB_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(local_gh, "_home", lambda: tmp_path)
    monkeypatch.setattr(local_gh.shutil, "which", lambda name: "/mock/gh")
    gh = Mock(return_value=SimpleNamespace(returncode=0, stdout=b"fixture-only\n"))
    monkeypatch.setattr(local_gh.subprocess, "run", gh)
    confirm = Mock(return_value=True)
    monkeypatch.setattr(local_gh, "_confirm", confirm)
    monkeypatch.setattr(
        repo_admin, "_credential", Mock(side_effect=AssertionError("provider fallback"))
    )
    state = SimpleNamespace(
        gh=gh,
        confirm=confirm,
        user=USER.copy(),
        data=DATA.copy(),
        outcome=None,
        writes=[],
        calls=[],
        directory=tmp_path / ".gway-repo-local",
    )

    def api(request, timeout):
        assert timeout == 10
        assert request.get_header("Authorization") == "Bearer fixture-only"
        method = request.get_method()
        state.calls.append(method)
        if request.full_url == "https://api.github.com/user":
            assert method == "GET"
            data = state.user
        else:
            assert request.full_url == "https://api.github.com/repos/" + REPO
            if method == "PATCH":
                body = json.loads(request.data)
                assert set(body) == {"description"}
                state.writes.append(body)
                state.data.update(body)
                if state.outcome:
                    raise state.outcome
            else:
                assert method == "GET"
            data = state.data
        stream = io.BytesIO(json.dumps(data).encode())
        stream.status = 200
        return stream

    monkeypatch.setattr(
        mcp_create, "build_opener", lambda *a: SimpleNamespace(open=api)
    )
    return state


def cli(op, **args):
    return repo_operations._cli(op, dict(args, local_gh=True))


def planned(local):
    result = cli("preview", action="update", **VALUES)
    assert result["confirmation_required"] and not result["blockers"]
    assert result["account"]["github_id"] == USER["id"]
    assert not local.directory.exists()
    return {**VALUES, **{k: result[k] for k in EXECUTION}}


def test_update_confirmation_receipt_and_idempotency(local):
    args = planned(local)
    result = cli("update", **args)
    assert result["status"] == "updated" and result["verified"]
    assert local.calls == ["GET"] * 6 + ["PATCH", "GET"]
    local.confirm.assert_called_once()
    assert local.confirm.call_args.args[0]["plan_digest"] == args["plan_digest"]
    assert local.confirm.call_args.args[1] == args["request_id"]
    assert cli("update", **args)["status"] == "already_updated"
    assert cli("update", **dict(args, description="different"))["status"] == "conflict"
    assert local.writes == [{"description": "proposed"}]
    assert local.confirm.call_count == 1
    for call in local.gh.call_args_list:
        assert call.args[0] == [
            "/mock/gh",
            "auth",
            "token",
            "-h",
            "github.com",
            "--no-refresh",
        ]
        assert call.kwargs["stderr"] == subprocess.DEVNULL
    local.gh.reset_mock()
    receipt = cli("receipt", repository=REPO, request_id=args["request_id"])
    local.gh.assert_not_called()
    assert receipt["status"] == "updated" and receipt["recorded_id"] == 74
    assert not receipt["verified"]
    for text in ("fixture-only", "previous", "proposed"):
        assert text.encode() not in (local.directory / "receipts.sqlite3").read_bytes()


@pytest.mark.parametrize(
    "change", ["cancel", "account", "admin", "archived", "id", "state", "expired"]
)
def test_revalidation_after_confirmation(local, change, monkeypatch):
    args = planned(local)

    def confirm(*_):
        if change == "cancel":
            return False
        if change == "account":
            local.user["id"] = 78
        if change == "admin":
            local.data["permissions"] = {"admin": False}
        if change == "archived":
            local.data["archived"] = True
        if change == "id":
            local.data["id"] = 999
        if change == "state":
            local.data["description"] = "external"
        if change == "expired":
            monkeypatch.setattr(local_gh.time, "time", lambda: args["expires_at"])
        return True

    local.confirm.side_effect = confirm
    assert cli("update", **args)["status"] in {"denied", "conflict"}
    assert local.writes == []
    if change in ("cancel", "expired"):
        assert not local.directory.exists()


@pytest.mark.parametrize(
    "change",
    [
        {"expected_id": 99},
        {"plan_digest": "1" * 64},
        {"expires_at": 1},
        {"description": "other"},
    ],
)
def test_unapproved_plan_rejected(local, change):
    args = planned(local)
    assert cli("update", **{**args, **change})["status"] == "conflict"
    local.confirm.assert_not_called()
    assert not local.directory.exists()


@pytest.mark.parametrize("name", ["GH_TOKEN", "GITHUB_TOKEN"])
def test_no_environment_override(local, monkeypatch, name):
    monkeypatch.setenv(name, "untrusted")
    result = cli("inspect", repository=REPO)
    assert result["reason_code"] == "repo.local_token_override"
    local.gh.assert_not_called()
    assert not local.calls


@pytest.mark.parametrize("error", [True, False])
def test_no_refresh_or_secret_fallback(local, error):
    if error:
        local.gh.side_effect = subprocess.TimeoutExpired("fixture-only", 5)
    else:
        local.gh.return_value.returncode = 1
    result = cli("inspect", repository=REPO)
    assert result["reason_code"] == "repo.local_gh_unavailable"
    assert "fixture-only" not in str(result)
    local.gh.assert_called_once()
    assert not local.calls


def test_ambiguous_submission_blocks_all_keys(local):
    args = planned(local)
    local.outcome = TimeoutError("fixture-only")
    for key in [args["request_id"], args["request_id"], str(uuid4())]:
        result = cli("update", **dict(args, request_id=key))
        assert result["status"] == "unknown" and result["verify_before_retry"]
        assert result["changed"] is None and "fixture-only" not in str(result)
    fingerprint = repo_admin.digest([local_gh.binding(), "update", args])
    with closing(sqlite3.connect(local.directory / "receipts.sqlite3")) as db:
        assert db.execute(
            "SELECT request_id,target,fingerprint,status,repo_id FROM receipts"
        ).fetchall() == [
            (args["request_id"], REPO.lower(), fingerprint, "pending", None)
        ]
    assert (
        cli("receipt", repository=REPO, request_id=args["request_id"])["status"]
        == "unknown"
    )
    assert len(local.writes) == 1
    local.confirm.assert_called_once()


@pytest.mark.parametrize("bad", ["symlink", "absent", "mode", "empty"])
def test_malformed_ledger_never_reinitialized(local, bad):
    args = planned(local)
    local.directory.mkdir(mode=0o700)
    path = local.directory / "receipts.sqlite3"
    if bad == "symlink":
        path.symlink_to(local.directory / "other")
    elif bad == "mode":
        local.directory.chmod(0o755)
    elif bad == "empty":
        path.touch(mode=0o600)
    assert cli("update", **args)["status"] == "unavailable"
    local.confirm.assert_not_called()
    assert not local.writes


def test_no_mcp_or_unsupported_operation_upgrade(local):
    args = planned(local)
    local.gh.reset_mock()
    assert (
        repo_operations.invoke("update", args)["reason_code"]
        == "repo.verified_operator_required"
    )
    for name in ("github_repo_update", "github_repo_preview"):
        reply = mcp_stdio.respond(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": dict(args, local_gh=True)},
            }
        )
        assert reply["result"]["isError"]
    assert cli("create", **args)["reason_code"] == "repo.invalid_arguments"
    assert (
        cli("change_visibility", **args)["reason_code"]
        == "repo.local_operation_not_supported"
    )
    local.gh.assert_not_called()
    local.confirm.assert_not_called()
    assert not local.writes


def test_terminal_required(monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("yes\n"))
    assert not local_gh._confirm({}, str(uuid4()))


def test_exact_terminal_challenge(monkeypatch):
    snapshot = {
        "before": DATA,
        "repository": REPO,
        "proposed": {"description": "x"},
        "plan_digest": "1" * 64,
        "expires_at": 12,
    }
    monkeypatch.setattr(sys, "stdin", Mock(isatty=lambda: True))
    monkeypatch.setattr(os, "tcgetpgrp", lambda fd: os.getpgrp())
    for answer, accepted in [
        ("yes", False),
        ("update arthexis/other 111111111111", False),
        ("update arthexis/gway-repo 111111111111", True),
    ]:
        source = io.StringIO(answer + "\n")
        source.fileno = lambda: 4
        monkeypatch.setattr(
            local_gh,
            "open",
            lambda path, mode, source=source, **kw: (
                source if mode == "r" else io.StringIO()
            ),
            raising=False,
        )
        assert local_gh._confirm(snapshot, str(uuid4())) is accepted


def test_cli_script_parses_explicit_fields(local, monkeypatch):
    args = planned(local)
    argv = ["gway_repo.repo_operations", REPO, "--local-gh"]
    for key, value in args.items():
        if key != "repository":
            argv.extend(["--" + key.replace("_", "-"), str(value)])
    monkeypatch.setattr(sys, "argv", argv)
    assert repo_operations.update_repo()["status"] == "updated"
    monkeypatch.setattr(
        sys,
        "argv",
        ["gway_repo.repo_operations", REPO, "--request-id", args["request_id"]],
    )
    assert repo_operations.receipt_status()["status"] == "updated"
    assert len(local.writes) == 1


def test_noop_is_replayable(local):
    args = dict(VALUES, description="previous")
    preview = cli("preview", action="update", **args)
    args.update({key: preview[key] for key in EXECUTION})
    for _ in range(2):
        assert cli("update", **args)["status"] == "unchanged"
    assert not local.writes
    local.confirm.assert_called_once()


def test_no_implicit_local_scope(local):
    for repo in ("elsewhere/name", "arthexis/new/sub", "arthexis/.."):
        assert "reason_code" in cli("inspect", repository=repo)
    assert "reason_code" in cli(
        "preview", action="update", **VALUES, principal="caller"
    )
    assert "reason_code" in cli(
        "preview", action="update", **dict(VALUES, repository="arthexis/new")
    )
    local.gh.assert_not_called()
    assert not local.calls


def test_receipt_read_does_not_bootstrap(local):
    assert (
        cli("receipt", repository=REPO, request_id=str(uuid4()))["status"]
        == "not_found"
    )
    assert not local.directory.exists()
    local.gh.assert_not_called()


def test_receipt_loss_does_not_bootstrap(local):
    args = planned(local)
    assert cli("update", **args)["status"] == "updated"
    path = local.directory / "receipts.sqlite3"
    path.rename(local.directory / "missing")
    assert cli("update", **args)["status"] == "unavailable"
    assert not path.exists()
    assert len(local.writes) == 1


@pytest.mark.parametrize(
    "change",
    [
        "swapped",
        "missing_pk",
        "nullable",
        "collation",
        "extra_index",
        "trigger",
        "version",
    ],
)
def test_unknown_receipt_schema_never_reserves_or_submits(local, change):
    args = planned(local)
    local.outcome = TimeoutError("fixture-only")
    local.directory.mkdir(mode=0o700)
    path = local.directory / "receipts.sqlite3"
    path.touch(mode=0o600)
    ddl = """CREATE TABLE receipts (
        request_id TEXT PRIMARY KEY, target TEXT NOT NULL,
        fingerprint TEXT NOT NULL, status TEXT NOT NULL, repo_id INTEGER
    )"""
    if change == "swapped":
        ddl = (
            ddl.replace("target", "temp")
            .replace("fingerprint", "target")
            .replace("temp", "fingerprint")
        )
    elif change == "missing_pk":
        ddl = ddl.replace(" PRIMARY KEY", "")
    elif change == "nullable":
        ddl = ddl.replace("target TEXT NOT NULL", "target TEXT")
    elif change == "collation":
        ddl = ddl.replace(" TEXT PRIMARY", " TEXT COLLATE NOCASE PRIMARY")
    with closing(sqlite3.connect(path)) as db:
        db.execute(ddl)
        if change == "extra_index":
            db.execute("CREATE UNIQUE INDEX unexpected ON receipts(target)")
        elif change == "trigger":
            db.execute(
                "CREATE TRIGGER unexpected AFTER INSERT ON receipts BEGIN DELETE FROM receipts; END"
            )
        elif change == "version":
            db.execute("PRAGMA user_version=2")
    result = cli("update", **args)
    assert not local.writes
    assert result["status"] == "unavailable"
    local.confirm.assert_not_called()
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM receipts").fetchone() == (0,)


@pytest.mark.parametrize(
    "change", ["fingerprint", "target", "status", "repo_id", "missing"]
)
def test_submit_requires_exact_committed_reservation(local, monkeypatch, change):
    from gway_repo import repo_execution

    args = planned(local)
    read = repo_execution.read

    def interfere(*params):
        snapshot = read(*params)
        with closing(sqlite3.connect(local.directory / "receipts.sqlite3")) as db, db:
            if change == "missing":
                db.execute("DELETE FROM receipts")
            else:
                db.execute(f"UPDATE receipts SET {change}=?", ("changed",))
        return snapshot

    monkeypatch.setattr(repo_execution, "read", interfere)
    result = cli("update", **args)
    assert not local.writes
    assert result["status"] == "unavailable"


@pytest.mark.parametrize(
    "case",
    [
        "verified",
        "timeout",
        "crash_before",
        "changed",
        "cancel",
        "wrong_payload",
        "wrong_key",
        "switched",
        "locked",
        "missing",
        "changed_after",
    ],
)
def test_reconcile_only_captured_success(local, monkeypatch, case):
    import contextlib

    from gway_repo import repo_execution
    from gway_repo.repo_receipts import Receipts

    args = planned(local)
    original = repo_execution.read

    def interrupted(*params):
        if local.writes:
            raise SystemExit("simulated process loss")
        return original(*params)

    with monkeypatch.context() as m:
        if case == "timeout":
            local.outcome = TimeoutError()
            assert cli("update", **args)["status"] == "unknown"
        else:
            if case == "crash_before":
                m.setattr(Receipts, "acknowledge", Mock(side_effect=SystemExit))
            m.setattr(repo_execution, "read", interrupted)
            with pytest.raises(SystemExit):
                cli("update", **args)
    local.confirm.reset_mock()
    if case == "changed":
        local.data["id"] += 1
    if case == "cancel":
        local.confirm.return_value = False
    if case == "switched":
        local.user["id"] += 1
    if case == "missing":
        monkeypatch.setattr(
            local_gh,
            "read",
            Mock(side_effect=local_gh.WorkflowError("github_http_404")),
        )
    if case == "changed_after":

        def drift(*_):
            local.data["description"] = "external"
            return True

        local.confirm.side_effect = drift
    supplied = args.copy()
    if case == "wrong_payload":
        supplied["description"] = "different"
    if case == "wrong_key":
        supplied["request_id"] = str(uuid4())
    with local_gh._ledger().writer() if case == "locked" else contextlib.nullcontext():
        outcome = cli("reconcile", **supplied)
    assert len(local.writes) == 1
    status = cli("receipt", repository=REPO, request_id=args["request_id"])["status"]
    if case == "verified":
        assert outcome["reconciled"] and status == "updated"
        local.confirm.assert_called_once()
    else:
        assert outcome["status"] == status == "unknown"
