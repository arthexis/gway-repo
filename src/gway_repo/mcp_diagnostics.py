"""Bounded read-only diagnostics for failed GitHub Actions jobs."""

import re

from .mcp_read import _get_authorized
from .mcp_workflows import JOB, STEP, WorkflowError, _fields, _positive

# Match the existing owner-scoped MCP PR/issue/check read operations, not the
# narrower Actions mutation registry. GitHub independently authorizes access.
_OWNER_REPO = re.compile(r"arthexis/[A-Za-z0-9_.-]{1,100}")
_FAILURES = ("failure", "startup_failure", "action_required", "timed_out")
_MAX_JOBS = 5
_SHA = re.compile(r"[0-9a-f]{40}")

# GitHub can emit annotations before any workflow step runs. Treat all report
# text as untrusted, including text on checks owned by the GitHub Actions app.
# Export only fixed classifications, not arbitrary annotation strings or paths.
_SIGNATURES = {
    "account_payment_or_spending_limit": (
        (
            "job was not started because recent account payments have failed or "
            "your spending limit needs to be increased"
        ),
    ),
    "spending_limit": (
        "job was not started because you have exceeded your spending limit",
        "job was not started because your spending limit has been reached",
    ),
    "actions_disabled": (
        "github actions has been disabled for this repository",
        "github actions is disabled for this repository",
        "actions are disabled for this repository",
    ),
    "runner_unavailable": (
        "no runner matching the specified labels",
        "no runners matching the specified labels",
    ),
}


def _allow(repository):
    if (
        type(repository) is not str
        or _OWNER_REPO.fullmatch(repository) is None
        or repository.rsplit("/", 1)[1] in (".", "..")
    ):
        raise ValueError("repository_not_allowed")
    return repository


def _get(repository, path, params=None):
    return _get_authorized(_allow(repository), path, params)


def _check_id(repository, url):
    if type(url) is not str:
        return None
    prefix = "https://api.github.com/repos/" + repository + "/check-runs/"
    if not url.startswith(prefix):
        return None
    suffix = url[len(prefix) :]
    if re.fullmatch(r"[1-9][0-9]{0,17}", suffix) is None:
        return None
    return int(suffix)


def _matches(*values):
    evidence = set()
    for value in values:
        if not isinstance(value, str):
            continue
        normalized = " ".join(value.lower().split())
        for code, signatures in _SIGNATURES.items():
            if any(signature in normalized for signature in signatures):
                evidence.add(code)
    return sorted(evidence)


def _diagnostic(repository, job, limit):
    check_id = _check_id(repository, job.get("check_run_url"))
    result = {
        "check_run_id": check_id,
        "evidence_status": "unavailable",
        "error": None,
        "annotation_count": None,
        "annotations_examined": 0,
        "annotations_truncated": None,
        "reported_reason_codes": [],
        "reason_sources": {},
    }
    if check_id is None:
        result["error"] = "missing_or_invalid_check_run_reference"
        return result
    path = "check-runs/" + str(check_id)
    try:
        check = _get(repository, path)
        if not isinstance(check, dict) or check.get("id") != check_id:
            raise WorkflowError("github_check_identity_mismatch")
        # The authoritative job's check reference is the association. Check
        # the head too when available, but never compare against a PR's
        # potentially different synthetic merge SHA.
        job_sha = job.get("head_sha")
        check_sha = check.get("head_sha")
        if (
            isinstance(job_sha, str)
            and _SHA.fullmatch(job_sha)
            and check_sha != job_sha
        ):
            raise WorkflowError("github_check_head_mismatch")
        app = check.get("app")
        if not isinstance(app, dict) or app.get("slug") != "github-actions":
            raise WorkflowError("github_check_not_actions")
        output = check.get("output")
        if not isinstance(output, dict):
            raise WorkflowError("github_invalid_response")
        count = output.get("annotations_count")
        if type(count) is not int or count < 0:
            raise WorkflowError("github_invalid_response")
        result["annotation_count"] = count
        sources = result["reason_sources"]
        for code in _matches(output.get("title"), output.get("summary")):
            sources.setdefault(code, []).append("check_output")
        if count:
            annotations = _get(
                repository, path + "/annotations", {"per_page": limit, "page": 1}
            )
            if (
                not isinstance(annotations, list)
                or len(annotations) != min(count, limit)
                or any(not isinstance(item, dict) for item in annotations)
            ):
                raise WorkflowError("github_inconsistent_annotations")
            result["annotations_examined"] = len(annotations)
            for item in annotations:
                for code in _matches(item.get("title"), item.get("message")):
                    evidence = sources.setdefault(code, [])
                    if "annotation" not in evidence:
                        evidence.append("annotation")
        result["annotations_truncated"] = count > limit
        result["evidence_status"] = "partial" if count > limit else "complete"
    except WorkflowError as exc:
        # WorkflowError from the bounded reader consists of fixed error codes.
        result["error"] = str(exc)
        if result["annotation_count"] is not None:
            result["evidence_status"] = "partial"
    result["reported_reason_codes"] = sorted(result["reason_sources"])
    return result


def errors(args):
    if (
        type(args) is not dict
        or set(args) - {"repository", "run_id", "job_id", "limit"}
        or not {"repository", "run_id"} <= set(args)
    ):
        raise ValueError("invalid_arguments")
    repository = _allow(args["repository"])
    run_id = _positive(args["run_id"], 10**18)
    limit = _positive(args.get("limit", 20), 30)
    job_id = _positive(args["job_id"], 10**18) if "job_id" in args else None
    path = "actions/runs/" + str(run_id)
    run = _get(repository, path)
    if not isinstance(run, dict) or run.get("id") != run_id:
        raise WorkflowError("github_run_identity_mismatch")
    attempt = run.get("run_attempt")
    if type(attempt) is not int or attempt < 1:
        raise WorkflowError("github_invalid_response")
    # Use the observed attempt, not a moving 'latest' job listing.
    jobs = _get(
        repository, path + "/attempts/" + str(attempt) + "/jobs", {"per_page": 100}
    )
    if not isinstance(jobs, dict):
        raise WorkflowError("github_invalid_response")
    items = jobs.get("jobs")
    if (
        not isinstance(items, list)
        or type(jobs.get("total_count")) is not int
        or jobs["total_count"] != len(items)
        or len(items) > 100
    ):
        raise WorkflowError("github_jobs_truncated")
    seen = set()
    for job in items:
        if (
            not isinstance(job, dict)
            or type(job.get("id")) is not int
            or not 1 <= job["id"] <= 10**18
            or job["id"] in seen
            or job.get("run_id") != run_id
            or job.get("run_attempt", attempt) != attempt
        ):
            raise WorkflowError("github_invalid_job_identity")
        steps = job.get("steps")
        if steps is not None and (
            not isinstance(steps, list)
            or any(not isinstance(step, dict) for step in steps)
        ):
            raise WorkflowError("github_invalid_response")
        seen.add(job["id"])
    if job_id is not None and job_id not in seen:
        raise WorkflowError("github_job_not_in_run_attempt")
    failed = [
        job
        for job in items
        if job.get("conclusion") in _FAILURES
        and (job_id is None or job["id"] == job_id)
    ]
    selected = failed[:_MAX_JOBS]
    failures = []
    for job in selected:
        reported_steps = job.get("steps") or []
        steps = [
            _fields(step, STEP)
            for step in reported_steps
            if step.get("conclusion") == "failure"
        ]
        failures.append(
            {
                "job": _fields(job, JOB),
                "failed_steps": steps[:limit],
                "failed_steps_truncated": len(steps) > limit,
                "steps_reported": bool(reported_steps),
                "log_excerpt": "withheld_untrusted_build_output",
                "diagnostics": _diagnostic(repository, job, limit),
            }
        )
    return {
        "source": "github_live",
        "repository": repository,
        "run_id": run_id,
        "run_attempt": attempt,
        "failures": failures,
        "failed_job_count": len(failed),
        "failures_truncated": len(failed) > len(selected),
        "logs_available": False,
    }


def check_annotations(args):
    """Return one bounded page without exposing arbitrary annotation content."""
    if type(args) is not dict or set(args) - {
        "repository",
        "check_run_id",
        "page",
        "limit",
    }:
        raise ValueError("invalid_arguments")
    repository = _allow(args.get("repository"))
    check_id = _positive(args.get("check_run_id"), 10**18 - 1)
    page = _positive(args.get("page", 1), 1000)
    limit = _positive(args.get("limit", 20), 50)
    path = f"check-runs/{check_id}"
    check = _get(repository, path)
    if (
        type(check) is not dict
        or type(check.get("id")) is not int
        or check["id"] != check_id
    ):
        raise WorkflowError("github_check_identity_mismatch")
    output = check.get("output")
    count = output.get("annotations_count") if isinstance(output, dict) else None
    if type(count) is not int or count < 0:
        raise WorkflowError("github_invalid_response")
    offset = (page - 1) * limit
    expected = min(limit, max(0, count - offset))
    items = (
        _get(repository, path + "/annotations", {"per_page": limit, "page": page})
        if expected
        else []
    )
    if type(items) is not list or len(items) != expected:
        raise WorkflowError("github_inconsistent_annotations")
    annotations = []
    for index, item in enumerate(items, offset + 1):
        if type(item) is not dict or item.get("annotation_level") not in (
            "failure",
            "warning",
            "notice",
        ):
            raise WorkflowError("github_invalid_response")
        annotations.append(
            {
                "index": index,
                "level": item["annotation_level"],
                "reported_reason_codes": _matches(
                    item.get("title"), item.get("message")
                ),
            }
        )
    app = check.get("app")
    return {
        "source": "github_live",
        "repository": repository,
        "check_run_id": check_id,
        "github_actions": isinstance(app, dict) and app.get("slug") == "github-actions",
        "annotations": annotations,
        "text_withheld": True,
        "pagination": {
            "page": page,
            "per_page": limit,
            "total_count": count,
            "has_more": offset + limit < count,
        },
    }
