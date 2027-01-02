"""Bounded GitHub Actions control using the existing MCP GitHub token and scopes.

This module uses the GitHub API for Actions and identity checks. It never performs node deployment,
SSH, shell execution, or alters workflow YAML.
"""

import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .auth import github_token
from .mcp_workflows import (
    CI_BASE,
    WorkflowError,
    _actions_allowed,
    _allowed,
    _positive,
    runs,
)

MAX_INPUTS = 10
MAX_INPUT_LENGTH = 200
_REF = re.compile(r"^[A-Za-z0-9_./-]{1,200}$")
_INPUT_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,63}$")


def _arguments(args, required, optional=(), *, admission=_allowed):
    if (
        type(args) is not dict
        or not set(required) <= set(args)
        or set(args) - set(required) - set(optional)
    ):
        raise ValueError("invalid_arguments")
    return admission(args["repository"])


def _reference(value):
    if (
        type(value) is not str
        or not _REF.fullmatch(value)
        or value.startswith((".", "/"))
        or value.endswith("/")
        or ".." in value
        or "//" in value
    ):
        raise ValueError("invalid_ref")
    return value


def workflow_list(args):
    from .repo_admin import selected_read

    if type(args) is not dict or set(args) - {"repository", "page", "limit"}:
        raise ValueError("invalid_arguments")
    repository = args.get("repository")
    page = _positive(args.get("page", 1), 50)
    limit = _positive(args.get("limit", 20), 50)
    data = selected_read(repository, workflow_page=(page, limit))
    items, total = data.get("workflows"), data.get("total_count")
    if (
        type(total) is not int
        or total < 0
        or not isinstance(items, list)
        or len(items) > min(limit, total)
    ):
        raise WorkflowError("github_invalid_response")
    workflows = []
    for item in items:
        if (
            type(item) is not dict
            or type(item.get("id")) is not int
            or not 0 < item["id"] < 2**63
            or any(
                item.get(key) is not None and type(item[key]) is not str
                for key in ("path", "html_url")
            )
            or not isinstance(item.get("name"), str)
            or not isinstance(item.get("state"), str)
        ):
            raise WorkflowError("github_invalid_response")
        workflows.append(
            {key: item.get(key) for key in ("id", "name", "path", "state", "html_url")}
        )
    return {
        "source": "github_live",
        "repository": repository,
        "workflows": workflows,
        "pagination": {
            "page": page,
            "per_page": limit,
            "total_count": total,
            "has_more": page * limit < total,
        },
    }


def workflow_health(args):
    """Report only the sampled latest runs, never claim complete CI coverage."""
    repository = _arguments(
        args, ("repository",), ("branch", "limit"), admission=_actions_allowed
    )
    limit = _positive(args.get("limit", 10), 20)
    query = {"repository": repository, "limit": limit, "page": 1}
    if "branch" in args:
        query["branch"] = _reference(args["branch"])
    data = runs(query)
    recent = data["runs"]
    counts = {"success": 0, "failure": 0, "pending": 0, "other": 0}
    failures, pending = [], []
    for item in recent:
        if item["status"] != "completed":
            counts["pending"] += 1
            pending.append(
                {key: item.get(key) for key in ("id", "name", "status", "html_url")}
            )
        elif item["conclusion"] in ("failure", "timed_out", "action_required"):
            counts["failure"] += 1
            failures.append(
                {key: item.get(key) for key in ("id", "name", "conclusion", "html_url")}
            )
        elif item["conclusion"] == "success":
            counts["success"] += 1
        else:
            counts["other"] += 1
    if not recent:
        state = "unknown"
    elif counts["failure"]:
        state = "failure_observed"
    elif counts["pending"]:
        state = "in_progress"
    elif counts["other"]:
        state = "mixed"
    else:
        state = "recent_success"
    return {
        "schema": "github/workflow-health/v1",
        "source": "github_live",
        "repository": repository,
        "scope": "recent_runs_only",
        "state": state,
        "sampled": len(recent),
        "counts": counts,
        "failures": failures,
        "pending": pending,
        "older_runs_unchecked": data["pagination"]["has_more"],
    }


class _PreflightError(WorkflowError):
    """A CI Base read-side admission check failed before submission."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# Reviewed arthexis/ci-base#30. Updating this pin requires another review.
_AUDIT_HEAD = "7983b3304ceaaa8a9b177c560b9ca2bd6673b16a"
_AUDIT_FILE = "audit-triggers.yml"


def _verify_audit(token, workflow_id):
    from .mcp_read import _get_with_token

    def read(path):
        result = _get_with_token(CI_BASE, path, None, token)
        if type(result) is not dict:
            raise WorkflowError("github_invalid_response")
        return result

    repo = read("")
    if (
        repo.get("full_name") != CI_BASE
        or type(repo.get("id")) is not int
        or repo["id"] != 1360205041
        or repo.get("default_branch") != "main"
    ):
        raise WorkflowError("github_repository_mismatch")
    workflow = read("actions/workflows/" + _AUDIT_FILE)
    if (
        type(workflow.get("id")) is not int
        or workflow["id"] != workflow_id
        or workflow.get("path") != ".github/workflows/" + _AUDIT_FILE
        or workflow.get("state") != "active"
    ):
        raise WorkflowError("github_workflow_mismatch")
    ref = read("git/ref/heads/main")
    commit = ref.get("object")
    if (
        ref.get("ref") != "refs/heads/main"
        or type(commit) is not dict
        or commit.get("type") != "commit"
        or commit.get("sha") != _AUDIT_HEAD
    ):
        raise WorkflowError("github_ref_mismatch")


def _post(repository, path, payload, expected_status):
    if repository == CI_BASE:
        match = re.fullmatch(r"workflows/([1-9][0-9]{0,18})/dispatches", path)
        if (
            not match
            or payload != {"ref": "main", "inputs": {}}
            or expected_status != 204
        ):
            raise ValueError("repository_not_allowed")
    else:
        _allowed(repository)
    token = github_token()
    if not token:
        raise WorkflowError("github_not_configured")
    if repository == CI_BASE:
        try:
            _verify_audit(token, int(match[1]))
        except WorkflowError as exc:
            # Preserve the existing pre-submission refusal at the MCP boundary.
            # This is not a rejected/ambiguous POST.
            raise _PreflightError(str(exc)) from None
        path = "workflows/" + _AUDIT_FILE + "/dispatches"
    request = Request(
        "https://api.github.com/repos/" + repository + "/actions/" + path,
        data=json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with build_opener(_NoRedirect).open(request, timeout=10) as response:
            if response.getcode() != expected_status:
                raise WorkflowError("github_unexpected_response")
    except HTTPError as exc:
        code = exc.code
        exc.close()
        if code in (301, 302, 303, 307, 308):
            raise WorkflowError("github_redirect_rejected") from None
        if code in (401, 403, 404, 409, 422, 429):
            raise WorkflowError("github_http_" + str(code)) from None
        raise WorkflowError("github_result_unknown") from None
    except (URLError, TimeoutError, OSError):
        # A failed connection after submission cannot prove that GitHub did
        # not accept the operation. Never retry automatically.
        raise WorkflowError("github_result_unknown") from None


def workflow_dispatch(args):
    repository = _arguments(
        args,
        ("repository", "workflow_id", "ref"),
        ("inputs",),
        admission=_actions_allowed,
    )
    workflow_id = _positive(args["workflow_id"], 10**18)
    ref = _reference(args["ref"])
    # A caller-selected workflow from an unreviewed branch could execute on
    # a privileged self-hosted runner. Only the reviewed default branch is
    # permitted in this initial control surface.
    if ref != "main":
        raise ValueError("unsupported_ref")
    inputs = args.get("inputs", {})
    if (
        type(inputs) is not dict
        or (repository == CI_BASE and inputs)
        or len(inputs) > MAX_INPUTS
        or any(
            type(k) is not str
            or not _INPUT_NAME.fullmatch(k)
            or type(v) is not str
            or len(v) > MAX_INPUT_LENGTH
            for k, v in inputs.items()
        )
    ):
        raise ValueError("invalid_inputs")
    receipt = {
        "source": "github_live",
        "repository": repository,
        "workflow_id": workflow_id,
        "ref": ref,
        "execution_verified": False,
    }
    try:
        _post(
            repository,
            "workflows/" + str(workflow_id) + "/dispatches",
            {"ref": ref, "inputs": inputs},
            204,
        )
    except _PreflightError:
        raise
    except WorkflowError as exc:
        # Never echo headers, response bodies, exception text or inputs.
        known = {
            "github_not_configured": "not_submitted",
            **{
                "github_http_" + str(code): "rejected"
                for code in (401, 403, 404, 409, 422, 429)
            },
        }
        outcome = known.get(str(exc), "unknown")
        return {
            **receipt,
            "accepted": None if outcome == "unknown" else False,
            "outcome": outcome,
            "error": str(exc) if outcome != "unknown" else "github_result_unknown",
            "retry_automatically": False,
        }
    return {
        **receipt,
        "accepted": True,
        "note": "Accepted by GitHub; check runs for the resulting workflow execution",
    }


def workflow_cancel(args):
    repository = _arguments(args, ("repository", "run_id"))
    run_id = _positive(args["run_id"], 10**18)
    _post(repository, "runs/" + str(run_id) + "/cancel", {}, 202)
    return {
        "source": "github_live",
        "repository": repository,
        "run_id": run_id,
        "accepted": True,
        "cancelled_verified": False,
    }
