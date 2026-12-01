"""Нормализация «сырых» ответов 5ka.ru в доменные модели.

Парсеры намеренно терпимы к вариациям API: X5 может отдавать цены
строками, числами, списком или словарём, а адрес — вложенным объектом.
Всё, что не удалось разобрать, не роняет весь каталог: товар/магазин
просто пропускается с debug-логом.
"""

from __future__ import annotations

import logging
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping, Sequence

from hunter.models import Category, Product, Store

logger = logging.getLogger(__name__)

_NUMBER_RE = re.compile(r"-?\d+(?:[.,]\d+)?")


def as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def first_value(data: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        value = data.get(key)
        if value is not None:
            return value
    return None


def to_decimal(value: Any) -> Decimal | None:
    """Аккуратно приводит цену к Decimal.

    Поддерживает ``"999.99"``, ``"1 299,50"``, ``"99,9 ₽"``, int/float.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    match = _NUMBER_RE.search(str(value).replace("\xa0", " "))
    if not match:
        return None
    try:
        return Decimal(match.group(0).replace(",", "."))
    except InvalidOperation:
        return None


def to_float(value: Any) -> float | None:
    number = to_decimal(value)
    return float(number) if number is not None else None


def _first_url(value: Any) -> str | None:
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        for item in value:
            if isinstance(item, str) and item.strip():
                return item.strip()
        return None
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _position(raw: Mapping[str, Any]) -> tuple[float | None, float | None]:
    """Достаёт координаты из разных вариантов ответа API."""
    source: Any = raw.get("coordinates") or raw.get("location") or raw
    if isinstance(source, Mapping):
        lat = first_value(source, "latitude", "lat", "Lat")
        lon = first_value(source, "longitude", "lon", "lng", "Lon")
        return to_float(lat), to_float(lon)
    if isinstance(source, Sequence) and not isinstance(source, (str, bytes)):
        # GeoJSON: [longitude, latitude]
        if len(source) >= 2:
            return to_float(source[1]), to_float(source[0])
    lat = first_value(raw, "latitude", "lat")
    lon = first_value(raw, "longitude", "lon", "lng")
    return to_float(lat), to_float(lon)


def _address(raw: Mapping[str, Any]) -> str:
    value = first_value(
        raw,
        "address",
        "shop_address",
        "storeAddress",
        "shopAddress",
        "formatted_address",
    )
    if isinstance(value, Mapping):
        value = first_value(
            value, "formatted_address", "formattedAddress", "full", "address"
        )
    if value:
        return str(value).strip()
    return str(first_value(raw, "name", "title", "store_name") or "").strip()


def parse_store(raw: Any, *, distance_m: float | None = None) -> Store | None:
    """Парсит магазин из map/store-info ответа."""
    data = as_mapping(raw)
    if isinstance(data.get("store"), Mapping):
        data = as_mapping(data["store"])

    store_id = first_value(
        data, "sapCode", "sap_code", "storeSapCode", "store_id", "id"
    )
    if store_id is None:
        return None

    latitude, longitude = _position(data)
    city = first_value(data, "settlement", "city", "store_city")
    if isinstance(city, Mapping):
        city = first_value(city, "name", "title")
    if isinstance(city, str):
        city_text = city.strip()
        # Карта магазинов отдаёт код города ("msk"), а не название.
        # Такой код не нужен в заголовке — адрес уже содержит город.
        city = (
            None
            if city_text.isascii() and len(city_text) <= 4
            else city_text
        )

    raw_distance = first_value(data, "distance", "distance_m")
    if distance_m is None:
        distance_m = to_float(raw_distance)
        if isinstance(raw_distance, str):
            lowered = raw_distance.lower()
            if "км" in lowered and distance_m is not None:
                distance_m *= 1000
            elif "м" not in lowered and distance_m is not None:
                # API обычно отдаёт метры, но подстрахуемся.
                pass

    return Store(
        id=str(store_id),
        address=_address(data),
        city=str(city) if city else None,
        latitude=latitude,
        longitude=longitude,
        distance_m=distance_m,
        is_24h=bool(
            first_value(
                data,
                "is_24h",
                "is24h",
                "round_the_clock",
                "has_24h_works",
                "has_24h_delivery",
            )
            or False
        ),
        raw=data,
    )


def parse_store_list(payload: Any) -> list[Store]:
    """Достаёт список магазинов из ответа map/orders API."""
    items: Iterable[Any]
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, Mapping):
        items = []
        for key in ("items", "shops", "stores", "results", "data", "features"):
            value = payload.get(key)
            if isinstance(value, list):
                items = value
                break
        else:
            items = [payload]
    else:
        items = []

    stores: list[Store] = []
    seen: set[str] = set()
    for item in items:
        store = parse_store(item)
        if store is not None and store.id not in seen:
            seen.add(store.id)
            stores.append(store)
    return stores


def parse_category_tree(payload: Any) -> list[Category]:
    """Разворачивает дерево категорий в плоский список с путями."""
    if isinstance(payload, list):
        roots = payload
    elif isinstance(payload, Mapping):
        roots = []
        for key in ("categories", "items", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                roots = value
                break
    else:
        roots = []

    result: list[Category] = []

    def walk(
        nodes: Iterable[Any], parent_id: str | None, prefix: str, depth: int
    ) -> None:
        for node in nodes:
            data = as_mapping(node)
            category_id = first_value(data, "id", "category_id")
            name = str(first_value(data, "name", "title") or "").strip()
            if category_id is None or not name:
                continue
            path = f"{prefix} / {name}" if prefix else name
            children = (
                data.get("categories")
                or data.get("children")
                or data.get("subcategories")
                or []
            )
            if not isinstance(children, list):
                children = []
            result.append(
                Category(
                    id=str(category_id),
                    name=name,
                    path=path,
                    parent_id=parent_id,
                    depth=depth,
                    is_leaf=not children,
                )
            )
            if children:
                walk(children, str(category_id), path, depth + 1)

    walk(roots, None, "", 0)
    return result


def _labels(raw: Mapping[str, Any]) -> str | None:
    labels = raw.get("labels")
    if isinstance(labels, list):
        values = [
            str(item.get("label")).strip()
            for item in labels
            if isinstance(item, Mapping) and item.get("label")
        ]
        if values:
            return ", ".join(dict.fromkeys(values))
    return None


def _promo_label(raw: Mapping[str, Any]) -> str | None:
    label = _labels(raw)
    if label:
        return label
    promo = raw.get("promo")
    if isinstance(promo, Mapping):
        n_plus_m = promo.get("n_plus_m")
        if isinstance(n_plus_m, Mapping):
            buy = n_plus_m.get("units_to_activate")
            free = n_plus_m.get("units_to_add")
            if buy and free:
                return f"{buy}+{free}"
        rebate = promo.get("rebate")
        if isinstance(rebate, Mapping) and rebate.get("units_to_activate"):
            return f"от {rebate['units_to_activate']} шт"
    return None


def parse_product(raw: Any, *, category_id: str | None = None) -> Product | None:
    """Парсит товар из catalog/v2 products или v3 search."""
    data = as_mapping(raw)
    product_id = first_value(data, "plu", "id", "product_id", "sku")
    name = str(first_value(data, "name", "title") or "").strip()
    if product_id is None or not name:
        return None

    regular: Decimal | None = None
    price: Decimal | None = None
    promo_price: Decimal | None = None

    prices = data.get("prices")
    if isinstance(prices, Mapping):
        regular = to_decimal(first_value(prices, "regular", "price_regular", "old_price"))
        discount = to_decimal(first_value(prices, "discount", "price_discount"))
        cpd = to_decimal(first_value(prices, "cpd_promo_price", "promo_price"))
        markdown = to_decimal(first_value(prices, "markdown", "price_markdown"))

        if regular is not None:
            if discount is not None and discount < regular:
                price = discount
            elif markdown is not None and markdown < regular:
                price = markdown
            else:
                price = regular
        else:
            price = discount or cpd or markdown
            regular = price

        if cpd is not None and regular is not None and cpd < regular:
            promo_price = cpd
    elif isinstance(prices, list):
        # Некоторые версии API отдают список price-объектов.
        by_type: dict[str, Decimal] = {}
        for item in prices:
            item_data = as_mapping(item)
            placement = str(
                first_value(item_data, "placement_type", "type", "price_type") or ""
            )
            amount = to_decimal(first_value(item_data, "value", "price"))
            if placement and amount is not None:
                by_type[placement] = amount
        regular = (
            by_type.get("regular_primary")
            or by_type.get("regular")
            or by_type.get("old_price")
        )
        discount = (
            by_type.get("promo_primary")
            or by_type.get("discount")
            or by_type.get("loyalty")
        )
        price = discount or regular
        if regular is not None and discount is not None and discount < regular:
            promo_price = discount

    if price is None:
        price = to_decimal(first_value(data, "price", "price_promo", "current_price"))
    if regular is None:
        regular = to_decimal(
            first_value(data, "regular_price", "old_price", "price_regular")
        )
    if regular is not None and price is not None and regular <= price:
        # Старая цена не должна быть меньше новой — это не скидка.
        # Равенство допустимо, если есть условная промо-цена (1+1, «от 2 шт»):
        # она считается именно от регулярной цены.
        if regular < price or promo_price is None:
            regular = None

    images = data.get("image_links")
    image_url = None
    if isinstance(images, Mapping):
        image_url = _first_url(images.get("normal")) or _first_url(images.get("small"))
    if image_url is None:
        image_url = _first_url(data.get("image")) or _first_url(data.get("image_url"))

    available_raw = first_value(data, "is_available", "available", "in_stock")
    is_available = available_raw if isinstance(available_raw, bool) else None

    return Product(
        id=str(product_id),
        name=name,
        price=price,
        old_price=regular,
        promo_price=promo_price,
        promo_label=_promo_label(data),
        unit=str(first_value(data, "uom", "unit", "measure") or "") or None,
        size=str(
            first_value(data, "property_clarification", "size", "quantity", "weight")
            or ""
        )
        or None,
        category_id=category_id,
        image_url=image_url,
        is_available=is_available,
        raw=data,
    )


def parse_products(payload: Any, *, category_id: str | None = None) -> list[Product]:
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, Mapping):
        items = []
        for key in ("products", "items", "results", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                items = value
                break
    else:
        items = []

    products: list[Product] = []
    seen: set[str] = set()
    for item in items:
        product = parse_product(item, category_id=category_id)
        if product is not None and product.id not in seen:
            seen.add(product.id)
            products.append(product)
    return products
