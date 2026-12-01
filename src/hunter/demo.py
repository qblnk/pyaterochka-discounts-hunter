"""Небольшой offline-набор товаров для проверки логики без сети.

Нужен, когда 5ka.ru недоступен (например, IP вне разрешённой сети), а
проверить ранжирование и вывод всё равно хочется.
"""

from __future__ import annotations

from decimal import Decimal

from hunter.models import Product


def demo_products() -> list[Product]:
    return [
        Product(
            id="demo-1",
            name="Йогурт греческий с малиной 150 г",
            price=Decimal("39.00"),
            old_price=Decimal("199.00"),
            size="150 г",
            unit="шт",
            is_available=True,
        ),
        Product(
            id="demo-2",
            name="Сыр «Российский» 45% 200 г",
            price=Decimal("149.00"),
            old_price=Decimal("500.00"),
            size="200 г",
            unit="шт",
            is_available=True,
        ),
        Product(
            id="demo-3",
            name="Молоко пастеризованное 3,2% 1 л",
            price=Decimal("39.00"),
            old_price=Decimal("120.00"),
            size="1 л",
            unit="шт",
            is_available=True,
        ),
        Product(
            id="demo-4",
            name="Окорочок куриный охлаждённый",
            price=Decimal("99.00"),
            old_price=Decimal("300.00"),
            size="1 кг",
            unit="кг",
            is_available=True,
        ),
        Product(
            id="demo-5",
            name="Хлеб «Бородинский» 400 г",
            price=Decimal("25.00"),
            old_price=Decimal("60.00"),
            size="400 г",
            unit="шт",
            is_available=True,
        ),
        Product(
            id="demo-6",
            name="Кофе молотый 250 г",
            price=Decimal("299.99"),
            old_price=Decimal("299.99"),
            promo_price=Decimal("149.99"),
            promo_label="1+1",
            size="250 г",
            unit="шт",
            is_available=True,
        ),
        Product(
            id="demo-7",
            name="Яйца куриные С1 10 шт",
            price=Decimal("59.00"),
            old_price=Decimal("120.00"),
            size="10 шт",
            unit="уп",
            is_available=True,
        ),
    ]
