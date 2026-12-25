"""Single-attempt repository creation under the reviewed personal account."""

import json
import re
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import Request, build_opener

from .auth import github_token
from .mcp_read import MAX_BYTES, _NoRedirect
from .mcp_workflows import WorkflowError


def _account_api(token, payload=None):
    creating = payload is not None
    request = Request(
        "https://api.github.com/user" + ("/repos" if creating else ""),
        method="POST" if creating else "GET",
        data=json.dumps(payload).encode() if creating else None,
        headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    failure = "creation_unknown" if creating else "github_unavailable"
    try:
        with build_opener(_NoRedirect).open(request, timeout=10) as response:
            if response.status != (201 if creating else 200):
                raise WorkflowError(failure)
            body = response.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise WorkflowError(failure)
            data = json.loads(body)
            if type(data) is not dict:
                raise WorkflowError(failure)
            return data
    except HTTPError as exc:
        exc.close()
        if exc.code in (401, 403, 404, 409, 422, 429):
            raise WorkflowError(f"github_http_{exc.code}") from None
        raise WorkflowError(failure) from None
    except (HTTPException, OSError, ValueError, RecursionError):
        raise WorkflowError(failure) from None


def create(args):
    if type(args) is not dict or set(args) - {
        "repository",
        "visibility",
        "description",
        "auto_init",
    }:
        raise ValueError("invalid_arguments")
    repo = args.get("repository")
    visibility = args.get("visibility", "private")
    description = args.get("description", "")
    init = args.get("auto_init", True)
    if (
        type(repo) is not str
        or not re.fullmatch(r"arthexis/[A-Za-z0-9_.-]{1,100}", repo)
        or repo.endswith(("/.", "/.."))
        or visibility not in ("private", "public")
        or type(init) is not bool
        or type(description) is not str
        or len(description) > 350
        or not description.isprintable()
    ):
        raise ValueError("invalid_arguments")
    token = github_token()
    if not token:
        raise WorkflowError("github_not_configured")
    identity = _account_api(token)
    if identity.get("login") != "arthexis" or identity.get("id") != 780437:
        raise WorkflowError("github_owner_mismatch")
    payload = {
        "name": repo.split("/")[1],
        "private": visibility == "private",
        "auto_init": init,
        "description": description,
    }
    try:
        data = _account_api(token, payload)
    except WorkflowError as exc:
        if str(exc) == "creation_unknown":
            return {
                "repository": repo,
                "status": "unknown",
                "verify_before_retry": True,
            }
        raise
    if (
        data.get("full_name") != repo
        or data.get("private") is not payload["private"]
        or type(data.get("id")) is not int
        or data["id"] <= 0
    ):
        return {"repository": repo, "status": "unknown", "verify_before_retry": True}
    return {
        "source": "github_live",
        "status": "created",
        "repository": repo,
        "id": data["id"],
        "visibility": visibility,
        "url": "https://github.com/" + repo,
    }
