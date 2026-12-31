"""Offline tests. Never invoke the real gh executable or contact GitHub."""

import json
import subprocess
from datetime import UTC, datetime
from email.message import Message
from unittest.mock import MagicMock, Mock
from urllib.error import HTTPError

import pytest

from gway_repo import auth, auth_status, commands, mcp_stdio

SECRET = "test-sensitive-value"
USER = {"login": "arthexis", "id": 780437, "other": SECRET}
HEADER = "GitHub-Authentication-Token-Expiration"
NOW = datetime(2026, 12, 31, 12, tzinfo=UTC)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("GH_TOKEN", SECRET)
    monkeypatch.setenv("GITHUB_TOKEN", "second-credential")
    run = Mock(return_value=Mock(returncode=0, stdout="gh-credential\n"))
    monkeypatch.setattr(auth.subprocess, "run", run)
    monkeypatch.setattr(auth.Path, "is_file", lambda self: True)
    clock = Mock(wraps=datetime)
    clock.now.return_value = NOW
    monkeypatch.setattr(auth_status, "datetime", clock)
    opener = MagicMock()
    response = opener.open.return_value.__enter__.return_value
    response.status = 200
    response.read.return_value = json.dumps(USER).encode()
    response.headers = Message()
    response.headers["Other"] = SECRET
    monkeypatch.setattr(auth_status, "build_opener", Mock(return_value=opener))
    return run, opener.open, response


def call(args):
    return mcp_stdio.respond(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "github_auth_status", "arguments": args},
        }
    )


def result():
    reply = call({})
    assert SECRET not in json.dumps(reply)
    return json.loads(reply["result"]["content"][0]["text"])


@pytest.mark.parametrize(
    "source,token",
    [
        ("GH_TOKEN", SECRET),
        ("GITHUB_TOKEN", "second-credential"),
        ("gh", "gh-credential"),
    ],
)
def test_selected_credential(offline, monkeypatch, source, token):
    run, get, response = offline
    if source != "GH_TOKEN":
        monkeypatch.setenv("GH_TOKEN", "")
    if source == "gh":
        monkeypatch.delenv("GITHUB_TOKEN")
    data = result()
    assert data["source"] == source
    assert data["status"] == "healthy"
    assert data["observed_at"] == NOW.isoformat()
    assert (data["account_id"], data["login"]) == (780437, "arthexis")
    assert data["expiry"] == "unknown" and data["expiry_reason"] == "absent"
    assert data["expires_at"] is data["days_left"] is None
    assert token not in json.dumps(data)
    if source == "gh":
        run.assert_called_once()
        assert run.call_args.args[0][1:] == [
            "auth",
            "token",
            "-h",
            "github.com",
            "--no-refresh",
        ]
    else:
        run.assert_not_called()
    get.assert_called_once()
    req = get.call_args.args[0]
    assert req.full_url == "https://api.github.com/user"
    assert req.get_method() == "GET" and req.data is None
    assert req.get_header("Authorization") == "Bearer " + token
    assert get.call_args.kwargs["timeout"] == 10
    response.read.assert_called_once_with(auth_status.MAX_BYTES + 1)
    auth_status.build_opener.assert_called_once_with(auth_status._NoRedirect)


@pytest.mark.parametrize(
    "value,expiry,days",
    [
        ("2027-01-07 12:00:00 UTC", "expiring", 7),
        ("2026-12-31 12:00:01 UTC", "expiring", 0),
        ("2026-12-31 12:00:00 UTC", "expired", 0),
        ("2026-01-01 00:00:00 UTC", "expired", 0),
        ("2026-02-30 00:00:00 UTC", "unknown", None),
        ("never", "unknown", None),
        (SECRET, "unknown", None),
        ("2027-01-07 12:00:00 PST", "unknown", None),
    ],
)
def test_expiration(offline, value, expiry, days):
    offline[2].headers[HEADER] = value
    data = result()
    assert data["expiry"] == expiry and data["days_left"] == days
    if days is None:
        assert data["expires_at"] is None and data["expiry_reason"] == "malformed"
    else:
        assert (
            data["expires_at"]
            == datetime.strptime(value, "%Y-%m-%d %H:%M:%S UTC")
            .replace(tzinfo=UTC)
            .isoformat()
        )


def test_duplicate_header(offline):
    for _ in range(2):
        offline[2].headers[HEADER] = "2027-01-07 12:00:00 UTC"
    assert result()["expiry_reason"] == "malformed"


@pytest.mark.parametrize(
    "code,status",
    [
        (401, "unauthorized"),
        (403, "forbidden"),
        (429, "rate_limited"),
        (302, "unavailable"),
        (500, "unavailable"),
        (None, "unavailable"),
    ],
)
def test_denial_never_retries_or_infers_expiry(offline, code, status):
    run, get, response = offline
    response.headers[HEADER] = "2026-01-01 00:00:00 UTC"
    get.side_effect = (
        HTTPError("url", code, SECRET, response.headers, None)
        if code
        else TimeoutError(SECRET)
    )
    data = result()
    assert data["status"] == status and data["source"] == "GH_TOKEN"
    assert data["expiry"] == "unknown" and data["expires_at"] is None
    assert data["account_id"] is data["login"] is None
    if not code:
        assert data["reason"] == "network"
    get.assert_called_once()
    assert get.call_args.args[0].get_header("Authorization") == "Bearer " + SECRET
    run.assert_not_called()
    response.read.assert_not_called()


@pytest.mark.parametrize("failure", ["unsupported", "timeout", "missing", "empty"])
def test_no_refresh_fallback(offline, monkeypatch, failure):
    run, get, _ = offline
    monkeypatch.delenv("GH_TOKEN")
    monkeypatch.delenv("GITHUB_TOKEN")
    if failure == "missing":
        monkeypatch.setattr(auth.Path, "is_file", lambda self: False)
    elif failure == "timeout":
        run.side_effect = subprocess.TimeoutExpired(SECRET, 3)
    else:
        run.return_value = Mock(
            returncode=int(failure == "unsupported"),
            stdout=SECRET if failure == "unsupported" else "",
            stderr=SECRET,
        )
    data = result()
    assert data["status"] == "unavailable"
    assert run.call_count == int(failure != "missing")
    if run.called:
        assert run.call_args.args[0][-1] == "--no-refresh"
    get.assert_not_called()


@pytest.mark.parametrize(
    "body",
    [
        b"[]",
        b"{",
        b"x" * (auth_status.MAX_BYTES + 1),
        json.dumps(dict(USER, id=True)).encode(),
        json.dumps(dict(USER, login=SECRET)).encode(),
        json.dumps(dict(USER, id=1)).encode(),
    ],
)
def test_untrusted_user(offline, body):
    offline[2].read.return_value = body
    data = result()
    assert data["status"] != "healthy"
    assert data["login"] is data["account_id"] is None


def test_read_only_contract(offline, capsys):
    tool = next(t for t in mcp_stdio.TOOLS if t["name"] == "github_auth_status")
    assert (
        tool["annotations"]["readOnlyHint"]
        and not tool["annotations"]["destructiveHint"]
    )
    assert tool["inputSchema"]["properties"] == {}
    assert not tool["inputSchema"]["additionalProperties"]
    for args in (None, [], {"token": SECRET}, {"host": SECRET}, {"node": SECRET}):
        assert call(args)["error"]["code"] == -32602
    offline[1].assert_not_called()
    assert commands.auth_status.__gway_mutates__ is False
    assert commands.auth_status() == result()
    assert capsys.readouterr() == ("", "")


def test_console_adapter(offline, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["repo.auth-status", SECRET])
    with pytest.raises(SystemExit, match="takes no arguments"):
        auth_status.main()
    offline[1].assert_not_called()
    monkeypatch.setattr("sys.argv", ["repo.auth-status"])
    assert auth_status.main() is None
    monkeypatch.setattr("sys.argv", ["gway_repo.auth_status"])
    assert json.loads(capsys.readouterr().out) == auth_status.main()
    assert capsys.readouterr() == ("", "")


def test_omitted_mcp_arguments(offline):
    reply = mcp_stdio.respond(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "github_auth_status"},
        }
    )
    assert json.loads(reply["result"]["content"][0]["text"]) == result()


@pytest.mark.parametrize(
    "name",
    [
        "github_workflow_runs",
        "github_workflow_dispatch",
        "github_workflow_cancel",
        "github_repo_create",
    ],
)
@pytest.mark.parametrize("fields", [{}, {"arguments": None}], ids=["omitted", "null"])
def test_missing_arguments_do_not_dispatch(monkeypatch, name, fields):
    invoke = Mock()
    monkeypatch.setattr(mcp_stdio, "_invoke", invoke)
    reply = mcp_stdio.respond(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, **fields},
        }
    )
    invoke.assert_not_called()
    if name == "github_workflow_runs":
        assert reply["result"]["isError"] is True
        assert json.loads(reply["result"]["content"][0]["text"]) == {
            "error": "invalid_arguments"
        }
    else:
        assert reply["error"]["code"] == -32602
