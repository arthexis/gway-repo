"""Common executor for separate interactive and transport admission policies."""

import sqlite3
import time
from typing import Protocol

from . import local_gh
from .mcp_create import initialized, submit
from .mcp_workflows import WorkflowError
from .repo_admin import TTL, credential, digest, plan, read, state, validate
from .repo_contract import EXECUTION
from .repo_receipts import Receipts


class Admission(Protocol):
    """Transport-only capability. Never deserialize this from a tool invocation."""

    principal: str
    node: str

    def permits(
        self, action: str, repository: str, plan_digest: str, request_id: str
    ) -> bool:
        """Verify execute scope, authenticated node and current target grant."""
        ...

    def confirms_absence(self, repository: str) -> bool:
        """Provide independent trusted evidence beyond the GET 404."""
        ...

    def consume_approval(self, plan_digest: str, request_id: str) -> bool:
        """Atomically verify and consume exact, unexpired transition approval."""
        ...


def _outcome(args, status, reason, *, changed=False, **fields):
    return {
        "status": status,
        "repository": args["repository"],
        "request_id": args["request_id"],
        "changed": changed,
        "verified": status
        in ("created", "updated", "unchanged", "already_created", "already_updated"),
        "verify_before_retry": status == "unknown",
        **({"reason_code": "repo." + reason} if reason else {}),
        **fields,
    }


def _unknown(args):
    return _outcome(args, "unknown", "reconciliation_required", changed=None)


def _replay(args, receipt, token):
    status, repo_id = receipt
    if status == "pending":
        return _unknown(args)
    if status in ("updated", "unchanged") and "description" in args:
        live = read(token, args["repository"])
        if (
            live["id"] == repo_id == args["expected_id"]
            and live["description"] == args["description"]
        ):
            return _outcome(
                args,
                "already_updated" if status == "updated" else "unchanged",
                None,
                after=live,
            )
    if status == "created":
        live = read(token, args["repository"])
        if live["id"] == repo_id and live["visibility"] == "private":
            return _outcome(args, "already_created", None, after=live)
    return _outcome(args, "conflict", "request_already_used")


def _execute(
    operation: str,
    args: dict,
    admission: Admission | local_gh.ApprovedWrite | None,
    receipts: Receipts | None,
):
    """No implicit local fallback for transport calls."""
    if operation not in ("create", "update", "change_visibility"):
        raise ValueError("invalid_arguments")
    args = validate(operation, args)
    action = "visibility" if operation == "change_visibility" else operation
    repo = args["repository"]
    request = args["request_id"]
    if action == "visibility":
        if args["visibility"] == "public":
            return _outcome(args, "denied", "publication_disabled")
        if not args["accept_consequences"]:
            return _outcome(args, "denied", "consequences_not_accepted")
    local = isinstance(admission, local_gh.ApprovedWrite)
    if (
        not admission
        or admission.permits(action, repo, args["plan_digest"], request) is not True
    ):
        return _outcome(args, "denied", "verified_operator_required")
    if local:
        if action not in ("update", "create"):
            return _outcome(args, "denied", "local_operation_not_supported")
        binding = local_gh.binding()
    else:
        if (
            type(admission.principal) is not str
            or not admission.principal.strip()
            or type(admission.node) is not str
            or not admission.node.strip()
        ):
            return _outcome(args, "denied", "verified_operator_required")
        binding = {"operator": admission.principal, "node": admission.node}
    if receipts is None:
        return _outcome(args, "denied", "receipts_required")
    values = {
        k: v
        for k, v in args.items()
        if k not in EXECUTION and k != "accept_consequences"
    }
    values["action"] = action
    key = (request, repo.lower(), digest([binding, action, args]))
    token = local_gh.credential() if local else credential()
    previous = receipts.lookup(*key)
    if previous[0] != "new":
        return _replay(args, previous, token)
    expires = args["expires_at"]
    if not 0 < expires - time.time() <= TTL:
        return _outcome(args, "conflict", "stale_plan")
    # Commit a pending marker before re-reading inside the per-target exclusion.
    reservation = receipts.lookup(*key, reserve=True)
    if reservation[0] != "new":
        return _replay(args, reservation, token)

    def still_admitted():
        return (
            admission.permits(action, repo, args["plan_digest"], request) is True
            and (
                local_gh.binding() == binding
                if local
                else (
                    admission.principal == binding["operator"]
                    and admission.node == binding["node"]
                )
            )
            and time.time() < expires
        )

    def stop(status, reason, **fields):
        receipts.finish(request, status, fields.get("after", {}).get("id"))
        return _outcome(args, status, reason, **fields)

    try:
        try:
            before = (
                local_gh._before(token, values)
                if local and action == "create"
                else read(token, repo)
            )
        except WorkflowError as exc:
            if local or action != "create" or str(exc) != "github_http_404":
                raise
            if admission.confirms_absence(repo) is not True:
                return stop("denied", "absence_unverified")
            before = None
        if action == "create" and before is not None:
            return stop("conflict", "already_exists")
        snapshot = plan(values, before, expires, binding)
        if snapshot["blockers"] or snapshot["plan_digest"] != args["plan_digest"]:
            return stop("conflict", "stale_plan")
        desired = snapshot["proposed"]
        if before and all(before[k] == v for k, v in desired.items()):
            return stop("unchanged", None, after=before)
        if action == "visibility":
            if not still_admitted():
                return stop("denied", "admission_expired")
            if admission.consume_approval(args["plan_digest"], request) is not True:
                return stop("denied", "transition_approval_required")
        # Approval and GitHub reads can block. Require the exact committed
        # reservation and fresh authority immediately before submission.
        receipts.verify_pending(*key)
        if not still_admitted():
            return stop("denied", "admission_expired")
    except WorkflowError:
        receipts.finish(request, "rejected")
        raise

    try:
        try:
            result = submit(token, values)
        except WorkflowError as exc:
            if (
                local
                and action == "create"
                and str(exc) in {"github_http_409", "github_http_422"}
            ):
                return _unknown(args)
            if str(exc) in {
                "github_http_401",
                "github_http_403",
                "github_http_404",
                "github_http_409",
                "github_http_422",
                "github_http_429",
            }:
                return stop("rejected", str(exc))
            return _unknown(args)
        returned = state(repo, result)
        if local:
            if (
                (action == "update" and returned["id"] != args["expected_id"])
                or returned["description"] != args["description"]
                or returned["visibility"]
                != ("private" if action == "create" else before["visibility"])
                or not returned["admin"]
                or returned["archived"]
            ):
                return _unknown(args)
            receipts.acknowledge(key, returned["id"], returned["state_version"])
        after = read(token, repo)
        if local and after != returned:
            return _unknown(args)
        if returned["id"] != after["id"] or (before and after["id"] != before["id"]):
            return _unknown(args)
        if action == "update":
            desired["visibility"] = before["visibility"]
        if action == "visibility":
            desired["description"] = before["description"]
        for field, value in desired.items():
            if field != "auto_init" and (
                after[field] != value or returned[field] != value
            ):
                return _unknown(args)
        if action == "create" and not initialized(token, repo, values["auto_init"]):
            return _unknown(args)
        status = "created" if action == "create" else "updated"
        if local:
            receipts.resolve(key, after["id"], after["state_version"], status)
        else:
            receipts.finish(request, status, after["id"])
        return _outcome(args, status, None, changed=True, before=before, after=after)
    except (RuntimeError, OSError, ValueError, TypeError, LookupError, sqlite3.Error):
        # Preserve the pending row even when response validation or persistence fails.
        return _unknown(args)
