"""Node-owned, bounded MCP stdio adapter for repository intelligence.

No HTTP, SSH, arbitrary checkout paths or caller-supplied credentials.
Transport authorization and release registration belong to GWay Remote.
"""

import json
import re
import sys
from functools import partial
from importlib import import_module

from .repo_contract import HELP, SCHEMAS, TARGET
from .repo_contract import required as required_fields


def _lazy_handler(module_name, function_name):
    """Resolve only the selected, code-owned handler at invocation time."""

    def invoke(*args, **kwargs):
        function = getattr(import_module(module_name, __package__), function_name)
        return function(*args, **kwargs)

    return invoke


context_state = _lazy_handler(".context", "context_state")
issue_state = _lazy_handler(".github", "issue_state")
pull_request_state = _lazy_handler(".github", "pull_request_state")
issue_pull_requests_state = _lazy_handler(".links", "issue_pull_requests_state")
check_state = _lazy_handler(".live", "check_state")
review_state = _lazy_handler(".live", "review_state")
review_summary_state = _lazy_handler(".live", "review_summary_state")
workflow_state = _lazy_handler(".live", "workflow_state")

PROTOCOL = "2025-03-26"
MAX_LINE = 256 * 1024
_REPO = re.compile(r"^arthexis/[A-Za-z0-9_.-]{1,100}$")


def _tool(name, description, *, extra=None):
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": {
                "repository": {"type": "string"},
                "number": {"type": "integer", "minimum": 1},
                **(extra or {}),
            },
            "required": ["repository", "number"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True},
    }


_CONTEXT_SECTIONS = ("reviews", "checks", "workflows")


TOOLS = [
    _tool("pr", "Read bounded pull-request metadata."),
    _tool("issue", "Read bounded issue metadata."),
    _tool(
        "reviews",
        "Read a pull request's review state. Set summary_only=true for a decision "
        "and sampled thread counts without comments.",
        extra={"summary_only": {"type": "boolean", "default": False}},
    ),
    _tool("checks", "Read a pull request's CI checks."),
    _tool("workflows", "Read a pull request's workflow runs."),
    _tool("prs", "Find pull requests linked to an issue."),
    _tool(
        "context",
        "Read PR context. Omit sections for the full default, or select reviews, "
        "checks, and workflows. An empty array returns just the PR metadata. "
        "Set include_workflow_jobs=false for run summaries only.",
        extra={
            "include_workflow_jobs": {"type": "boolean", "default": True},
            "sections": {
                "type": "array",
                "items": {"type": "string", "enum": list(_CONTEXT_SECTIONS)},
                "maxItems": len(_CONTEXT_SECTIONS),
                "uniqueItems": True,
            },
        },
    ),
]


def _github_tool(name, description, properties, required, *, write=False):
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": not write,
            "destructiveHint": write,
            "idempotentHint": not write,
        },
    }


_REPOSITORY = {"type": "string"}
_NUMBER = {"type": "integer", "minimum": 1}
_TEXT = {"type": "string"}

TOOLS.extend(
    [
        _github_tool(
            "github_auth_status",
            "Check current GitHub account and known expiry without refreshing.",
            {},
            [],
        ),
        _github_tool(
            "github_check_annotations",
            "Read levels and reported diagnostic codes for one check. Untrusted annotation text is withheld.",
            {
                "repository": _REPOSITORY,
                "check_run_id": _NUMBER,
                "page": {**_NUMBER, "maximum": 1000},
                "limit": {**_NUMBER, "maximum": 50},
            },
            ["repository", "check_run_id"],
        ),
        _github_tool(
            "github_workflow_runs",
            "List bounded paginated Actions runs from reviewed repositories (limit 1–20; page 1–50).",
            {
                "repository": _REPOSITORY,
                "branch": _TEXT,
                "status": {
                    **_TEXT,
                    "enum": [
                        "queued",
                        "in_progress",
                        "completed",
                        "success",
                        "failure",
                        "cancelled",
                        "timed_out",
                        "neutral",
                    ],
                },
                "event": _TEXT,
                "limit": {**_NUMBER, "maximum": 20, "default": 10},
                "page": {**_NUMBER, "maximum": 50, "default": 1},
                "workflow_id": {**_NUMBER, "maximum": 10**18},
            },
            [],
        ),
        _github_tool(
            "github_workflow_status",
            "Read a run's latest jobs and step metadata.",
            {"repository": _REPOSITORY, "run_id": {**_NUMBER, "maximum": 10**18}},
            ["repository", "run_id"],
        ),
        _github_tool(
            "github_workflow_errors",
            "Read failed job/step metadata and bounded check-run diagnostic codes, "
            "including failures with no steps; no raw logs or annotation text.",
            {
                "repository": _REPOSITORY,
                "run_id": {**_NUMBER, "maximum": 10**18},
                "job_id": {**_NUMBER, "maximum": 10**18},
                "limit": {**_NUMBER, "maximum": 30, "default": 20},
            },
            ["repository", "run_id"],
        ),
        _github_tool(
            "github_branch_effective_rules",
            "Read the complete effective rules on one GitHub branch.",
            {"repository": _REPOSITORY, "branch": _TEXT},
            ["repository", "branch"],
        ),
        _github_tool(
            "github_commit_checks",
            "Read bounded and completeness-checked commit checks.",
            {"repository": _REPOSITORY, "sha": _TEXT},
            ["repository", "sha"],
        ),
        _github_tool(
            "github_workflow_list",
            "List workflows for one explicitly selected, verified owner repository.",
            {
                "repository": TARGET,
                "page": {**_NUMBER, "maximum": 50, "default": 1},
                "limit": {**_NUMBER, "maximum": 50, "default": 20},
            },
            ["repository"],
        ),
        _github_tool(
            "github_workflow_health",
            "Summarize only sampled recent GitHub Actions runs.",
            {
                "repository": _REPOSITORY,
                "branch": _TEXT,
                "limit": {**_NUMBER, "maximum": 20, "default": 10},
            },
            ["repository"],
        ),
        _github_tool(
            "github_workflow_dispatch",
            "Request workflow_dispatch on reviewed main using existing execute scope.",
            {
                "repository": _REPOSITORY,
                "workflow_id": _NUMBER,
                "ref": _TEXT,
                "inputs": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                },
            },
            ["repository", "workflow_id", "ref"],
            write=True,
        ),
        _github_tool(
            "github_workflow_cancel",
            "Request cancellation of one Actions run using execute scope.",
            {"repository": _REPOSITORY, "run_id": _NUMBER},
            ["repository", "run_id"],
            write=True,
        ),
    ]
)

# Local intelligence is dispatched only by repository identity, never by a host path.
_LOCAL_FIELDS = {
    "map": {"file_limit": {"type": "integer", "minimum": 1, "maximum": 100}},
    "files": {
        "kind": _TEXT,
        "extension": _TEXT,
        "package": _TEXT,
        "limit": {"type": "integer", "minimum": 1, "maximum": 100},
    },
    "symbols": {
        "file": _TEXT,
        "kind": _TEXT,
        "name": _TEXT,
        "package": _TEXT,
        "limit": {"type": "integer", "minimum": 1, "maximum": 100},
        "import_limit": {"type": "integer", "minimum": 0, "maximum": 100},
        "error_limit": {"type": "integer", "minimum": 0, "maximum": 30},
        "include_imports": {"type": "boolean"},
    },
    "relations": {
        "file": _TEXT,
        "symbol": _TEXT,
        "kind": _TEXT,
        "edge_limit": {"type": "integer", "minimum": 1, "maximum": 200},
        "node_limit": {"type": "integer", "minimum": 1, "maximum": 200},
        "error_limit": {"type": "integer", "minimum": 0, "maximum": 30},
    },
    "impact": {
        "file": _TEXT,
        "pr": _NUMBER,
        "issue": _NUMBER,
        "depth": {"type": "integer", "minimum": 0, "maximum": 3},
    },
    "code": {
        "file": _TEXT,
        "symbol": _TEXT,
        "start_line": _NUMBER,
        "end_line": _NUMBER,
        "context": {"type": "integer", "minimum": 0, "maximum": 10},
        "max_lines": {"type": "integer", "minimum": 1, "maximum": 160},
        "max_chars": {"type": "integer", "minimum": 1, "maximum": 12000},
    },
}
_LOCAL_DOCS = {
    "map": "Inspect the bounded Git-index repository structure.",
    "files": "List tracked repository files using bounded filters.",
    "symbols": "Find bounded Python symbol definitions and imports.",
    "relations": "Inspect conservative static dependency relationships.",
    "impact": "Inspect bounded change impact for a file, PR or issue.",
    "code": "Read a bounded Git-index source snippet by file or symbol.",
}
for _name, _fields in _LOCAL_FIELDS.items():
    TOOLS.append(
        _github_tool(
            _name,
            _LOCAL_DOCS[_name],
            {
                "repository": {
                    "type": "string",
                    "enum": [
                        "arthexis/gway-repo",
                        "arthexis/gway-remote",
                        "arthexis/ocpp-csms",
                    ],
                },
                **_fields,
            },
            ["repository"],
        )
    )


_REPO_OPERATIONS = {}
for _op, _fields in SCHEMAS.items():
    _name = "github_repo_" + _op
    TOOLS.append(
        _github_tool(
            _name,
            HELP[_op],
            _fields,
            required_fields(_op),
            write=_op not in ("inspect", "preview"),
        )
    )
    _REPO_OPERATIONS[_name] = partial(_lazy_handler(".repo_operations", "invoke"), _op)

_GITHUB_HANDLERS = {
    **_REPO_OPERATIONS,
    "github_auth_status": _lazy_handler(".auth_status", "invoke"),
    "github_check_annotations": _lazy_handler(".mcp_diagnostics", "check_annotations"),
    "github_workflow_runs": _lazy_handler(".mcp_workflows", "runs"),
    "github_workflow_status": _lazy_handler(".mcp_workflows", "status"),
    "github_workflow_errors": _lazy_handler(".mcp_workflows", "errors"),
    "github_branch_effective_rules": _lazy_handler(
        ".mcp_read", "branch_effective_rules"
    ),
    "github_commit_checks": _lazy_handler(".mcp_read", "commit_checks"),
    "github_workflow_list": _lazy_handler(".mcp_actions", "workflow_list"),
    "github_workflow_health": _lazy_handler(".mcp_actions", "workflow_health"),
    "github_workflow_dispatch": _lazy_handler(".mcp_actions", "workflow_dispatch"),
    "github_workflow_cancel": _lazy_handler(".mcp_actions", "workflow_cancel"),
}


def _invoke(name, args):
    if name in _LOCAL_FIELDS:
        return _lazy_handler(".mcp_local", "invoke")(name, args)
    if name in _GITHUB_HANDLERS:
        return _GITHUB_HANDLERS[name](args)
    required = {"repository", "number"}
    allowed = set(required)
    if name == "context":
        allowed.update(("include_workflow_jobs", "sections"))
    elif name == "reviews":
        allowed.add("summary_only")
    if (
        type(args) is not dict
        or not required <= set(args) <= allowed
        or (
            "include_workflow_jobs" in args
            and type(args["include_workflow_jobs"]) is not bool
        )
        or ("summary_only" in args and type(args["summary_only"]) is not bool)
        or type(args["number"]) is not int
        or args["number"] < 1
        or type(args["repository"]) is not str
        or not _REPO.fullmatch(args["repository"])
    ):
        raise ValueError("invalid_arguments")
    repository = args["repository"]
    number = args["number"]
    if name == "pr":
        return pull_request_state(number, repository=repository)
    if name == "issue":
        return issue_state(number, repository=repository)
    if name == "reviews":
        if args.get("summary_only", False):
            return review_summary_state(number, repository=repository)
        return review_state(number, repository=repository)
    if name == "checks":
        return check_state(number, repository=repository)
    if name == "workflows":
        return workflow_state(number, repository=repository)
    if name == "prs":
        return issue_pull_requests_state(number, repository=repository)
    if name == "context":
        options = {} if args.get("include_workflow_jobs", True) else {"job_limit": 0}
        if "sections" in args:
            sections = args["sections"]
            if (
                type(sections) is not list
                or len(sections) > len(_CONTEXT_SECTIONS)
                or any(
                    type(section) is not str or section not in _CONTEXT_SECTIONS
                    for section in sections
                )
                or len(set(sections)) != len(sections)
            ):
                raise ValueError("invalid_arguments")
            options.update(
                {f"include_{name}": name in sections for name in _CONTEXT_SECTIONS}
            )
        return context_state(
            pr=number,
            repository=repository,
            include_impact=False,
            parallel_live=True,
            **options,
        )
    raise ValueError("tool_not_found")


def _error(request_id, code, message):
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


_WORKFLOW_READS = frozenset(
    (
        "github_workflow_runs",
        "github_workflow_status",
        "github_workflow_errors",
        "github_workflow_list",
        "github_workflow_health",
    )
)
_WORKFLOW_INPUT_ERRORS = frozenset(
    (
        "invalid_arguments",
        "invalid_number",
        "invalid_filter",
        "invalid_ref",
        "repository_not_allowed",
        "repository_required_for_workflow",
    )
)
_WORKFLOW_UPSTREAM_ERRORS = frozenset(
    (
        "github_not_configured",
        "github_owner_mismatch",
        "github_read_not_verified",
        "github_http_401",
        "github_http_403",
        "github_http_404",
        "github_http_429",
        "github_unavailable",
        "github_response_too_large",
        "github_invalid_response",
        "github_jobs_truncated",
        "github_redirect_rejected",
        "github_run_identity_mismatch",
        "github_invalid_job_identity",
        "github_job_not_in_run_attempt",
        "github_check_identity_mismatch",
        "github_check_head_mismatch",
        "github_check_not_actions",
        "github_inconsistent_annotations",
    )
)


def _workflow_read_error(exc):
    """Return only stable safe reason codes; never transport exception text."""
    from .mcp_workflows import WorkflowError

    if isinstance(exc, ValueError):
        code = str(exc) if str(exc) in _WORKFLOW_INPUT_ERRORS else "invalid_arguments"
    elif isinstance(exc, WorkflowError):
        code = (
            str(exc) if str(exc) in _WORKFLOW_UPSTREAM_ERRORS else "github_unavailable"
        )
    else:
        code = "repository_operation_unavailable"
    return {
        "content": [
            {"type": "text", "text": json.dumps({"error": code}, sort_keys=True)}
        ],
        "isError": True,
    }


def respond(request):
    """Handle one JSON-RPC request without leaking upstream failures."""
    if type(request) is not dict or request.get("jsonrpc") != "2.0":
        return _error(None, -32600, "Invalid Request")
    request_id = request.get("id")
    if "id" not in request:
        return None
    method = request.get("method")
    params = request.get("params", {})
    if type(params) is not dict:
        return _error(request_id, -32602, "Invalid params")
    if method == "initialize":
        if params.get("protocolVersion") != PROTOCOL:
            return _error(request_id, -32602, "Unsupported protocol")
        result = {
            "protocolVersion": PROTOCOL,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "gway-repo", "version": "0.1.0"},
        }
    elif method == "tools/list":
        if params:
            return _error(request_id, -32602, "Invalid params")
        result = {"tools": TOOLS}
    elif method == "tools/call":
        name = params.get("name")
        arguments = params.get(
            "arguments", {} if name == "github_auth_status" else None
        )
        if name not in {tool["name"] for tool in TOOLS}:
            return _error(request_id, -32601, "Unknown tool")
        try:
            if arguments is None:
                raise ValueError("invalid_arguments")
            data = _invoke(name, arguments)
            payload = json.dumps(data, sort_keys=True, allow_nan=False)
            if len(payload.encode("utf-8")) > MAX_LINE // 2:
                raise ValueError("oversized_reply")
        except ValueError as exc:
            if name not in _WORKFLOW_READS:
                return _error(request_id, -32602, "Invalid arguments or result")
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": _workflow_read_error(exc),
            }
        except (RuntimeError, OSError, TypeError, LookupError) as exc:
            if name not in _WORKFLOW_READS:
                return _error(request_id, -32000, "Repository operation unavailable")
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": _workflow_read_error(exc),
            }
        result = {"content": [{"type": "text", "text": payload}]}
        if (
            (name in _REPO_OPERATIONS and "reason_code" in data)
            or (name == "github_workflow_dispatch" and data.get("accepted") is not True)
        ):
            result["isError"] = True
    else:
        return _error(request_id, -32601, "Method not found")
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def serve(stdin=sys.stdin, stdout=sys.stdout):
    for line in stdin:
        if len(line.encode("utf-8")) > MAX_LINE:
            continue
        try:
            response = respond(json.loads(line))
            if response is None:
                continue
            encoded = json.dumps(response, separators=(",", ":"), allow_nan=False)
            if len(encoded.encode("utf-8")) > MAX_LINE:
                continue
            stdout.write(encoded + "\n")
            stdout.flush()
        except (UnicodeError, ValueError, TypeError):
            continue


def main():
    serve()


if __name__ == "__main__":
    main()
