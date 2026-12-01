from __future__ import annotations

from decimal import Decimal

from hunter.api.parsers import (
    parse_category_tree,
    parse_product,
    parse_store,
    parse_store_list,
)


def test_parse_product_with_discount() -> None:
    raw = {
        "plu": 3406629,
        "name": "Зефир Шарлиз глазированный ваниль 240г",
        "prices": {
            "regular": "169.99",
            "discount": "99.99",
            "cpd_promo_price": None,
        },
        "labels": [{"label": "-41%"}],
        "uom": "шт",
        "property_clarification": "240 г",
        "is_available": True,
        "image_links": {
            "normal": ["https://example.test/product.jpeg"],
            "small": ["https://example.test/product-small.jpeg"],
        },
    }
    product = parse_product(raw, category_id="cat-1")
    assert product is not None
    assert product.id == "3406629"
    assert product.price == Decimal("99.99")
    assert product.old_price == Decimal("169.99")
    assert round(product.discount_percent, 1) == 41.2
    assert product.promo_label == "-41%"
    assert product.image_url == "https://example.test/product.jpeg"
    assert product.category_id == "cat-1"


def test_parse_product_conditional_promo() -> None:
    raw = {
        "plu": 4332173,
        "name": "Колбаски 1+1",
        "prices": {
            "regular": "119.98",
            "discount": None,
            "cpd_promo_price": "59.99",
        },
        "promo": {"n_plus_m": {"units_to_activate": 1, "units_to_add": 1}},
        "labels": [{"label": "1+1"}],
        "is_available": True,
    }
    product = parse_product(raw)
    assert product is not None
    assert product.price == Decimal("119.98")
    assert product.promo_price == Decimal("59.99")
    assert product.is_conditional
    assert round(product.best_discount_percent, 1) == 50.0
    assert product.promo_label == "1+1"


def test_parse_product_without_id_is_skipped() -> None:
    assert parse_product({"name": "Без PLU"}) is None


def test_parse_category_tree_flattens_children() -> None:
    payload = [
        {
            "id": "root",
            "name": "Молочная продукция",
            "categories": [
                {"id": "milk", "name": "Молоко, сметана"},
                {"id": "cheese", "name": "Сыр"},
            ],
        },
        {"id": "meat", "name": "Мясо"},
    ]
    categories = parse_category_tree(payload)
    assert [category.id for category in categories] == [
        "root",
        "milk",
        "cheese",
        "meat",
    ]
    root = categories[0]
    assert root.is_leaf is False
    assert root.path == "Молочная продукция"
    milk = categories[1]
    assert milk.is_leaf is True
    assert milk.parent_id == "root"
    assert milk.path == "Молочная продукция / Молоко, сметана"


def test_parse_store_from_map_item() -> None:
    raw = {
        "sapCode": "S105",
        "address": "Москва, Кировоградская, 17",
        "settlement": "Москва",
        "coordinates": {"latitude": 55.61, "longitude": 37.6},
        "is_24h": True,
    }
    store = parse_store(raw)
    assert store is not None
    assert store.id == "S105"
    assert store.city == "Москва"
    assert store.latitude == 55.61
    assert store.longitude == 37.6
    assert store.is_24h is True


def test_parse_store_list_from_shops_map_payload() -> None:
    payload = {
        "shops": [
            {
                "sap_code": "3C5B",
                "address": "Москва г, Бутырская ул, Дом 6",
                "city": "msk",
                "lat": "55.795440630000000",
                "lon": "37.585131690000000",
                "has_24h_works": True,
            },
            {
                "sap_code": "J826",
                "address": "г Москва, 4-й Вятский пер, д 21",
                "city": "msk",
                "lat": "55.800483090000000",
                "lon": "37.574449190000000",
                "has_24h_works": False,
            },
        ]
    }

    stores = parse_store_list(payload)

    assert [store.id for store in stores] == ["3C5B", "J826"]
    assert stores[0].city is None
    assert stores[0].latitude == 55.79544063
    assert stores[0].is_24h is True
    assert stores[0].title == "Москва г, Бутырская ул, Дом 6"
    assert stores[1].is_24h is False
