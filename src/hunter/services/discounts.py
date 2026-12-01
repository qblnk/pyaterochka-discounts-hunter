"""Правила «аномально большой» скидки.

Правило отделено от парсера и транспорта: его легко покрыть тестами и
менять без переписывания API-слоя.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable

from hunter.models import Product


@dataclass(frozen=True, slots=True)
class DiscountRule:
    """Порог, ниже которого товар считается «охотничьей» находкой.

    По умолчанию: скидка от 55% и итоговая цена не выше 50 ₽. Значения
    по умолчанию совпадают с настройками мастера первого запуска.
    """

    min_discount_percent: float = 55.0
    max_price: Decimal | None = Decimal("50")
    min_savings: Decimal | None = None
    min_old_price: Decimal | None = None
    include_conditional: bool = False
    require_available: bool = True

    def discount_for(self, product: Product) -> float:
        """Скидка, по которой проверяется правило."""
        if self.include_conditional:
            return product.best_discount_percent
        return product.discount_percent

    def matches(self, product: Product) -> bool:
        if self.require_available and product.is_available is False:
            return False
        if product.price is None:
            return False
        if self.discount_for(product) < self.min_discount_percent:
            return False
        if self.max_price is not None and product.price > self.max_price:
            return False
        if self.min_old_price is not None:
            if product.old_price is None or product.old_price < self.min_old_price:
                return False
        if self.min_savings is not None:
            if product.savings is None or product.savings < self.min_savings:
                return False
        return True

    def rank_key(self, product: Product) -> tuple[float, Decimal, Decimal]:
        """Ключ сортировки: сначала скидка, затем экономия, затем цена.

        Для рейтинга всегда берём лучшую скидку (включая «1+1»), чтобы
        показать пользователю самые яркие предложения. Фильтр ``matches``
        при этом может не учитывать условные акции — это осознанно.
        """
        savings = product.savings or Decimal("0")
        price = product.price if product.price is not None else Decimal("999999")
        return (product.best_discount_percent, savings, -price)

    def select(self, products: Iterable[Product]) -> list[Product]:
        """Фильтрует и сортирует товары по убыванию выгоды."""
        matched = [product for product in products if self.matches(product)]
        return sorted(matched, key=self.rank_key, reverse=True)

    def top(self, products: Iterable[Product], limit: int = 5) -> list[Product]:
        """Топ-N по размеру скидки без фильтрации по порогу."""
        return sorted(products, key=self.rank_key, reverse=True)[: max(1, limit)]
