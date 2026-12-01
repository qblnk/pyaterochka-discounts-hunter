"""Консольный прототип «Охотника за скидками».

Запуск:
    python run_prototype.py --city Москва --category Молочная --top 5

Скрипт делает реальные запросы к 5ka.ru. Если сайт отдал защитную
страницу, он либо переключится на Playwright (если установлен), либо
завершится понятной ошибкой — без попыток обхода защиты.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from decimal import Decimal, InvalidOperation
from typing import Sequence

from hunter.api import PyaterochkaAPI
from hunter.config import Settings
from hunter.demo import demo_products
from hunter.exceptions import HunterError
from hunter.models import Product, Store
from hunter.services.categories import match_categories
from hunter.services.discounts import DiscountRule

logger = logging.getLogger(__name__)

DEFAULT_CATEGORIES = (
    "Молочная",
    "Мясо",
    "Готовая еда",
    "Овощи, фрукты",
)


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _money(value: Decimal | None) -> str:
    if value is None:
        return "—"
    return f"{value:.2f}".replace(".", ",")


def _discount_label(product: Product) -> str:
    if product.is_conditional and product.promo_label:
        return f"{product.promo_label} (~{product.best_discount_percent:.0f}%)"
    if product.discount_percent > 0:
        return f"-{product.discount_percent:.0f}%"
    return "—"


def _short(text: str, width: int = 62) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


def print_stores(stores: Sequence[Store]) -> None:
    print("\nНайденные магазины:")
    for index, store in enumerate(stores, start=1):
        distance = (
            f" · {store.distance_m / 1000:.1f} км"
            if store.distance_m is not None
            else ""
        )
        print(f"  {index}. [{store.id}] {store.title}{distance}")


def print_products(
    products: Sequence[Product], rule: DiscountRule, top: int, *, only_anomalies: bool
) -> None:
    ranked = rule.select(products) if only_anomalies else rule.top(products, top)
    ranked = ranked[: max(1, top)]

    if not ranked:
        print("\nТовары с подходящими скидками не найдены.")
        return

    title = "Аномальные скидки" if only_anomalies else f"Топ-{len(ranked)} по размеру скидки"
    print(f"\n{title}:")
    print("-" * 108)
    print(f"{'№':>2}  {'Товар':<62} {'Цена':>9} {'Было':>9} {'Скидка':>12}")
    print("-" * 108)

    anomalies = 0
    for index, product in enumerate(ranked, start=1):
        is_anomaly = rule.matches(product)
        anomalies += int(is_anomaly)
        marker = " *" if is_anomaly else ""
        print(
            f"{index:>2}. {_short(product.name):<62} "
            f"{_money(product.price):>9} {_money(product.old_price):>9} "
            f"{_discount_label(product):>12}{marker}"
        )

    print("-" * 108)
    print(
        f"Правило: скидка >= {rule.min_discount_percent:.0f}%, "
        f"цена <= {_money(rule.max_price) if rule.max_price is not None else 'без ограничения'} руб. "
        f"Под правило подходит: {anomalies}."
    )
    print("* — товар проходит фильтр «охотника».")


def _parse_max_price(raw: str | None) -> Decimal | None:
    if raw is None or raw.strip().lower() in {"none", "no", "-", "off"}:
        return None
    try:
        return Decimal(raw)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError("Цена должна быть числом или none") from exc


async def _run_live(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    rule = DiscountRule(
        min_discount_percent=args.min_discount,
        max_price=_parse_max_price(args.max_price),
        include_conditional=args.include_conditional,
    )

    async with PyaterochkaAPI(settings, transport=args.transport) as api:
        if args.store_id:
            store = await api.get_store(args.store_id)
            stores = [store]
        elif args.address:
            stores = await api.find_stores_by_address(
                args.address, limit=args.limit_stores
            )
        else:
            stores = await api.find_stores_by_city(
                args.city,
                limit=args.limit_stores,
                radius_deg=args.radius,
                grid_steps=args.grid_steps,
            )

        if not stores:
            print("Магазины не найдены. Уточните город/адрес.", file=sys.stderr)
            return 2

        print_stores(stores)
        if args.store_index < 1 or args.store_index > len(stores):
            print(
                f"Некорректный --store-index: {args.store_index} "
                f"(доступно 1..{len(stores)})",
                file=sys.stderr,
            )
            return 2
        store = stores[args.store_index - 1]
        print(f"\nВыбран магазин: [{store.id}] {store.title}")

        categories = await api.get_categories(store.id)
        print(f"Категорий в каталоге: {len(categories)}")

        if args.list_categories:
            print("\nКатегории (листья):")
            for category in categories:
                if category.is_leaf:
                    print(f"  {category.id}  {category.path}")
            return 0

        queries = args.category or list(DEFAULT_CATEGORIES)
        selected = match_categories(categories, queries)
        if not selected:
            print(
                "\nНе удалось сопоставить категории. Доступные листья (первые 40):",
                file=sys.stderr,
            )
            for category in [item for item in categories if item.is_leaf][:40]:
                print(f"  {category.path}", file=sys.stderr)
            return 2

        print("\nВыбранные категории:")
        for category in selected:
            print(f"  • {category.path}")

        products = await api.get_products_for_categories(
            store.id,
            selected,
            max_products_per_category=args.max_products,
        )
        print(f"\nСобрано товаров: {len(products)}")
        if not products:
            print("В выбранных категориях не оказалось товаров.", file=sys.stderr)
            return 2

        print_products(
            products, rule, args.top, only_anomalies=args.only_anomalies
        )
        return 0


def _run_demo(args: argparse.Namespace) -> int:
    rule = DiscountRule(
        min_discount_percent=args.min_discount,
        max_price=_parse_max_price(args.max_price),
        include_conditional=args.include_conditional,
    )
    print("Демо-режим: сеть не используется, данные локальные.")
    print_products(
        demo_products(), rule, args.top, only_anomalies=args.only_anomalies
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Охотник за скидками Пятёрочки — консольный прототип"
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--city", default="Москва", help="Город для поиска магазинов")
    source.add_argument("--address", help="Точный адрес (приоритетнее города)")
    source.add_argument("--store-id", help="SAP-код магазина, например S105")

    parser.add_argument(
        "--category",
        action="append",
        help="Категория или её часть; можно указать несколько раз",
    )
    parser.add_argument(
        "--min-discount",
        type=float,
        default=55.0,
        help="Минимальная скидка для фильтра, %% (по умолчанию 55)",
    )
    parser.add_argument(
        "--max-price",
        default="50",
        help="Максимальная цена товара в рублях; none — без ограничения",
    )
    parser.add_argument(
        "--include-conditional",
        action="store_true",
        help="Учитывать условные акции (1+1, «от 2 шт») в фильтре",
    )
    parser.add_argument("--top", type=int, default=5, help="Сколько товаров показать")
    parser.add_argument(
        "--only-anomalies",
        action="store_true",
        help="Показывать только товары, проходящие правило",
    )
    parser.add_argument(
        "--store-index", type=int, default=1, help="Номер магазина из списка (с 1)"
    )
    parser.add_argument(
        "--limit-stores", type=int, default=5, help="Сколько магазинов искать"
    )
    parser.add_argument(
        "--radius",
        type=float,
        default=0.06,
        help="Радиус поиска магазинов в градусах (0.06 ≈ 6–7 км)",
    )
    parser.add_argument(
        "--grid-steps",
        type=int,
        default=3,
        help="Сетка запросов к карте (3 = 9 запросов, точнее, но медленнее)",
    )
    parser.add_argument(
        "--max-products",
        type=int,
        default=300,
        help="Максимум товаров на категорию",
    )
    parser.add_argument(
        "--transport",
        choices=("auto", "http", "browser"),
        default="auto",
        help="auto: curl_cffi, при 403 — Playwright; http: только curl_cffi; browser: только Playwright",
    )
    parser.add_argument(
        "--list-categories", action="store_true", help="Только показать категории"
    )
    parser.add_argument(
        "--demo", action="store_true", help="Показать локальные демо-данные"
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="DEBUG-логи")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    # На Windows консоль часто cp1251: не роняем вывод из-за «экзотических»
    # символов вроде ₽ или ≥, просто заменяем их на «?».
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="replace")

    args = build_parser().parse_args(argv)
    _setup_logging(args.verbose)
    try:
        if args.demo:
            return _run_demo(args)
        return asyncio.run(_run_live(args))
    except KeyboardInterrupt:
        print("\nОстановлено пользователем.", file=sys.stderr)
        return 130
    except HunterError as exc:
        logger.error("%s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
