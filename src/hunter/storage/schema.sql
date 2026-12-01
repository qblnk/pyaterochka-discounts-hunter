-- Схема SQLite для «Охотника за скидками Пятёрочки».
-- Версия: 2. Все времена — UTC, строки ISO-8601 (datetime('now')).
--
-- Назначение схемы — хранить справочники и историю уведомлений, чтобы
-- один и тот же товар по одной и той же цене не показывался повторно.
--
--   * users / user_stores / user_categories — что и где искать;
--   * stores / categories / products        — нормализованный справочник;
--   * offers                                — текущая цена товара в магазине;
--   * notifications                         — что уже показано пользователю.

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------------------
-- Пользователь. Локальному CLI достаточно одной записи с external_key = 0.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    external_key  INTEGER NOT NULL UNIQUE,
    username      TEXT,
    city          TEXT,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now')),
    updated_at    TEXT    NOT NULL DEFAULT (datetime('now'))
);

-- ---------------------------------------------------------------------------
-- Магазины
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS stores (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    external_id   TEXT    NOT NULL UNIQUE,   -- SAP-код: S105, J200, ...
    address       TEXT    NOT NULL,
    city          TEXT,
    latitude      REAL,
    longitude     REAL,
    is_24h        INTEGER NOT NULL DEFAULT 0 CHECK (is_24h IN (0, 1)),
    is_active     INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    last_seen_at  TEXT    NOT NULL DEFAULT (datetime('now')),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_stores_city ON stores (city);

-- ---------------------------------------------------------------------------
-- Категории (глобальный справочник 5ka.ru)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS categories (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    external_id          TEXT    NOT NULL UNIQUE,
    parent_external_id   TEXT,
    name                 TEXT    NOT NULL,
    path                 TEXT    NOT NULL,
    is_leaf              INTEGER NOT NULL DEFAULT 1 CHECK (is_leaf IN (0, 1)),
    last_seen_at         TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_categories_parent ON categories (parent_external_id);

-- ---------------------------------------------------------------------------
-- Связи пользователя с магазинами и категориями
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS user_stores (
    user_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    store_id  INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    added_at  TEXT    NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, store_id)
);

CREATE INDEX IF NOT EXISTS idx_user_stores_store ON user_stores (store_id);

CREATE TABLE IF NOT EXISTS user_categories (
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category_id  INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    added_at     TEXT    NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, category_id)
);

CREATE INDEX IF NOT EXISTS idx_user_categories_category ON user_categories (category_id);

-- ---------------------------------------------------------------------------
-- Товары
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS products (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    external_id           TEXT    NOT NULL UNIQUE,   -- PLU
    name                  TEXT    NOT NULL,
    brand                 TEXT,
    unit                  TEXT,
    size                  TEXT,
    image_url             TEXT,
    category_external_id  TEXT,
    first_seen_at         TEXT    NOT NULL DEFAULT (datetime('now')),
    last_seen_at          TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_products_category ON products (category_external_id);

-- ---------------------------------------------------------------------------
-- Текущие предложения: одна строка на пару (товар, магазин).
-- При изменении цены строка обновляется.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS offers (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id         INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    store_id           INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    price              REAL    NOT NULL,
    old_price          REAL,
    promo_price        REAL,
    promo_label        TEXT,
    discount_percent   REAL    NOT NULL DEFAULT 0
                               CHECK (discount_percent BETWEEN 0 AND 100),
    is_conditional     INTEGER NOT NULL DEFAULT 0 CHECK (is_conditional IN (0, 1)),
    is_active          INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    first_seen_at      TEXT    NOT NULL DEFAULT (datetime('now')),
    last_seen_at       TEXT    NOT NULL DEFAULT (datetime('now')),
    UNIQUE (product_id, store_id)
);

CREATE INDEX IF NOT EXISTS idx_offers_active_discount
    ON offers (is_active, discount_percent DESC);
CREATE INDEX IF NOT EXISTS idx_offers_store ON offers (store_id, is_active);

-- ---------------------------------------------------------------------------
-- История показанных находок.
-- UNIQUE(user_id, product_id, store_id, price) не даёт показать один и тот
-- же товар по одной и той же цене повторно. Если цена изменилась — появится
-- новая запись и новое уведомление.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS notifications (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id           INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    product_id        INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    store_id          INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    offer_id          INTEGER REFERENCES offers(id) ON DELETE SET NULL,
    price             REAL    NOT NULL,
    discount_percent  REAL    NOT NULL,
    status            TEXT    NOT NULL DEFAULT 'pending'
                              CHECK (status IN ('pending', 'sent')),
    created_at        TEXT    NOT NULL DEFAULT (datetime('now')),
    sent_at           TEXT,
    UNIQUE (user_id, product_id, store_id, price)
);

CREATE INDEX IF NOT EXISTS idx_notifications_status
    ON notifications (status, created_at);
CREATE INDEX IF NOT EXISTS idx_notifications_user_sent
    ON notifications (user_id, sent_at DESC);

-- ---------------------------------------------------------------------------
-- Триггер updated_at
-- ---------------------------------------------------------------------------
CREATE TRIGGER IF NOT EXISTS trg_users_updated_at
AFTER UPDATE ON users
FOR EACH ROW
BEGIN
    UPDATE users SET updated_at = datetime('now') WHERE id = OLD.id;
END;

PRAGMA user_version = 2;
