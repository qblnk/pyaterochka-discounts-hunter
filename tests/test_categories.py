from __future__ import annotations

from hunter.models import Category
from hunter.services.categories import match_categories


def _category(category_id: str, name: str, path: str) -> Category:
    return Category(id=category_id, name=name, path=path)


def test_milk_alias_matches_plural_category_name() -> None:
    categories = [
        _category(
            "milk",
            "Молоко, сливки",
            "Молочные продукты, яйца / Молоко, сливки",
        ),
        _category("cheese", "Сыр", "Молочные продукты, яйца / Сыр"),
    ]

    for query in ("Молочная", "молочка", "молоко", "Молочные"):
        matched = match_categories(categories, [query])
        assert {category.id for category in matched} == {"milk", "cheese"}
