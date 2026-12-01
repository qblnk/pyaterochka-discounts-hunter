"""Высокоуровневый клиент каталога 5ka.ru.

Клиент умеет:
* геокодировать город/адрес через публичный геокодер сайта;
* искать магазины в прямоугольнике карты (сеткой, чтобы покрыть город);
* получать дерево категорий конкретного магазина;
* листать товары категории с пагинацией;
* искать товары по строке;
* автоматически переключаться на Playwright при защитной странице.
"""

from __future__ import annotations

import asyncio
import logging
import math
from typing import Any, Iterable, Mapping

from hunter.api import endpoints
from hunter.api.browser import BrowserTransport
from hunter.api.parsers import (
    parse_category_tree,
    parse_product,
    parse_products,
    parse_store,
    parse_store_list,
)
from hunter.api.transport import HttpTransport
from hunter.config import Settings
from hunter.exceptions import (
    AccessBlockedError,
    ApiError,
    NotFoundError,
    TransportError,
)
from hunter.models import Category, GeoPoint, Product, Store

logger = logging.getLogger(__name__)


class PyaterochkaAPI:
    """Единая async-точка доступа к каталогу.

    Пример::

        async with PyaterochkaAPI() as api:
            stores = await api.find_stores_by_city("Москва", limit=5)
            categories = await api.get_categories(stores[0].id)
    """

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: str = "auto",
    ) -> None:
        if transport not in {"auto", "http", "browser"}:
            raise ValueError("transport должен быть auto, http или browser")
        self.settings = settings or Settings.from_env()
        self.transport_mode = transport
        self._transport: HttpTransport | BrowserTransport | None = None

    async def __aenter__(self) -> "PyaterochkaAPI":
        if self.transport_mode == "browser":
            browser = BrowserTransport(self.settings)
            await browser.start()
            self._transport = browser
        else:
            http = HttpTransport(self.settings)
            await http.start()
            self._transport = http
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()

    async def close(self) -> None:
        if self._transport is not None:
            await self._transport.close()
            self._transport = None

    @property
    def transport_name(self) -> str:
        if isinstance(self._transport, BrowserTransport):
            return "browser"
        return "http"

    @property
    def cookies_status(self) -> str:
        """Состояние cookies текущего транспорта (для логов)."""
        return getattr(self._transport, "cookies_status", "неизвестно")

    # ------------------------------------------------------------------
    # Транспорт
    # ------------------------------------------------------------------

    async def _get(
        self, base_url: str, path: str, params: Mapping[str, Any] | None = None
    ) -> Any:
        if self._transport is None:
            raise RuntimeError("PyaterochkaAPI используется вне async with")
        url = f"{base_url.rstrip('/')}/{path.lstrip('/')}"
        try:
            return await self._transport.get_json(url, params)
        except AccessBlockedError as exc:
            if (
                self.transport_mode != "auto"
                or self.settings.browser_fallback is False
                or isinstance(self._transport, BrowserTransport)
            ):
                logger.error(
                    "Fallback на Playwright недоступен: transport=%s, "
                    "browser_fallback=%s, текущий транспорт=%s. "
                    "Причина: %s",
                    self.transport_mode,
                    self.settings.browser_fallback,
                    self.transport_name,
                    exc,
                )
                raise

            logger.warning(
                "HTTP-транспорт получил 403/ServicePipe (cookies: %s). "
                "Пробую Playwright/Chromium.",
                self.cookies_status,
            )
            await self._transport.close()
            browser = BrowserTransport(self.settings)
            try:
                await browser.start()
            except TransportError as browser_exc:
                logger.error(
                    "Playwright-fallback не запустился: %s. "
                    "Установите: pip install playwright && "
                    "python -m playwright install chromium",
                    browser_exc,
                )
                raise AccessBlockedError(
                    f"{exc}. Браузерный fallback недоступен: {browser_exc}",
                    status=exc.status,
                    url=exc.url,
                ) from browser_exc
            logger.info(
                "Playwright-fallback запущен (%s). Повторяю запрос через "
                "контекст браузера.",
                browser.cookies_status,
            )
            self._transport = browser
            return await self._transport.get_json(url, params)

    async def _get_site(
        self, path: str, params: Mapping[str, Any] | None = None
    ) -> Any:
        return await self._get(self.settings.site_url, path, params)

    async def _get_catalog(
        self, path: str, params: Mapping[str, Any] | None = None
    ) -> Any:
        return await self._get(self.settings.catalog_url, path, params)

    # ------------------------------------------------------------------
    # Геокодирование и магазины
    # ------------------------------------------------------------------

    async def geocode(self, address: str) -> GeoPoint:
        """Геокодирует строку (город, улица, дом) через API сайта."""
        payload = await self._get_site(endpoints.SITE_GEOCODE, {"geocode": address})
        try:
            members = payload["response"]["GeoObjectCollection"]["featureMember"]
            geo = members[0]["GeoObject"]
            longitude, latitude = (float(value) for value in geo["Point"]["pos"].split()[:2])
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise NotFoundError(f"Геокодер не нашёл координаты для «{address}»") from exc

        formatted = None
        try:
            meta = geo["metaDataProperty"]["GeocoderMetaData"]
            formatted = (
                meta.get("Address", {}).get("formatted")
                or meta.get("text")
                or geo.get("name")
            )
        except (KeyError, TypeError):
            pass

        return GeoPoint(latitude=latitude, longitude=longitude, formatted=formatted)

    async def find_stores_by_city(
        self,
        city: str,
        *,
        limit: int = 10,
        radius_deg: float = 0.06,
        grid_steps: int = 3,
    ) -> list[Store]:
        """Ищет магазины вокруг центра города.

        5ka.ru не отдаёт «все магазины города» одним запросом, поэтому
        используется сетка вокруг координат центра. Для точного адреса
        лучше ``find_stores_by_address``.
        """
        point = await self.geocode(city)
        logger.info(
            "Город %s -> (%.5f, %.5f), сетка %sx%s",
            city,
            point.latitude,
            point.longitude,
            grid_steps,
            grid_steps,
        )
        return await self.find_stores_near(
            point.latitude,
            point.longitude,
            limit=limit,
            radius_deg=radius_deg,
            grid_steps=grid_steps,
        )

    async def find_stores_by_address(
        self,
        address: str,
        *,
        limit: int = 10,
        radius_deg: float = 0.02,
    ) -> list[Store]:
        """Ищет магазины рядом с конкретным адресом (1 запрос к карте)."""
        point = await self.geocode(address)
        return await self.find_stores_near(
            point.latitude,
            point.longitude,
            limit=limit,
            radius_deg=radius_deg,
            grid_steps=1,
        )

    async def find_stores_near(
        self,
        latitude: float,
        longitude: float,
        *,
        limit: int = 10,
        radius_deg: float = 0.06,
        grid_steps: int = 3,
    ) -> list[Store]:
        """Возвращает ближайшие магазины, отсортированные по расстоянию."""
        stores: dict[str, Store] = {}
        failures: list[Exception] = []

        for tile in self._tiles(latitude, longitude, radius_deg, grid_steps):
            top, bottom, left, right = tile
            params = {
                "top_latitude": round(top, 6),
                "bottom_latitude": round(bottom, 6),
                "left_longitude": round(left, 6),
                "right_longitude": round(right, 6),
            }
            try:
                payload = await self._get_catalog(endpoints.STORE_MAP, params)
            except AccessBlockedError:
                raise
            except ApiError as exc:
                failures.append(exc)
                logger.warning("Квадрат карты не отдался: %s", exc)
                continue

            for store in parse_store_list(payload):
                distance = self._distance_m(
                    latitude, longitude, store.latitude, store.longitude
                )
                if distance is not None:
                    store = Store(
                        id=store.id,
                        address=store.address,
                        city=store.city,
                        latitude=store.latitude,
                        longitude=store.longitude,
                        distance_m=distance,
                        is_24h=store.is_24h,
                        raw=store.raw,
                    )
                existing = stores.get(store.id)
                if existing is None or (
                    distance is not None
                    and (existing.distance_m is None or distance < existing.distance_m)
                ):
                    stores[store.id] = store

        if not stores:
            if failures:
                raise failures[-1]
            raise NotFoundError("Магазины рядом не найдены")

        result = sorted(
            stores.values(),
            key=lambda item: item.distance_m
            if item.distance_m is not None
            else float("inf"),
        )
        return result[: max(1, limit)]

    async def get_store(self, store_id: str) -> Store:
        payload = await self._get_catalog(
            endpoints.catalog_path(endpoints.STORE_INFO, store_id=store_id)
        )
        store = parse_store(payload)
        if store is None:
            raise NotFoundError(f"Магазин {store_id} не найден")
        return store

    # ------------------------------------------------------------------
    # Категории
    # ------------------------------------------------------------------

    async def get_categories(self, store_id: str) -> list[Category]:
        """Возвращает плоский список категорий с полными путями."""
        params = {
            "mode": "store",
            "include_restrict": "true",
            "include_subcategories": "1",
        }
        path = endpoints.catalog_path(endpoints.CATEGORIES_V2, store_id=store_id)
        try:
            payload = await self._get_catalog(path, params)
        except ApiError as exc:
            if exc.status != 404:
                raise
            logger.info("v2 категорий недоступен, пробую v3")
            payload = await self._get_catalog(
                endpoints.catalog_path(endpoints.CATEGORIES_V3, store_id=store_id),
                params,
            )

        categories = parse_category_tree(payload)
        if not categories:
            raise NotFoundError(f"Категории магазина {store_id} не найдены")
        return categories

    # ------------------------------------------------------------------
    # Товары
    # ------------------------------------------------------------------

    async def get_category_products(
        self,
        store_id: str,
        category_id: str,
        *,
        page_size: int = 100,
        max_pages: int = 10,
        max_products: int | None = None,
    ) -> list[Product]:
        """Листает товары категории с пагинацией.

        API может вернуть меньше ``page_size`` из-за ограничений магазина —
        в этом случае считаем страницу последней.
        """
        page_size = max(1, min(page_size, 100))
        products: list[Product] = []
        seen: set[str] = set()
        offset = 0

        for page in range(max_pages):
            params = {
                "mode": "store",
                "include_restrict": "true",
                "limit": page_size,
                "offset": offset,
            }
            payload = await self._category_products_page(
                store_id, category_id, params
            )
            batch = parse_products(payload, category_id=category_id)
            if not batch:
                break

            added = 0
            for product in batch:
                if product.id in seen:
                    continue
                seen.add(product.id)
                products.append(product)
                added += 1
                if max_products is not None and len(products) >= max_products:
                    return products

            logger.debug(
                "Категория %s: страница %s, товаров %s, новых %s",
                category_id,
                page + 1,
                len(batch),
                added,
            )
            if len(batch) < page_size or added == 0:
                break
            offset += page_size

        return products

    async def _category_products_page(
        self,
        store_id: str,
        category_id: str,
        params: Mapping[str, Any],
    ) -> Any:
        path = endpoints.catalog_path(
            endpoints.CATEGORY_PRODUCTS,
            store_id=store_id,
            category_id=category_id,
        )
        try:
            return await self._get_catalog(path, params)
        except ApiError as exc:
            if exc.status != 404:
                raise
            logger.info("v2 товаров категории недоступен, пробую v3")
            return await self._get_catalog(
                endpoints.catalog_path(
                    endpoints.CATEGORY_PRODUCTS_V3,
                    store_id=store_id,
                    category_id=category_id,
                ),
                params,
            )

    async def get_products_for_categories(
        self,
        store_id: str,
        categories: Iterable[Category],
        *,
        max_products_per_category: int | None = 300,
        page_size: int = 100,
        max_pages: int = 10,
    ) -> list[Product]:
        """Собирает товары по выбранным категориям последовательно.

        Последовательно — специально: параллельные запросы к 5ka.ru
        повышают риск 429. Транспорт и так держит минимальный интервал.
        """
        result: list[Product] = []
        seen: set[str] = set()
        category_list = list(categories)

        for index, category in enumerate(category_list, start=1):
            logger.info(
                "[%s/%s] %s", index, len(category_list), category.display
            )
            batch = await self.get_category_products(
                store_id,
                category.id,
                page_size=page_size,
                max_pages=max_pages,
                max_products=max_products_per_category,
            )
            for product in batch:
                if product.id not in seen:
                    seen.add(product.id)
                    result.append(product)

        return result

    async def search_products(
        self,
        store_id: str,
        query: str,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Product]:
        params = {
            "q": query,
            "mode": "store",
            "include_restrict": "true",
            "limit": max(1, min(limit, 100)),
            "offset": max(0, offset),
        }
        payload = await self._get_catalog(
            endpoints.catalog_path(endpoints.SEARCH, store_id=store_id), params
        )
        return parse_products(payload)

    async def get_product(self, store_id: str, product_id: str) -> Product | None:
        payload = await self._get_catalog(
            endpoints.catalog_path(
                endpoints.PRODUCT_INFO, store_id=store_id, product_id=product_id
            ),
            {"mode": "store", "include_restrict": "true"},
        )
        return parse_product(payload)

    # ------------------------------------------------------------------
    # Геометрия
    # ------------------------------------------------------------------

    @staticmethod
    def _tiles(
        latitude: float, longitude: float, radius_deg: float, grid_steps: int
    ) -> list[tuple[float, float, float, float]]:
        """Разбивает область вокруг точки на прямоугольники для map API."""
        steps = max(1, grid_steps)
        size = (2 * radius_deg) / steps if steps > 1 else 2 * radius_deg
        tiles: list[tuple[float, float, float, float]] = []
        for row in range(steps):
            top = latitude + radius_deg - row * size
            bottom = top - size
            for col in range(steps):
                left = longitude - radius_deg + col * size
                right = left + size
                tiles.append((top, bottom, left, right))
        return tiles

    @staticmethod
    def _distance_m(
        lat1: float, lon1: float, lat2: float | None, lon2: float | None
    ) -> float | None:
        if lat2 is None or lon2 is None:
            return None
        radius = 6_371_000.0
        phi1, phi2 = math.radians(lat1), math.radians(lat2)
        d_phi = math.radians(lat2 - lat1)
        d_lambda = math.radians(lon2 - lon1)
        a = (
            math.sin(d_phi / 2) ** 2
            + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
        )
        return 2 * radius * math.asin(math.sqrt(a))
