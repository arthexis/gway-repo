"""Read-only, normalized evidence boundary for offline initializer planning."""

import hashlib
import re
import time
from collections.abc import Callable
from copy import deepcopy
from typing import Literal, NotRequired, Protocol, TypedDict

from .initializers import (
    Snapshot,
    digest,
    fields,
    plan,
    require,
    select,
    validate_target,
)

SCHEMA = "initializer-observation/v1"
MAX_AGE = 300


class Target(TypedDict):
    repository: str
    id: int
    branch: str
    head: str | None


class Request(TypedDict):
    target: Target
    initializers: list[str]
    profile: str
    provider: NotRequired[str]


class Ruleset(TypedDict):
    id: int
    source: Literal["repository", "organization", "enterprise"]
    version: str
    effective: bool
    definition: dict


class Observation(TypedDict):
    observed_at: int
    complete: bool
    snapshot: Snapshot
    policies: list[Ruleset]


class Reader(Protocol):
    def read(self, target: Target) -> Observation:
        """Read complete normalized evidence, including inherited policies."""
        ...


class Receipt(TypedDict):
    schema: str
    observed_at: int
    target: Target
    request_digest: str
    evidence_digest: str
    plan_digest: str
    receipt_digest: str
    scope: Literal["files", "review"]


class Review(TypedDict):
    status: str
    changed: Literal[False]
    authorized: Literal[False]
    simulation: Literal[True]
    preview: NotRequired[dict]
    receipt: NotRequired[Receipt]
    effective_ids: NotRequired[list[int]]
    blockers: NotRequired[list[str]]


def _result(status: str) -> Review:
    return {"status": status, "changed": False, "authorized": False, "simulation": True}


def _fresh(stamp: int, now: int) -> bool:
    return type(stamp) is int and 0 < stamp <= now < stamp + MAX_AGE


def _policies(items: list[Ruleset]) -> tuple[list[dict], list[int], list[str]]:
    require(type(items) is list)
    seen = set()
    effective = []
    local = []
    blockers = []
    for item in items:
        fields(item, Ruleset.__annotations__)
        number = item["id"]
        require(type(number) is int and number > 0 and number not in seen)
        seen.add(number)
        require(item["source"] in ("repository", "organization", "enterprise"))
        require(type(item["version"]) is str and item["version"].strip())
        require(type(item["effective"]) is bool)
        rule = item["definition"]
        require(
            type(rule) is dict
            and type(rule.get("name")) is str
            and rule["name"].strip()
        )
        owned = item["source"] == "repository"
        if owned:
            local.append(rule)
        require(rule.get("enforcement") in ("active", "disabled", "evaluate"))
        require(
            type(rule.get("rules")) is list
            and all(
                type(r) is dict and type(r.get("type")) is str and r["type"]
                for r in rule["rules"]
            )
        )
        if item["effective"]:
            require(rule["enforcement"] == "active" and rule["rules"])
            effective.append(number)
            if not owned or rule["name"] != "ci-base-v1":
                blockers.append("overlap_review")
        elif rule["name"] == "ci-base-v1":
            blockers.append("ineffective_policy")
        if not owned and rule["name"] == "ci-base-v1":
            blockers.append("inherited_name_conflict")
    return local, sorted(effective), sorted(set(blockers))


def _normalize(observation: Observation):
    fields(observation, Observation.__annotations__)
    require(observation["complete"] is True)
    snapshot = deepcopy(observation["snapshot"])
    require(type(snapshot) is dict and "rulesets" not in snapshot)

    require({"contents:read", "administration:read"} <= set(snapshot["permissions"]))
    for path, entry in snapshot["files"].items():
        fields(entry, ("mode", "sha256"), ("text",))
        require(entry["mode"] in ("100644", "100755", "120000", "160000"))
        require(re.fullmatch("[0-9a-f]{64}", entry["sha256"]))
        require("\x00" not in path)
        if "text" in entry:
            require(
                type(entry["text"]) is str
                and hashlib.sha256(entry["text"].encode()).hexdigest()
                == entry["sha256"]
            )
    local, effective, blockers = _policies(observation["policies"])
    snapshot["rulesets"] = local
    return snapshot, effective, blockers


def review(
    reader: Reader,
    request: Request,
    previous: Receipt | None = None,
    *,
    clock: Callable[[], float] = time.time,
) -> Review:
    """Two independent reads per review. Never treat a receipt as approval."""
    try:
        request = deepcopy(request)
        fields(request, ("target", "initializers", "profile"), ("provider",))
        target = request["target"]
        fields(target, Target.__annotations__)
        validate_target(target)
        select(request["initializers"], request["profile"], request.get("provider"))
        if previous is not None:
            previous = deepcopy(previous)
            fields(previous, Receipt.__annotations__)
            if previous["request_digest"] != digest(request) or previous[
                "receipt_digest"
            ] != digest({k: v for k, v in previous.items() if k != "receipt_digest"}):
                return _result("drift")
            if not _fresh(previous["observed_at"], int(clock())):
                return _result("stale")
        first = deepcopy(reader.read(deepcopy(target)))
        second = deepcopy(reader.read(deepcopy(target)))
        now = int(clock())
        if not all(_fresh(x["observed_at"], now) for x in (first, second)):
            return _result("stale")
        if first["observed_at"] > second["observed_at"] or (
            previous is not None and first["observed_at"] < previous["observed_at"]
        ):
            return _result("stale")
        if any(x["complete"] is not True for x in (first, second)):
            return _result("incomplete")
        evidence = digest({k: v for k, v in second.items() if k != "observed_at"})
        if evidence != digest({k: v for k, v in first.items() if k != "observed_at"}):
            return _result("drift")
        if digest({k: second["snapshot"][k] for k in target}) != digest(target):
            return _result("drift")
        snapshot, effective, blockers = _normalize(second)
        preview = plan(
            snapshot,
            request["initializers"],
            request["profile"],
            request.get("provider"),
        )
        stamp = (
            previous["observed_at"] if previous is not None else second["observed_at"]
        )
        payload = {
            "schema": SCHEMA,
            "scope": "files"
            if any(
                s.get("ruleset", {}).get("status") == "blocked"
                for s in preview["steps"]
            )
            else "review",
            "observed_at": stamp,
            "target": target,
            "request_digest": digest(request),
            "evidence_digest": evidence,
            "plan_digest": preview["plan_digest"],
        }
        receipt: Receipt = {**payload, "receipt_digest": digest(payload)}
        if previous is not None and digest(previous) != digest(receipt):
            return _result("drift")
        final_now = int(clock())
        if (
            not _fresh(first["observed_at"], final_now)
            or not _fresh(stamp, final_now)
            or not _fresh(second["observed_at"], final_now)
        ):
            return _result("stale")
        for step in preview["steps"]:
            if step["missing_file_permissions"]:
                blockers.append("file_permissions_missing")
            if step["status"] == "blocked":
                blockers.append("files_blocked")
            if step.get("ruleset", {}).get("status") == "blocked":
                blockers.append("rules_blocked")
        blockers.extend(preview["blockers"])
        status = preview["status"]
        if blockers and status != "conflict":
            status = "blocked"
        result = _result(status)
        result.update(
            preview=preview, effective_ids=effective, blockers=sorted(set(blockers))
        )
        if status != "conflict" and set(blockers) <= {"rules_blocked"}:
            # Pending first PR checks can coexist with a file-only plan.
            if blockers and not any(
                f["state"] == "missing"
                for step in preview["steps"]
                for f in step["files"]
            ):
                return result
            result["receipt"] = receipt
        return result
    except (
        KeyError,
        AttributeError,
        ValueError,
        TypeError,
        OverflowError,
        RecursionError,
        OSError,
        StopIteration,
    ):
        return _result("incomplete")


def simulate(data: dict) -> Review:
    fields(data, ("schema", "request", "reads"), ("previous",))
    require(
        data["schema"] == SCHEMA
        and type(data["reads"]) is list
        and len(data["reads"]) == 2
    )
    if "previous" in data:
        require(type(data["previous"]) is dict)
    reads = iter(data["reads"])

    class Fixture:
        def read(self, target: Target) -> Observation:
            return next(reads)

    return review(Fixture(), data["request"], data.get("previous"))
