import base64
import json
from copy import deepcopy
from unittest.mock import Mock

import pytest

from gway_repo.initializer_evidence import SCHEMA, Reader, review
from gway_repo.initializers import preview_initializers

TARGET = {"repository": "example/demo", "branch": "main", "id": 42, "head": "a" * 40}
REQUEST = {
    "target": TARGET,
    "initializers": ["ansibler@consumer-v1"],
    "profile": "python-service",
    "provider": "demo",
}
FILE = {"sha256": "a" * 64, "mode": "100644"}
POLICY = {
    "source": "organization",
    "version": "1",
    "effective": True,
    "id": 91,
    "definition": {
        "name": "org-policy",
        "enforcement": "active",
        "rules": [{"type": "deletion"}],
    },
}


@pytest.fixture
def obs():
    return {
        "observed_at": 1000,
        "complete": True,
        "policies": [],
        "snapshot": {
            **TARGET,
            "origin": "existing",
            "visibility": "private",
            "permissions": [
                "contents:read",
                "contents:write",
                "administration:read",
                "workflows:write",
            ],
            "prerequisites": ["posix", "tests", "python_package"],
            "files": {},
        },
    }


def run(obs, previous=None, *, second=None, request=REQUEST, now=1010):
    reader = Mock(spec_set=Reader)
    reader.read.side_effect = [obs, second or deepcopy(obs)]
    result = review(reader, request, previous, clock=lambda: now)
    assert not result["authorized"] and not result["changed"]
    return result


def test_repeat(obs):
    initial = run(obs)
    assert initial["status"] == "planned"
    assert initial == run(obs)
    obs["observed_at"] += 1
    assert initial == run(obs, initial["receipt"])
    prev = initial["receipt"].copy()
    prev["observed_at"] += 1
    assert run(obs, prev)["status"] == "drift"
    assert (
        run(obs, initial["receipt"], request=dict(REQUEST, provider="other"))["status"]
        == "drift"
    )


@pytest.mark.parametrize(
    "key,value",
    [
        ("id", 43),
        ("repository", "example/other"),
        ("branch", "other"),
        ("head", "b" * 40),
        ("files", {"README.md": FILE}),
        ("permissions", ["administration:read", "contents:read"]),
    ],
)
def test_drift(obs, key, value):
    receipt = run(obs)["receipt"]
    new = deepcopy(obs)
    new["snapshot"][key] = value
    assert run(obs, second=new)["status"] == "drift"
    assert run(new, receipt)["status"] == "drift"


@pytest.mark.parametrize(
    "name",
    [
        "Ansible",
        "ANSIBLE/other",
        "ansible/Hooks/cut/a",
        "ansible/hooks/CUT",
        "DEPLOY.sh/child",
        "ansible/README.MD/foo",
    ],
)
def test_alias(obs, name):
    obs["snapshot"]["files"][name] = FILE
    result = run(obs)
    assert result["status"] == "conflict" and "receipt" not in result


def test_ci_files(obs):
    request = {
        "target": TARGET,
        "initializers": ["ci-base@pr-only-v1"],
        "profile": "python-library",
    }
    result = run(obs, request=request)
    assert result["receipt"]["scope"] == "files"
    assert result["blockers"] == ["rules_blocked"]
    obs["snapshot"]["files"][".GitHub/workflows/unrelated.yml"] = FILE
    assert run(obs, request=request)["status"] == "conflict"


def test_inherited(obs):
    obs["policies"] = [deepcopy(POLICY)]
    result = run(obs)
    assert result["effective_ids"] == [91]
    assert "receipt" not in result and "overlap_review" in result["blockers"]
    obs["policies"][0]["effective"] = False
    receipt = run(obs)["receipt"]
    obs["policies"][0]["version"] = "2"
    assert run(obs, receipt)["status"] == "drift"
    obs["policies"].append(POLICY)
    assert run(obs)["status"] == "incomplete"


def test_stale(obs):
    receipt = run(obs)["receipt"]
    assert run(obs, now=999)["status"] == "stale"
    assert run(obs, now=1300)["status"] == "stale"
    obs["observed_at"] = 1299
    clock = Mock(side_effect=[1299, 1299, 1300])
    reader = Mock(spec_set=Reader)
    reader.read.return_value = obs
    assert review(reader, REQUEST, receipt, clock=clock)["status"] == "stale"


@pytest.mark.parametrize(
    "update",
    [
        {"complete": False},
        {"complete": 1},
        {"policies": None},
        {"snapshot": {}},
        {"policies": [{}]},
    ],
)
def test_incomplete(obs, update):
    result = run(dict(obs, **update))
    assert result["status"] == "incomplete" and "receipt" not in result


def test_reader_failure(obs):
    reader = Mock(spec_set=Reader)
    reader.read.side_effect = [obs, TimeoutError("private detail")]
    result = review(reader, REQUEST, clock=lambda: 1000)
    assert result["status"] == "incomplete" and "private" not in str(result)
    assert reader.read.call_count == 2
    reader.reset_mock()
    assert (
        review(reader, dict(REQUEST, target=dict(TARGET, repository="../x")))["status"]
        == "incomplete"
    )
    reader.read.assert_not_called()


def test_cli(obs, monkeypatch):
    monkeypatch.setattr(
        "gway_repo.initializer_evidence.review",
        lambda reader, request, previous: review(
            reader, request, previous, clock=lambda: 1010
        ),
    )
    data = {"schema": SCHEMA, "reads": [obs, obs], "request": REQUEST}
    encoded = base64.b64encode(json.dumps(data).encode()).decode()
    assert preview_initializers(specification=encoded) == run(obs)


def test_mode_change_and_incomplete_permissions(obs):
    obs["snapshot"]["files"]["notes"] = FILE.copy()
    receipt = run(obs)["receipt"]
    obs["snapshot"]["files"]["notes"]["mode"] = "100755"
    assert run(obs, receipt)["status"] == "drift"
    obs["snapshot"]["permissions"].remove("administration:read")
    assert run(obs)["status"] == "incomplete"


def test_effective_ci_policy(obs):
    request = {
        "target": TARGET,
        "initializers": ["ci-base@pr-only-v1"],
        "profile": "python-library",
    }
    step = run(obs, request=request)["preview"]["steps"][0]
    snapshot = obs["snapshot"]
    snapshot["files"] = {
        f["path"]: {"mode": f["mode"], "sha256": f["template_sha256"]}
        for f in step["files"]
    }
    snapshot["permissions"].append("checks:read")
    rule = step["ruleset"]["desired"]
    checks = rule["rules"][0]["parameters"]["required_status_checks"]
    snapshot["run"] = {
        "repository_id": 42,
        "head": TARGET["head"],
        "event": "pull_request",
        "base": "main",
        "checks": [
            {
                "name": c["context"],
                "app_id": c["integration_id"],
                "conclusion": "success",
            }
            for c in checks
        ],
    }
    obs["policies"] = [dict(POLICY, source="repository", definition=rule)]
    assert run(obs, request=request)["status"] == "matching"
    obs["policies"][0]["effective"] = False
    assert run(obs, request=request)["status"] == "blocked"
    rule["bypass_actors"].append({"actor_type": "RepositoryRole"})
    assert run(obs, request=request)["status"] == "conflict"
