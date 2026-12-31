"""Single-writer receipts for a future, provisioned provider-owned directory."""

import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


class Receipts:
    """A pending row survives process loss and blocks all new keys for the target."""

    def __init__(self, directory: Path):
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
        if self.path.is_symlink():
            raise PermissionError("unsafe_receipt_file")
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS receipts (
                request_id TEXT PRIMARY KEY, target TEXT NOT NULL,
                fingerprint TEXT NOT NULL, status TEXT NOT NULL, repo_id INTEGER
            )""")

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self.path, timeout=3)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db

    def lookup(self, request_id, target, fingerprint, *, reserve=False):
        with self._transaction() as db:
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
