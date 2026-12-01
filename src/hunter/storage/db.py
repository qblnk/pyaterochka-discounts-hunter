"""Инициализация и подключение к SQLite.

Схема лежит рядом в ``schema.sql`` и применяется идемпотентно
(``CREATE TABLE IF NOT EXISTS``), поэтому инициализацию можно вызывать при
каждом запуске программы.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import aiosqlite

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def init_db(path: str | Path) -> Path:
    """Создаёт файл БД и применяет схему (синхронно, при старте)."""
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    schema = SCHEMA_PATH.read_text(encoding="utf-8")
    connection = sqlite3.connect(db_path)
    try:
        connection.executescript(schema)
        connection.commit()
    finally:
        # Контекстный менеджер sqlite3 делает commit, но не закрывает файл;
        # на Windows открытый handle мешает удалить/переместить БД.
        connection.close()
    return db_path


async def connect(path: str | Path) -> "aiosqlite.Connection":
    """Асинхронное подключение с включёнными foreign keys и Row factory."""
    import aiosqlite

    db_path = init_db(path)
    db = await aiosqlite.connect(db_path)
    db.row_factory = aiosqlite.Row
    for pragma in ("PRAGMA foreign_keys = ON", "PRAGMA journal_mode = WAL"):
        cursor = await db.execute(pragma)
        await cursor.close()
    return db
