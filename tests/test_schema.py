from __future__ import annotations

import sqlite3

from hunter.storage.db import init_db


def test_schema_creates_all_tables(tmp_path) -> None:
    path = init_db(tmp_path / "hunter.sqlite3")
    with sqlite3.connect(path) as connection:
        rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    tables = {row[0] for row in rows}
    expected = {
        "users",
        "stores",
        "categories",
        "products",
        "offers",
        "notifications",
        "user_stores",
        "user_categories",
    }
    assert expected <= tables


def test_schema_is_idempotent(tmp_path) -> None:
    path = init_db(tmp_path / "hunter.sqlite3")
    init_db(path)
    with sqlite3.connect(path) as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
    assert version == 2


def test_init_db_releases_file_on_windows(tmp_path) -> None:
    path = init_db(tmp_path / "hunter.sqlite3")
    # На Windows открытый sqlite3-handle не даёт удалить файл.
    path.unlink()
    assert not path.exists()
