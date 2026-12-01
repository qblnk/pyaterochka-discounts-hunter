"""Проверенные маршруты публичного каталога 5ka.ru.

Часть маршрутов взята из открытых клиентов 5ka.ru (веб-бандл и APK).
X5 периодически меняет версии API, поэтому все пути собраны в одном
месте — при поломке достаточно поправить константу, а не искать строки
по всему проекту.
"""

from __future__ import annotations

# Сайт (геокодер, подсказки адресов)
SITE_GEOCODE = "/api/maps/geocode/"
SITE_SUGGEST = "/api/maps/suggest/"

# Каталог (5d.5ka.ru/api)
STORE_MAP = "/cita/v1/stores/map"
STORE_INFO = "/cita/v1/stores/{store_id}"
STORE_BY_COORDS = "/orders/v1/orders/stores/"
CATEGORIES_V2 = "/catalog/v2/stores/{store_id}/categories"
CATEGORIES_V3 = "/catalog/v3/stores/{store_id}/categories"
CATEGORY_PRODUCTS = "/catalog/v2/stores/{store_id}/categories/{category_id}/products"
CATEGORY_PRODUCTS_V3 = "/catalog/v3/stores/{store_id}/categories/{category_id}/products"
PRODUCT_INFO = "/catalog/v2/stores/{store_id}/products/{product_id}"
SEARCH = "/catalog/v3/stores/{store_id}/search"


def catalog_path(template: str, **values: str) -> str:
    """Подставляет значения в шаблон пути и экранирует их.

    Идентификаторы магазинов/категорий приходят из API, но экранирование
    всё равно полезно: это защищает от случайного path traversal.
    """
    from urllib.parse import quote

    encoded = {key: quote(str(value), safe="") for key, value in values.items()}
    return template.format(**encoded)
