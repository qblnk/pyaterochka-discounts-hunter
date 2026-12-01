# Охотник за скидками Пятёрочки

Проект ищет аномально большие скидки в каталоге **5ka.ru** для выбранного
магазина и категорий. HTTP-транспорт работает на `curl_cffi` с
`impersonate="chrome"` (браузерный TLS/HTTP2-отпечаток), поэтому запросы
проходят защиту ServicePipe без aiohttp. Готовы консольный прототип,
схема SQLite и каркас Telegram-бота на aiogram 3.x с APScheduler.

> Проект использует только публичные страницы и API сайта, не обходит CAPTCHA
> и защиту ServicePipe. Если сеть/IP заблокированы, программа сообщает об этом
> и предлагает запуск из разрешённой сети или легальный VPN. Cookies можно
> импортировать только из собственной легальной сессии.

## Быстрый старт

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

rem Проверка логики без сети:
python run_prototype.py --demo

rem Реальный каталог:
python run_prototype.py --city Москва --category Молочная --top 5
```

Для реального режима нужен Python 3.11+, пакет `curl_cffi` (ставится из
`requirements.txt`) и доступ к `5ka.ru` / `5d.5ka.ru`. Проверить установку:

```bat
.venv\Scripts\pip show curl_cffi
```

Telegram-бот:

```bat
pip install -e ".[bot]"
set TELEGRAM_BOT_TOKEN=123456:ABC...
python -m hunter.bot
```

`python -m hunter.bot` работает после `pip install -e .`; без установки
пакета задайте `set PYTHONPATH=src`.

## Команды

```bat
rem Топ-5 скидок в магазинах Москвы (по умолчанию 4 категории)
python run_prototype.py --city Москва

rem Конкретный адрес и категория
python run_prototype.py --address "Москва, Кировоградская, 17" --category Сыр

rem Известный SAP-код магазина
python run_prototype.py --store-id S105 --category Молочная

rem Только категории магазина (удобно искать id/названия)
python run_prototype.py --city Москва --list-categories

rem Только товары, проходящие правило «скидка >= 55% и цена <= 50 руб.»
python run_prototype.py --city Москва --only-anomalies

rem Учитывать условные акции 1+1 / «от 2 шт»
python run_prototype.py --city Москва --include-conditional

rem Больше магазинов / точнее сетка / больше товаров
python run_prototype.py --limit-stores 10 --radius 0.08 --grid-steps 4 --max-products 500
```

Основные параметры:

| Параметр | По умолчанию | Назначение |
|---|---|---|
| `--city` | `Москва` | Геокодирование города и поиск магазинов вокруг центра |
| `--address` | — | Точный адрес, приоритетнее города |
| `--store-id` | — | SAP-код магазина (`S105`) |
| `--category` | 4 категории | Можно повторять; понимает алиасы («молочка», «мясо») |
| `--min-discount` | `55` | Порог скидки для фильтра, % |
| `--max-price` | `50` | Максимальная цена; `none` — без ограничения |
| `--include-conditional` | выкл. | Учитывать `1+1` и «от N шт» в фильтре |
| `--top` | `5` | Сколько строк показать |
| `--only-anomalies` | выкл. | Показать только прошедшие правило |
| `--store-index` | `1` | Номер магазина из найденного списка |
| `--transport` | `auto` | `auto` / `http` / `browser` (Playwright fallback) |
| `--demo` | выкл. | Локальные данные без сети |

Пример вывода демо-режима:

```text
Топ-5 по размеру скидки:
 1. Йогурт греческий с малиной 150 г      39,00  199,00   -80% *
 2. Сыр «Российский» 45% 200 г           149,00  500,00   -70%
 3. Молоко пастеризованное 3,2% 1 л       39,00  120,00   -68% *
 ...
Правило: скидка >= 55%, цена <= 50,00 руб. Под правило подходит: 3.
* — товар проходит фильтр «охотника».
```

## Архитектура

```text
BOT PYATEROSHKA/
├── run_prototype.py            # запуск без установки пакета
├── pyproject.toml              # метаданные, extras: browser/storage/bot/dev
├── requirements.txt
├── .env.example
├── src/hunter/
│   ├── config.py               # настройки из .env
│   ├── models.py               # Store, Category, Product, GeoPoint
│   ├── exceptions.py           # TransportError, ApiError, AccessBlockedError
│   ├── demo.py                 # офлайн-данные для --demo
│   ├── cli.py                  # консольный интерфейс
│   ├── api/
│   │   ├── endpoints.py        # все URL 5ka.ru в одном месте
│   │   ├── transport.py        # curl_cffi: retry, cookies, 403, заголовки
│   │   ├── browser.py          # опциональный Playwright fallback
│   │   ├── client.py           # геокод, магазины, категории, товары
│   │   └── parsers.py          # нормализация «сырых» ответов
│   ├── services/
│   │   ├── discounts.py        # DiscountRule: фильтр и ранжирование
│   │   ├── categories.py       # алиасы и выбор категорий
│   │   └── watcher.py          # этап 2: цикл проверки и дедупликация
│   ├── storage/
│   │   ├── schema.sql          # полная схема SQLite
│   │   ├── db.py               # init_db()/connect()
│   │   └── repository.py       # SQL-операции для watcher/бота
│   └── bot/
│       ├── __main__.py         # polling + Dispatcher + APScheduler
│       ├── catalog.py          # магазины/категории с demo-fallback
│       ├── keyboards.py        # меню, inline-магазины и категории
│       ├── notifier.py         # instant-сообщения через aiogram
│       ├── scheduler.py        # дайджест + watcher каждые 20–30 минут
│       └── handlers/
│           ├── __init__.py
│           └── start.py        # /start, FSM: город -> магазин -> категории
└── tests/                      # pytest: парсеры, скидки, cookies, схема, бот
```

Слои не зависят от Telegram: `watcher` принимает любой объект с методом
`send_discount(...)`, поэтому его можно тестировать с фейковым нотификатором,
а в боте подставить aiogram-реализацию.

### Поток данных

1. `cli` → `PyaterochkaAPI` → `HttpTransport`.
2. Геокодер даёт координаты города/адреса.
3. `stores/map` опрашивается сеткой прямоугольников; магазины
   дедуплицируются и сортируются по расстоянию.
4. Для выбранного магазина загружается дерево категорий, выбираются листья.
5. Товары категорий листаются с пагинацией (`limit=100`).
6. `parse_product` приводит цены к `Decimal`, отделяет прямую скидку от
   условной акции.
7. `DiscountRule` фильтрует и сортирует по скидке, затем по экономии.

## API 5ka.ru

Все маршруты собраны в `src/hunter/api/endpoints.py`:

| Назначение | Маршрут |
|---|---|
| Геокодер | `GET https://5ka.ru/api/maps/geocode/?geocode=...` |
| Подсказки адресов | `GET https://5ka.ru/api/maps/suggest/?text=...` |
| Магазины в прямоугольнике | `GET https://5d.5ka.ru/api/cita/v1/stores/map?top_latitude=...&bottom_latitude=...&left_longitude=...&right_longitude=...` |
| Информация о магазине | `GET /cita/v1/stores/{store_id}` |
| Категории | `GET /catalog/v2/stores/{store_id}/categories?mode=store&include_restrict=true&include_subcategories=1` |
| Товары категории | `GET /catalog/v2/stores/{store_id}/categories/{category_id}/products?mode=store&limit=100&offset=0` |
| Поиск | `GET /catalog/v3/stores/{store_id}/search?q=...` |
| Товар | `GET /catalog/v2/stores/{store_id}/products/{product_id}` |

Для v2 предусмотрен автоматический откат на v3 при `404`. X5 периодически
меняет версии API — при поломке достаточно поправить константу в
`endpoints.py`.

## Cookies и защита ServicePipe

5ka.ru может отдавать `403` и защитную страницу ServicePipe. Транспорт
работает на `curl_cffi` с `impersonate="chrome"`: libcurl повторяет
TLS/HTTP2-отпечаток настоящего Chrome, поэтому ServicePipe пропускает
запросы, которые `aiohttp` отбивал с `403`. Транспорт **не решает CAPTCHA
и не обходит защиту**. Он умеет использовать cookies вашей собственной
легальной сессии, если вы экспортировали их из браузера:

1. Откройте 5ka.ru в браузере, в котором сайт работает.
2. Экспортируйте cookies расширением Cookie-Editor (JSON) или сохраните
   `cookies.txt` в формате Netscape.
3. Положите файл, например, в `data/cookies/5ka.json` (папка `data/`
   уже в `.gitignore`).
4. Укажите путь:

```bat
set PYATEROCHKA_COOKIES_FILE=data/cookies/5ka.json
python run_prototype.py --city Москва
```

Поддерживаются:

* JSON-массив Cookie-Editor / Playwright `storage_state` (объект с
  массивом `cookies`);
* Netscape `cookies.txt` (строки `domain<TAB>flag<TAB>path<TAB>secure<TAB>expires<TAB>name<TAB>value`).

Транспорт отбрасывает истёкшие cookie и домены, не относящиеся к `5ka.ru`,
перечитывает файл не чаще `PYATEROCHKA_COOKIE_RELOAD` секунд (по умолчанию
60) и делает одну повторную попытку, если файл обновился во время запроса.

Важно: cookies помогают только при разрешённом IP. Если сеть заблокирована
на уровне ServicePipe, ни cookies, ни браузерный fallback не гарантируют
доступ — нужна разрешённая сеть или легальный VPN/прокси. Никогда не
публикуйте экспортированные cookies: это доступ к вашей сессии.

Заголовки транспорта соответствуют Chrome на Windows (`User-Agent`,
`x-device-id`, `sec-ch-ua`, `Sec-Fetch-*`, `Accept-Language`), но это
совместимость с сайтом, а не средство обхода защиты.

## Как перейти с Demo на Real режим

По умолчанию бот может показывать demo-адреса, если 5ka.ru ответил `403`
или недоступен. Demo — это только проверка FSM; реальные магазины и
instant-уведомления требуют данных 5ka.ru.

### 1. Проверьте, что сайт вообще доступен

Откройте `https://5ka.ru` в обычном браузере на этом же компьютере.
Если сайт не открывается или показывает «Доступ ограничен», то ни cookies,
ни Playwright не помогут: нужна разрешённая сеть или легальный VPN/прокси.
Если сайт открывается — переходите к варианту A или B.

### Вариант A. Cookies из своей сессии (рекомендуется)

1. Установите в Chrome/Edge расширение **Cookie-Editor**.
2. Откройте `https://5ka.ru`, дождитесь загрузки каталога и выберите город.
3. Нажмите иконку Cookie-Editor → **Export** → **Export as JSON**.
4. Создайте папку и файл:

```powershell
New-Item -ItemType Directory -Force data\cookies
notepad data\cookies\5ka.json
```

5. Вставьте JSON в блокнот и сохраните файл.
6. Пропишите в `.env`:

```env
BOT_CATALOG_MODE=auto
PYATEROCHKA_COOKIES_FILE=data/cookies/5ka.json
PYATEROCHKA_BROWSER_FALLBACK=1
```

Путь можно указывать относительным — он разрешается от корня проекта,
даже если запустить Python из другой папки. Если файл лежит ровно по
пути `data/cookies/5ka.json`, переменную можно не задавать: транспорт
подхватит его автоматически.

Поддерживаются:

* JSON-массив Cookie-Editor;
* Playwright `storage_state` (объект с массивом `cookies`);
* Netscape `cookies.txt`.

Cookies должны относиться к домену `5ka.ru` или `5d.5ka.ru`. Истёкшие
cookie отбрасываются. Файл перечитывается не чаще
`PYATEROCHKA_COOKIE_RELOAD` секунд, поэтому обновлённую сессию можно
подхватить без перезапуска бота.

### Вариант B. Playwright/Chromium без cookies

Если не хотите возиться с экспортом cookies, включите браузерный fallback.
Проект сам переключится на Chromium, когда HTTP-транспорт получит `403`:

```powershell
.venv\Scripts\pip install playwright
.venv\Scripts\python -m playwright install chromium
```

В `.env`:

```env
PYATEROCHKA_BROWSER_FALLBACK=1
PYATEROCHKA_HEADLESS=1
```

`PYATEROCHKA_HEADLESS=0` откроет окно браузера — удобно увидеть, что
именно показывает 5ka.ru. Playwright использует cookies из файла, если
он задан, но работает и с чистым профилем.

Важно: Playwright — не обход CAPTCHA. Если ServicePipe блокирует IP,
браузер получит ту же защитную страницу, что и обычный Chrome.

### 3. Проверка реального каталога без Telegram

Самый быстрый способ убедиться, что cookies/Playwright работают:

```powershell
.venv\Scripts\python run_prototype.py --city Москва --limit-stores 3 --list-categories
```

В логах должно быть:

```text
Cookies: загружено N шт. для 5ka.ru из ...\data\cookies\5ka.json
Найденные магазины:
  1. [S...] Москва, ...
```

Если CLI завершился ошибкой `403/ServicePipe`, API всё ещё отдаёт
защитную страницу. Смотрите строки `Cookies:` и `Причина:` в логе.
В боте признак того же самого — адреса `demo-s105`, `demo-s217` вместо
реальных SAP-кодов.

### 4. Запуск бота в real-режиме

```powershell
.venv\Scripts\python -m hunter.bot
```

В логах при старте:

```text
Cookies: ожидаемый файл ...\data\cookies\5ka.json
Cookies: загружено N шт. для 5ka.ru из ...
```

При выборе города в Telegram должны появиться реальные адреса магазинов,
а не `demo-*`. После выбора магазина и категорий watcher будет проверять
реальные SAP-коды каждые 20–30 минут.

### 5. Что означают сообщения об откате

| Лог | Причина | Что делать |
|---|---|---|
| `Cookies: файл НЕ НАЙДЕН` | Неверный путь или файл не создан | Проверить `PYATEROCHKA_COOKIES_FILE`, создать `data/cookies/5ka.json` |
| `Cookies: в ... нет актуальных cookies` | Куки истекли или экспортированы с другого домена | Заново экспортировать с `5ka.ru` |
| `HTTP 403 ... защитная страница ServicePipe` | IP/сеть не входит в разрешённые | Сменить сеть/VPN, обновить cookies |
| `не-JSON` / `Content-Type: text/html` | Вместо API вернулась HTML-заглушка | Смотреть статус и cookies, повторить позже |
| `сетевая ошибка/таймаут` | Нет доступа к 5ka.ru/DNS/прокси | Проверить интернет, прокси, `PYATEROCHKA_TIMEOUT` |
| `Playwright не установлен` | Нет пакета или Chromium | `pip install playwright` и `python -m playwright install chromium` |
| `Playwright ... HTTP 403` | Браузер получил ту же защиту | IP заблокирован; cookies/сеть не помогут |

## SQLite: обзор схемы

Файл: `src/hunter/storage/schema.sql`, версия `PRAGMA user_version = 1`.
Все времена — UTC-строки `datetime('now')`, включены WAL и foreign keys.

| Таблица | Назначение |
|---|---|
| `users` | Telegram ID, город, режим (`instant`/`digest`/`off`), час дайджеста, порог скидки, максимальная цена, учитывать ли условные акции |
| `stores` | Справочник магазинов, `external_id` = SAP-код, координаты, активность |
| `categories` | Плоский справочник категорий с `path` и родителем |
| `user_stores` | Какие магазины отслеживает пользователь |
| `user_categories` | Какие категории отслеживает пользователь |
| `products` | Карточки товаров, `external_id` = PLU |
| `offers` | Текущая цена товара в магазине, уникальная пара `(product_id, store_id)` |
| `price_snapshots` | История цен для поиска локальных сбросов |
| `notifications` | Очередь и история: `pending`/`sent`/`failed`/`skipped` |
| `watch_runs` | Журнал фоновых проверок (сколько товаров, ошибки, длительность) |

Ключевая защита от спама — уникальность:

```sql
UNIQUE (user_id, product_id, store_id, price)
```

Один и тот же товар по той же цене повторно не уведомляется; если цена упала
ниже — появится новая запись.

Инициализация:

```python
from hunter.storage.db import init_db

init_db("data/hunter.sqlite3")
```

## Правила скидок

`DiscountRule` (`src/hunter/services/discounts.py`) по умолчанию:

* скидка от **55%**;
* цена не выше **50 ₽**;
* товар доступен;
* условные акции **не** учитываются (включаются `include_conditional=True`).

Прямая скидка считается от `prices.regular` к `prices.discount`/`markdown`.
Условная — от `regular` к `cpd_promo_price` при наличии `promo.n_plus_m` или
`promo.rebate`. Ранжирование: `best_discount_percent`, затем абсолютная
экономия, затем более низкая цена.

## Этап 2: watcher

`src/hunter/services/watcher.py` уже содержит каркас:

* `run_forever()` — цикл «проверка → случайная пауза 15–30 минут»;
* `run_once()` — проход по активным целям из `repository.get_active_targets()`;
* загрузка категорий и товаров магазина;
* `upsert_product` / `upsert_offer` / `record_snapshot`;
* дедупликация через `was_notified` и `UNIQUE` в `notifications`;
* `instant` — сразу, `digest` — в очередь до часа дайджеста;
* запись результата в `watch_runs`.

В Telegram-боте watcher подключён к APScheduler задачей `price-watch`:
интервал 25 минут с jitter ±5 минут (то есть каждый запуск происходит
случайно через 20–30 минут). В режиме `BOT_CATALOG_MODE=demo` задача не
создаётся, потому что demo-магазины не имеют реальных SAP-кодов. Watcher
пропускает магазины с `external_id`, начинающимся на `demo-`.

## Этап 3: Telegram-бот

Зависимости: `pip install -e ".[bot]"` (`aiogram`, `apscheduler`,
`aiosqlite`, `tzdata` для Windows).

Структура:

```text
src/hunter/bot/
├── __main__.py          # Bot, Dispatcher, MemoryStorage, CatalogProvider
├── catalog.py           # API 5ka.ru + demo-fallback и cooldown
├── keyboards.py         # «Настройки», «Мои скидки», город, inline-выбор
├── notifier.py          # отправка instant-карточек в Telegram
├── scheduler.py         # APScheduler: digest + watcher (20–30 минут)
└── handlers/
    └── start.py         # /start, FSM-город -> магазин -> категории
```

Запуск:

```bat
set TELEGRAM_BOT_TOKEN=123456:ABC...
set BOT_TIMEZONE=Europe/Moscow
rem auto — API с fallback на demo; demo — только локальные данные
set BOT_CATALOG_MODE=auto
python -m hunter.bot
```

Что работает:

1. `/start` регистрирует пользователя в SQLite и запускает FSM-ввод города.
2. После города бот через `CatalogProvider` получает магазины (API или
   demo-набор) и показывает inline-клавиатуру адресов.
3. Выбранный магазин сохраняется в `stores` и `user_stores` (предыдущий
   магазин пользователя заменяется).
4. Затем загружаются категории; inline-клавиатура поддерживает мультивыбор
   (✅/☐) и кнопку «Готово». Выбор пишется в `categories` и
   `user_categories`.
5. «Настройки» показывает город, магазин, число категорий, режим
   уведомлений, порог скидки и цену.
6. «Мои скидки» показывает очередь найденных предложений.
7. APScheduler:
   * `daily-digest` — в начале каждого часа отправляет digest-уведомления
     пользователям, у которых `digest_hour` совпал с текущим часом;
   * `price-watch` — каждые 20–30 минут запускает watcher; найденные
     скидки при `notify_mode=instant` уходят сразу через
     `bot/notifier.py`, при `digest` — только попадают в очередь.

Если 5ka.ru отдаёт 403 или не отвечает, `BOT_CATALOG_MODE=auto` переключает
магазины и категории на локальный demo-набор на 5 минут, чтобы FSM не
зависал на таймаутах. Для реального магазина при сбое категории не
подменяются чужими demo- id.

## Ошибки и блокировки

* `TransportError` — таймаут, DNS, обрыв; retry с экспоненциальной паузой.
* `ApiError` — неожиданный HTTP-статус или не-JSON.
* `AccessBlockedError` — защитная страница ServicePipe / 403.

При `403` или тексте «Проблемы со связью…»/«Используйте VPN» программа **не**
обходит защиту и не решает CAPTCHA. Варианты, которые поддерживаются:

1. Запуск из сети, которой 5ka.ru доверяет.
2. Легальный VPN/прокси:

```bat
set PYATEROCHKA_PROXY=http://user:pass@host:port
python run_prototype.py --city Москва
```

3. Cookies собственной сессии из браузера (см. раздел «Cookies и защита
   ServicePipe»).
4. Playwright-fallback, если сайт блокирует только «голый» HTTP-клиент:

```bat
pip install playwright
python -m playwright install chromium
python run_prototype.py --transport auto
```

Интеграция fallback уже есть в `PyaterochkaAPI._get`: при
`AccessBlockedError` в режиме `auto` HTTP-транспорт закрывается, запускается
`BrowserTransport`, и тот же URL запрашивается через `fetch` в контексте
страницы 5ka.ru. Если IP заблокирован, браузер получит ту же защитную
страницу — это ожидаемо.

## Тесты

```bat
.venv\Scripts\python -m pytest -q
```

Покрыто: парсинг товара с прямой и условной скидкой, парсинг магазина и
дерева категорий, правила фильтрации/ранжирования, идемпотентность схемы,
загрузка cookies из JSON/Netscape, сохранение магазина/категорий и замена
старого магазина, а также instant/digest-логика watcher.

## Ограничения

* `pip install -e .` работает; для запуска без установки есть
  `run_prototype.py`.
* Живой каталог проверяется только из разрешённой сети; в текущей сети
  5ka.ru отдаёт 403, поэтому для демонстрации есть `--demo`.
* Условные акции по умолчанию не считаются «скидкой» — это сделано осознанно,
  чтобы не показывать «1+1» как прямую скидку 50%.
* Прокси, cookies и браузерный fallback не гарантируют доступ: защита
  оценивает IP и поведение, а не только заголовки. Обхода CAPTCHA в проекте
  нет.
* Demo-магазины (`demo-*`) нужны только для настройки FSM без сети; watcher
  их пропускает, поэтому instant-уведомления в demo-режиме не приходят.

## Дисклеймер

Проект учебный. Соблюдайте условия использования 5ka.ru, не снижайте
частоту запросов без необходимости и не используйте проект для
автоматизированной скупки товаров.

---

## Поддержка
`TNmT4JFVhDvGCQEvYdh68ZYkNfJBy7BAts` USDT TRC20
