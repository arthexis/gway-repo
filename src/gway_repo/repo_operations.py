"""Explicit local project scripts and an independent, unbound MCP adapter."""

import json
import sqlite3
import sys

from .mcp_workflows import WorkflowError
from .repo_admin import inspect, preview
from .repo_contract import CLI_SCHEMAS
from .repo_execution import _execute

_SAFE = {
    "absence_unverified",
    "already_exists",
    "local_user_required",
    "local_gh_unavailable",
    "local_token_override",
    "local_operation_not_supported",
    "repository_not_admitted",
    "github_not_configured",
    "github_owner_mismatch",
    "github_read_not_verified",
    "github_invalid_response",
    "github_unavailable",
    *(f"github_http_{code}" for code in (401, 403, 404, 409, 422, 429)),
}


def failure(reason, status="denied"):
    return {
        "status": status,
        "reason_code": "repo." + reason,
        "changed": False,
        "verified": False,
    }


def invoke(operation, args):
    """MCP has no route to local admission."""
    return _invoke(operation, args, local=False)


def _cli(operation, args):
    args = args.copy()
    local = args.pop("local_gh", False)
    if type(local) is not bool:
        return failure("invalid_arguments", "rejected")
    return _invoke(operation, args, local=local or operation == "receipt")


def _invoke(operation, args, *, local):
    try:
        if local:
            from .local_gh import run

            return run(operation, args)
        if operation == "inspect":
            return inspect(args)
        if operation == "preview":
            return preview(args)
        # No caller argument, environment override or local CLI fallback can
        # substitute for the missing verified Remote transport context.
        return _execute(operation, args, admission=None, receipts=None)
    except ValueError:
        return failure("invalid_arguments", "rejected")
    except WorkflowError as exc:
        code = str(exc)
        if code not in _SAFE:
            code = "github_unavailable"
        return failure(
            code,
            "denied"
            if code
            in (
                "github_http_401",
                "github_http_403",
                "github_owner_mismatch",
                "github_read_not_verified",
                "repository_not_admitted",
            )
            else "unavailable",
        )
    except (OSError, RuntimeError, TypeError, LookupError, sqlite3.Error):
        return failure("unavailable", "unavailable")


def _arguments(operation, argv):
    """Parse GWay's project-script argv, rejecting repeated and unknown bindings."""
    fields = {**CLI_SCHEMAS[operation], "local_gh": {"type": "boolean"}}
    args = {}
    it = iter(argv)
    for item in it:
        if not item.startswith("--"):
            if args:
                raise ValueError
            args["repository"] = item
            continue
        name, sep, value = item[2:].partition("=")
        negative = name.startswith("no-")
        key = name.removeprefix("no-").replace("-", "_")
        if key not in fields or key in args:
            raise ValueError
        kind = fields[key]["type"]
        if kind == "boolean":
            if sep:
                raise ValueError
            args[key] = not negative
        else:
            if negative:
                raise ValueError
            if not sep:
                value = next(it, None)
                if value is None or value.startswith("--"):
                    raise ValueError
            args[key] = (
                int(value)
                if kind == "integer" and value.isascii() and value.isdecimal()
                else value
            )
    return args


def _script(operation):
    try:
        args = _arguments(operation, sys.argv[1:])
    except ValueError:
        raise SystemExit("repo.invalid_arguments") from None
    result = _cli(operation, args)
    if "reason_code" in result:
        raise SystemExit(json.dumps(result))
    if sys.argv[0] == __name__:
        return result
    print(json.dumps(result))
    return None


def _read(operation, targets, fields):
    # GWay forwards typed producer results to parameterized project scripts.
    # A directly installed console script calls the entry point with no args.
    if not targets and not fields:
        return _script(operation)
    args = fields.copy()
    if targets:
        if len(targets) != 1 or "repository" in args:
            raise SystemExit("repo.invalid_arguments")
        target = targets[0]
        args["repository"] = (
            target.get("repository") if type(target) is dict else target
        )
    if "no_auto_init" in args:
        if "auto_init" in args or args.pop("no_auto_init") is not True:
            raise SystemExit("repo.invalid_arguments")
        args["auto_init"] = False
    number = args.get("expected_id")
    if (
        type(number) is str
        and len(number) <= 19
        and number.isascii()
        and number.isdecimal()
    ):
        args["expected_id"] = int(number)
    result = _cli(operation, args)
    if "reason_code" in result:
        raise SystemExit(json.dumps(result))
    return result


def inspect_repo(*targets, **fields):
    return _read("inspect", targets, fields)


def preview_repo(*targets, **fields):
    return _read("preview", targets, fields)


def receipt_status():
    return _script("receipt")


def create_repo():
    return _script("create")


def update_repo():
    return _script("update")


def change_visibility():
    return _script("change_visibility")


receipt_status.__gway_mutates__ = False
inspect_repo.__gway_mutates__ = False
preview_repo.__gway_mutates__ = False
create_repo.__gway_mutates__ = True
update_repo.__gway_mutates__ = True
change_visibility.__gway_mutates__ = True


def reconcile_update():
    return _script("reconcile")


reconcile_update.__gway_mutates__ = True


def reconcile_create():
    return _script("reconcile_create")


reconcile_create.__gway_mutates__ = True
