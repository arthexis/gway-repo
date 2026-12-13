"""Best-effort JSON persistence for the repository index caches."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal

CacheTable = Literal["maps", "symbol_blobs", "relation_graphs"]


def _ensure_table(connection: sqlite3.Connection, table: CacheTable) -> None:
    if table not in ("maps", "symbol_blobs", "relation_graphs"):
        raise ValueError("Unknown cache table")
    connection.execute(
        f"CREATE TABLE IF NOT EXISTS {table} "
        "(cache_key TEXT PRIMARY KEY, payload TEXT NOT NULL)"
    )


def read_json(path: Path, table: CacheTable, key: str) -> dict[str, object] | None:
    if not path.exists():
        return None
    try:
        with closing(sqlite3.connect(path)) as connection, connection:
            _ensure_table(connection, table)
            row = connection.execute(
                f"SELECT payload FROM {table} WHERE cache_key = ?", (key,)
            ).fetchone()
    except (OSError, sqlite3.Error):
        return None
    if row is None:
        return None
    try:
        payload = json.loads(row[0])
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def write_json(
    path: Path, table: CacheTable, key: str, payload: dict[str, object]
) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as connection, connection:
            _ensure_table(connection, table)
            connection.execute(
                f"INSERT OR REPLACE INTO {table}(cache_key, payload) VALUES (?, ?)",
                (key, json.dumps(payload, sort_keys=True, separators=(",", ":"))),
            )
    except (OSError, sqlite3.Error):
        return
