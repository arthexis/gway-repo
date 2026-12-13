"""Exercise the shared cache against the original on-disk contract."""

import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import pytest

from gway_repo import mapping, relationships, symbols
from gway_repo.cache import read_json, write_json


@pytest.mark.parametrize(
    ("table", "stored_key", "key", "get", "put"),
    [
        ("maps", "v1:tree", "v1:tree", mapping._cache_get, mapping._cache_put),
        (
            "symbol_blobs",
            "v2:blob",
            "blob",
            symbols._cache_get,
            symbols._cache_put,
        ),
        (
            "relation_graphs",
            "v1:tree",
            "tree",
            relationships._graph_cache_get,
            relationships._graph_cache_put,
        ),
    ],
)
def test_legacy_cache_compatibility(tmp_path, table, stored_key, key, get, put):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    path = tmp_path / ".git" / "gway-repo" / "map.sqlite3"
    path.parent.mkdir()
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            f"CREATE TABLE {table} (cache_key TEXT PRIMARY KEY, payload TEXT NOT NULL)"
        )
        connection.executemany(
            f"INSERT INTO {table} VALUES (?, ?)",
            [(stored_key, '{"legacy":true}'), ("untouched", '{"keep":true}')],
        )
    assert get(tmp_path, key) == {"legacy": True}
    put(tmp_path, key, {"z": 1, "a": 2})
    with closing(sqlite3.connect(path)) as connection:
        rows = dict(connection.execute(f"SELECT cache_key, payload FROM {table}"))
    assert rows == {stored_key: '{"a":2,"z":1}', "untouched": '{"keep":true}'}


def test_missing_invalid_and_unusable_cache(tmp_path: Path) -> None:
    path = tmp_path / "cache" / "map.sqlite3"
    assert read_json(path, "maps", "key") is None
    assert not path.exists()
    write_json(path, "maps", "key", {"ok": True})
    assert read_json(path, "maps", "key") == {"ok": True}
    assert read_json(path, "symbol_blobs", "key") is None
    assert read_json(path, "maps", "missing") is None
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executemany(
            "INSERT INTO maps VALUES (?, ?)",
            [("broken", "{"), ("non-object", "[]")],
        )
    assert read_json(path, "maps", "broken") is None
    assert read_json(path, "maps", "non-object") is None
    broken = tmp_path / "broken.sqlite3"
    broken.write_text("not a database")
    assert read_json(broken, "maps", "key") is None
    write_json(broken, "maps", "key", {})
    assert broken.read_text() == "not a database"
