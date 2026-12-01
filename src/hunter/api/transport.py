"""HTTP-транспорт на curl_cffi (impersonate="chrome").

Транспорт отвечает только за сеть: заголовки, cookies, retry, rate limit
и распознавание защитных страниц. Бизнес-логика живёт выше, в клиенте.

Про защиту 5ka.ru
-----------------
Сайт использует ServicePipe и может отдавать 403 даже обычному браузеру,
если IP/сеть не входит в разрешённые. Этот модуль **не решает CAPTCHA и не
обходит защиту**. Он умеет:

* подхватывать cookies, экспортированные пользователем из собственного
  браузера (JSON Cookie-Editor/Playwright или Netscape ``cookies.txt``);
* периодически перечитывать файл cookies без перезапуска;
* отправлять браузерные заголовки, чтобы запрос выглядел как обычный
  веб-клиент, а не как «голый» Python-скрипт.

Если IP заблокирован, cookies не помогут: нужна разрешённая сеть или
легальный VPN/прокси. Для этого в клиенте предусмотрен Playwright-fallback
(``transport="auto"``), но и он получит ту же защитную страницу при
блокировке на уровне IP.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from http.cookiejar import Cookie
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlencode

from curl_cffi.requests import AsyncSession, RequestsError

from hunter.config import Settings
from hunter.exceptions import AccessBlockedError, ApiError, TransportError

logger = logging.getLogger(__name__)

_BLOCK_MARKERS = (
    "доступ ограничен",
    "проблемы со связью",
    "используйте vpn",
    "servicepipe",
    "captcha",
    "проверьте настройки интернета",
    "access denied",
)

# Cookie-файл может содержать только домены 5ka.ru и его поддомены.
_ALLOWED_COOKIE_HOST = "5ka.ru"


@dataclass(frozen=True, slots=True)
class CookieRecord:
    """Одна cookie из экспорта браузера."""

    name: str
    value: str
    domain: str = ".5ka.ru"
    path: str = "/"
    expires: int = 0  # 0 = сессионная cookie
    secure: bool = False
    http_only: bool = False
    same_site: str | None = None


def _normalize_domain(raw: str | None) -> str | None:
    """Приводит домен к виду ``.5ka.ru`` и отсекает чужие домены."""
    value = (raw or _ALLOWED_COOKIE_HOST).strip().lower()
    if not value:
        value = _ALLOWED_COOKIE_HOST
    if not value.startswith("."):
        value = f".{value}"
    host = value.lstrip(".")
    if host != _ALLOWED_COOKIE_HOST and not host.endswith(f".{_ALLOWED_COOKIE_HOST}"):
        return None
    return value


def _normalize_same_site(raw: Any) -> str | None:
    value = str(raw or "").strip().lower()
    if value in {"strict", "lax", "none"}:
        return value.capitalize()
    return None


def _parse_json_cookies(payload: Any) -> list[CookieRecord]:
    """Парсит JSON-экспорт Cookie-Editor / Playwright storage_state."""
    if isinstance(payload, Mapping):
        items = payload.get("cookies")
        if not isinstance(items, list):
            raise ValueError("в JSON нет массива 'cookies'")
    elif isinstance(payload, list):
        items = payload
    else:
        raise ValueError("ожидался JSON-массив cookie или объект с 'cookies'")

    records: list[CookieRecord] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        domain = _normalize_domain(str(item.get("domain") or ""))
        if domain is None:
            continue
        path = str(item.get("path") or "/").strip() or "/"
        raw_expires = item.get("expirationDate", item.get("expires", 0))
        try:
            expires = int(float(raw_expires or 0))
        except (TypeError, ValueError):
            expires = 0
        records.append(
            CookieRecord(
                name=name,
                value=str(item.get("value") or ""),
                domain=domain,
                path=path,
                expires=expires,
                secure=bool(item.get("secure")),
                http_only=bool(item.get("httpOnly")),
                same_site=_normalize_same_site(item.get("sameSite")),
            )
        )
    return records


def _parse_netscape_cookies(text: str) -> list[CookieRecord]:
    """Парсит Netscape ``cookies.txt`` (формат curl/wget/browser extensions)."""
    records: list[CookieRecord] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        http_only = line.startswith("#HttpOnly_")
        if http_only:
            line = line[len("#HttpOnly_") :]
        elif line.startswith("#"):
            continue

        parts = line.split("\t", 6)
        if len(parts) != 7:
            continue
        domain_raw, _flag, path, secure_raw, expires_raw, name, value = parts
        domain = _normalize_domain(domain_raw)
        if domain is None or not name:
            continue
        try:
            expires = int(float(expires_raw or 0))
        except (TypeError, ValueError):
            expires = 0
        records.append(
            CookieRecord(
                name=name,
                value=value,
                domain=domain,
                path=path or "/",
                expires=expires,
                secure=secure_raw.strip().upper() == "TRUE",
                http_only=http_only,
            )
        )
    return records


def _deduplicate(records: list[CookieRecord]) -> list[CookieRecord]:
    """Оставляет последнюю cookie для каждой пары domain/path/name."""
    by_key: dict[tuple[str, str, str], CookieRecord] = {}
    for record in records:
        by_key[(record.domain, record.path, record.name)] = record
    return list(by_key.values())


def load_cookie_file(path: str | Path) -> list[CookieRecord]:
    """Читает cookies из JSON или Netscape-файла.

    Публичная функция, чтобы её можно было проверить тестами и использовать
    в CLI/диагностике. Истёкшие cookie отбрасываются.
    """
    cookie_path = Path(path)
    text = cookie_path.read_text(encoding="utf-8")
    stripped = text.lstrip()

    if stripped.startswith(("[", "{")):
        logger.info("Cookies: читаю JSON %s (%s байт)", cookie_path, len(text))
        records = _parse_json_cookies(json.loads(text))
    else:
        logger.info(
            "Cookies: читаю Netscape %s (%s байт)", cookie_path, len(text)
        )
        records = _parse_netscape_cookies(text)

    now = int(time.time())
    fresh = [
        record
        for record in records
        if record.expires == 0 or record.expires > now
    ]
    expired = len(records) - len(fresh)
    if expired:
        logger.info("Cookies: отброшено истёкших — %s", expired)
    if not fresh:
        logger.warning(
            "Cookies: в %s нет актуальных cookies для домена 5ka.ru", cookie_path
        )
    return _deduplicate(fresh)


class HttpTransport:
    """Асинхронный GET-клиент с вежливым rate limit и cookie-файлом."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._session: AsyncSession | None = None
        self._last_request_at = 0.0
        self._pace_lock = asyncio.Lock()
        self._cookies_mtime_ns: int | None = None
        self._cookies_checked_at = 0.0
        self._cookies_count = 0
        self._cookies_status = "cookies не заданы"

    @property
    def cookies_count(self) -> int:
        return self._cookies_count

    @property
    def cookies_status(self) -> str:
        """Короткое описание состояния cookies для логов и ошибок."""
        return self._cookies_status

    async def start(self) -> None:
        if self._session is not None:
            return
        logger.info(
            "HTTP-транспорт: curl_cffi impersonate=chrome, timeout=%.1f c, "
            "retries=%s, proxy=%s, browser_fallback=%s",
            self.settings.timeout_seconds,
            self.settings.max_retries,
            "да" if self.settings.proxy else "нет",
            self.settings.browser_fallback,
        )
        # curl_cffi подменяет TLS/HTTP2-отпечаток на браузерный, поэтому
        # ServicePipe пропускает запросы так же, как обычный Chrome.
        # trust_env=True позволяет использовать HTTPS_PROXY из окружения.
        self._session = AsyncSession(
            impersonate="chrome",
            timeout=self.settings.timeout_seconds,
            headers=self._headers(),
            proxy=self.settings.proxy,
            trust_env=True,
        )
        await self._load_cookies(force=True)
        await self._warmup()

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def __aenter__(self) -> "HttpTransport":
        await self.start()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()

    def _headers(self) -> dict[str, str]:
        """Заголовки обычного Chrome на Windows.

        Это не «маскировка под другого пользователя», а совместимость с
        сайтом: без браузерных заголовков публичный API чаще отдаёт 403.
        """
        return {
            "User-Agent": self.settings.user_agent,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
            "Origin": self.settings.site_url,
            "Referer": f"{self.settings.site_url}/",
            "X-APP-VERSION": "8.45.0",
            "X-PLATFORM": "web",
            "X-CAN-RECEIVE-PUSH": "true",
            "x-device-id": self.settings.device_id,
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
            "DNT": "1",
            "Priority": "u=1, i",
            "format": "json",
            "sec-ch-ua": '"Chromium";v="131", "Not_A Brand";v="24", "Google Chrome";v="131"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-site",
            "Upgrade-Insecure-Requests": "1",
        }

    # ------------------------------------------------------------------
    # Cookies
    # ------------------------------------------------------------------

    async def _load_cookies(self, *, force: bool = False) -> int:
        """Загружает cookies из файла в cookie jar curl_cffi.

        Возвращает число применённых cookie. Если файл не задан/не найден,
        просто пишет debug/warning и продолжает работу без него.
        """
        path = self.settings.cookies_file
        if self._session is None:
            return 0
        if path is None:
            self._cookies_status = (
                "cookies не заданы (PYATEROCHKA_COOKIES_FILE пуст, "
                "data/cookies/5ka.json отсутствует)"
            )
            if force:
                logger.info(
                    "Cookies не заданы. Работаю без них; при 403 укажите "
                    "PYATEROCHKA_COOKIES_FILE=data/cookies/5ka.json"
                )
            return 0

        if force:
            logger.info("Cookies: ожидаемый файл %s", path)

        try:
            stat = await asyncio.to_thread(path.stat)
        except OSError:
            self._cookies_status = f"файл не найден: {path}"
            if force:
                logger.warning(
                    "Cookies: файл НЕ НАЙДЕН — %s. Продолжаю без cookies. "
                    "Создайте его или проверьте PYATEROCHKA_COOKIES_FILE.",
                    path,
                )
            return 0

        if not force and stat.st_mtime_ns == self._cookies_mtime_ns:
            return self._cookies_count

        try:
            records = await asyncio.to_thread(load_cookie_file, path)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self._cookies_status = f"ошибка чтения {path}: {exc}"
            logger.warning(
                "Cookies: не удалось прочитать %s: %s. "
                "Ожидается JSON Cookie-Editor или Netscape cookies.txt.",
                path,
                exc,
            )
            return 0

        jar = self._session.cookies.jar
        for record in records:
            # Cookies.set() не принимает expires/httpOnly/sameSite, поэтому
            # собираем стандартный http.cookiejar.Cookie — его понимает
            # libcurl, и cookie будет отправлена только на 5ka.ru.
            rest: dict[str, str | None] = {}
            if record.http_only:
                rest["HttpOnly"] = None
            if record.same_site:
                rest["SameSite"] = record.same_site
            jar.set_cookie(
                Cookie(
                    version=0,
                    name=record.name,
                    value=record.value,
                    port=None,
                    port_specified=False,
                    domain=record.domain,
                    domain_specified=record.domain.startswith("."),
                    domain_initial_dot=record.domain.startswith("."),
                    path=record.path or "/",
                    path_specified=True,
                    secure=record.secure,
                    expires=record.expires or None,
                    discard=record.expires == 0,
                    comment=None,
                    comment_url=None,
                    rest=rest,
                    rfc2109=False,
                )
            )

        self._cookies_mtime_ns = stat.st_mtime_ns
        self._cookies_count = len(records)
        self._cookies_status = f"загружено {len(records)} из {path}"
        logger.info(
            "Cookies: загружено %s шт. для 5ka.ru из %s",
            len(records),
            path,
        )
        logger.debug(
            "Cookies: %s",
            ", ".join(
                f"{record.name}@{record.domain}" for record in records
            ),
        )
        return len(records)

    async def _maybe_reload_cookies(self) -> None:
        """Перечитывает cookie-файл не чаще ``cookie_reload_seconds``."""
        if self.settings.cookies_file is None:
            return
        interval = max(1.0, self.settings.cookie_reload_seconds)
        now = time.monotonic()
        if now - self._cookies_checked_at < interval:
            return
        self._cookies_checked_at = now
        await self._load_cookies()

    async def _reload_if_changed(self) -> bool:
        """Принудительно проверяет mtime; True — если cookies обновились."""
        path = self.settings.cookies_file
        if self._session is None or path is None:
            return False
        try:
            stat = await asyncio.to_thread(path.stat)
        except OSError:
            return False
        if stat.st_mtime_ns == self._cookies_mtime_ns:
            return False
        return await self._load_cookies(force=True) > 0

    async def _warmup(self) -> None:
        """Прогревает сайт, чтобы получить служебные cookies (в т.ч. spid).

        Ошибку прогрева не считаем фатальной: каталог может ответить и без
        него. Но если сайт отдал защитную страницу — просто пишем warning,
        а решение принимает уже конкретный API-запрос.
        """
        if self._session is None:
            return
        for url in (f"{self.settings.site_url}/", "https://5d.5ka.ru/"):
            try:
                response = await self._session.get(
                    url,
                    impersonate="chrome",
                    allow_redirects=True,
                    max_redirects=3,
                    proxy=self.settings.proxy,
                )
                body = response.content or b""
                text = response.text or self._decode(body, response.charset)
                blocked = self._is_block_page(response.status_code, text)
                log = logger.warning if blocked else logger.info
                log(
                    "Прогрев %s -> HTTP %s, %s байт, cookies: %s%s",
                    url,
                    response.status_code,
                    len(body),
                    self._cookies_status,
                    " | ЗАЩИТНАЯ СТРАНИЦА ServicePipe" if blocked else "",
                )
                if blocked:
                    logger.warning(
                        "Сайт уже на прогреве отдал защиту. "
                        "Причина обычно: нет cookies или IP не входит "
                        "в разрешённые для 5ka.ru."
                    )
                response.close()
            except (RequestsError, asyncio.TimeoutError, OSError) as exc:
                logger.warning(
                    "Прогрев %s не удался (%s): %s",
                    url,
                    type(exc).__name__,
                    exc,
                )

    async def _pace(self) -> None:
        """Держит минимальный интервал между запросами.

        Без этого 9 запросов к карте магазинов уходят почти одновременно,
        что выглядит как автоматический клиент и провоцирует 429/403.
        """
        loop = asyncio.get_running_loop()
        async with self._pace_lock:
            wait = (
                self._last_request_at
                + self.settings.min_interval_seconds
                - loop.time()
            )
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_request_at = loop.time()

    @staticmethod
    def _clean_params(params: Mapping[str, Any] | None) -> dict[str, str]:
        result: dict[str, str] = {}
        for key, value in (params or {}).items():
            if value is None:
                continue
            if isinstance(value, bool):
                result[key] = "true" if value else "false"
            else:
                result[key] = str(value)
        return result

    @staticmethod
    def _decode(body: bytes, charset: str | None) -> str:
        for encoding in (charset, "utf-8", "cp1251"):
            if not encoding:
                continue
            try:
                return body.decode(encoding)
            except (LookupError, UnicodeDecodeError):
                continue
        return body.decode("utf-8", errors="replace")

    @classmethod
    def _is_block_page(cls, status: int, text: str) -> bool:
        if status == 403:
            return True
        lowered = text.casefold()
        return any(marker in lowered for marker in _BLOCK_MARKERS)

    def _block_error(self, status: int, url: str) -> AccessBlockedError:
        if self.settings.cookies_file is None:
            cookies_hint = (
                " Cookies не заданы. Экспортируйте cookies легальной сессии "
                "в data/cookies/5ka.json и укажите "
                "PYATEROCHKA_COOKIES_FILE=data/cookies/5ka.json."
            )
        else:
            cookies_hint = (
                " Проверьте cookies: "
                f"{self._cookies_status}. Файл: {self.settings.cookies_file}."
            )
        return AccessBlockedError(
            "5ka.ru вернул защитную страницу "
            f"(HTTP {status}). Причина: ServicePipe отклонил запрос "
            "(IP/сеть или отсутствие валидных cookies). "
            "Код не обходит CAPTCHA и защиту автоматически. "
            "Запустите программу из разрешённой сети или включите легальный "
            "VPN/прокси." + cookies_hint,
            status=status,
            url=url,
        )

    async def get_json(
        self, url: str, params: Mapping[str, Any] | None = None
    ) -> Any:
        """GET + JSON с retry для временных ошибок.

        Retry не выполняется для 403/401: это не временная ошибка. Но если
        пользователь только что обновил cookie-файл, делается одна повторная
        попытка — вдруг сессия уже актуальна.
        """
        if self._session is None:
            raise TransportError("HTTP-транспорт не запущен")

        request_params = self._clean_params(params)
        # 5d.5ka.ru иногда отвечает 307 на «канонический» URL. utm_referrer
        # делает запрос похожим на переход с сайта и снимает лишний редирект.
        if url.startswith(self.settings.catalog_url):
            request_params.setdefault(
                "utm_referrer", f"{self.settings.site_url}/"
            )

        last_error: Exception | None = None
        attempts = max(1, self.settings.max_retries)

        for attempt in range(1, attempts + 1):
            await self._maybe_reload_cookies()
            await self._pace()
            try:
                response = await self._session.get(
                    url,
                    params=request_params,
                    impersonate="chrome",
                    allow_redirects=True,
                    max_redirects=3,
                    proxy=self.settings.proxy,
                )
                status = response.status_code
                response_url = str(response.url)
                text = response.text or ""

                try:
                    if self._is_block_page(status, text):
                        if attempt == 1 and await self._reload_if_changed():
                            logger.info(
                                "Cookies обновились — повторяю запрос %s", url
                            )
                            continue
                        logger.error(
                            "Запрос %s -> HTTP %s: защитная страница "
                            "ServicePipe. Cookies: %s",
                            response_url,
                            status,
                            self._cookies_status,
                        )
                        raise self._block_error(status, response_url)

                    if status == 429 or 500 <= status < 600:
                        last_error = ApiError(
                            f"Временная ошибка 5ka.ru: HTTP {status}",
                            status=status,
                            url=response_url,
                        )
                        if attempt < attempts:
                            delay = min(30.0, 1.5 * (2 ** (attempt - 1)))
                            logger.warning(
                                "HTTP %s от %s, повтор через %.1f c (%s/%s)",
                                status,
                                response_url,
                                delay,
                                attempt,
                                attempts,
                            )
                            await asyncio.sleep(delay)
                            continue
                        raise last_error

                    if status >= 400:
                        snippet = " ".join(text[:300].split())
                        logger.error(
                            "Запрос %s -> HTTP %s (%s): %s",
                            response_url,
                            status,
                            response.headers.get("Content-Type", "?"),
                            snippet,
                        )
                        raise ApiError(
                            f"5ka.ru ответил HTTP {status}: {snippet}",
                            status=status,
                            url=response_url,
                        )

                    try:
                        payload = json.loads(text)
                    except json.JSONDecodeError as exc:
                        snippet = " ".join(text[:300].split())
                        content_type = response.headers.get(
                            "Content-Type", "не указан"
                        )
                        logger.error(
                            "Запрос %s -> HTTP %s, но ответ не JSON "
                            "(Content-Type: %s): %s",
                            response_url,
                            status,
                            content_type,
                            snippet,
                        )
                        raise ApiError(
                            f"5ka.ru вернул не-JSON: {snippet}",
                            status=status,
                            url=response_url,
                        ) from exc

                    logger.debug(
                        "Запрос %s -> HTTP %s, cookies: %s",
                        response_url,
                        status,
                        self._cookies_status,
                    )
                    return payload
                finally:
                    response.close()

            except AccessBlockedError:
                raise
            except (RequestsError, asyncio.TimeoutError, OSError) as exc:
                last_error = exc
                if attempt < attempts:
                    delay = min(30.0, 1.5 * (2 ** (attempt - 1)))
                    logger.warning(
                        "Сетевая ошибка/таймаут %s: %s, повтор через %.1f c "
                        "(%s/%s)",
                        type(exc).__name__,
                        exc,
                        delay,
                        attempt,
                        attempts,
                    )
                    await asyncio.sleep(delay)
                    continue
                raise TransportError(
                    f"Не удалось получить {url}: {type(exc).__name__}: {exc}"
                ) from exc

        raise TransportError(f"Не удалось получить {url}: {last_error}")


def build_url(base: str, path: str, params: Mapping[str, Any] | None = None) -> str:
    """Собирает URL с query-строкой (удобно для логов и браузерного fetch)."""
    url = f"{base.rstrip('/')}/{path.lstrip('/')}"
    if params:
        clean = {key: value for key, value in params.items() if value is not None}
        if clean:
            url = f"{url}?{urlencode(clean, doseq=True)}"
    return url
