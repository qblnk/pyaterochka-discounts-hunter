"""Настройки локального консольного охотника (local_config.json).

Файл хранит только пользовательский выбор: город, список магазинов,
категории и правило скидки. История уведомлений (чтобы не спамить
одинаковыми товарами) живёт в SQLite через
``hunter.storage.repository.Repository``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hunter.models import Category, Store

DEFAULT_MIN_DISCOUNT = 55.0
DEFAULT_MAX_PRICE: float | None = 50.0
# 40–60 минут: реже дёргаем API и меньше рискуем получить 403/ServicePipe.
DEFAULT_INTERVAL_MIN_MINUTES = 40.0
DEFAULT_INTERVAL_MAX_MINUTES = 60.0


def _opt_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    return float(value)


def _store_to_dict(store: Store) -> dict[str, Any]:
    return {
        "id": store.id,
        "address": store.address,
        "city": store.city,
        "latitude": store.latitude,
        "longitude": store.longitude,
        "distance_m": store.distance_m,
        "is_24h": store.is_24h,
    }


def _store_from_dict(data: dict[str, Any]) -> Store:
    return Store(
        id=str(data["id"]),
        address=str(data.get("address") or ""),
        city=data.get("city") or None,
        latitude=_opt_float(data.get("latitude")),
        longitude=_opt_float(data.get("longitude")),
        distance_m=_opt_float(data.get("distance_m")),
        is_24h=bool(data.get("is_24h", False)),
    )


def _category_to_dict(category: Category) -> dict[str, Any]:
    return {
        "id": category.id,
        "name": category.name,
        "path": category.path,
        "parent_id": category.parent_id,
        "depth": category.depth,
        "is_leaf": category.is_leaf,
    }


@dataclass(slots=True)
class LocalHunterConfig:
    """Всё, что пользователь выбрал в интерактивном меню."""

    city: str
    stores: list[Store]
    categories: list[Category]
    # Координаты пользователя: если заданы, магазины ищутся вокруг них.
    latitude: float | None = None
    longitude: float | None = None
    min_discount_percent: float = DEFAULT_MIN_DISCOUNT
    max_price: float | None = DEFAULT_MAX_PRICE
    include_conditional: bool = False
    interval_min_minutes: float = DEFAULT_INTERVAL_MIN_MINUTES
    interval_max_minutes: float = DEFAULT_INTERVAL_MAX_MINUTES

    @property
    def max_price_label(self) -> str:
        if self.max_price is None:
            return "без ограничения"
        return f"{self.max_price:g} ₽"

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": 2,
            "city": self.city,
            "stores": [_store_to_dict(store) for store in self.stores],
            "latitude": self.latitude,
            "longitude": self.longitude,
            "categories": [
                _category_to_dict(category) for category in self.categories
            ],
            "min_discount_percent": self.min_discount_percent,
            "max_price": self.max_price,
            "include_conditional": self.include_conditional,
            "interval_min_minutes": self.interval_min_minutes,
            "interval_max_minutes": self.interval_max_minutes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LocalHunterConfig":
        # Совместимость: старые конфиги хранили один "store", новые — "stores".
        raw_stores = data.get("stores")
        if raw_stores is None:
            legacy_store = data.get("store")
            raw_stores = [legacy_store] if legacy_store else []
        stores = [
            _store_from_dict(item)
            for item in raw_stores
            if item and item.get("id")
        ]
        if not stores:
            raise ValueError("в конфиге нет ни одного магазина")

        categories: list[Category] = []
        for item in data.get("categories") or []:
            category_id = item.get("id")
            name = item.get("name")
            if not category_id or not name:
                continue
            categories.append(
                Category(
                    id=str(category_id),
                    name=str(name),
                    path=str(item.get("path") or name),
                    parent_id=(
                        str(item["parent_id"])
                        if item.get("parent_id")
                        else None
                    ),
                    depth=int(item.get("depth") or 0),
                    is_leaf=bool(item.get("is_leaf", True)),
                )
            )
        if not categories:
            raise ValueError("в конфиге нет ни одной категории")

        min_discount = float(
            data.get("min_discount_percent", DEFAULT_MIN_DISCOUNT)
        )
        if not 0 <= min_discount <= 100:
            raise ValueError("min_discount_percent должен быть от 0 до 100")

        interval_min = float(
            data.get("interval_min_minutes", DEFAULT_INTERVAL_MIN_MINUTES)
        )
        interval_max = float(
            data.get("interval_max_minutes", DEFAULT_INTERVAL_MAX_MINUTES)
        )
        if interval_min <= 0 or interval_max < interval_min:
            raise ValueError("некорректный интервал проверок")

        return cls(
            city=str(data.get("city") or stores[0].city or "Москва"),
            stores=stores,
            categories=categories,
            latitude=_opt_float(data.get("latitude")),
            longitude=_opt_float(data.get("longitude")),
            min_discount_percent=min_discount,
            max_price=_opt_float(data.get("max_price", DEFAULT_MAX_PRICE)),
            include_conditional=bool(data.get("include_conditional", False)),
            interval_min_minutes=interval_min,
            interval_max_minutes=interval_max,
        )


def load_config(path: str | Path) -> LocalHunterConfig | None:
    """Читает конфиг; None — файла нет или он повреждён."""
    config_path = Path(path)
    try:
        raw = config_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError:
        return None
    try:
        return LocalHunterConfig.from_dict(json.loads(raw))
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None


def save_config(path: str | Path, config: LocalHunterConfig) -> Path:
    """Атомарно сохраняет конфиг, чтобы не потерять его при сбое."""
    config_path = Path(path)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = config_path.with_name(f"{config_path.name}.tmp")
    temporary.write_text(
        json.dumps(config.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(config_path)
    return config_path
