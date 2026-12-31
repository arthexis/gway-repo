"""Durable receipts in a private per-writer directory."""

import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path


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
        if not existing and not self.path.exists():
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
        if existing:
            with self._reader() as db:
                db.execute(
                    "SELECT request_id,target,fingerprint,status,repo_id FROM receipts LIMIT 0"
                )
            return
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS receipts (
                request_id TEXT PRIMARY KEY, target TEXT NOT NULL,
                fingerprint TEXT NOT NULL, status TEXT NOT NULL, repo_id INTEGER
            )""")

    def _reader(self):
        return closing(
            sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=3)
        )

    @contextmanager
    def _transaction(self):
        with (
            closing(
                sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=3)
            ) as db,
            db,
        ):
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db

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
                return (
                    row[2:] if row[:2] == (target, fingerprint) else ("conflict", None)
                )
            if db.execute(
                "SELECT 1 FROM receipts WHERE target=? AND status='pending'", (target,)
            ).fetchone():
                return "pending", None
            if reserve:
                db.execute(
                    "INSERT INTO receipts VALUES (?,?,?,'pending',NULL)",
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
