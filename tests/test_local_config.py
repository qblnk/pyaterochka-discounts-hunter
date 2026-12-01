from __future__ import annotations

import json

from hunter.local_config import (
    DEFAULT_INTERVAL_MAX_MINUTES,
    DEFAULT_INTERVAL_MIN_MINUTES,
    LocalHunterConfig,
    load_config,
    save_config,
)
from hunter.models import Category, Store


def _store(store_id: str, address: str) -> Store:
    return Store(
        id=store_id,
        address=address,
        city=None,
        latitude=55.76,
        longitude=37.62,
        distance_m=700.0,
    )


def _config() -> LocalHunterConfig:
    return LocalHunterConfig(
        city="Москва",
        stores=[
            _store("3DET", "г Москва, ул Рождественка, д 5/7 стр 2"),
            _store("363H", "г Москва, ул Тверская, д 1"),
        ],
        categories=[
            Category(
                id="251C51941",
                name="Молоко, сливки",
                path="Молочные продукты, яйца / Молоко, сливки",
            )
        ],
        latitude=55.7558,
        longitude=37.6173,
        min_discount_percent=60.0,
        max_price=49.9,
        include_conditional=True,
        interval_min_minutes=20.0,
        interval_max_minutes=30.0,
    )


def test_config_round_trip(tmp_path) -> None:
    path = tmp_path / "local_config.json"
    save_config(path, _config())

    loaded = load_config(path)

    assert loaded is not None
    assert loaded.city == "Москва"
    assert [store.id for store in loaded.stores] == ["3DET", "363H"]
    assert loaded.stores[0].title == (
        "г Москва, ул Рождественка, д 5/7 стр 2"
    )
    assert loaded.latitude == 55.7558
    assert loaded.longitude == 37.6173
    assert [category.id for category in loaded.categories] == ["251C51941"]
    assert loaded.min_discount_percent == 60.0
    assert loaded.max_price == 49.9
    assert loaded.include_conditional is True
    assert loaded.max_price_label == "49.9 ₽"


def test_legacy_single_store_is_still_supported(tmp_path) -> None:
    path = tmp_path / "legacy.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "city": "Москва",
                "store": {"id": "3DET", "address": "Рождественка"},
                "categories": [
                    {
                        "id": "251C51941",
                        "name": "Молоко, сливки",
                        "path": "Молочные продукты, яйца / Молоко, сливки",
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    loaded = load_config(path)

    assert loaded is not None
    assert [store.id for store in loaded.stores] == ["3DET"]
    assert loaded.latitude is None
    assert loaded.longitude is None
    # Старый конфиг без интервала получает новый безопасный дефолт.
    assert loaded.interval_min_minutes == DEFAULT_INTERVAL_MIN_MINUTES
    assert loaded.interval_max_minutes == DEFAULT_INTERVAL_MAX_MINUTES


def test_default_interval_is_40_60() -> None:
    config = LocalHunterConfig(
        city="Москва",
        stores=[_store("3DET", "Рождественка")],
        categories=[
            Category(id="1", name="Молоко", path="Молоко")
        ],
    )

    assert DEFAULT_INTERVAL_MIN_MINUTES == 40.0
    assert DEFAULT_INTERVAL_MAX_MINUTES == 60.0
    assert config.interval_min_minutes == 40.0
    assert config.interval_max_minutes == 60.0


def test_missing_and_broken_config_returns_none(tmp_path) -> None:
    assert load_config(tmp_path / "missing.json") is None

    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert load_config(broken) is None


def test_config_without_categories_is_rejected(tmp_path) -> None:
    path = tmp_path / "bad.json"
    path.write_text(
        '{"city": "Москва", "store": {"id": "S1", "address": "x"}}',
        encoding="utf-8",
    )

    assert load_config(path) is None
