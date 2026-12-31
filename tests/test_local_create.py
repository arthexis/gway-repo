"""End-to-end local create admission with a synthetic GitHub API."""

import io
import json
from email.message import Message
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.error import HTTPError
from uuid import uuid4

import pytest

from gway_repo import local_gh, mcp_create, repo_operations
from gway_repo.repo_contract import EXECUTION

REPO = "arthexis/proposed"
USER = {"login": "arthexis", "id": 780437}
CREATE = {"repository": REPO, "visibility": "private", "expected_state": "absent"}
DATA = {
    "full_name": REPO,
    "owner": USER,
    "id": 710,
    "private": True,
    "visibility": "private",
    "permissions": {"admin": True},
    "description": "",
    "archived": False,
    "default_branch": "main",
}


def call(operation, **fields):
    return repo_operations._cli(operation, dict(fields, local_gh=True))


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(local_gh, "_home", lambda: tmp_path)
    monkeypatch.setattr(local_gh.shutil, "which", lambda name: "/fake/gh")
    monkeypatch.setattr(
        local_gh.subprocess,
        "run",
        Mock(return_value=SimpleNamespace(returncode=0, stdout=b"offline-only")),
    )
    f = SimpleNamespace(
        user=dict(USER, public_repos=0, owned_private_repos=0),
        scope="repo",
        rows=[],
        repo=None,
        posted=[],
        reply=DATA.copy(),
        confirm=Mock(return_value=True),
        failure=None,
        interrupt=False,
    )
    monkeypatch.setattr(local_gh, "_confirm", f.confirm)

    def send(request, timeout):
        path = request.full_url.removeprefix("https://api.github.com")
        status = 200
        if request.get_method() == "POST":
            assert path == "/user/repos" and not f.posted
            assert (tmp_path / ".gway-repo-local/receipts.sqlite3").exists()
            body = json.loads(request.data)
            assert body["private"] is True
            f.posted.append(body)
            if f.failure:
                raise f.failure
            data = f.reply
            f.repo = data.copy()
            status = 201
        else:
            assert request.get_method() == "GET"
            if path == "/user":
                data = f.user
            elif path == mcp_create.inventory_path(1):
                data = f.rows
            elif path == mcp_create.inventory_path(2):
                data = []
            elif path == "/repos/" + REPO:
                if f.repo is None:
                    raise HTTPError(path, 404, "fixture", {}, None)
                if f.interrupt:
                    raise TimeoutError()
                data = f.repo
            elif path.endswith("/readme"):
                assert f.posted[0]["auto_init"]
                data = {"type": "file", "path": "README.md"}
            else:
                assert (
                    path.endswith("/branches?per_page=1")
                    and not f.posted[0]["auto_init"]
                )
                data = []
        stream = io.BytesIO(json.dumps(data).encode())
        stream.status = status
        stream.headers = Message()
        if f.scope:
            stream.headers["X-OAuth-Scopes"] = f.scope
        return stream

    monkeypatch.setattr(
        mcp_create, "build_opener", lambda *_: SimpleNamespace(open=send)
    )
    return f


def plan(**fields):
    result = call("preview", action="create", **fields)
    assert not result["blockers"]
    return {**fields, **{k: result[k] for k in EXECUTION}}


@pytest.mark.parametrize("init", [True, False])
def test_private_only_readback_replay(api, init):
    args = plan(**(CREATE if init else dict(CREATE, auto_init=False)))
    assert call("create", **args)["status"] == "created"
    assert api.posted == [
        {"description": "", "private": True, "auto_init": init, "name": "proposed"}
    ]
    assert call("create", **args)["status"] == "already_created"
    api.repo["id"] = 960
    assert call("create", **args)["status"] == "conflict"
    assert len(api.posted) == 1
    api.confirm.assert_called_once()
    assert repo_operations.invoke("create", args)["status"] == "denied"


@pytest.mark.parametrize(
    "case",
    [
        "scope",
        "partial",
        "count",
        "existing",
        "exact",
        "duplicate",
        "account",
        "cancel",
        "late",
        "public",
        "implicit",
    ],
)
def test_no_proof_no_creation(api, case):
    args = plan(**CREATE)
    if case == "scope":
        api.scope = None
    if case == "partial":
        api.scope = "public_repo"
    if case == "count":
        api.user["owned_private_repos"] = 1
    if case == "existing":
        api.rows = [dict(DATA, full_name=REPO.upper().replace("ARTHEXIS", "arthexis"))]
        api.user["owned_private_repos"] = 1
    if case == "duplicate":
        api.rows = [DATA, DATA]
        api.user["owned_private_repos"] = 2
    if case == "exact":
        api.repo = DATA
    if case == "account":
        api.user["id"] = 98
    if case == "cancel":
        api.confirm.return_value = False
    if case == "late":

        def create_elsewhere(*_):
            api.repo = DATA
            return True

        api.confirm.side_effect = create_elsewhere
    if case == "public":
        args["visibility"] = "public"
    if case == "implicit":
        del args["visibility"]
    assert "reason_code" in call("create", **args)
    assert not api.posted


@pytest.mark.parametrize("case", [409, 422, "timeout", "wrong_owner", "public"])
def test_uncertain_or_collision_never_adopted(api, case):
    args = plan(**CREATE)
    if type(case) is int:
        api.failure = HTTPError("url", case, "fixture", {}, None)
    elif case == "timeout":
        api.failure = TimeoutError()
    elif case == "wrong_owner":
        api.reply["owner"] = dict(USER, id=9)
    else:
        api.reply.update(private=False, visibility="public")
    assert call("create", **args)["status"] == "unknown"
    api.repo = DATA
    assert call("reconcile_create", **args)["status"] == "unknown"
    for key in (args["request_id"], str(uuid4())):
        assert call("create", **dict(args, request_id=key))["status"] == "unknown"
    assert len(api.posted) == 1


def test_reconcile_exact_created_id(api):
    args = plan(**CREATE)
    api.interrupt = True
    assert call("create", **args)["status"] == "unknown"
    api.interrupt = False
    assert call("reconcile_create", **args)["status"] == "already_created"
    assert call("create", **args)["status"] == "already_created"
    assert len(api.posted) == 1
