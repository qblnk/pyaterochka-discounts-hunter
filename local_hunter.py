"""Автономный консольный «Охотник за скидками Пятёрочки».

Запуск:
    python local_hunter.py

Первый запуск спрашивает город, магазины, категории и правило скидки,
сохраняет выбор в ``local_config.json`` и дальше работает по кругу.
Находки печатаются в терминал и показываются системным уведомлением Windows.

История уведомлений хранится в существующей SQLite-базе проекта, поэтому
один и тот же товар по одной и той же цене не показывается повторно.
"""

from __future__ import annotations

import argparse
import asyncio
import inspect
import logging
import random
import sys
import time
import warnings
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Sequence

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))

from curl_cffi.utils import CurlCffiWarning
from rich import box
from rich.console import Console
from rich.logging import RichHandler
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

try:
    from win11toast import toast
except Exception:  # noqa: BLE001 — уведомления не должны ломать терминал
    toast = None

from hunter.api import PyaterochkaAPI
from hunter.config import Settings
from hunter.exceptions import (
    AccessBlockedError,
    ApiError,
    HunterError,
    TransportError,
)
from hunter.local_config import (
    LocalHunterConfig,
    load_config,
    save_config,
)
from hunter.models import Category, Product, Store
from hunter.services.categories import leaf_categories, match_categories
from hunter.services.discounts import DiscountRule
from hunter.storage.db import connect
from hunter.storage.repository import Repository

console = Console()
logger = logging.getLogger("local_hunter")

DEFAULT_CONFIG_PATH = PROJECT_ROOT / "local_config.json"
BLOCK_MESSAGE = (
    "Ошибка 403. Проверьте cookies или включите мобильный интернет/VPN."
)
LOCAL_USER_KEY = 0  # идентификатор единственного локального пользователя
MAX_TOASTS_PER_CYCLE = 5
PRODUCTS_PER_CATEGORY = 300
# Пауза между магазинами: 5ka.ru не любит частые/параллельные запросы.
STORE_REQUEST_DELAY_SECONDS = 2.0

# curl_cffi на Windows предупреждает про Proactor loop, но сам добавляет
# selector-поток и работает корректно. Пользователю это сообщение не нужно.
warnings.filterwarnings(
    "ignore", category=CurlCffiWarning, message=".*Proactor event loop.*"
)


@dataclass(slots=True)
class Finding:
    """Находка с привязкой к магазину, где она найдена."""

    store: Store
    product: Product


@dataclass(slots=True)
class ScanResult:
    findings: list[Finding]
    total_products: int
    matched_products: int
    duplicates: int


# ---------------------------------------------------------------------------
# Ввод в консоли
# ---------------------------------------------------------------------------


def _ask(prompt: str, default: str | None = None) -> str:
    suffix = f" [{default}]" if default not in (None, "") else ""
    while True:
        raw = input(f"{prompt}{suffix}: ").strip()
        if raw:
            return raw
        if default is not None:
            return str(default)
        console.print("[yellow]Значение не может быть пустым.[/]")


def _ask_yes_no(prompt: str, *, default: bool = False) -> bool:
    hint = "Y/n" if default else "y/N"
    while True:
        raw = input(f"{prompt} [{hint}]: ").strip().lower()
        if not raw:
            return default
        if raw in {"y", "yes", "д", "да", "1"}:
            return True
        if raw in {"n", "no", "н", "нет", "0"}:
            return False
        console.print("[yellow]Ответьте y или n.[/]")


def _ask_float(prompt: str, *, default: float) -> float:
    while True:
        raw = _ask(prompt, f"{default:g}").replace(",", ".")
        try:
            value = float(raw)
        except ValueError:
            console.print("[yellow]Введите число.[/]")
            continue
        if 0 <= value <= 100:
            return value
        console.print("[yellow]Скидка должна быть от 0 до 100%.[/]")


def _ask_max_price(*, default: float | None = 50.0) -> float | None:
    default_label = "none" if default is None else f"{default:g}"
    while True:
        raw = input(
            f"Максимальная цена, ₽ (none — без ограничения) [{default_label}]: "
        ).strip()
        if not raw:
            return default
        lowered = raw.lower().replace(",", ".")
        if lowered in {"none", "no", "off", "-", "нет"}:
            return None
        try:
            value = float(lowered)
        except ValueError:
            console.print("[yellow]Введите число или none.[/]")
            continue
        if value > 0:
            return value
        console.print("[yellow]Цена должна быть больше нуля.[/]")


def _ask_indices(prompt: str, count: int) -> list[int]:
    """Номера через запятую: "1, 3". Пустой ввод — первый магазин."""
    while True:
        raw = input(f"{prompt} (например, 1, 3) [1]: ").strip()
        if not raw:
            return [1]

        selected: list[int] = []
        invalid: list[str] = []
        for token in raw.replace(";", ",").split(","):
            token = token.strip()
            if not token:
                continue
            if not token.isdigit():
                invalid.append(token)
                continue
            index = int(token)
            if 1 <= index <= count:
                if index not in selected:
                    selected.append(index)
            else:
                invalid.append(token)

        if invalid:
            console.print(
                "[yellow]Нет таких номеров:[/] " + ", ".join(invalid)
            )
            continue
        if selected:
            return selected
        console.print("[yellow]Выберите хотя бы один магазин.[/]")


def _ask_coordinates() -> tuple[float | None, float | None]:
    """Возвращает (широта, долгота) или (None, None) для центра города."""
    while True:
        raw = input(
            "Введите координаты (Широта, Долгота) или нажмите Enter "
            "для центра Москвы: "
        ).strip()
        if not raw:
            return None, None

        parts = [
            part.strip()
            for part in raw.replace(";", ",").replace(" ", ",").split(",")
            if part.strip()
        ]
        if len(parts) != 2:
            console.print("[yellow]Формат: 55.7558, 37.6173[/]")
            continue
        try:
            latitude, longitude = (float(part) for part in parts)
        except ValueError:
            console.print("[yellow]Введите два числа через запятую.[/]")
            continue
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            console.print("[yellow]Координаты вне допустимого диапазона.[/]")
            continue
        return latitude, longitude


# ---------------------------------------------------------------------------
# Настройка
# ---------------------------------------------------------------------------


def _print_stores(stores: Sequence[Store]) -> None:
    table = Table(
        title="Найденные магазины",
        box=box.SIMPLE_HEAVY,
        header_style="bold cyan",
    )
    table.add_column("№", justify="right", style="cyan", no_wrap=True)
    table.add_column("SAP", style="magenta", no_wrap=True)
    table.add_column("Адрес", overflow="fold")
    table.add_column("Расстояние", justify="right")
    for index, store in enumerate(stores, start=1):
        distance = (
            f"{store.distance_m / 1000:.1f} км"
            if store.distance_m is not None
            else "—"
        )
        table.add_row(str(index), store.id, store.title, distance)
    console.print(table)


def _print_categories(categories: Sequence[Category]) -> None:
    table = Table(
        title="Категории магазина (листья)",
        box=box.SIMPLE,
        header_style="bold green",
    )
    table.add_column("№", justify="right", style="cyan", no_wrap=True)
    table.add_column("Категория", overflow="fold")
    table.add_column("ID", style="dim", no_wrap=True)
    for index, category in enumerate(categories, start=1):
        table.add_row(str(index), category.path, category.id)
    console.print(table)


def _select_categories(categories: Sequence[Category]) -> list[Category]:
    """Номера через запятую, ключевые слова или all."""
    console.print(
        "\n[bold]Как выбрать категории:[/]\n"
        "  • номера из таблицы: [cyan]1, 5, 12[/]\n"
        "  • ключевые слова: [cyan]молоко, мясо, сыр[/]\n"
        "  • всё сразу: [cyan]all[/]"
    )
    while True:
        raw = input("Категории: ").strip()
        if not raw:
            console.print("[yellow]Введите номера, слова или all.[/]")
            continue
        if raw.lower() in {"all", "все", "*"}:
            return list(categories)

        selected: dict[str, Category] = {}
        keywords: list[str] = []
        invalid: list[str] = []
        for token in (part.strip() for part in raw.replace(";", ",").split(",")):
            if not token:
                continue
            if token.isdigit():
                index = int(token)
                if 1 <= index <= len(categories):
                    category = categories[index - 1]
                    selected[category.id] = category
                else:
                    invalid.append(token)
            else:
                keywords.append(token)

        if keywords:
            for category in match_categories(categories, keywords):
                selected[category.id] = category
        if invalid:
            console.print(
                "[yellow]Нет таких номеров:[/] " + ", ".join(invalid)
            )
        if selected:
            return list(selected.values())
        console.print(
            "[yellow]Ничего не найдено. Попробуйте номера или другие слова.[/]"
        )


def _print_config(config: LocalHunterConfig) -> None:
    preview = ", ".join(category.name for category in config.categories[:3])
    if len(config.categories) > 3:
        preview += f" и ещё {len(config.categories) - 3}"

    store_lines = [
        escape(f"[{store.id}] {store.title}")
        for store in config.stores[:3]
    ]
    if len(config.stores) > 3:
        store_lines.append(f"и ещё {len(config.stores) - 3}")
    stores_text = "\n".join(f"  • {line}" for line in store_lines)

    coords = (
        f"{config.latitude:.6f}, {config.longitude:.6f}"
        if config.latitude is not None and config.longitude is not None
        else "центр города"
    )

    console.print(
        Panel(
            f"[bold]Город:[/] {escape(config.city)}\n"
            f"[bold]Координаты:[/] {coords}\n"
            f"[bold]Магазины ({len(config.stores)}):[/]\n{stores_text}\n"
            f"[bold]Категории:[/] {escape(preview)}\n"
            f"[bold]Правило:[/] скидка ≥ "
            f"{config.min_discount_percent:g}%, цена ≤ "
            f"{escape(config.max_price_label)}"
            f"{', учитываются 1+1' if config.include_conditional else ''}\n"
            f"[bold]Интервал:[/] {config.interval_min_minutes:g}–"
            f"{config.interval_max_minutes:g} мин",
            title="Локальный охотник",
            border_style="green",
        )
    )


async def interactive_setup(
    settings: Settings, config_path: Path
) -> LocalHunterConfig | None:
    console.print(
        Panel.fit(
            "[bold]Настройка локального охотника[/]\n"
            "Данные сохранятся в [cyan]local_config.json[/], "
            "настройки хранятся локально.",
            border_style="cyan",
        )
    )
    async with PyaterochkaAPI(settings) as api:
        city = _ask("Город", "Москва")
        latitude, longitude = _ask_coordinates()

        if latitude is not None and longitude is not None:
            console.print(
                f"\n[cyan]Ищу магазины вокруг "
                f"({latitude:.6f}, {longitude:.6f})…[/]"
            )
            stores = await api.find_stores_near(
                latitude,
                longitude,
                limit=15,
                radius_deg=0.05,
                grid_steps=1,
            )
        else:
            console.print(
                f"\n[cyan]Ищу магазины в «{escape(city)}»…[/]"
            )
            stores = await api.find_stores_by_city(
                city, limit=15, radius_deg=0.05, grid_steps=1
            )
        if not stores:
            console.print(
                "[bold red]Магазины не найдены.[/] Уточните город или "
                "проверьте доступ к 5ka.ru."
            )
            return None

        _print_stores(stores)
        selected_indexes = _ask_indices(
            "Выберите магазины", len(stores)
        )
        selected_stores = [
            stores[index - 1] for index in selected_indexes
        ]
        console.print(
            f"[green]Выбрано магазинов:[/] {len(selected_stores)}"
        )

        primary_store = selected_stores[0]
        console.print(
            f"\n[cyan]Загружаю категории магазина "
            f"[{escape(primary_store.id)}]…[/]"
        )
        categories = await api.get_categories(primary_store.id)
        leaves = leaf_categories(categories)
        if not leaves:
            console.print("[bold red]У магазина нет листовых категорий.[/]")
            return None

        _print_categories(leaves)
        selected = _select_categories(leaves)
        console.print(
            f"[green]Выбрано категорий:[/] {len(selected)}"
        )

        min_discount = _ask_float(
            "\nМинимальная скидка, %", default=55.0
        )
        max_price = _ask_max_price(default=50.0)
        include_conditional = _ask_yes_no(
            "Учитывать условные акции 1+1 / «от 2 шт»?", default=False
        )

    config = LocalHunterConfig(
        city=city,
        stores=selected_stores,
        categories=selected,
        latitude=latitude,
        longitude=longitude,
        min_discount_percent=min_discount,
        max_price=max_price,
        include_conditional=include_conditional,
    )
    save_config(config_path, config)
    console.print(
        f"\n[bold green]Готово.[/] Настройки сохранены в "
        f"[cyan]{escape(str(config_path))}[/]"
    )
    return config


# ---------------------------------------------------------------------------
# Одна проверка
# ---------------------------------------------------------------------------


def _db_path(settings: Settings) -> Path:
    path = settings.database_path
    return path if path.is_absolute() else PROJECT_ROOT / path


async def scan_once(config: LocalHunterConfig) -> ScanResult:
    """Последовательно обходит магазины, фильтрует и убирает повторы."""
    settings = Settings.from_env()
    rule = DiscountRule(
        min_discount_percent=config.min_discount_percent,
        max_price=(
            Decimal(str(config.max_price))
            if config.max_price is not None
            else None
        ),
        include_conditional=config.include_conditional,
    )

    # 1. Собираем товары по магазинам строго последовательно: параллельные
    # запросы к 5ka.ru повышают риск 403/ServicePipe.
    products_by_store: list[tuple[Store, list[Product]]] = []
    async with PyaterochkaAPI(settings) as api:
        for index, store in enumerate(config.stores):
            if index:
                await asyncio.sleep(STORE_REQUEST_DELAY_SECONDS)
            try:
                products = await api.get_products_for_categories(
                    store.id,
                    config.categories,
                    max_products_per_category=PRODUCTS_PER_CATEGORY,
                )
            except AccessBlockedError:
                raise
            except (ApiError, TransportError) as exc:
                logger.warning("Магазин %s пропущен: %s", store.id, exc)
                console.print(
                    f"[yellow]Магазин [{escape(store.id)}] пропущен:[/] "
                    f"{escape(str(exc))}"
                )
                continue
            products_by_store.append((store, products))

    if not products_by_store:
        return ScanResult([], 0, 0, 0)

    # 2. Проверяем правило и историю уведомлений в одной сессии БД.
    db = await connect(_db_path(settings))
    try:
        repository = Repository(db)
        user_id = await repository.upsert_user(
            LOCAL_USER_KEY, username="local_hunter", city=config.city
        )
        store_db_ids = {
            store.id: await repository.upsert_store(store)
            for store in config.stores
        }
        await repository.replace_user_stores(
            user_id, list(store_db_ids.values())
        )
        category_db_ids = [
            await repository.upsert_category(category)
            for category in config.categories
        ]
        await repository.replace_user_categories(user_id, category_db_ids)

        findings: list[Finding] = []
        total_products = 0
        matched_products = 0
        duplicates = 0

        for store, products in products_by_store:
            store_db_id = store_db_ids[store.id]
            total_products += len(products)
            matched = rule.select(products)
            matched_products += len(matched)

            for product in matched:
                if product.price is None:
                    continue
                product_db_id = await repository.upsert_product(product)
                offer_id = await repository.upsert_offer(
                    product_db_id, store_db_id, product
                )
                price = float(product.price)
                if await repository.was_notified(
                    user_id, product_db_id, store_db_id, price
                ):
                    duplicates += 1
                    continue

                notification_id = await repository.enqueue_notification(
                    user_id=user_id,
                    product_db_id=product_db_id,
                    store_db_id=store_db_id,
                    offer_id=offer_id,
                    price=product.price,
                    discount_percent=product.best_discount_percent,
                )
                if notification_id is None:
                    duplicates += 1
                    continue
                await repository.mark_notification_sent(notification_id)
                findings.append(Finding(store=store, product=product))

        return ScanResult(
            findings=findings,
            total_products=total_products,
            matched_products=matched_products,
            duplicates=duplicates,
        )
    finally:
        await db.close()


# ---------------------------------------------------------------------------
# Вывод и уведомления
# ---------------------------------------------------------------------------


def _money(value: Decimal | None) -> str:
    if value is None:
        return "—"
    return f"{value:.2f}".replace(".", ",") + " ₽"


def _discount_label(product: Product) -> str:
    label = f"{product.best_discount_percent:.0f}%"
    return f"{label} (условие)" if product.is_conditional else label


def _short(text: str, width: int = 60) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


def _print_scan_result(
    result: ScanResult, config: LocalHunterConfig
) -> None:
    if not result.findings:
        console.print(
            f"[dim]Проверено {result.total_products} товаров; "
            f"под правило подошло {result.matched_products}; "
            f"новых — 0 (уже показывали: {result.duplicates}).[/]"
        )
        return

    category_paths = {
        category.id: category.path for category in config.categories
    }
    table = Table(
        title=f"🔥 Новые находки: {len(result.findings)}",
        box=box.ROUNDED,
        header_style="bold white on red",
        show_lines=False,
    )
    table.add_column("Товар", style="bold", overflow="fold", max_width=48)
    table.add_column(
        "Магазин", style="cyan", overflow="ellipsis", max_width=30
    )
    table.add_column("Цена", justify="right", style="green")
    table.add_column("Было", justify="right", style="dim")
    table.add_column("Скидка", justify="right", style="bold red")
    table.add_column("Экономия", justify="right", style="yellow")
    table.add_column("Категория", overflow="ellipsis", max_width=30)

    for finding in result.findings:
        product = finding.product
        store = finding.store
        table.add_row(
            product.name,
            escape(f"[{store.id}] {_short(store.title, 26)}"),
            _money(product.price),
            _money(product.old_price),
            _discount_label(product),
            _money(product.savings),
            category_paths.get(product.category_id or "", "—"),
        )

    console.print(table)
    console.print(
        f"[dim]Проверено {result.total_products} товаров; "
        f"под правило подошло {result.matched_products}; "
        f"новых — {len(result.findings)}; "
        f"дублей — {result.duplicates}.[/]"
    )


def send_desktop_notifications(
    findings: Sequence[Finding],
    *,
    enabled: bool = True,
) -> None:
    if not enabled:
        return
    if toast is None:
        console.print(
            "[yellow]win11toast не установлен. Установите:[/] "
            "pip install win11toast"
        )
        return

    for finding in findings[:MAX_TOASTS_PER_CYCLE]:
        product = finding.product
        title = (
            f"🔥 {product.best_discount_percent:.0f}% · "
            f"{_short(product.name, 55)}"
        )
        body = (
            f"{_money(product.price)} вместо {_money(product.old_price)}\n"
            f"[{finding.store.id}] {finding.store.title}"
        )
        try:
            result = toast(title, body, duration="short")
            if inspect.isawaitable(result):
                asyncio.run(result)
        except Exception as exc:  # noqa: BLE001 — уведомление не критично
            logger.warning("Не удалось показать уведомление: %s", exc)
            break

    if len(findings) > MAX_TOASTS_PER_CYCLE:
        console.print(
            f"[dim]Системные уведомления показаны для первых "
            f"{MAX_TOASTS_PER_CYCLE} находок; остальные — в таблице выше.[/]"
        )


# ---------------------------------------------------------------------------
# Бесконечный цикл
# ---------------------------------------------------------------------------


def run_loop(
    config: LocalHunterConfig,
    *,
    once: bool,
    toasts_enabled: bool,
) -> None:
    _print_config(config)
    console.print(
        "[dim]Остановить можно по Ctrl+C. "
        "Для проверки без ожидания используйте --once.[/]\n"
    )
    cycle = 0
    while True:
        cycle += 1
        console.rule(
            f"[bold cyan]Проверка #{cycle} · "
            f"{datetime.now():%d.%m.%Y %H:%M}[/]"
        )
        started = time.monotonic()
        try:
            result = asyncio.run(scan_once(config))
        except AccessBlockedError:
            console.print(f"[bold red]{BLOCK_MESSAGE}[/]")
        except ApiError as exc:
            if exc.status == 403:
                console.print(f"[bold red]{BLOCK_MESSAGE}[/]")
            else:
                console.print("[bold red]Ошибка API:[/]", exc)
        except TransportError as exc:
            console.print("[bold red]Сетевая ошибка:[/]", exc)
            console.print(
                "[yellow]Проверьте интернет, прокси и доступ к 5ka.ru.[/]"
            )
        except HunterError as exc:
            console.print("[bold red]Ошибка:[/]", exc)
        except Exception as exc:  # noqa: BLE001 — цикл не должен падать
            logger.exception("Неожиданная ошибка проверки")
            console.print("[bold red]Неожиданная ошибка:[/]", exc)
        else:
            _print_scan_result(result, config)
            if result.findings:
                send_desktop_notifications(
                    result.findings, enabled=toasts_enabled
                )
            console.print(
                f"[dim]Проверка заняла "
                f"{time.monotonic() - started:.1f} c.[/]"
            )

        if once:
            console.print("[dim]Режим --once: завершаю работу.[/]")
            return

        min_seconds = max(3.0, config.interval_min_minutes * 60)
        max_seconds = max(min_seconds, config.interval_max_minutes * 60)
        delay = random.uniform(min_seconds, max_seconds)
        next_at = datetime.now() + timedelta(seconds=delay)
        console.print(
            f"[cyan]Следующая проверка около {next_at:%H:%M} "
            f"(через {delay / 60:.0f} мин). Ctrl+C — выход.[/]\n"
        )
        time.sleep(delay)


# ---------------------------------------------------------------------------
# Точка входа
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Локальный охотник за скидками Пятёрочки"
    )
    parser.add_argument(
        "--setup",
        action="store_true",
        help="заново выбрать город, магазины и категории",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="сделать одну проверку и выйти (удобно для теста)",
    )
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG_PATH),
        help="путь к JSON с настройками (по умолчанию local_config.json)",
    )
    parser.add_argument(
        "--interval-min",
        type=float,
        help="минимальный интервал между проверками, минуты",
    )
    parser.add_argument(
        "--interval-max",
        type=float,
        help="максимальный интервал между проверками, минуты",
    )
    parser.add_argument(
        "--no-toast",
        action="store_true",
        help="не показывать системные уведомления Windows",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="подробные логи API и транспорта",
    )
    return parser


def _config_path(raw: str) -> Path:
    path = Path(raw).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(message)s",
        datefmt="%H:%M:%S",
        handlers=[
            RichHandler(
                console=console,
                show_path=False,
                rich_tracebacks=True,
            )
        ],
    )
    logging.getLogger("hunter").setLevel(
        logging.DEBUG if verbose else logging.INFO
    )
    logging.getLogger("asyncio").setLevel(logging.WARNING)


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    _setup_logging(args.verbose)
    config_path = _config_path(args.config)

    config = None if args.setup else load_config(config_path)
    if config is not None:
        _print_config(config)
        if not _ask_yes_no(
            "Использовать сохранённую конфигурацию?", default=True
        ):
            config = None

    if config is None:
        try:
            config = asyncio.run(
                interactive_setup(Settings.from_env(), config_path)
            )
        except AccessBlockedError:
            console.print(f"[bold red]{BLOCK_MESSAGE}[/]")
            return 1
        except ApiError as exc:
            if exc.status == 403:
                console.print(f"[bold red]{BLOCK_MESSAGE}[/]")
            else:
                console.print("[bold red]Ошибка API:[/]", exc)
            return 1
        except (TransportError, HunterError) as exc:
            console.print("[bold red]Не удалось настроить:[/]", exc)
            return 1
        except KeyboardInterrupt:
            console.print("\n[dim]Настройка отменена.[/]")
            return 130
        if config is None:
            return 1

    low = (
        args.interval_min
        if args.interval_min is not None
        else config.interval_min_minutes
    )
    high = (
        args.interval_max
        if args.interval_max is not None
        else config.interval_max_minutes
    )
    config.interval_min_minutes = max(0.05, float(low))
    config.interval_max_minutes = max(
        config.interval_min_minutes, float(high)
    )
    save_config(config_path, config)

    try:
        run_loop(
            config,
            once=args.once,
            toasts_enabled=not args.no_toast,
        )
    except KeyboardInterrupt:
        console.print("\n[dim]Остановлено пользователем.[/]")
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
