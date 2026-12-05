from __future__ import annotations

import pytest

from gway_repo import context as context_module


def test_context_requires_exactly_one_target() -> None:
    with pytest.raises(ValueError, match="exactly one"):
        context_module.context_state()

    with pytest.raises(ValueError, match="exactly one"):
        context_module.context_state(pr=1, issue=2)


def test_issue_context_uses_unified_envelope(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        context_module,
        "resolve_repository",
        lambda repository, path: "arthexis/demo",
    )
    monkeypatch.setattr(
        context_module,
        "issue_state",
        lambda number, **kwargs: {
            "kind": "issue",
            "number": number,
            "state": "open",
            "state_reason": None,
            "labels": ["bug"],
            "comments": 2,
        },
    )

    result = context_module.context_state(
        issue=7,
        repository="arthexis/demo",
        include_impact=False,
    )

    assert result["target"] == {"kind": "issue", "number": 7}
    assert result["included_sections"] == ["issue"]
    assert result["summary"]["labels"] == ["bug"]
    assert result["pull_request"] is None
    assert result["reviews"] is None
    assert result["checks"] is None
    assert result["workflows"] is None
    assert result["impact"] is None


def test_pr_context_reuses_head_sha(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        context_module,
        "resolve_repository",
        lambda repository, path: "arthexis/demo",
    )
    monkeypatch.setattr(
        context_module,
        "pull_request_state",
        lambda number, **kwargs: {
            "kind": "pull_request",
            "number": number,
            "state": "open",
            "draft": False,
            "mergeable": True,
            "mergeable_state": "clean",
            "head": {"sha": "head-sha"},
        },
    )
    monkeypatch.setattr(
        context_module,
        "review_state",
        lambda number, **kwargs: {
            "decision": "APPROVED",
            "unresolved_count": 0,
        },
    )

    received: list[tuple[str, str | None]] = []

    def fake_checks(number: int, **kwargs):
        received.append(("checks", kwargs.get("sha")))
        return {"problem_checks": [], "pending_checks": []}

    def fake_workflows(number: int, **kwargs):
        received.append(("workflows", kwargs.get("sha")))
        return {
            "runs": [
                {
                    "id": 1,
                    "name": "CI",
                    "status": "completed",
                    "conclusion": "success",
                }
            ]
        }

    monkeypatch.setattr(context_module, "check_state", fake_checks)
    monkeypatch.setattr(context_module, "workflow_state", fake_workflows)

    result = context_module.context_state(
        pr=9,
        repository="arthexis/demo",
        include_impact=False,
    )

    assert received == [("checks", "head-sha"), ("workflows", "head-sha")]
    assert result["head_sha"] == "head-sha"
    assert result["included_sections"] == [
        "pull_request",
        "reviews",
        "checks",
        "workflows",
    ]
    assert result["summary"]["attention"] is False


def test_pr_context_runs_independent_sections_with_same_head_and_skips_jobs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from threading import Barrier, Lock

    repo = "arthexis/demo"
    monkeypatch.setattr(
        context_module,
        "pull_request_state",
        lambda number, **kw: {
            "kind": "pull_request",
            "number": number,
            "state": "open",
            "head": {"sha": "exact-head"},
        },
    )
    concurrent = Barrier(2, timeout=2)
    peak = active = 0
    lock = Lock()

    def record(label, opts):
        nonlocal peak, active
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            if label in {"workflows", "reviews"}:
                concurrent.wait()
            if label in {"checks", "workflows"}:
                assert opts["sha"] == "exact-head"
            if label == "workflows":
                assert opts["job_limit"] == 0
                return {
                    "runs": [
                        {"name": "CI", "status": "completed", "conclusion": "success"}
                    ]
                }
            return {}

        finally:
            with lock:
                active -= 1

    for name in ("workflows", "reviews", "checks"):
        key = {
            "workflows": "workflow_state",
            "reviews": "review_state",
            "checks": "check_state",
        }[name]
        monkeypatch.setattr(
            context_module, key, lambda _, label=name, **opts: record(label, opts)
        )
    result = context_module.context_state(
        pr=9, repository=repo, include_impact=False, parallel_live=True, job_limit=0
    )
    assert peak == 2
    assert result["head_sha"] == "exact-head"
    assert result["workflows"]["jobs_included"] is False
    assert result["included_sections"] == [
        "pull_request",
        "reviews",
        "checks",
        "workflows",
    ]


def test_pr_context_can_disable_live_sections(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        context_module,
        "resolve_repository",
        lambda repository, path: "arthexis/demo",
    )
    monkeypatch.setattr(
        context_module,
        "pull_request_state",
        lambda number, **kwargs: {
            "state": "open",
            "draft": False,
            "mergeable": True,
            "mergeable_state": "clean",
            "head": {"sha": "head-sha"},
        },
    )

    def unexpected(*args, **kwargs):
        raise AssertionError("disabled live section was called")

    monkeypatch.setattr(context_module, "review_state", unexpected)
    monkeypatch.setattr(context_module, "check_state", unexpected)
    monkeypatch.setattr(context_module, "workflow_state", unexpected)

    result = context_module.context_state(
        pr=3,
        repository="arthexis/demo",
        include_reviews=False,
        include_checks=False,
        include_workflows=False,
        include_impact=False,
    )

    assert result["included_sections"] == ["pull_request"]
    assert result["reviews"] is None
    assert result["checks"] is None
    assert result["workflows"] is None
    assert result["impact"] is None


def test_pr_context_summary_surfaces_attention_items(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        context_module,
        "resolve_repository",
        lambda repository, path: "arthexis/demo",
    )
    monkeypatch.setattr(
        context_module,
        "pull_request_state",
        lambda number, **kwargs: {
            "state": "open",
            "draft": False,
            "mergeable": True,
            "mergeable_state": "blocked",
            "head": {"sha": "head-sha"},
        },
    )
    monkeypatch.setattr(
        context_module,
        "review_state",
        lambda number, **kwargs: {
            "decision": "CHANGES_REQUESTED",
            "unresolved_count": 2,
        },
    )
    monkeypatch.setattr(
        context_module,
        "check_state",
        lambda number, **kwargs: {
            "problem_checks": ["Quality"],
            "pending_checks": ["Package"],
        },
    )
    monkeypatch.setattr(
        context_module,
        "workflow_state",
        lambda number, **kwargs: {
            "runs": [
                {
                    "id": 1,
                    "name": "Clean Install",
                    "status": "completed",
                    "conclusion": "failure",
                },
                {
                    "id": 2,
                    "name": "Compatibility",
                    "status": "in_progress",
                    "conclusion": None,
                },
            ]
        },
    )

    result = context_module.context_state(
        pr=5,
        repository="arthexis/demo",
        include_impact=False,
    )
    summary = result["summary"]

    assert summary["review_decision"] == "CHANGES_REQUESTED"
    assert summary["unresolved_threads"] == 2
    assert summary["problem_checks"] == ["Quality"]
    assert summary["pending_checks"] == ["Package"]
    assert summary["failed_workflows"] == ["Clean Install"]
    assert summary["pending_workflows"] == ["Compatibility"]
    assert summary["attention"] is True


def test_pr_context_reuses_fetched_pull_for_impact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        context_module,
        "resolve_repository",
        lambda repository, path: "arthexis/demo",
    )
    pull = {
        "kind": "pull_request",
        "number": 9,
        "state": "open",
        "draft": False,
        "mergeable": True,
        "mergeable_state": "clean",
        "head": {"sha": "head-sha"},
        "files": [],
        "files_truncated": False,
    }
    monkeypatch.setattr(
        context_module,
        "pull_request_state",
        lambda number, **kwargs: pull,
    )

    received: list[dict[str, object]] = []

    def fake_impact(item: dict[str, object], **kwargs):
        received.append(item)
        return {
            "kind": "impact",
            "available": True,
            "basis": {"authoritative": True},
            "summary": {"changed_symbols": 2, "dependents": 3, "tests": 4},
        }

    monkeypatch.setattr(context_module, "impact_for_pull_state", fake_impact)

    result = context_module.context_state(
        pr=9,
        repository="arthexis/demo",
        include_reviews=False,
        include_checks=False,
        include_workflows=False,
    )

    assert received == [pull]
    assert result["included_sections"] == ["pull_request", "impact"]
    assert result["summary"]["impact_available"] is True
    assert result["summary"]["impact_authoritative"] is True
    assert result["summary"]["changed_symbols"] == 2
    assert result["summary"]["dependent_symbols"] == 3
    assert result["summary"]["relevant_tests"] == 4


def test_issue_context_adds_aggregate_impact(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        context_module,
        "resolve_repository",
        lambda repository, path: "arthexis/demo",
    )
    monkeypatch.setattr(
        context_module,
        "issue_state",
        lambda number, **kwargs: {
            "kind": "issue",
            "number": number,
            "state": "open",
            "state_reason": None,
            "labels": [],
            "comments": 0,
        },
    )
    monkeypatch.setattr(
        context_module,
        "impact_state",
        lambda **kwargs: {
            "kind": "impact",
            "available": True,
            "basis": {"authoritative": False},
            "summary": {"changed_symbols": 5, "dependents": 8, "tests": 3},
            "pull_requests": [{"number": 10}, {"number": 11}],
        },
    )

    result = context_module.context_state(issue=7, repository="arthexis/demo")

    assert result["included_sections"] == ["issue", "impact"]
    assert result["impact"]["pull_requests"] == [{"number": 10}, {"number": 11}]
    assert result["summary"]["impact_available"] is True
    assert result["summary"]["impact_authoritative"] is False
    assert result["summary"]["changed_symbols"] == 5


def test_issue_context_keeps_base_packet_when_impact_lookup_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        context_module,
        "resolve_repository",
        lambda repository, path: "arthexis/demo",
    )
    monkeypatch.setattr(
        context_module,
        "issue_state",
        lambda number, **kwargs: {
            "kind": "issue",
            "number": number,
            "state": "open",
            "labels": [],
            "comments": 0,
        },
    )

    def fail_impact(**kwargs):
        raise RuntimeError("GitHub unavailable")

    monkeypatch.setattr(context_module, "impact_state", fail_impact)

    result = context_module.context_state(issue=7, repository="arthexis/demo")

    assert result["issue"]["number"] == 7
    assert result["impact"]["available"] is False
    assert result["summary"]["impact_available"] is False
