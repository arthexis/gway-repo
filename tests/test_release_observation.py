"""Disposable provider layout with a real Linux lock, never a real registry."""

import hashlib
import json
import os
import time

import pytest

from gway_repo import release_guard as guard
from gway_repo import release_observation as obs

REV = "a" * 40
OLD = "b" * 40
CHALLENGE = "c" * 64


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def layout(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / ".local/share/gway-repo"
    with guard.writer(root, "stage", REV):
        pass
    releases = root / "releases"
    releases.mkdir(mode=0o700)
    pins = {}
    for revision in (OLD, REV):
        folder = releases / revision
        folder.mkdir(mode=0o700)
        (folder / "bin").mkdir()
        exe = folder / "bin/gway-repo-mcp"
        exe.write_text(revision)
        exe.chmod(0o700)
        pins[revision] = digest(exe)
    checkout = root / "checkouts" / REV
    checkout.mkdir(parents=True)
    runner = checkout / "deploy.sh"
    runner.write_text("not executable code")
    runner.chmod(0o700)
    manifest = tmp_path / "repo.json"
    record = {
        "source_id": "repo",
        "revision": REV,
        "executable": str(exe),
        "argv": [str(exe)],
        "deployment": {
            "schema": 1,
            "checkout": str(checkout),
            "runner": str(runner),
            "revision": REV,
        },
    }
    manifest.write_text(json.dumps(record))
    manifest.chmod(0o600)
    monkeypatch.setattr(obs, "MANIFEST", manifest)
    monkeypatch.setattr(obs, "_ADMIN", os.getuid())
    info = (root / guard.LOCK).stat()
    return root, {
        "uid": os.getuid(),
        "lock": (info.st_dev, info.st_ino),
        "active": REV,
        "manifest_sha256": digest(manifest),
        "runner_sha256": digest(runner),
        "releases": pins,
        "deadline_ns": time.monotonic_ns() + 5_000_000_000,
    }


def test_continuous_native_hold_and_expiry(layout):
    root, args = layout
    with obs.observe(**args) as read:
        for action in ("stage", "publish", "prune"):
            with pytest.raises(BlockingIOError), guard.writer(root, action, REV):
                pytest.fail()
        row = read(CHALLENGE)
        assert row["launchers"] == 2
        assert row["backup_admitted"] is False
        assert row["external_effects"] == "unverified"
    with pytest.raises(ValueError):
        read("d" * 64)
    with guard.inventory(root) as sample:
        assert sample()["pending"] is None


def test_duplicate_challenge_invalidates_context(layout):
    _, args = layout
    with pytest.raises(ValueError), obs.observe(**args) as read:
        read(CHALLENGE)
        with pytest.raises(ValueError):
            read(CHALLENGE)


@pytest.mark.parametrize("fault", ["manifest", "runner", "retained", "lock", "stage"])
def test_change_before_exit(layout, fault):
    root, args = layout
    with pytest.raises(ValueError), obs.observe(**args) as read:
        read(CHALLENGE)
        if fault == "manifest":
            replacement = obs.MANIFEST.with_suffix(".new")
            replacement.write_bytes(obs.MANIFEST.read_bytes())
            replacement.replace(obs.MANIFEST)
        elif fault == "runner":
            (root / "checkouts" / REV / "deploy.sh").write_text("changed")
        elif fault == "retained":
            (root / "releases" / OLD / "bin/gway-repo-mcp").write_text("changed")
        elif fault == "lock":
            (root / guard.LOCK).rename(root / "old")
            (root / guard.LOCK).touch(mode=0o600)
        else:
            (root / "releases/.stage.12345678").mkdir(mode=0o700)


def test_interrupted_publication_preserved(layout):
    root, args = layout
    with pytest.raises(RuntimeError), guard.writer(root, "publish", REV):
        raise RuntimeError
    with pytest.raises(ValueError), obs.observe(**args):
        pytest.fail()
    with guard.inventory(root) as sample:
        assert sample()["pending"] == "publish"


def test_reject_mismatched_target_even_with_matching_manifest_digest(layout):
    _, args = layout
    row = json.loads(obs.MANIFEST.read_bytes())
    row["deployment"]["revision"] = OLD
    obs.MANIFEST.write_text(json.dumps(row))
    args["manifest_sha256"] = digest(obs.MANIFEST)
    with pytest.raises(ValueError), obs.observe(**args):
        pytest.fail()


def test_expired(layout):
    _, args = layout
    args["deadline_ns"] = time.monotonic_ns()
    with pytest.raises(ValueError), obs.observe(**args):
        pytest.fail()
