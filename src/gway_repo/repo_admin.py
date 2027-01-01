"""Shared GitHub repository inspection, validation and read-only planning."""

import hashlib
import json
import logging
import re
import time
from uuid import UUID

from .auth import _credential
from .mcp_create import _api
from .mcp_workflows import WorkflowError, _repositories
from .repo_contract import ACTIONS, CLI_SCHEMAS, required

OWNER_ID = 780437
TTL = 300


def digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def validate(operation: str, args: dict) -> dict:
    if type(args) is not dict:
        raise ValueError("invalid_arguments")
    schema = CLI_SCHEMAS[operation]
    if set(args) - schema.keys() or not set(required(operation)) <= args.keys():
        raise ValueError("invalid_arguments")
    for key, value in args.items():
        field = schema[key]
        if (
            type(value)
            is not {"boolean": bool, "integer": int, "string": str}[field["type"]]
        ):
            raise ValueError("invalid_arguments")
        if isinstance(value, str) and (
            len(value) > field.get("maxLength", 128) or not value.isprintable()
        ):
            raise ValueError("invalid_arguments")
        if "pattern" in field and not re.fullmatch(field["pattern"], value):
            raise ValueError("invalid_arguments")
        if "enum" in field and value not in field["enum"]:
            raise ValueError("invalid_arguments")
        if "minimum" in field and not 1 <= value < 2**63:
            raise ValueError("invalid_arguments")
        if key == "request_id" and (str(UUID(value)) != value or UUID(value).int == 0):
            raise ValueError("invalid_arguments")
    if operation == "preview":
        action = args["action"]
        fields = ACTIONS[action]
        optional = {"description", "auto_init"} if action == "create" else set()
        supplied = set(args) - {"action", "repository"}
        if supplied - fields.keys() or not (fields.keys() - optional) <= supplied:
            raise ValueError("invalid_arguments")
    else:
        action = operation
    values = args.copy()
    if action == "create":
        if args["visibility"] != "private":
            raise ValueError("invalid_arguments")
        values.setdefault("description", "")
        values.setdefault("auto_init", True)
    elif (
        operation != "inspect"
        and action != "receipt"
        and args["repository"] not in _repositories()
    ):
        raise WorkflowError("repository_not_admitted")
    return values


def credential():
    _, token = _credential(no_refresh=True)
    if not token or len(token) > 4096 or not token.isascii() or not token.isprintable():
        raise WorkflowError("github_not_configured")
    user = _api(token, "/user")
    verify_owner(user)
    return token


def verify_owner(owner):
    if (
        type(owner) is not dict
        or owner.get("login") != "arthexis"
        or type(owner.get("id")) is not int
        or owner["id"] != OWNER_ID
    ):
        raise WorkflowError("github_owner_mismatch")


def state(repo, data):
    verify_owner(data.get("owner"))
    description = data.get("description")
    branch = data.get("default_branch")
    rights = data.get("permissions")
    if (
        "description" not in data
        or "default_branch" not in data
        or data.get("full_name") != repo
        or type(data.get("id")) is not int
        or not 0 < data["id"] < 2**63
        or data.get("visibility") not in ("private", "public")
        or data.get("private") is not (data["visibility"] == "private")
        or type(data.get("archived")) is not bool
        or type(rights) is not dict
        or type(rights.get("admin")) is not bool
        or (
            description is not None
            and (
                type(description) is not str
                or len(description) > 350
                or not description.isprintable()
            )
        )
        or (
            branch is not None
            and (
                type(branch) is not str or len(branch) > 255 or not branch.isprintable()
            )
        )
    ):
        raise WorkflowError("github_invalid_response")
    result = {
        "repository": repo,
        "id": data["id"],
        "owner_id": OWNER_ID,
        "url": "https://github.com/" + repo,
        "visibility": data["visibility"],
        "description": description or "",
        "archived": data["archived"],
        "default_branch": branch,
        "admin": rights["admin"],
    }
    return {**result, "state_version": digest(result)}


def read(token, repo):
    return state(repo, _api(token, "/repos/" + repo))


def _readable(token, repo):
    data = _api(token, "/repos/" + repo)
    result = state(repo, data)
    if data["permissions"].get("pull") is not True:
        raise WorkflowError("github_read_not_verified")
    return result


def selected_read(repo, *, workflow_page=None, local_credential=None):
    """One explicit target, one verified credential. Never a mutation grant."""
    validate("inspect", {"repository": repo})
    operation = "inspect" if workflow_page is None else "workflow_list"
    verified_id = None
    actor_id = None
    outcome = "denied"
    try:
        token = (local_credential or credential)()
        actor_id = OWNER_ID
        metadata = _readable(token, repo)
        verified_id = metadata["id"]
        if workflow_page is None:
            result = {"status": "inspected", "verified": True, **metadata}
        else:
            result = _api(token, "/repos/" + repo, workflow_page=workflow_page)
            if _readable(token, repo)["id"] != verified_id:
                raise WorkflowError("github_owner_mismatch")
        outcome = "read"
        return result
    finally:
        logging.getLogger(__name__).info(
            "github_read operation=%s repository=%s repository_id=%s actor_id=%s outcome=%s",
            operation,
            repo,
            verified_id,
            actor_id,
            outcome,
        )


def inspect(args):
    return selected_read(validate("inspect", args)["repository"])


def plan(values, before, expires_at, binding=None):
    """Compute a snapshot, never an authorization. None means an ambiguous 404."""
    action = values["action"]
    blockers = (
        [] if binding else ["verified_operator_required", "target_authority_required"]
    )
    consequences = []
    unknowns = ["effective_write_access"]
    if action == "create":
        if before is not None:
            blockers.append("already_exists")
        elif not binding:
            blockers.append("absence_unverified")
            unknowns.append("repository_absence")
        proposed = {k: values[k] for k in ("visibility", "description", "auto_init")}
    else:
        if (
            before["id"] != values["expected_id"]
            or before["state_version"] != values["expected_version"]
        ):
            blockers.append("stale_state")
        if before["archived"] or not before["admin"]:
            blockers.append("admin_required_or_archived")
        if action == "update":
            proposed = {"description": values["description"]}
        else:
            if before["visibility"] != values["expected_visibility"]:
                blockers.append("stale_visibility")
            proposed = {"visibility": values["visibility"]}
            if not binding:
                blockers.append("transition_approval_required")
            if values["visibility"] == "public":
                blockers.extend(
                    [
                        "content_review_required",
                        "concurrency_control_required",
                        "publication_disabled",
                    ]
                )
                consequences.append("history_and_actions_logs_exposed")
            else:
                consequences.append("public_forks_and_copies_may_remain")
    scope = {
        "policy": "repo-v1",
        "owner_id": OWNER_ID,
        "binding": binding,
        "values": values,
        "state": before,
        "expires_at": expires_at,
    }
    return {
        "status": "preview",
        "repository": values["repository"],
        "action": action,
        "before": before,
        "proposed": proposed,
        "blockers": blockers,
        "consequences": consequences,
        "unknowns": unknowns,
        "changed": False,
        "expires_at": expires_at,
        "plan_digest": digest(scope),
    }


def preview(args):
    values = validate("preview", args)
    repo = values["repository"]
    if values["action"] == "create" and repo not in _repositories():
        # A proposed name grants no right to discover a private repository.
        return plan(values, None, int(time.time()) + TTL)
    token = credential()
    if values["action"] == "create":
        try:
            _api(token, "/repos/" + repo)
        except WorkflowError as exc:
            if str(exc) != "github_http_404":
                raise
            before = None
        else:
            # Creation grants never confer access to an existing repository.
            before = {"exists": True}
    else:
        before = read(token, repo)
    return plan(values, before, int(time.time()) + TTL)
