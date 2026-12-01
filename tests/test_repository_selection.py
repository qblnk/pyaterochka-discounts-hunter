"""Сохранение выбранного магазина и категорий в SQLite."""

from __future__ import annotations

from hunter.models import Category, Store
from hunter.storage.db import connect
from hunter.storage.repository import Repository


async def test_user_store_and_categories_are_saved(tmp_path) -> None:
    db = await connect(tmp_path / "hunter.sqlite3")
    try:
        repo = Repository(db)
        user_id = await repo.upsert_user(
            100500, username="hunter", city="Москва"
        )
        store = Store(
            id="S105",
            address="ул. Кировоградская, 17",
            city="Москва",
            latitude=55.613,
            longitude=37.600,
        )
        store_db_id = await repo.upsert_store(store)
        await repo.replace_user_stores(user_id, store_db_id)

        milk = Category(
            id="c-milk", name="Молоко", path="Молочная продукция / Молоко"
        )
        cheese = Category(
            id="c-cheese", name="Сыр", path="Молочная продукция / Сыр"
        )
        category_ids = [
            await repo.upsert_category(milk),
            await repo.upsert_category(cheese),
        ]
        await repo.replace_user_categories(user_id, category_ids)

        stores = await repo.get_user_stores(user_id)
        categories = await repo.get_user_categories(user_id)

        assert [row["external_id"] for row in stores] == ["S105"]
        assert {row["external_id"] for row in categories} == {
            "c-milk",
            "c-cheese",
        }
    finally:
        await db.close()


async def test_selecting_another_store_replaces_previous_one(tmp_path) -> None:
    db = await connect(tmp_path / "hunter.sqlite3")
    try:
        repo = Repository(db)
        user_id = await repo.upsert_user(200600, city="Москва")
        first = await repo.upsert_store(
            Store(id="S105", address="ул. Кировоградская, 17", city="Москва")
        )
        second = await repo.upsert_store(
            Store(id="S217", address="ул. Чертановская, 32", city="Москва")
        )

        await repo.replace_user_stores(user_id, first)
        await repo.replace_user_stores(user_id, second)

        stores = await repo.get_user_stores(user_id)
        assert [row["external_id"] for row in stores] == ["S217"]

        milk = await repo.upsert_category(
            Category(id="c-milk", name="Молоко", path="Молочная / Молоко")
        )
        cheese = await repo.upsert_category(
            Category(id="c-cheese", name="Сыр", path="Молочная / Сыр")
        )
        await repo.replace_user_categories(user_id, [milk, cheese])
        await repo.replace_user_categories(user_id, [cheese])

        categories = await repo.get_user_categories(user_id)
        assert [row["external_id"] for row in categories] == ["c-cheese"]
    finally:
        await db.close()
