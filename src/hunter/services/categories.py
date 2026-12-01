"""Выбор категорий по названию/пути.

В консоли удобнее писать «молочка» или «мясо», чем выбирать пункты меню.
Здесь живут алиасы и правило: если совпала родительская категория — берём
её листья, чтобы не дублировать товары.
"""

from __future__ import annotations

import re
from typing import Iterable

from hunter.models import Category

# Простые человеческие алиасы. Ключ — то, что может написать пользователь,
# значение — фрагмент, который ищем в пути категории.
CATEGORY_ALIASES: dict[str, tuple[str, ...]] = {
    "молочка": ("молочн",),
    "молочная": ("молочн",),
    "молочные": ("молочн",),
    "молоко": ("молоко", "молочн"),
    "мясо": ("мясо", "птица", "колбас"),
    "готовая еда": ("готовая еда",),
    "готовая": ("готовая еда",),
    "овощи": ("овощи",),
    "фрукты": ("фрукты",),
    "хлеб": ("хлеб",),
    "сладкое": ("сладости", "шоколад", "конфеты"),
    "рыба": ("рыба", "морепродукты"),
    "снеки": ("снеки", "чипсы"),
    "бакалея": ("бакалея", "макароны", "крупы"),
}


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold().replace("ё", "е")


def _variants(query: str) -> tuple[str, ...]:
    normalized = _normalize(query)
    aliases = CATEGORY_ALIASES.get(normalized, ())
    return tuple(dict.fromkeys((normalized, *aliases)))


def match_categories(
    categories: Iterable[Category], queries: Iterable[str]
) -> list[Category]:
    """Возвращает листья, путь которых содержит любой из запросов/алиасов."""
    category_list = list(categories)
    result: list[Category] = []
    seen: set[str] = set()

    for query in queries:
        variants = _variants(query)
        if not variants:
            continue
        matches = [
            category
            for category in category_list
            if any(variant in _normalize(category.path) for variant in variants)
        ]
        leaves = [category for category in matches if category.is_leaf]
        # Если листьев нет (например, у категории ещё не подгрузились дети),
        # берём саму категорию — API всё равно может отдать по ней товары.
        for category in leaves or matches:
            if category.id not in seen:
                seen.add(category.id)
                result.append(category)

    return result


def leaf_categories(categories: Iterable[Category]) -> list[Category]:
    return [category for category in categories if category.is_leaf]
