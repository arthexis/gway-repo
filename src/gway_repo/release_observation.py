"""Local publication observations only. No command, install or admission path."""

import hashlib
import json
import os
import re
import stat
import time
from contextlib import contextmanager
from pathlib import Path

from . import release_guard as guard
from .release_guard import require

_ADMIN = 0
MANIFEST = Path("/etc/gway-mcp-providers/repo.json")
DIGEST = re.compile("[0-9a-f]{64}")


def _read(path, uid, expected, *, executable):
    before = path.lstat()
    limit = 1024 * 1024 if executable else 8192
    require(
        path.resolve(strict=True) == path
        and before.st_uid == uid
        and stat.S_ISREG(before.st_mode)
        and before.st_nlink == 1
        and not before.st_mode & 0o022
        and (not executable or before.st_mode & 0o111)
        and 0 < before.st_size <= limit
    )
    stamp = guard._stamp(before)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        require(guard._stamp(os.fstat(fd)) == stamp)
        data = stream.read(limit + 1)
        require(guard._stamp(os.fstat(fd)) == stamp == guard._stamp(path.lstat()))
    require(len(data) == before.st_size)
    require(hashlib.sha256(data).hexdigest() == expected)
    return data, stamp


def _unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def _manifest(root, active, digest):
    folder = MANIFEST.parent.lstat()
    require(
        stat.S_ISDIR(folder.st_mode)
        and folder.st_uid == _ADMIN
        and not folder.st_mode & 0o022
    )
    data, stamp = _read(MANIFEST, _ADMIN, digest, executable=False)
    row = json.loads(data, object_pairs_hook=_unique)
    exe = str(root / "releases" / active / "bin/gway-repo-mcp")
    checkout = root / "checkouts" / active
    expected = {
        "source_id": "repo",
        "revision": active,
        "executable": exe,
        "argv": [exe],
        "deployment": {
            "schema": 1,
            "checkout": str(checkout),
            "runner": str(checkout / "deploy.sh"),
            "revision": active,
        },
    }
    require(row == expected and type(row["deployment"]["schema"]) is int)
    return guard._stamp(folder), stamp


def _held(root, lock):
    info = guard._private(root / guard.LOCK)
    require((info.st_dev, info.st_ino) == lock)
    device = f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino}"
    expected = ["FLOCK", "ADVISORY", "WRITE", str(os.getpid()), device, "0", "EOF"]
    require(
        any(
            line.split()[1:] == expected
            for line in Path("/proc/locks").read_text().splitlines()
        )
    )
    return guard._stamp(info)


@contextmanager
def observe(
    *, uid, lock, active, manifest_sha256, runner_sha256, releases, deadline_ns
):
    """Pin the complete launcher set while retaining the native inventory lock."""
    require(type(uid) is int and uid == os.getuid() == os.geteuid() != 0)
    require(type(lock) is tuple and len(lock) == 2)
    require(all(type(x) is int for x in lock))
    require(
        type(deadline_ns) is int
        and 0 < deadline_ns - time.monotonic_ns() <= 30_000_000_000
    )
    require(type(releases) is dict and active in releases and 0 < len(releases) <= 4096)
    releases = releases.copy()
    for revision, digest in releases.items():
        require(guard.REVISION.fullmatch(revision) and DIGEST.fullmatch(digest))
    require(DIGEST.fullmatch(manifest_sha256) and DIGEST.fullmatch(runner_sha256))
    root = Path.home() / ".local/share/gway-repo"
    pid = os.getpid()
    live = True
    used = set()

    def check():
        require(live and pid == os.getpid() and time.monotonic_ns() < deadline_ns)
        return _held(root, lock)

    with guard.inventory(root) as inventory:

        def measure():
            held = check()
            before = _manifest(root, active, manifest_sha256)
            state = inventory()
            require(
                state["pending"] is None
                and state["staging"] == 0
                and state["releases"] == len(releases)
            )
            runner = root / "checkouts" / active / "deploy.sh"
            _, identity = _read(runner, uid, runner_sha256, executable=True)
            stamps = []
            for revision, digest in sorted(releases.items()):
                require(time.monotonic_ns() < deadline_ns)
                path = root / "releases" / revision / "bin/gway-repo-mcp"
                _, stamp = _read(path, uid, digest, executable=True)
                stamps.append(stamp)
            require(inventory() == state)
            require(before == _manifest(root, active, manifest_sha256))
            require(check() == held)
            return held, before, identity, tuple(stamps)

        baseline = measure()

        def sample(challenge):
            nonlocal live
            try:
                require(DIGEST.fullmatch(challenge) and challenge not in used)
                used.add(challenge)
                require(measure() == baseline)
                return {
                    "challenge": challenge,
                    "observed_ns": time.monotonic_ns(),
                    "revision": active,
                    "manifest_sha256": manifest_sha256,
                    "lock": lock,
                    "launchers": len(releases),
                    "external_effects": "unverified",
                    "backup_admitted": False,
                }
            except BaseException:
                live = False
                raise

        try:
            yield sample
            require(measure() == baseline)
        finally:
            live = False
