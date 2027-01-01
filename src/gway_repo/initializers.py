"""Offline simulation. All evidence is hypothetical, never admission."""

import base64
import hashlib
import json
import re
from dataclasses import asdict, dataclass
from typing import Literal, NotRequired, TypedDict

from .initializer_pins import CI, CONSUMER


@dataclass(frozen=True)
class Manifest:
    name: Literal["ci-base", "ansibler"]
    version: str
    revision: str
    profiles: tuple[str, ...]
    prerequisites: tuple[str, ...]


BASE = Manifest(
    "ci-base",
    "pr-only-v1",
    "883d51552a22ac404782893d3968f143baaedf36",
    ("python-library", "python-service"),
    ("python_package", "tests"),
)
ANS = Manifest(
    "ansibler",
    "consumer-v1",
    "574af61f672311f259b8875f87ae0d51da038d84",
    ("python-service",),
    ("posix",),
)
REGISTRY = {m.name + "@" + m.version: m for m in (BASE, ANS)}
CHECKS = (
    "python / Quality",
    "python / Package",
    "python / Python compatibility",
    "Clean Install",
)
APP = 15368


def require(ok):
    if not ok:
        raise ValueError("repo.invalid_initializer_plan")


def digest(data):
    return hashlib.sha256(
        json.dumps(
            data, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def fields(value, required, optional=()):
    require(
        type(value) is dict
        and set(required) <= value.keys() <= set(required) | set(optional)
    )


def output_files(manifest, provider):
    if manifest == BASE:
        for name, sha in sorted(CI.items()):
            yield ".github/workflows/" + name, sha, None
        return
    for path, name in (
        ("deploy.sh", "deploy.sh"),
        ("ansible/migrations/README.md", "migrations.md"),
        ("ansible/README.md", "README.md"),
        ("ansible/release.yml", "release.yml"),
    ):
        yield (
            path,
            CONSUMER[name],
            provider if name in ("README.md", "release.yml") else None,
        )
    for phase in ("pre_cut", "cut", "post_cut"):
        path = "ansible/hooks/" + phase + "/"
        yield path + "main.yml", CONSUMER["main.yml"], None
        yield path + "tasks/main.yml", CONSUMER["tasks.yml"], None


def inspect_file(path, expected, provider, files):
    # Snapshot entries are leaf nodes, including symlinks and submodules.
    parts = path.split("/")
    for name in files:
        if name == path:
            continue
        # Reject aliases of any shared directory, even for unrelated leaves.
        for wanted, actual in zip(parts, name.split("/"), strict=False):
            if wanted.casefold() != actual.casefold():
                break
            if wanted != actual:
                return "conflict"
        else:
            # One leaf would need to become a directory.
            return "conflict"
    if path not in files:
        return "missing"
    item = files[path]
    fields(item, ("mode", "sha256"), ("text",))
    if item["mode"] != ("100755" if path == "deploy.sh" else "100644"):
        return "conflict"
    if not provider:
        return "matching" if item["sha256"] == expected else "conflict"
    # Verify exact substitutions at pinned line positions without vendoring templates.
    raw = item.get("text")
    if (
        type(raw) is not str
        or hashlib.sha256(raw.encode()).hexdigest() != item["sha256"]
    ):
        return "unknown"
    lines = raw.splitlines(keepends=True)
    for index, marker in (
        [(12, "--provider ")]
        if path.endswith(".md")
        else [(2, 'provider: "'), (5, '  profile: "')]
    ):
        if index >= len(lines) or marker + provider not in lines[index]:
            return "conflict"
        lines[index] = lines[index].replace(marker + provider, marker + "@provider@", 1)
    return (
        "matching"
        if hashlib.sha256("".join(lines).encode()).hexdigest() == expected
        else "conflict"
    )


def rules(snapshot, ready):
    desired = {
        "name": "ci-base-v1",
        "target": "branch",
        "enforcement": "active",
        "bypass_actors": [],
        "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
        "rules": [
            {
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": True,
                    "required_status_checks": [
                        {"context": name, "integration_id": APP} for name in CHECKS
                    ],
                },
            }
        ],
    }
    observed = snapshot.get("rulesets")
    require(observed is None or type(observed) is list)
    state = "unknown"
    if "administration:read" in snapshot["permissions"] and observed is not None:
        for rule in observed:
            require(type(rule) is dict and type(rule.get("name")) is str)
        same = [r for r in observed if r["name"] == desired["name"]]
        state = (
            "missing"
            if not same
            else "matching"
            if digest(same) == digest([desired])
            else "conflict"
        )
    evidence = snapshot.get("run")
    expected = {
        "repository_id": snapshot["id"],
        "head": snapshot["head"],
        "event": "pull_request",
        "base": snapshot["branch"],
        "checks": [
            {"name": name, "app_id": APP, "conclusion": "success"} for name in CHECKS
        ],
    }
    verified = bool(
        snapshot["head"]
        and "checks:read" in snapshot["permissions"]
        and digest(evidence) == digest(expected)
    )
    return {
        "missing_permission": "administration:write" not in snapshot["permissions"],
        "desired": desired,
        "state": state,
        "checks_observed": verified,
        "status": "conflict"
        if state == "conflict"
        else "blocked"
        if not ready or not verified or state == "unknown"
        else "matching"
        if state == "matching"
        else "blocked"
        if "administration:write" not in snapshot["permissions"]
        else "review_required",
        "requires": "administration:write",
        "separate_approval": True,
    }


class ObservedFile(TypedDict):
    mode: Literal["100644", "100755", "120000", "160000"]
    sha256: str
    text: NotRequired[str]


class Snapshot(TypedDict):
    repository: str
    id: int
    visibility: Literal["private"]
    branch: str
    head: str | None
    origin: Literal["created", "existing"]
    files: dict[str, ObservedFile]
    permissions: list[str]
    prerequisites: list[str]
    creation: NotRequired[dict]
    uncertain: NotRequired[bool]
    rulesets: NotRequired[list[dict]]
    run: NotRequired[dict]


def validate_target(snapshot):
    repo = snapshot["repository"]
    require(
        type(repo) is str
        and re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", repo)
        and repo.split("/")[1] not in (".", "..")
    )
    require(type(snapshot["id"]) is int and snapshot["id"] > 0)
    require(
        type(snapshot["branch"]) is str
        and re.fullmatch(r"[\w.-]+", snapshot["branch"], re.ASCII)
    )
    branch = snapshot["branch"]
    require(
        not branch.startswith((".", "-"))
        and not branch.endswith((".", ".lock"))
        and ".." not in branch
    )
    head = snapshot["head"]
    require(head is None or (type(head) is str and re.fullmatch("[0-9a-f]{40}", head)))


def select(initializers, profile, provider):
    require(
        type(initializers) is list
        and initializers
        and all(type(i) is str and i in REGISTRY for i in initializers)
    )
    require(len(set(initializers)) == len(initializers))
    selected = [REGISTRY[i] for i in initializers]
    require(all(profile in m.profiles for m in selected))
    require(
        (type(provider) is str and re.fullmatch("[a-z][a-z0-9_-]{0,62}", provider))
        if ANS in selected
        else provider is None
    )
    return selected


def plan(
    snapshot: Snapshot,
    initializers: list[str],
    profile: str,
    provider: str | None = None,
) -> dict:
    fields(
        snapshot,
        (
            "repository",
            "id",
            "visibility",
            "branch",
            "head",
            "origin",
            "files",
            "permissions",
            "prerequisites",
        ),
        ("creation", "run", "rulesets", "uncertain"),
    )
    validate_target(snapshot)
    require(
        snapshot["visibility"] == "private"
        and snapshot["origin"] in ("created", "existing")
    )
    repo = snapshot["repository"]
    files = snapshot["files"]
    require(
        type(files) is dict
        and all(
            type(p) is str and not set(p.split("/")) & {"", ".", ".."} and "\\" not in p
            for p in files
        )
    )
    require(snapshot["head"] is not None or not files)
    for key in ("permissions", "prerequisites"):
        require(
            type(snapshot[key]) is list and all(type(x) is str for x in snapshot[key])
        )
    selected = select(initializers, profile, provider)
    require(
        set(snapshot["permissions"])
        <= {
            "administration:read",
            "administration:write",
            "checks:read",
            "contents:read",
            "contents:write",
            "workflows:write",
        }
    )
    require(set(snapshot["prerequisites"]) <= {"python_package", "tests", "posix"})
    require(type(snapshot.get("uncertain", False)) is bool)
    blockers = []
    if snapshot["origin"] == "created":
        receipt = snapshot.get("creation")
        if (
            type(receipt) is not dict
            or receipt.get("status") != "created"
            or receipt.get("repository") != repo
            or type(receipt.get("recorded_id")) is not int
            or receipt["recorded_id"] != snapshot["id"]
            or receipt.get("source") != "local_receipt"
            or receipt.get("verify_before_retry") is not False
        ):
            blockers.append("creation_unconfirmed")
    else:
        require("creation" not in snapshot)
    if snapshot.get("uncertain", False):
        blockers.append("reconciliation_required")
    if "contents:read" not in snapshot["permissions"]:
        blockers.append("contents_unavailable")
    steps = []
    occupied = set()
    for m in selected:
        outputs = []
        for path, sha, parameter in output_files(m, provider):
            require(path not in occupied)
            occupied.add(path)
            state = (
                inspect_file(path, sha, parameter, files) if not blockers else "unknown"
            )
            outputs.append(
                {
                    "path": path,
                    "template_sha256": sha,
                    "provider": parameter,
                    "mode": "100755" if path == "deploy.sh" else "100644",
                    "state": state,
                }
            )
        missing = sorted(set(m.prerequisites) - set(snapshot["prerequisites"]))
        states = {o["state"] for o in outputs}
        status = (
            "conflict"
            if "conflict" in states
            else "blocked"
            if missing or "unknown" in states
            else "matching"
            if states == {"matching"}
            else "partial"
            if "matching" in states
            else "planned"
        )
        permissions = ["contents:write"] + (["workflows:write"] if m == BASE else [])
        step = {
            "manifest": asdict(m),
            "source": "arthexis/" + m.name,
            "files": outputs,
            "missing_prerequisites": missing,
            "status": status,
            "file_permissions": permissions,
            "missing_file_permissions": sorted(
                set(permissions) - set(snapshot["permissions"])
            )
            if "missing" in states
            else [],
        }
        if m == BASE:
            step["ruleset"] = rules(snapshot, status == "matching")
        steps.append(step)
    statuses = {s["status"] for s in steps} | {
        s["ruleset"]["status"] for s in steps if "ruleset" in s
    }
    status = (
        "conflict"
        if "conflict" in statuses
        else "blocked"
        if blockers
        else "matching"
        if statuses == {"matching"}
        else "partial"
        if "matching" in statuses or "partial" in statuses
        else "blocked"
        if "blocked" in statuses
        else "planned"
    )
    result = {
        k: snapshot[k]
        for k in ("repository", "id", "branch", "head", "origin", "visibility")
    }
    result.update(
        profile=profile,
        simulation=True,
        changed=False,
        authorized=False,
        steps=steps,
        status=status,
        blockers=blockers,
        snapshot_digest=digest(snapshot),
    )
    return dict(result, plan_digest=digest(result))


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def preview_initializers(*, specification: str):
    """Preview a base64 encoded JSON initializer specification offline."""
    try:
        require(type(specification) is str and len(specification) <= 100000)
        data = json.loads(
            base64.b64decode(specification, validate=True).decode("utf-8"),
            object_pairs_hook=unique,
        )
        if type(data) is dict and "schema" in data:
            from .initializer_evidence import simulate

            return simulate(data)
        fields(data, ("snapshot", "initializers", "profile"), ("provider",))
        return plan(**data)
    except (TypeError, ValueError, RecursionError, OverflowError):
        raise SystemExit("repo.invalid_initializer_plan") from None


preview_initializers.__gway_mutates__ = False
