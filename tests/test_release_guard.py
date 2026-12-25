"""Disposable owner state only. No deployment service or privileged commands."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from gway_repo import release_guard as guard

REV = "a" * 40
HELPER = Path(guard.__file__).resolve()


@pytest.fixture
def root(tmp_path):
    return tmp_path / ".local/share/gway-repo"


@pytest.mark.parametrize("action", ["stage", "publish", "prune"])
def test_writer_and_inventory_exclude_each_other(root, action):
    with guard.writer(root, action, REV):
        with pytest.raises(BlockingIOError), guard.inventory(root):
            pytest.fail()
        with pytest.raises(BlockingIOError), guard.writer(root, "stage", REV):
            pytest.fail()
    with guard.inventory(root) as sample:
        before = sample()
        assert before == {
            "staging": 0,
            "pending": None,
            "releases": 0,
            "backup_admitted": False,
        }
        with pytest.raises(BlockingIOError), guard.writer(root, action, REV):
            pytest.fail()
        assert sample() == before
    with pytest.raises(ValueError):
        sample()


def test_reader_never_creates_missing_lock_or_root(root):
    with pytest.raises(FileNotFoundError), guard.inventory(root):
        pytest.fail()
    assert not root.exists()
    root.mkdir(mode=0o700, parents=True)
    with pytest.raises(FileNotFoundError), guard.inventory(root):
        pytest.fail()
    assert not list(root.iterdir())


@pytest.mark.parametrize("action", ["stage", "publish", "prune"])
def test_process_death_preserves_intent_and_blocks_restart(root, action):
    code = """import os,sys,runpy,pathlib
guard=runpy.run_path(sys.argv[1])
with guard["writer"](pathlib.Path(sys.argv[2]),sys.argv[3],sys.argv[4]):
 os._exit(19)
"""
    result = subprocess.run(
        [sys.executable, "-IB", "-c", code, str(HELPER), str(root), action, REV],
        check=False,
    )
    assert result.returncode == 19
    marker = root / guard.PENDING
    original = marker.read_bytes()
    for _ in range(2):
        with guard.inventory(root) as sample:
            assert sample()["pending"] == action
        with pytest.raises(ValueError), guard.writer(root, "stage", REV):
            pytest.fail()
    assert marker.read_bytes() == original


def test_only_real_ancestor_and_exact_revision_can_nest(tmp_path, root):
    def verify(action, sha):
        return subprocess.run(
            [sys.executable, "-IB", str(HELPER), action, sha],
            check=False,
            env={**os.environ, "HOME": str(tmp_path)},
            capture_output=True,
        ).returncode

    with guard.writer(root, "stage", REV):
        assert verify("verify-stage", REV) == 0
        assert verify("verify-publish", REV) != 0
    with guard.writer(root, "publish", REV):
        assert verify("verify-publish", REV) == 0
        assert verify("verify-stage", "b" * 40) != 0
    (root / guard.PENDING).write_text(
        json.dumps(
            {"operation": "publish", "revision": REV, "pid": os.getpid()},
            sort_keys=True,
        )
    )
    (root / guard.PENDING).chmod(0o600)
    assert verify("verify-publish", REV) != 0


def test_legacy_staging_and_unsafe_entries_block(root):
    with guard.writer(root, "stage", REV):
        (root / "releases").mkdir(mode=0o700)
    stage = root / "releases/.stage.12345678"
    stage.mkdir(mode=0o700)
    with guard.inventory(root) as sample:
        assert sample()["staging"] == 1
    with pytest.raises(ValueError), guard.writer(root, "publish", REV):
        pytest.fail()
    (root / "releases" / REV).symlink_to(stage)
    with guard.inventory(root) as sample, pytest.raises(ValueError):
        sample()


def test_replaced_lock_fails_closed(root):
    with pytest.raises(ValueError), guard.writer(root, "publish", REV):
        lock = root / guard.LOCK
        lock.rename(root / "other")
        lock.touch(mode=0o600)
    assert (root / guard.PENDING).exists()


def test_malformed_marker_never_looks_idle(root):
    with guard.writer(root, "prune", REV):
        pass
    marker = root / guard.PENDING
    marker.write_text("{}")
    marker.chmod(0o600)
    with guard.inventory(root) as sample, pytest.raises(ValueError):
        sample()
    assert marker.read_text() == "{}"
