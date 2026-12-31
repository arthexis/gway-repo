import base64
import copy
import json

import pytest

from gway_repo.initializers import plan, preview_initializers

CI = "ci-base@pr-only-v1"
ANS = "ansibler@consumer-v1"


@pytest.fixture
def snapshot():
    return {
        "repository": "example/demo",
        "id": 42,
        "visibility": "private",
        "branch": "main",
        "head": "a" * 40,
        "origin": "existing",
        "files": {},
        "permissions": ["contents:read", "checks:read", "administration:read"],
        "prerequisites": ["python_package", "tests", "posix"],
        "rulesets": [{"name": "other"}],
    }


def preview(s, order=None):
    return plan(s, order or [CI, ANS], "python-service", "demo")


def test_order_repeat_and_layout(snapshot):
    original = copy.deepcopy(snapshot)
    a = preview(snapshot)
    assert a == preview(snapshot) and original == snapshot
    b = preview(snapshot, [ANS, CI])
    assert a["steps"] == b["steps"][::-1] and a["plan_digest"] != b["plan_digest"]
    ci, ans = a["steps"]
    assert ci["manifest"]["revision"] == "883d51552a22ac404782893d3968f143baaedf36"
    assert ans["manifest"]["revision"] == "574af61f672311f259b8875f87ae0d51da038d84"
    assert len(ci["files"]) == 4 and len(ans["files"]) == 10
    assert [f["path"] for f in ans["files"]].count("deploy.sh") == 1
    assert ans["files"][0]["mode"] == "100755"
    assert ci["missing_file_permissions"] == ["contents:write", "workflows:write"]
    assert not a["changed"] and not a["authorized"]


@pytest.mark.parametrize(
    "path",
    [
        "deploy.sh",
        "ansible",
        "ansible/hooks/cut",
        "ansible/release.yml",
        "deploy.sh/child",
        ".github/workflows/quality.yml",
    ],
)
def test_collision(snapshot, path):
    snapshot["files"][path] = {"mode": "120000", "sha256": "custom"}
    assert preview(snapshot)["status"] == "conflict"


def test_partial_and_drift(snapshot):
    file = preview(snapshot)["steps"][1]["files"][0]
    snapshot["files"]["deploy.sh"] = {
        "mode": "100755",
        "sha256": file["template_sha256"],
    }
    assert preview(snapshot)["steps"][1]["status"] == "partial"
    snapshot["files"]["deploy.sh"]["sha256"] = "changed"
    assert preview(snapshot)["status"] == "conflict"
    snapshot["uncertain"] = True
    assert preview(snapshot)["status"] == "blocked"


def test_created(snapshot):
    snapshot.update(origin="created", head=None, prerequisites=[])
    assert preview(snapshot)["blockers"] == ["creation_unconfirmed"]
    receipt = {
        "status": "created",
        "source": "local_receipt",
        "repository": "example/demo",
        "recorded_id": 42,
        "verify_before_retry": False,
    }
    snapshot["creation"] = receipt
    assert not preview(snapshot)["blockers"]
    assert preview(snapshot)["steps"][0]["status"] == "blocked"
    receipt["recorded_id"] = 43
    assert preview(snapshot)["blockers"]
    receipt.update(recorded_id=42, status="unknown")
    assert preview(snapshot)["blockers"]


def ci_step(snapshot):
    return plan(snapshot, [CI], "python-library")["steps"][0]


def test_bootstrap(snapshot):
    step = ci_step(snapshot)
    for f in step["files"]:
        snapshot["files"][f["path"]] = {
            "mode": f["mode"],
            "sha256": f["template_sha256"],
        }
    assert ci_step(snapshot)["status"] == "matching"
    assert ci_step(snapshot)["ruleset"]["status"] == "blocked"
    checks = [
        {"name": name, "app_id": 15368, "conclusion": "success"}
        for name in (
            "python / Quality",
            "python / Package",
            "python / Python compatibility",
            "Clean Install",
        )
    ]
    snapshot["run"] = {
        "repository_id": 42,
        "head": "a" * 40,
        "event": "pull_request",
        "base": "main",
        "checks": checks,
    }
    rules = ci_step(snapshot)["ruleset"]
    assert rules["status"] == "blocked" and rules["missing_permission"]
    snapshot["permissions"].append("administration:write")
    assert ci_step(snapshot)["ruleset"]["status"] == "review_required"
    desired = rules["desired"]
    assert desired["bypass_actors"] == []
    assert desired["conditions"]["ref_name"] == {
        "include": ["~DEFAULT_BRANCH"],
        "exclude": [],
    }
    snapshot["rulesets"].append(desired)
    assert ci_step(snapshot)["ruleset"]["status"] == "matching"
    for change in ({"name": "renamed"}, {"app_id": 2}, {"conclusion": "skipped"}):
        broken = copy.deepcopy(snapshot)
        broken["run"]["checks"][0].update(change)
        assert ci_step(broken)["ruleset"]["status"] == "blocked"
    for key, value in [
        ("head", "b" * 40),
        ("event", "push"),
        ("base", "other"),
        ("repository_id", 5),
        ("checks", checks[:-1]),
    ]:
        broken = dict(snapshot, run=dict(snapshot["run"], **{key: value}))
        assert ci_step(broken)["ruleset"]["status"] == "blocked"
    desired["enforcement"] = "disabled"
    assert ci_step(snapshot)["ruleset"]["status"] == "conflict"
    snapshot["permissions"].remove("administration:read")
    assert ci_step(snapshot)["ruleset"]["state"] == "unknown"
    assert snapshot["rulesets"][0] == {"name": "other"}


@pytest.mark.parametrize(
    "change",
    [
        {"initializers": [CI, CI]},
        {"initializers": ["ci-base@main"]},
        {"initializers": []},
        {"profile": "ansible-service"},
        {"provider": "../x"},
        {"apply": True},
        {"url": "https://example.test"},
    ],
)
def test_cli(snapshot, change):
    data = {
        "snapshot": snapshot,
        "initializers": [CI, ANS],
        "profile": "python-service",
        "provider": "demo",
    }

    def invoke(spec):
        return preview_initializers(
            specification=base64.b64encode(json.dumps(spec).encode()).decode()
        )

    assert invoke(data) == preview(snapshot)
    assert preview_initializers.__gway_mutates__ is False
    with pytest.raises(SystemExit, match="repo.invalid_initializer_plan"):
        invoke(dict(data, **change))


@pytest.mark.parametrize(
    "change",
    [
        {"visibility": "public"},
        {"id": True},
        {"files": {"../escape": {}}},
        {"apply": True},
    ],
)
def test_invalid_target(snapshot, change):
    with pytest.raises(ValueError):
        preview(dict(snapshot, **change))


def test_unrelated_readme_and_no_access(snapshot):
    snapshot["files"]["README.md"] = {"mode": "100644", "sha256": "custom"}
    assert ci_step(snapshot)["status"] == "planned"
    snapshot["permissions"] = []
    assert preview(snapshot)["blockers"] == ["contents_unavailable"]
    assert ci_step(snapshot)["ruleset"]["state"] == "unknown"


def test_template_evidence(snapshot):
    entry = {"mode": "100644", "sha256": "wrong"}
    snapshot["files"]["ansible/release.yml"] = entry
    assert preview(snapshot)["steps"][1]["status"] == "blocked"
    entry.update(
        text="",
        sha256="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    )
    assert preview(snapshot)["steps"][1]["status"] == "conflict"
