"""Local Linux writer exclusion. No service, broker admission or recovery action."""

import fcntl
import json
import os
import re
import stat
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

LOCK = ".deploy.lock"
PENDING = ".deploy.pending"
REVISION = re.compile("[0-9a-f]{40}")


def require(ok):
    if not ok:
        raise ValueError("unverified release state")


def _stamp(info):
    # Reading the directory or intent may advance atime.
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _directory(root):
    info = root.lstat()
    require(
        root.is_absolute()
        and root.resolve(strict=True) == root
        and stat.S_ISDIR(info.st_mode)
        and info.st_uid == os.geteuid()
        and stat.S_IMODE(info.st_mode) == 0o700
    )
    return info


def _private(path):
    info = path.lstat()
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and info.st_uid == os.geteuid()
        and stat.S_IMODE(info.st_mode) == 0o600
    )
    return info


def _sync(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def _hold(root, *, create):
    if create:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    parent = _directory(root)
    path = root / LOCK
    if os.path.lexists(path):
        _private(path)
    flags = os.O_CREAT | os.O_RDWR if create else os.O_RDONLY
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    live = True
    try:

        def check():
            require(
                live
                and os.path.samestat(parent, _directory(root))
                and os.path.samestat(_private(path), os.fstat(fd))
            )

        check()
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        check()
        yield check
        check()
    finally:
        live = False
        os.close(fd)


def _pending(root):
    path = root / PENDING
    if not os.path.lexists(path):
        return None
    info = _private(path)
    require(0 < info.st_size <= 512)
    raw = path.read_bytes()
    row = json.loads(raw)
    require(
        type(row) is dict
        and set(row) == {"operation", "revision", "pid"}
        and row["operation"] in ("stage", "publish", "prune")
        and type(row["pid"]) is int
        and row["pid"] > 0
        and REVISION.fullmatch(row["revision"])
        and raw == json.dumps(row, sort_keys=True).encode()
        and _stamp(_private(path)) == _stamp(info)
    )
    return row


def _scan(root):
    row = _pending(root)
    releases = root / "releases"
    staged = complete = 0
    if os.path.lexists(releases):
        before = _directory(releases)
        for entry in releases.iterdir():
            require(staged + complete < 4096)
            _directory(entry)
            if re.fullmatch(r"\.stage\.[A-Za-z0-9]{8}", entry.name):
                staged += 1
                continue
            require(REVISION.fullmatch(entry.name))
            exe = entry / "bin/gway-repo-mcp"
            info = exe.lstat()
            require(
                exe.resolve(strict=True) == exe
                and stat.S_ISREG(info.st_mode)
                and info.st_uid == os.geteuid()
                and info.st_nlink == 1
                and info.st_mode & 0o111
                and not info.st_mode & 0o022
            )
            complete += 1
        require(_stamp(before) == _stamp(_directory(releases)))
    return {
        "pending": row["operation"] if row else None,
        "staging": staged,
        "releases": complete,
        "backup_admitted": False,
    }


@contextmanager
def inventory(root):
    """Read-only existing lock. The sample expires when the context exits."""
    with _hold(root, create=False) as check:

        def sample():
            check()
            result = _scan(root)
            check()
            return result

        yield sample


@contextmanager
def writer(root, operation, revision):
    """Every failed operation leaves its intent for independent review."""
    require(operation in ("stage", "publish", "prune") and REVISION.fullmatch(revision))
    with _hold(root, create=True) as check:
        state = _scan(root)
        require(not state["pending"] and not state["staging"])
        row = {"operation": operation, "revision": revision, "pid": os.getpid()}
        marker = root / PENDING
        fd = os.open(
            marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600
        )
        with os.fdopen(fd, "wb") as stream:
            stream.write(json.dumps(row, sort_keys=True).encode())
            stream.flush()
            os.fsync(stream.fileno())
        _sync(root)
        check()
        require(_pending(root) == row)
        yield check
        check()
        require(not _scan(root)["staging"] and _pending(root) == row)
        marker.unlink()
        _sync(root)


def verify_enclosing(root, revision, operations):
    """A marker or environment variable alone cannot authorize nesting."""
    _directory(root)
    lock = _private(root / LOCK)
    row = _pending(root)
    require(row and row["revision"] == revision and row["operation"] in operations)
    pid = os.getppid()
    for _ in range(64):
        if pid == row["pid"]:
            break
        require(pid > 1)
        pid = int(
            next(
                line.split()[1]
                for line in Path(f"/proc/{pid}/status").read_text().splitlines()
                if line.startswith("PPid:")
            )
        )
    require(pid == row["pid"] and Path(f"/proc/{pid}").stat().st_uid == os.geteuid())
    device = f"{os.major(lock.st_dev):02x}:{os.minor(lock.st_dev):02x}:{lock.st_ino}"
    require(
        any(
            line.split()[1:6] == ["FLOCK", "ADVISORY", "WRITE", str(pid), device]
            for line in Path("/proc/locks").read_text().splitlines()
        )
    )
    require(_stamp(_private(root / LOCK)) == _stamp(lock) and _pending(root) == row)


def main(args):
    root = Path.home() / ".local/share/gway-repo"
    require(os.geteuid() != 0)
    if args == ["inventory"]:
        with inventory(root) as sample:
            print(json.dumps(sample()))
        return
    action, revision = args
    require(REVISION.fullmatch(revision))
    if action in ("verify-publish", "verify-stage"):
        verify_enclosing(
            root,
            revision,
            ("publish",) if action == "verify-publish" else ("stage", "publish"),
        )
        return
    require(action in ("stage", "publish"))
    checkout = Path(__file__).resolve().parents[2]
    command = ["/bin/bash", str(checkout / "deploy.sh"), "--held-sha", revision]
    if action == "publish":
        require(
            Path.home() == Path("/home/arthe")
            and os.uname().nodename.split(".")[0] == "gway-001"
        )
        command = [
            "ansible-playbook",
            "-i",
            "localhost,",
            str(checkout / "ansible/provider.yml"),
            "-e",
            "repo_revision=" + revision,
        ]
    with writer(root, action, revision):
        result = subprocess.run(
            command,
            check=True,
            cwd=checkout,
            stdout=subprocess.PIPE if action == "stage" else None,
        )
        if action == "stage":
            _sync(root / "releases")
    if action == "stage":
        sys.stdout.buffer.write(result.stdout)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError):
        sys.exit("Release busy, interrupted or unverifiable. Inspect owner state.")
