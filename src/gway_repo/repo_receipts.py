"""Durable receipts in a private per-writer directory."""

import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path

# The only supported on-disk layout. Never migrate or repair during admission.
_SCHEMA = """CREATE TABLE receipts (
    request_id TEXT PRIMARY KEY, target TEXT NOT NULL,
    fingerprint TEXT NOT NULL, status TEXT NOT NULL, repo_id INTEGER
)"""


def _validate_schema(db):
    # SQLite preserves the table definition (including constraints/collations)
    # and drops IF NOT EXISTS. Reject all additional objects, including triggers.
    objects = db.execute(
        "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name LIMIT 3"
    ).fetchall()
    if (
        db.execute("PRAGMA user_version").fetchone() != (0,)
        or db.execute("PRAGMA application_id").fetchone() != (0,)
        or len(objects) != 2
        or objects[0] != ("index", "sqlite_autoindex_receipts_1", "receipts", None)
        or objects[1][:3] != ("table", "receipts", "receipts")
        or (objects[1][3] or "").split() != _SCHEMA.split()
        or db.execute("PRAGMA index_list(receipts)").fetchall()
        != [(0, "sqlite_autoindex_receipts_1", 1, "pk", 0)]
        or db.execute("PRAGMA index_info(sqlite_autoindex_receipts_1)").fetchall()
        != [(0, 0, "request_id")]
    ):
        raise sqlite3.DatabaseError("unsupported_receipt_schema")


class Receipts:
    """A pending row survives process loss and blocks all new keys for the target."""

    @classmethod
    def local(cls, directory: Path, *, create: bool):
        """Initialize only a new private directory, never replace a missing ledger."""
        fresh = False
        if create:
            try:
                directory.mkdir(mode=0o700)
                fresh = True
            except FileExistsError:
                pass
        return cls(directory, existing=not fresh)

    def __init__(self, directory: Path, *, existing=False):
        info = directory.stat()
        if (
            not directory.is_absolute()
            or directory.resolve() != directory
            or not directory.is_dir()
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
        ):
            raise PermissionError("unsafe_receipt_directory")
        self.path = directory / "receipts.sqlite3"
        initialize = not existing and not self.path.exists()
        if initialize:
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
        meta = self.path.lstat()
        if (
            not stat.S_ISREG(meta.st_mode)
            or meta.st_nlink != 1
            or meta.st_uid != os.geteuid()
            or meta.st_mode & 0o077
        ):
            raise PermissionError("unsafe_receipt_file")
        if initialize:
            with self._transaction(initialize=True):
                pass
        else:
            with self._reader():
                pass

    @contextmanager
    def _reader(self):
        with closing(
            sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=3)
        ) as db:
            db.execute("BEGIN")
            _validate_schema(db)
            yield db

    @contextmanager
    def _transaction(self, *, initialize=False):
        with (
            closing(
                sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=3)
            ) as db,
            db,
        ):
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            if initialize:
                db.execute(_SCHEMA)
            _validate_schema(db)
            yield db

    def verify_pending(self, request_id, target, fingerprint):
        """Read back the committed reservation on a separate connection."""
        with self._reader() as db:
            rows = db.execute(
                "SELECT request_id,target,fingerprint,status,repo_id FROM receipts "
                "WHERE request_id=? OR (target=? AND status='pending') LIMIT 2",
                (request_id, target),
            ).fetchall()
            if rows != [(request_id, target, fingerprint, "pending", None)]:
                raise sqlite3.DatabaseError("receipt_reservation_mismatch")

    def status(self, request_id, target):
        with self._reader() as db:
            return db.execute(
                "SELECT status,repo_id FROM receipts WHERE request_id=? AND target=?",
                (request_id, target),
            ).fetchone()

    def lookup(self, request_id, target, fingerprint, *, reserve=False):
        with self._transaction() if reserve else self._reader() as db:
            row = db.execute(
                "SELECT target,fingerprint,status,repo_id FROM receipts WHERE request_id=?",
                (request_id,),
            ).fetchone()
            if row:
                if row[0] == target and row[2] == "pending":
                    return "pending", None
                return (
                    row[2:] if row[:2] == (target, fingerprint) else ("conflict", None)
                )
            if db.execute(
                "SELECT 1 FROM receipts WHERE target=? AND status='pending'", (target,)
            ).fetchone():
                return "pending", None
            if reserve:
                db.execute(
                    "INSERT INTO receipts (request_id,target,fingerprint,status,repo_id) "
                    "VALUES (?,?,?,'pending',NULL)",
                    (request_id, target, fingerprint),
                )
            return "new", None

    def finish(self, request_id, status, repo_id=None):
        with self._transaction() as db:
            if (
                db.execute(
                    "UPDATE receipts SET status=?,repo_id=? WHERE request_id=? AND status='pending'",
                    (status, repo_id, request_id),
                ).rowcount
                != 1
            ):
                raise RuntimeError("receipt_conflict")

    @contextmanager
    def writer(self):
        """Serialize live local submission and reconciliation, including readback."""
        import fcntl

        fd = os.open(self.path.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)

    def acknowledge(self, key, repo_id, version):
        fingerprint = key[2]
        marker = f"ack1:{fingerprint}:{version}"
        with self._transaction() as db:
            if (
                db.execute(
                    """UPDATE receipts SET fingerprint=?,repo_id=?
              WHERE request_id=? AND target=? AND fingerprint=? AND status='pending'
              AND repo_id IS NULL""",
                    (marker, repo_id, *key),
                ).rowcount
                != 1
            ):
                raise sqlite3.DatabaseError("reservation_changed")

    def resolve(self, key, repo_id, version, status):
        """Compare and swap only the exact acknowledged pending operation."""
        request, target, fingerprint = key
        marker = f"ack1:{fingerprint}:{version}"
        with self._transaction() as db:
            if (
                db.execute(
                    """UPDATE receipts SET status=?,fingerprint=?
                WHERE request_id=? AND target=? AND fingerprint=? AND repo_id=?
                AND status='pending' AND
                (SELECT COUNT(*) FROM receipts WHERE target=? AND status='pending')=1""",
                    (status, fingerprint, request, target, marker, repo_id, target),
                ).rowcount
                != 1
            ):
                raise sqlite3.DatabaseError("acknowledgement_changed")

    def acknowledged(self, key):
        request, target, fingerprint = key
        with self._reader() as db:
            rows = db.execute(
                """SELECT request_id,fingerprint,repo_id FROM receipts
               WHERE target=? AND status='pending' LIMIT 2""",
                (target,),
            ).fetchall()
        if len(rows) != 1 or rows[0][0] != request:
            return None
        _, marker, repo_id = rows[0]
        prefix = f"ack1:{fingerprint}:"
        if (
            type(marker) is not str
            or not marker.startswith(prefix)
            or type(repo_id) is not int
            or repo_id <= 0
        ):
            return None
        return repo_id, marker[len(prefix) :]
