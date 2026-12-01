"""Доменные модели проекта.

Модели не знают ничего про HTTP и SQLite: их удобно тестировать и
переиспользовать в консольном скрипте и в API-слое.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Mapping


@dataclass(frozen=True, slots=True)
class GeoPoint:
    """Координаты, полученные от геокодера 5ka.ru."""

    latitude: float
    longitude: float
    formatted: str | None = None


@dataclass(frozen=True, slots=True)
class Store:
    """Физический магазин Пятёрочки."""

    id: str  # SAP-код, например S105
    address: str
    city: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    distance_m: float | None = None
    is_24h: bool = False
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def title(self) -> str:
        if self.city:
            return f"{self.city}, {self.address}"
        return self.address


@dataclass(frozen=True, slots=True)
class Category:
    """Категория каталога в «плоском» виде с полным путём."""

    id: str
    name: str
    path: str
    parent_id: str | None = None
    depth: int = 0
    is_leaf: bool = True

    @property
    def display(self) -> str:
        return self.path


@dataclass(frozen=True, slots=True)
class Product:
    """Нормализованный товар.

    ``price`` — цена, которую реально платит покупатель за одну единицу.
    ``old_price`` — регулярная цена до скидки.
    ``promo_price`` — цена по условию («1+1», «% от 2 шт»), она может быть
    выгоднее, но требует выполнения условия.
    """

    id: str
    name: str
    price: Decimal | None
    old_price: Decimal | None = None
    promo_price: Decimal | None = None
    promo_label: str | None = None
    unit: str | None = None
    size: str | None = None
    category_id: str | None = None
    image_url: str | None = None
    is_available: bool | None = None
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def discount_percent(self) -> float:
        """Прямая скидка от регулярной цены, %."""
        return _percent(self.old_price, self.price)

    @property
    def conditional_discount_percent(self) -> float:
        """Скидка по условию (1+1, «от 2 шт»), %."""
        return _percent(self.old_price, self.promo_price)

    @property
    def best_discount_percent(self) -> float:
        """Максимальная из прямой и условной скидок."""
        return max(self.discount_percent, self.conditional_discount_percent)

    @property
    def savings(self) -> Decimal | None:
        """Абсолютная экономия на одной единице (без учёта условий)."""
        if self.old_price is None or self.price is None:
            return None
        value = self.old_price - self.price
        return value if value > 0 else Decimal("0")

    @property
    def is_conditional(self) -> bool:
        return (
            self.promo_price is not None
            and self.price is not None
            and self.promo_price < self.price
        )

    @property
    def unit_label(self) -> str:
        parts = [part for part in (self.size, self.unit) if part]
        return " ".join(parts)


def _percent(old: Decimal | None, new: Decimal | None) -> float:
    if old is None or new is None or old <= 0 or new >= old:
        return 0.0
    return float((old - new) / old * 100)
