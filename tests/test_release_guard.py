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


def test_supervised_child_extends_flock_after_parent_exit(root):
    # A pipe controls only this disposable subprocess. No host services.
    import select

    child = """import sys
print("ready",flush=True)
sys.stdin.readline()
"""
    code = """import os,sys,runpy,pathlib,subprocess
guard=runpy.run_path(sys.argv[1])
with guard["writer"](pathlib.Path(sys.argv[2]),'publish',sys.argv[3]) as check:
 subprocess.Popen([sys.executable,'-IB','-c',sys.argv[4]],pass_fds=(check.descriptor,))
 os._exit(19)
"""
    with subprocess.Popen(
        [sys.executable, "-IB", "-c", code, str(HELPER), str(root), REV, child],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as p:
        try:
            assert p.wait(timeout=10) == 19
            assert select.select([p.stdout], [], [], 10)[0]
            assert p.stdout.readline() == b"ready\n"
            with pytest.raises(BlockingIOError), guard.inventory(root):
                pytest.fail()
        finally:
            p.stdin.close()
        assert select.select([p.stdout], [], [], 10)[0]
        assert p.stdout.read() == b""
    with guard.inventory(root) as read:
        assert read()["pending"] == "publish"


@pytest.mark.parametrize(
    "outcome", ["ok", "other", "duplicate", "rollback", "missing", "unsafe"]
)
def test_publication_requires_real_postcondition(root, monkeypatch, outcome):
    executable = root / "releases" / REV / "bin/gway-repo-mcp"
    for path in [root, root / "releases", root / "releases" / REV, executable.parent]:
        path.mkdir(mode=0o700, parents=True)
    executable.touch(mode=0o755)
    # Simulate admin ownership only in the disposable manifest namespace.
    from types import SimpleNamespace

    def admin(info):
        if info.st_ino in (
            directory.stat().st_ino,
            manifest.stat().st_ino if manifest.exists() else None,
        ):
            return SimpleNamespace(
                **{
                    k: 0 if k in ("st_uid", "st_gid") else getattr(info, k)
                    for k in dir(info)
                    if k.startswith("st_")
                }
            )
        return info

    original = Path.lstat
    fstat = os.fstat
    monkeypatch.setattr(
        Path,
        "lstat",
        lambda p: admin(original(p)) if p in (manifest, directory) else original(p),
    )
    monkeypatch.setattr(os, "fstat", lambda fd: admin(fstat(fd)))
    # Fixture root itself remains owned by the writer.
    directory = root / "admin"
    directory.mkdir(mode=0o755)
    manifest = directory / "repo.json"
    monkeypatch.setattr(guard, "MANIFEST", manifest)
    data = json.dumps(guard._declaration(root, REV if outcome != "other" else "b" * 40))
    if outcome == "duplicate":
        data = '{"revision":"bad",' + data[1:]
    if outcome != "missing":
        manifest.write_text(data)
        manifest.chmod(0o666 if outcome == "unsafe" else 0o644)

    def run():
        guard._supervise(
            root,
            "publish",
            REV,
            root,
            [
                sys.executable,
                "-IB",
                "-c",
                "raise SystemExit(" + ("1" if outcome == "rollback" else "0") + ")",
            ],
        )

    if outcome == "ok":
        run()
    else:
        with pytest.raises((ValueError, OSError, subprocess.CalledProcessError)):
            run()
    assert (root / guard.PENDING).exists() == (outcome != "ok")


def test_lost_open_description_cannot_settle(root):
    with pytest.raises(ValueError), guard.writer(root, "publish", REV) as check:
        guard.fcntl.flock(check.descriptor, guard.fcntl.LOCK_UN)
    assert (root / guard.PENDING).exists()


def test_writer_history_and_torn_tail(root):
    log = root / ".release-events-v1"
    with guard.writer(root, "stage", REV):
        assert json.loads(log.read_bytes())["kind"] == "intent"
    previous = log.read_bytes()
    with guard.writer(root, "publish", REV):
        pass
    assert log.read_bytes().startswith(previous)
    rows = list(map(json.loads, log.read_bytes().splitlines()))
    assert [r["seq"] for r in rows] == [1, 2, 3, 4]
    assert [r["kind"] for r in rows] == ["intent", "returned"] * 2
    with log.open("ab") as stream:
        stream.write(b"{")
    with pytest.raises(ValueError), guard.writer(root, "stage", REV):
        pytest.fail()


def test_publication_controller_is_exact_committed_source(tmp_path):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    bootstrap = checkout / "bootstrap"
    bootstrap.mkdir()
    for name in ("controller.sh", "controller_probe.py", "run-playbook.sh"):
        (bootstrap / name).write_text("fixture " + name)
    subprocess.run(["git", "init", "-q", str(checkout)], check=True)
    subprocess.run(["git", "-C", str(checkout), "add", "bootstrap"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(checkout),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "-qm",
            "fixture",
        ],
        check=True,
    )
    sha = subprocess.check_output(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True
    ).strip()
    assert guard._publication_controller(checkout, sha) == bootstrap / "run-playbook.sh"
    (bootstrap / "controller.sh").write_text("changed fixture")
    with pytest.raises(ValueError):
        guard._publication_controller(checkout, sha)
