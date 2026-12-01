"""SQLite-операции локального охотника.

Репозиторий хранит справочники (магазины, категории, товары), текущие
предложения и историю показанных находок. Именно таблица ``notifications``
обеспечивает дедупликацию: один товар по одной цене не показывается дважды.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Iterable, Sequence

import aiosqlite

from hunter.models import Category, Product, Store


class Repository:
    def __init__(self, db: aiosqlite.Connection) -> None:
        self.db = db

    async def _fetchone(
        self, sql: str, params: Sequence[Any] = ()
    ) -> aiosqlite.Row | None:
        cursor = await self.db.execute(sql, params)
        try:
            return await cursor.fetchone()
        finally:
            await cursor.close()

    # ------------------------------------------------------------------
    # Пользователь
    # ------------------------------------------------------------------

    async def upsert_user(
        self,
        external_key: int,
        *,
        username: str | None = None,
        city: str | None = None,
    ) -> int:
        """Создаёт локального пользователя или обновляет его данные."""
        await self.db.execute(
            """
            INSERT INTO users (external_key, username, city)
            VALUES (?, ?, ?)
            ON CONFLICT(external_key) DO UPDATE SET
                username = COALESCE(excluded.username, users.username),
                city = COALESCE(excluded.city, users.city)
            """,
            (external_key, username, city),
        )
        await self.db.commit()
        row = await self._fetchone(
            "SELECT id FROM users WHERE external_key = ?", (external_key,)
        )
        if row is None:
            raise RuntimeError("Не удалось создать пользователя")
        return int(row["id"])

    # ------------------------------------------------------------------
    # Справочники
    # ------------------------------------------------------------------

    async def upsert_store(self, store: Store) -> int:
        await self.db.execute(
            """
            INSERT INTO stores
                (external_id, address, city, latitude, longitude, is_24h, last_seen_at)
            VALUES (?, ?, ?, ?, ?, ?, datetime('now'))
            ON CONFLICT(external_id) DO UPDATE SET
                address = excluded.address,
                city = COALESCE(excluded.city, stores.city),
                latitude = COALESCE(excluded.latitude, stores.latitude),
                longitude = COALESCE(excluded.longitude, stores.longitude),
                is_24h = excluded.is_24h,
                is_active = 1,
                last_seen_at = datetime('now')
            """,
            (
                store.id,
                store.address,
                store.city,
                store.latitude,
                store.longitude,
                int(store.is_24h),
            ),
        )
        await self.db.commit()
        row = await self._fetchone(
            "SELECT id FROM stores WHERE external_id = ?", (store.id,)
        )
        if row is None:
            raise RuntimeError("Не удалось сохранить магазин")
        return int(row["id"])

    async def upsert_category(self, category: Category) -> int:
        await self.db.execute(
            """
            INSERT INTO categories
                (external_id, parent_external_id, name, path, is_leaf, last_seen_at)
            VALUES (?, ?, ?, ?, ?, datetime('now'))
            ON CONFLICT(external_id) DO UPDATE SET
                parent_external_id = excluded.parent_external_id,
                name = excluded.name,
                path = excluded.path,
                is_leaf = excluded.is_leaf,
                last_seen_at = datetime('now')
            """,
            (
                category.id,
                category.parent_id,
                category.name,
                category.path,
                int(category.is_leaf),
            ),
        )
        await self.db.commit()
        row = await self._fetchone(
            "SELECT id FROM categories WHERE external_id = ?", (category.id,)
        )
        if row is None:
            raise RuntimeError("Не удалось сохранить категорию")
        return int(row["id"])

    async def replace_user_stores(
        self, user_id: int, store_db_id: int | Iterable[int]
    ) -> None:
        """Заменяет список отслеживаемых магазинов пользователя."""
        if isinstance(store_db_id, int):
            store_ids = [store_db_id]
        else:
            store_ids = list(store_db_id)

        await self.db.execute(
            "DELETE FROM user_stores WHERE user_id = ?", (user_id,)
        )
        await self.db.executemany(
            "INSERT OR IGNORE INTO user_stores (user_id, store_id) "
            "VALUES (?, ?)",
            [(user_id, store_id) for store_id in store_ids],
        )
        await self.db.commit()

    async def replace_user_categories(
        self, user_id: int, category_db_ids: Iterable[int]
    ) -> None:
        await self.db.execute(
            "DELETE FROM user_categories WHERE user_id = ?", (user_id,)
        )
        await self.db.executemany(
            "INSERT OR IGNORE INTO user_categories (user_id, category_id) VALUES (?, ?)",
            [(user_id, category_id) for category_id in category_db_ids],
        )
        await self.db.commit()

    async def get_user_stores(self, user_id: int) -> list[aiosqlite.Row]:
        cursor = await self.db.execute(
            """
            SELECT s.* FROM stores s
            JOIN user_stores us ON us.store_id = s.id
            WHERE us.user_id = ? AND s.is_active = 1
            ORDER BY s.id
            """,
            (user_id,),
        )
        try:
            return list(await cursor.fetchall())
        finally:
            await cursor.close()

    async def get_user_categories(self, user_id: int) -> list[aiosqlite.Row]:
        cursor = await self.db.execute(
            """
            SELECT c.* FROM categories c
            JOIN user_categories uc ON uc.category_id = c.id
            WHERE uc.user_id = ?
            ORDER BY c.path
            """,
            (user_id,),
        )
        try:
            return list(await cursor.fetchall())
        finally:
            await cursor.close()

    # ------------------------------------------------------------------
    # Товары и предложения
    # ------------------------------------------------------------------

    async def upsert_product(self, product: Product) -> int:
        await self.db.execute(
            """
            INSERT INTO products
                (external_id, name, unit, size, image_url, category_external_id, last_seen_at)
            VALUES (?, ?, ?, ?, ?, ?, datetime('now'))
            ON CONFLICT(external_id) DO UPDATE SET
                name = excluded.name,
                unit = excluded.unit,
                size = excluded.size,
                image_url = excluded.image_url,
                category_external_id = COALESCE(excluded.category_external_id, products.category_external_id),
                last_seen_at = datetime('now')
            """,
            (
                product.id,
                product.name,
                product.unit,
                product.size,
                product.image_url,
                product.category_id,
            ),
        )
        await self.db.commit()
        row = await self._fetchone(
            "SELECT id FROM products WHERE external_id = ?", (product.id,)
        )
        if row is None:
            raise RuntimeError("Не удалось сохранить товар")
        return int(row["id"])

    async def upsert_offer(
        self, product_db_id: int, store_db_id: int, product: Product
    ) -> int:
        price = float(product.price or 0)
        old_price = float(product.old_price) if product.old_price is not None else None
        promo_price = (
            float(product.promo_price) if product.promo_price is not None else None
        )
        await self.db.execute(
            """
            INSERT INTO offers
                (product_id, store_id, price, old_price, promo_price, promo_label,
                 discount_percent, is_conditional, is_active, last_seen_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, datetime('now'))
            ON CONFLICT(product_id, store_id) DO UPDATE SET
                price = excluded.price,
                old_price = excluded.old_price,
                promo_price = excluded.promo_price,
                promo_label = excluded.promo_label,
                discount_percent = excluded.discount_percent,
                is_conditional = excluded.is_conditional,
                is_active = 1,
                last_seen_at = datetime('now')
            """,
            (
                product_db_id,
                store_db_id,
                price,
                old_price,
                promo_price,
                product.promo_label,
                product.best_discount_percent,
                int(product.is_conditional),
            ),
        )
        await self.db.commit()
        row = await self._fetchone(
            "SELECT id FROM offers WHERE product_id = ? AND store_id = ?",
            (product_db_id, store_db_id),
        )
        if row is None:
            raise RuntimeError("Не удалось сохранить предложение")
        return int(row["id"])

    # ------------------------------------------------------------------
    # Дедупликация уведомлений
    # ------------------------------------------------------------------

    async def was_notified(
        self, user_id: int, product_db_id: int, store_db_id: int, price: float
    ) -> bool:
        row = await self._fetchone(
            """
            SELECT 1 FROM notifications
            WHERE user_id = ? AND product_id = ? AND store_id = ? AND price = ?
            LIMIT 1
            """,
            (user_id, product_db_id, store_db_id, price),
        )
        return row is not None

    async def enqueue_notification(
        self,
        *,
        user_id: int,
        product_db_id: int,
        store_db_id: int,
        offer_id: int,
        price: Decimal,
        discount_percent: float,
    ) -> int | None:
        """Сохраняет находку; None — если такая пара уже была."""
        cursor = await self.db.execute(
            """
            INSERT OR IGNORE INTO notifications
                (user_id, product_id, store_id, offer_id, price, discount_percent)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                product_db_id,
                store_db_id,
                offer_id,
                float(price),
                discount_percent,
            ),
        )
        await self.db.commit()
        inserted = cursor.rowcount > 0
        notification_id = cursor.lastrowid if inserted else None
        await cursor.close()
        return int(notification_id) if notification_id is not None else None

    async def mark_notification_sent(self, notification_id: int) -> None:
        await self.db.execute(
            """
            UPDATE notifications
            SET status = 'sent', sent_at = datetime('now')
            WHERE id = ?
            """,
            (notification_id,),
        )
        await self.db.commit()
