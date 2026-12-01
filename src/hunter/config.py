"""Настройки приложения, читаемые из переменных окружения."""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# В editable-установке это корень проекта (рядом лежат pyproject.toml и data/).
# Если пакет установлен иначе, откатываемся к текущей директории.
_PACKAGE_ROOT = Path(__file__).resolve().parents[2]
_PROJECT_ROOT = (
    _PACKAGE_ROOT if (_PACKAGE_ROOT / "pyproject.toml").is_file() else Path.cwd()
)

# Явно читаем .env из корня проекта: CLI можно запускать не только из него.
_ENV_FILE = _PROJECT_ROOT / ".env"
load_dotenv(_ENV_FILE if _ENV_FILE.is_file() else None)

_DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _resolve_path(raw: str | None) -> Path | None:
    """Разрешает относительный путь от корня проекта, а не от cwd.

    Так ``PYATEROCHKA_COOKIES_FILE=data/cookies/5ka.json`` указывает на
    ``<проект>/data/cookies/5ka.json`` даже при запуске из другой папки.
    """
    value = (raw or "").strip().strip('"').strip("'")
    if not value:
        return None
    path = Path(value).expanduser()
    if path.is_absolute():
        return path
    return (_PROJECT_ROOT / path).resolve()


def _default_cookies_file() -> Path | None:
    """Подхватывает стандартный файл, даже если переменная не задана."""
    candidate = _PROJECT_ROOT / "data" / "cookies" / "5ka.json"
    return candidate if candidate.is_file() else None


@dataclass(frozen=True, slots=True)
class Settings:
    """Единая точка конфигурации транспорта и хранилища."""

    site_url: str = "https://5ka.ru"
    catalog_url: str = "https://5d.5ka.ru/api"
    timeout_seconds: float = 20.0
    min_interval_seconds: float = 0.45
    max_retries: int = 3
    proxy: str | None = None
    browser_fallback: bool = True
    headless: bool = True
    user_agent: str = _DEFAULT_USER_AGENT
    # Cookies, экспортированные из браузера пользователя (JSON или Netscape).
    # Это сессия самого пользователя, а не способ обхода CAPTCHA/ServicePipe.
    cookies_file: Path | None = None
    cookie_reload_seconds: float = 60.0
    # Стабильный идентификатор устройства в рамках процесса. Сайт использует
    # его в заголовке x-device-id; для нас это просто вежливая маскировка под
    # обычный веб-клиент, а не средство обхода защиты.
    device_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    database_path: Path = Path("data/hunter.sqlite3")

    @classmethod
    def from_env(cls) -> "Settings":
        """Собирает настройки из .env/окружения."""
        defaults = cls()
        return cls(
            site_url=os.getenv("PYATEROCHKA_SITE_URL", defaults.site_url).rstrip("/"),
            catalog_url=os.getenv(
                "PYATEROCHKA_CATALOG_URL", defaults.catalog_url
            ).rstrip("/"),
            timeout_seconds=_env_float(
                "PYATEROCHKA_TIMEOUT", defaults.timeout_seconds
            ),
            min_interval_seconds=_env_float(
                "PYATEROCHKA_MIN_INTERVAL", defaults.min_interval_seconds
            ),
            max_retries=_env_int(
                "PYATEROCHKA_MAX_RETRIES", defaults.max_retries
            ),
            proxy=os.getenv("PYATEROCHKA_PROXY") or None,
            browser_fallback=_env_bool(
                "PYATEROCHKA_BROWSER_FALLBACK", defaults.browser_fallback
            ),
            headless=_env_bool("PYATEROCHKA_HEADLESS", defaults.headless),
            user_agent=os.getenv("PYATEROCHKA_USER_AGENT", _DEFAULT_USER_AGENT),
            cookies_file=(
                _resolve_path(os.getenv("PYATEROCHKA_COOKIES_FILE"))
                or _default_cookies_file()
            ),
            cookie_reload_seconds=_env_float(
                "PYATEROCHKA_COOKIE_RELOAD", defaults.cookie_reload_seconds
            ),
            database_path=Path(
                os.getenv("DATABASE_PATH", str(defaults.database_path))
            ),
        )
