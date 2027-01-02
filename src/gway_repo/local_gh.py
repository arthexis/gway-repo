"""Interactive local admission for private creation and description edits. No MCP entry point."""

import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from .mcp_create import _api, initialized, inventory_path
from .mcp_workflows import WorkflowError
from .repo_admin import (
    OWNER_ID,
    TTL,
    digest,
    plan,
    read,
    selected_read,
    validate,
    verify_owner,
)
from .repo_contract import EXECUTION
from .repo_receipts import Receipts


def _home() -> Path:
    # Avoid alternate HOME/XDG paths silently selecting a new receipt ledger.
    if os.name != "posix" or os.getuid() != os.geteuid():
        raise WorkflowError("local_user_required")
    import pwd

    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    if (
        not home.is_absolute()
        or home.resolve() != home
        or home.stat().st_uid != os.getuid()
        or home.stat().st_mode & 0o022
    ):
        raise WorkflowError("local_user_required")
    return home


def credential():
    """Use the active stored github.com identity, never a token override."""
    if any(os.environ.get(name) for name in ("GH_TOKEN", "GITHUB_TOKEN")):
        raise WorkflowError("local_token_override")
    home = _home()
    executable = shutil.which("gh")
    if not executable:
        executable = str(home / ".local/bin/gh")
    if not Path(executable).is_absolute():
        raise WorkflowError("local_gh_unavailable")
    try:
        result = subprocess.run(
            [executable, "auth", "token", "-h", "github.com", "--no-refresh"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={
                **os.environ,
                "HOME": str(home),
                "GH_PROMPT_DISABLED": "1",
                "GH_NO_UPDATE_NOTIFIER": "1",
            },
            timeout=5,
            check=False,
        )
        token = result.stdout.rstrip(b"\r\n").decode("ascii")
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise WorkflowError("local_gh_unavailable") from None
    if (
        result.returncode != 0
        or not 10 <= len(token) <= 4096
        or not token.isprintable()
        or " " in token
    ):
        raise WorkflowError("local_gh_unavailable")
    verify_owner(_api(token, "/user"))
    return token


def binding():
    return {
        "authority": "local-gh-v1",
        "uid": os.geteuid(),
        "github_id": OWNER_ID,
        "login": "arthexis",
    }


@dataclass(frozen=True)
class ApprovedWrite:
    action: str
    uid: int
    repository: str
    plan_digest: str
    request_id: str

    def permits(self, action, repository, plan_digest, request_id):
        return (
            action == self.action
            and action in ("create", "update")
            and self.uid == os.geteuid() == os.getuid()
            and (repository, plan_digest, request_id)
            == (self.repository, self.plan_digest, self.request_id)
        )


def _confirm(snapshot, request_id):
    """Only a foreground terminal can confirm. Never read a flag or piped answer."""
    if not sys.stdin.isatty():
        return False
    before = snapshot["before"] or {
        "id": None,
        "visibility": "private",
        "description": None,
    }
    verb = snapshot.get("verb", "update")
    phrase = f"{verb} {snapshot['repository']} {snapshot['plan_digest'][:12]}"
    summary = {
        "operation": snapshot.get("operation", "update description"),
        "account": binding(),
        "repository": snapshot["repository"],
        "repository_id": before["id"],
        "visibility": before["visibility"],
        "previous": before["description"],
        "proposed": snapshot["proposed"],
        "request_id": request_id,
        "plan_digest": snapshot["plan_digest"],
        "expires_at": snapshot["expires_at"],
    }
    try:
        with (
            open("/dev/tty", "r", encoding="utf-8") as source,
            open("/dev/tty", "w", encoding="utf-8") as output,
        ):
            if (
                os.tcgetpgrp(source.fileno()) != os.getpgrp()
                or os.tcgetpgrp(sys.stdin.fileno()) != os.getpgrp()
            ):
                return False
            print(json.dumps(summary, ensure_ascii=True, indent=2), file=output)
            print(f"Type {phrase} to confirm once: ", file=output, end="", flush=True)
            return source.readline(256) == phrase + "\n"
    except (OSError, UnicodeError, KeyboardInterrupt):
        return False


def _ledger(create=False):
    directory = _home() / ".gway-repo-local"
    if directory.is_symlink():
        raise PermissionError("unsafe_receipt_directory")
    if not directory.exists() and not create:
        return None
    return Receipts.local(directory, create=create)


def _receipt(args):
    ledger = _ledger()
    row = (
        ledger.status(args["request_id"], args["repository"].lower())
        if ledger
        else None
    )
    if not row:
        return {
            "status": "not_found",
            "request_id": args["request_id"],
            "repository": args["repository"],
            "verified": False,
        }
    status, repo_id = row
    if status not in {
        "pending",
        "created",
        "updated",
        "unchanged",
        "conflict",
        "denied",
        "rejected",
    } or (repo_id is not None and (type(repo_id) is not int or repo_id <= 0)):
        raise RuntimeError("invalid_receipt")
    return {
        "status": "unknown" if status == "pending" else status,
        "repository": args["repository"],
        "request_id": args["request_id"],
        "recorded_id": repo_id,
        "verify_before_retry": status == "pending",
        "source": "local_receipt",
        "verified": False,
    }


def run(operation, args):
    """Called only by local project scripts. Never import or route from MCP."""
    from .repo_execution import _execute, _outcome, _replay

    if operation == "reconcile":
        return _reconcile(validate("update", args))
    if operation == "reconcile_create":
        return _reconcile(validate("create", args), "create")
    if operation == "receipt":
        return _receipt(validate("receipt", args))
    if operation not in ("inspect", "preview", "update", "create") or (
        operation == "preview" and args.get("action") not in ("update", "create")
    ):
        raise WorkflowError("local_operation_not_supported")
    values = validate(operation, args)
    repo = values["repository"]
    if operation == "inspect":
        return {
            **selected_read(repo, local_credential=credential),
            "account": binding(),
        }
    token = credential()
    if operation == "preview":
        snapshot = plan(
            values, _before(token, values), int(time.time()) + TTL, binding()
        )
        return {
            **snapshot,
            "account": binding(),
            "request_id": str(uuid4()),
            "confirmation_required": True,
        }

    identity = binding()
    ledger = _ledger()
    request = values["request_id"]
    if ledger:
        prior = ledger.lookup(
            request, repo.lower(), digest([identity, operation, values])
        )
        if prior[0] != "new":
            return _replay(values, prior, token)
    proposed = {k: v for k, v in values.items() if k not in EXECUTION}
    proposed["action"] = operation
    expiry = values["expires_at"]
    snapshot = plan(proposed, _before(token, proposed), expiry, identity)
    if operation == "create":
        snapshot.update(verb="create", operation="create private repository")
    if (
        snapshot["blockers"]
        or snapshot["plan_digest"] != values["plan_digest"]
        or not 0 < expiry - time.time() <= TTL
    ):
        return _outcome(values, "conflict", "stale_plan")
    if not _confirm(snapshot, request):
        return _outcome(values, "denied", "local_confirmation_required")
    if time.time() >= expiry or identity != binding():
        return _outcome(values, "denied", "admission_expired")
    approved = ApprovedWrite(
        operation, identity["uid"], repo, values["plan_digest"], request
    )
    ledger = ledger or _ledger(create=True)
    with ledger.writer():
        return _execute(operation, values, approved, ledger)


def _reconcile(values, action="update"):
    """Only an attributed successful response can close a pending receipt."""
    from .repo_execution import _outcome, _unknown

    repo = values["repository"]
    key = (values["request_id"], repo.lower(), digest([binding(), action, values]))
    ledger = _ledger()
    if not ledger:
        return _unknown(values)
    try:
        with ledger.writer():
            evidence = ledger.acknowledged(key)
            if not evidence or (
                action == "update" and evidence[0] != values["expected_id"]
            ):
                return _unknown(values)
            live = read(credential(), repo)
            if (
                (live["id"], live["state_version"]) != evidence
                or live["description"] != values["description"]
                or (action == "create" and live["visibility"] != "private")
                or not live["admin"]
                or live["archived"]
            ):
                return _unknown(values)
            deadline = int(time.time()) + TTL
            snapshot = {
                "verb": "reconcile",
                "operation": "resolve local receipt only",
                "repository": repo,
                "before": live,
                "proposed": {"description": values["description"]},
                "plan_digest": digest([key, evidence, deadline]),
                "expires_at": deadline,
            }
            if not _confirm(snapshot, key[0]):
                return _unknown(values)
            token = credential()
            if (
                (
                    action == "create"
                    and not initialized(token, repo, values["auto_init"])
                )
                or read(token, repo) != live
                or time.time() >= deadline
                or digest([binding(), action, values]) != key[2]
            ):
                return _unknown(values)
            ledger.resolve(
                key, *evidence, "created" if action == "create" else "updated"
            )
            return _outcome(
                values,
                "already_created" if action == "create" else "already_updated",
                None,
                after=live,
                reconciled=True,
            )
    except (WorkflowError, OSError):
        return _unknown(values)


def _counts(token):
    user = _api(token, "/user", require_scope=True)
    verify_owner(user)
    counts = (user.get("public_repos"), user.get("owned_private_repos"))
    if any(type(n) is not int or n < 0 for n in counts) or sum(counts) > 1000:
        raise WorkflowError("absence_unverified")
    return counts


def _before(token, values):
    repo = values["repository"]
    if values["action"] != "create":
        return read(token, repo)
    # A restricted inventory cannot prove absence. Require existing full scope,
    # stable account totals and a bounded complete, duplicate-free traversal.
    counts = _counts(token)
    names = set()
    ids = set()
    private = 0
    for page in range(1, 102):
        rows = _api(token, inventory_path(page))
        if len(rows) > 10:
            raise WorkflowError("absence_unverified")
        for row in rows:
            if type(row) is not dict:
                raise WorkflowError("absence_unverified")
            verify_owner(row.get("owner"))
            name = row.get("full_name")
            number = row.get("id")
            if (
                type(name) is not str
                or not name.startswith("arthexis/")
                or type(number) is not int
                or number <= 0
                or type(row.get("private")) is not bool
                or number in ids
                or name.lower() in names
            ):
                raise WorkflowError("absence_unverified")
            names.add(name.lower())
            ids.add(number)
            private += row["private"]
        if len(rows) < 10:
            break
    if (len(ids) - private, private) != counts or _counts(token) != counts:
        raise WorkflowError("absence_unverified")
    if repo.lower() in names:
        raise WorkflowError("already_exists")
    try:
        _api(token, "/repos/" + repo)
    except WorkflowError as exc:
        if str(exc) == "github_http_404":
            return None
        raise
    raise WorkflowError("already_exists")
