"""Fixed GitHub account and repository transport for repository management."""

import json
import re
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import Request, build_opener

from .mcp_read import MAX_BYTES, _NoRedirect
from .mcp_workflows import WorkflowError
from .repo_contract import TARGET


def inventory_path(page):
    return f"/user/repos?affiliation=owner&visibility=all&sort=full_name&direction=asc&per_page=10&page={page}"


def _api(token, path, payload=None, *, require_scope=False, workflow_page=None):
    inventory = path in {inventory_path(i) for i in range(1, 102)}
    if require_scope and path != "/user":
        raise ValueError("invalid_arguments")
    creating = path == "/user/repos"
    writing = payload is not None
    branches = path.endswith("/branches?per_page=1")
    if path == "/user" or inventory:
        if writing:
            raise ValueError("invalid_arguments")
    elif creating:
        if (
            not writing
            or set(payload) != {"name", "private", "auto_init", "description"}
            or payload["private"] is not True
            or not re.fullmatch(TARGET["pattern"], "arthexis/" + payload["name"])
        ):
            raise ValueError("invalid_arguments")
    else:
        base = path
        if path.count("/") == 4:
            base = path.removesuffix("/branches?per_page=1")
            if not branches:
                base = path.removesuffix("/readme")
        if not base.startswith("/repos/") or not re.fullmatch(
            TARGET["pattern"], base[7:]
        ):
            raise ValueError("invalid_arguments")
        if writing and (
            base != path
            or not (
                set(payload) == {"description"}
                or (set(payload) == {"private"} and payload["private"] is True)
            )
        ):
            raise ValueError("invalid_arguments")
    if workflow_page is not None:
        page, limit = workflow_page
        if (
            writing
            or not path.startswith("/repos/")
            or not re.fullmatch(TARGET["pattern"], path[7:])
            or type(page) is not int
            or type(limit) is not int
            or not 1 <= page <= 50
            or not 1 <= limit <= 50
        ):
            raise ValueError("invalid_arguments")
        path += f"/actions/workflows?per_page={limit}&page={page}"
    method = "POST" if creating else "PATCH" if writing else "GET"
    request = Request(
        "https://api.github.com" + path,
        method=method,
        data=json.dumps(payload).encode() if writing else None,
        headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    failure = "write_unknown" if writing else "github_unavailable"
    try:
        with build_opener(_NoRedirect).open(request, timeout=10) as response:
            if response.status != (201 if creating else 200):
                raise WorkflowError(failure)
            if require_scope:
                scopes = response.headers.get_all("X-OAuth-Scopes", [])
                if len(scopes) != 1 or "repo" not in {
                    v.strip() for v in scopes[0].split(",")
                }:
                    raise WorkflowError("absence_unverified")
            body = response.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise WorkflowError(failure)
            data = json.loads(body)
            if type(data) is not (list if branches or inventory else dict):
                raise WorkflowError(failure)
            return data
    except HTTPError as exc:
        exc.close()
        if exc.code in (401, 403, 404, 409, 422, 429):
            raise WorkflowError(f"github_http_{exc.code}") from None
        raise WorkflowError(failure) from None
    except (HTTPException, OSError, ValueError, RecursionError):
        raise WorkflowError(failure) from None


def submit(token, values):
    """One submission after admission and durable reservation. Never publish."""
    repo = values["repository"]
    if values["action"] == "create" and values["visibility"] == "private":
        return _api(
            token,
            "/user/repos",
            {
                "name": repo.split("/")[1],
                "private": True,
                "auto_init": values["auto_init"],
                "description": values["description"],
            },
        )
    if values["action"] == "update":
        payload = {"description": values["description"]}
    elif values["action"] == "visibility" and values["visibility"] == "private":
        payload = {"private": True}
    else:
        raise ValueError("invalid_arguments")
    return _api(token, "/repos/" + repo, payload)


def initialized(token, repo, auto_init):
    """Check only the README metadata or absence of branches. Never export contents."""
    if auto_init:
        readme = _api(token, "/repos/" + repo + "/readme")
        return readme.get("type") == "file" and readme.get("path") == "README.md"
    return _api(token, "/repos/" + repo + "/branches?per_page=1") == []
