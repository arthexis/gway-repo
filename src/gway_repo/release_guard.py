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
    held = False
    pid = os.getpid()
    try:

        def check():
            require(
                live
                and os.path.samestat(parent, _directory(root))
                and os.path.samestat(_private(path), os.fstat(fd))
            )

            if held:
                info = os.fstat(fd)
                dev = f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino}"
                require(
                    os.getpid() == pid
                    and any(
                        line.split()[2:]
                        == ["FLOCK", "ADVISORY", "WRITE", str(pid), dev, "0", "EOF"]
                        and line.startswith("lock:")
                        for line in Path(f"/proc/self/fdinfo/{fd}")
                        .read_text()
                        .splitlines()
                    )
                )

        check()
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        held = True
        check()
        check.descriptor = fd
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


def _archived(root, raw):
    """Require an independently sealed byte-for-byte checkpoint before rotation."""
    import hashlib
    import stat

    tip = hashlib.sha256(raw).hexdigest()
    archive = Path("/var/lib/gway-box/release-checkpoints") / root.name / tip
    for parent in archive.parents:
        info = parent.lstat()
        if info.st_uid or not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o022:
            raise ValueError("unsafe checkpoint authority")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(archive, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not (
            stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1
            and info.st_uid == 0
            and stat.S_IMODE(info.st_mode) == 0o440
            and info.st_gid == os.getegid()
            and stream.read(4194305) == raw
            and os.path.samestat(archive.lstat(), info)
        ):
            raise ValueError("unverified checkpoint")
    chain = hashlib.sha256()
    start = None
    generation = None
    for seq, line in enumerate(raw.splitlines(keepends=True), 1):
        row = json.loads(line)
        if generation is None:
            generation = row["generation"]
        if not (
            row.pop("seq") == seq
            and row.pop("previous") == chain.hexdigest()
            and row["generation"] == generation
            and row["uid"] == os.geteuid()
            and row["resource"] == root.name
            and row["node"] == os.uname().nodename
            and row.pop("kind") == ("intent" if seq % 2 else "returned")
        ):
            raise ValueError("checkpoint discontinuity")
        if seq % 2:
            start = row
        elif start != row:
            raise ValueError("unmatched checkpoint entry")
        else:
            start = None
        chain.update(line)
    if start is not None or not raw:
        raise ValueError("incomplete checkpoint")
    return tip


def _record(root, operation, targets, intent=None):
    """Record local facts only. A sealed independent checkpoint is still required."""
    import hashlib
    import stat

    path = root / ".release-events-v1"
    flags = os.O_APPEND | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    if intent is None:
        flags |= os.O_CREAT
    with os.fdopen(os.open(path, flags, 0o600), "r+b", buffering=0) as stream:
        info = os.fstat(stream.fileno())
        if not (
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.geteuid()
            and stat.S_IMODE(info.st_mode) == 0o600
            and info.st_nlink == 1
            and os.path.samestat(info, path.lstat())
            and info.st_size <= 4194304
        ):
            raise ValueError("unsafe release sequence")
        raw = stream.read(4194305)
        if len(raw) != info.st_size or (raw and not raw.endswith(b"\n")):
            raise ValueError("torn release sequence")
        seq = raw.count(b"\n") + 1
        tail = json.loads(raw[:-1].rsplit(b"\n", 1)[-1]) if raw else {}
        generation = tail["generation"] if raw else os.urandom(32).hex()
        previous = hashlib.sha256(raw).hexdigest()
        if tail.get("seq", 0) != seq - 1 or (intent and intent != previous):
            raise ValueError("release sequence changed")
        lock = (root / ".deploy.lock").lstat()
        event = {
            "generation": generation,
            "seq": seq,
            "previous": previous,
            "kind": "returned" if intent else "intent",
            "resource": root.name,
            "operation": operation,
            "targets": targets,
            "uid": os.geteuid(),
            "node": os.uname().nodename,
            "lock": [lock.st_dev, lock.st_ino],
            "boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        }
        data = json.dumps(event, sort_keys=True, separators=(",", ":")).encode() + b"\n"
        # Reserve space for the matching return before any mutation.
        space = len(data) if intent else 2 * len(data) + 16
        if seq > (8192 if intent else 8191) or len(raw) + space > 4194304:
            if intent:
                raise ValueError("release checkpoint required")
            # No inference about cleanup. Only rotate after a separate root
            # authority preserved and validated every byte under exclusion.
            event["generation"] = _archived(root, raw)
            event["seq"] = 1
            event["previous"] = hashlib.sha256(b"").hexdigest()
            data = json.dumps(event, sort_keys=True, separators=(",", ":")).encode()
            tmp = root / (".release-next-" + os.urandom(16).hex())
            flags = os.O_CREAT | os.O_WRONLY | os.O_EXCL | os.O_NOFOLLOW
            with os.fdopen(os.open(tmp, flags, 0o600), "wb") as out:
                out.write(data + b"\n")
                out.flush()
                os.fsync(out.fileno())
            if not os.path.samestat(info, path.lstat()):
                raise ValueError("release sequence replaced")
            os.replace(tmp, path)
            _sync(root)
            return hashlib.sha256(data + b"\n").hexdigest()
        if stream.write(data) != len(data):
            raise OSError("incomplete release event")
        os.fsync(stream.fileno())
        if not os.path.samestat(info, path.lstat()):
            raise ValueError("release sequence replaced")
        _sync(root)
        return hashlib.sha256(raw + data).hexdigest()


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
        intent = _record(root, operation, [revision])
        yield check
        check()
        require(not _scan(root)["staging"] and _pending(root) == row)
        _record(root, operation, [revision], intent)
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


MANIFEST = Path("/etc/gway-mcp-providers/repo.json")


def _declaration(root, revision):
    checkout = root / "checkouts" / revision
    executable = str(root / "releases" / revision / "bin/gway-repo-mcp")
    return {
        "source_id": "repo",
        "revision": revision,
        "executable": executable,
        "argv": [executable],
        "deployment": {
            "schema": 1,
            "checkout": str(checkout),
            "runner": str(checkout / "deploy.sh"),
            "revision": revision,
        },
    }


def _publication(root, revision):
    # Verify the admin namespace independently of the installer's exit code.
    path = MANIFEST
    parent = path.parent.lstat()
    require(
        path.parent.resolve(strict=True) == path.parent
        and stat.S_ISDIR(parent.st_mode)
        and parent.st_uid == 0
        and not parent.st_mode & 0o022
    )
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        require(
            stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1
            and info.st_uid == info.st_gid == 0
            and stat.S_IMODE(info.st_mode) == 0o644
            and 0 < info.st_size <= 16384
        )
        data = stream.read(16385)
        require(len(data) == info.st_size)

        def unique(pairs):
            result = dict(pairs)
            require(len(result) == len(pairs))
            return result

        value = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
        require(
            json.dumps(value, sort_keys=True)
            == json.dumps(_declaration(root, revision), sort_keys=True)
        )
        os.fsync(fd)
        _sync(path.parent)
        require(
            _stamp(info) == _stamp(path.lstat()) == _stamp(os.fstat(fd))
            and _stamp(parent) == _stamp(path.parent.lstat())
        )


def _supervise(root, action, revision, checkout, command):
    with writer(root, action, revision) as check:
        # Keep the same open description through the immediate child. Further
        # descendants (including sudo) may close it, so retain durable intent.
        result = subprocess.run(
            command,
            check=True,
            cwd=checkout,
            pass_fds=(check.descriptor,),
            stdout=subprocess.PIPE if action == "stage" else None,
        )
        check()
        _directory(root / "releases" / revision)
        _sync(root / "releases")
        if action == "publish":
            _publication(root, revision)
        return result


def _publication_controller(checkout, revision):
    # The existing owner, exact checkout and enclosing publication lock
    # remain the authority. Verify the committed helper bytes before use.
    for relative in (
        "bootstrap/controller.sh",
        "bootstrap/controller_probe.py",
        "bootstrap/run-playbook.sh",
    ):
        path = checkout / relative
        require(path.is_file() and path.resolve(strict=True) == path)
        require(
            subprocess.check_output(
                ["git", "-C", str(checkout), "show", revision + ":" + relative],
                timeout=20,
            )
            == path.read_bytes()
        )
    return checkout / "bootstrap/run-playbook.sh"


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
            "/bin/sh",
            str(_publication_controller(checkout, revision)),
            "-i",
            "localhost,",
            str(checkout / "ansible/provider.yml"),
            "-e",
            "repo_revision=" + revision,
        ]
    result = _supervise(root, action, revision, checkout, command)
    if action == "stage":
        sys.stdout.buffer.write(result.stdout)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError):
        sys.exit("Release busy, interrupted or unverifiable. Inspect owner state.")
