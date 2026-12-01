from __future__ import annotations

from decimal import Decimal

from hunter.models import Product
from hunter.services.discounts import DiscountRule


def product(
    old: str,
    new: str,
    *,
    promo: str | None = None,
    label: str | None = None,
    available: bool = True,
) -> Product:
    return Product(
        id="p1",
        name="Тестовый товар",
        old_price=Decimal(old),
        price=Decimal(new),
        promo_price=Decimal(promo) if promo else None,
        promo_label=label,
        is_available=available,
    )


def test_direct_discount_matches() -> None:
    rule = DiscountRule(min_discount_percent=55, max_price=Decimal("50"))
    item = product("199.00", "39.00")
    assert item.discount_percent == 80.40201005025126
    assert rule.matches(item)


def test_small_discount_does_not_match() -> None:
    rule = DiscountRule(min_discount_percent=55, max_price=Decimal("50"))
    assert not rule.matches(product("120.00", "59.00"))


def test_price_above_limit_does_not_match() -> None:
    rule = DiscountRule(min_discount_percent=55, max_price=Decimal("50"))
    assert not rule.matches(product("500.00", "149.00"))


def test_unavailable_does_not_match() -> None:
    rule = DiscountRule(min_discount_percent=55, max_price=Decimal("50"))
    assert not rule.matches(product("199.00", "39.00", available=False))


def test_conditional_is_ignored_by_default() -> None:
    rule = DiscountRule(min_discount_percent=50, max_price=None)
    item = product("299.99", "299.99", promo="149.99", label="1+1")
    assert item.discount_percent == 0
    assert item.is_conditional
    assert not rule.matches(item)


def test_conditional_can_be_enabled() -> None:
    rule = DiscountRule(
        min_discount_percent=50,
        max_price=None,
        include_conditional=True,
    )
    item = product("299.99", "299.99", promo="149.99", label="1+1")
    assert rule.matches(item)


def test_ranking_prefers_bigger_discount_then_savings() -> None:
    rule = DiscountRule(min_discount_percent=0, max_price=None)
    items = [
        product("100.00", "50.00"),  # 50%
        product("200.00", "40.00"),  # 80%, экономия 160 ₽
        product("100.00", "20.00"),  # 80%, экономия 80 ₽
    ]
    ranked = rule.top(items, 3)
    assert ranked[0].price == Decimal("40.00")
    assert ranked[1].price == Decimal("20.00")
    assert ranked[2].price == Decimal("50.00")


def test_select_filters_and_sorts() -> None:
    rule = DiscountRule(min_discount_percent=55, max_price=Decimal("50"))
    items = [
        product("199.00", "39.00"),  # подходит
        product("120.00", "59.00"),  # скидка мала
        product("500.00", "149.00"),  # дорого
    ]
    selected = rule.select(items)
    assert len(selected) == 1
    assert selected[0].price == Decimal("39.00")
