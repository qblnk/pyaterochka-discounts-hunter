"""Опциональный браузерный транспорт на Playwright.

Нужен как fallback, когда прямой HTTP-запрос curl_cffi всё равно получает
защитную страницу. Запросы выполняются через ``fetch`` из контекста настоящей
страницы 5ka.ru: браузер сам несёт cookies, Origin и Referer.

Это не обход CAPTCHA и не взлом защиты. Если IP заблокирован, браузер
получит ту же защитную страницу — тогда нужно менять сеть, а не код.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Mapping
from urllib.parse import urlencode, urlparse

from hunter.api.transport import load_cookie_file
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
)


class BrowserTransport:
    """Playwright/Chromium-транспорт с тем же интерфейсом, что HttpTransport."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        self._last_request_at = 0.0
        self._lock = asyncio.Lock()
        self._cookies_status = "cookies не заданы"

    @property
    def cookies_status(self) -> str:
        return self._cookies_status

    async def start(self) -> None:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            logger.error(
                "Playwright не установлен. Команды: "
                "pip install playwright && python -m playwright install chromium"
            )
            raise TransportError(
                "Playwright не установлен. Установите: "
                "pip install playwright && python -m playwright install chromium"
            ) from exc

        logger.info(
            "Playwright: запускаю Chromium (headless=%s, proxy=%s)",
            self.settings.headless,
            "да" if self.settings.proxy else "нет",
        )
        self._playwright = await async_playwright().start()
        launch_kwargs: dict[str, Any] = {"headless": self.settings.headless}
        proxy = self._proxy_config()
        if proxy:
            launch_kwargs["proxy"] = proxy

        try:
            self._browser = await self._playwright.chromium.launch(**launch_kwargs)
            self._context = await self._browser.new_context(
                locale="ru-RU",
                user_agent=self.settings.user_agent,
                viewport={"width": 1366, "height": 900},
            )
            await self._load_cookies_into_context()
            self._page = await self._context.new_page()
            try:
                await self._page.goto(
                    f"{self.settings.site_url}/",
                    wait_until="domcontentloaded",
                    timeout=int(self.settings.timeout_seconds * 1000),
                )
            except Exception as exc:  # noqa: BLE001 — таймаут главной не фатален
                logger.warning("Не удалось открыть 5ka.ru в браузере: %s", exc)

            body = await self._safe_body_text()
            if any(marker in body.casefold() for marker in _BLOCK_MARKERS):
                logger.warning(
                    "Браузер тоже получил защитную страницу 5ka.ru. "
                    "Запросы к API, скорее всего, вернут 403."
                )
        except Exception as exc:  # noqa: BLE001
            await self.close()
            raise TransportError(f"Не удалось запустить Chromium: {exc}") from exc

    async def _load_cookies_into_context(self) -> None:
        """Переносит cookies из файла в контекст Chromium.

        Без этого Playwright-fallback стартовал бы с пустым профилем и терял
        cookies легальной сессии пользователя.
        """
        path = self.settings.cookies_file
        if self._context is None:
            return
        if path is None:
            self._cookies_status = "cookies не заданы"
            logger.info(
                "Playwright: cookies не заданы, использую чистый контекст"
            )
            return

        try:
            records = await asyncio.to_thread(load_cookie_file, path)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self._cookies_status = f"ошибка чтения {path}: {exc}"
            logger.warning(
                "Playwright: не удалось прочитать cookies %s: %s", path, exc
            )
            return

        if not records:
            self._cookies_status = f"в {path} нет актуальных cookies"
            logger.warning(
                "Playwright: файл %s не дал актуальных cookies для 5ka.ru",
                path,
            )
            return

        added = 0
        for record in records:
            cookie: dict[str, Any] = {
                "name": record.name,
                "value": record.value,
                "domain": record.domain,
                "path": record.path or "/",
                "secure": record.secure,
                "httpOnly": record.http_only,
            }
            if record.expires:
                cookie["expires"] = record.expires
            if record.same_site:
                cookie["sameSite"] = record.same_site
            try:
                await self._context.add_cookies([cookie])
                added += 1
            except Exception as exc:  # noqa: BLE001 — одна битая cookie не критична
                logger.debug(
                    "Playwright: cookie %s@%s не принята: %s",
                    record.name,
                    record.domain,
                    exc,
                )

        self._cookies_status = f"загружено {added} из {path}"
        logger.info(
            "Playwright: в Chromium загружено %s cookies из %s",
            added,
            path,
        )

    def _proxy_config(self) -> dict[str, str] | None:
        raw = (self.settings.proxy or "").strip()
        if not raw:
            return None
        if "://" not in raw:
            raw = f"http://{raw}"
        parsed = urlparse(raw)
        if not parsed.hostname or not parsed.port:
            raise TransportError(
                "Прокси должен иметь вид http://[user:pass@]host:port"
            )
        config: dict[str, str] = {
            "server": f"{parsed.scheme}://{parsed.hostname}:{parsed.port}"
        }
        if parsed.username:
            config["username"] = parsed.username
        if parsed.password:
            config["password"] = parsed.password
        return config

    async def _safe_body_text(self) -> str:
        if self._page is None:
            return ""
        try:
            return await self._page.inner_text("body")
        except Exception:  # noqa: BLE001
            return ""

    async def close(self) -> None:
        for obj, method in (
            (self._context, "close"),
            (self._browser, "close"),
        ):
            if obj is not None:
                try:
                    await getattr(obj, method)()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Ошибка закрытия браузера: %s", exc)
        self._page = None
        self._context = None
        self._browser = None
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Ошибка остановки Playwright: %s", exc)
            self._playwright = None

    async def __aenter__(self) -> "BrowserTransport":
        await self.start()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()

    async def _pace(self) -> None:
        loop = asyncio.get_running_loop()
        async with self._lock:
            wait = self._last_request_at + self.settings.min_interval_seconds - loop.time()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_request_at = loop.time()

    @staticmethod
    def _with_query(url: str, params: Mapping[str, Any] | None) -> str:
        if not params:
            return url
        clean = {key: value for key, value in params.items() if value is not None}
        if not clean:
            return url
        separator = "&" if "?" in url else "?"
        return f"{url}{separator}{urlencode(clean, doseq=True)}"

    async def _restart(self) -> None:
        await self.close()
        await self.start()

    async def get_json(
        self, url: str, params: Mapping[str, Any] | None = None
    ) -> Any:
        if self._page is None:
            raise TransportError("Браузерный транспорт не запущен")

        request_params = dict(params or {})
        if url.startswith(self.settings.catalog_url):
            request_params.setdefault("utm_referrer", f"{self.settings.site_url}/")
        full_url = self._with_query(url, request_params)

        attempts = max(1, min(2, self.settings.max_retries))
        last_error: Exception | None = None
        for attempt in range(1, attempts + 1):
            await self._pace()
            logger.debug(
                "Playwright fetch %s (cookies: %s)", full_url, self._cookies_status
            )
            try:
                result = await self._page.evaluate(
                    """
                    async ({ url }) => {
                      const response = await fetch(url, {
                        method: 'GET',
                        credentials: 'include',
                        mode: 'cors',
                        redirect: 'follow',
                        headers: { 'Accept': 'application/json, text/plain, */*' },
                      });
                      const text = await response.text();
                      return { status: response.status, text };
                    }
                    """,
                    {"url": full_url},
                )
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                text = str(exc)
                if "Target closed" in text or "Execution context was destroyed" in text:
                    if attempt < attempts:
                        logger.warning("Страница 5ka.ru перезагружается, перезапускаю браузер")
                        await self._restart()
                        continue
                raise TransportError(f"Ошибка fetch в браузере: {exc}") from exc

            status = int(result.get("status") or 0)
            body = str(result.get("text") or "")

            if status == 403 or any(
                marker in body.casefold() for marker in _BLOCK_MARKERS
            ):
                logger.error(
                    "Playwright: %s -> HTTP %s, защитная страница ServicePipe. "
                    "Cookies: %s. IP/сеть всё ещё заблокированы.",
                    full_url,
                    status,
                    self._cookies_status,
                )
                raise AccessBlockedError(
                    "5ka.ru вернул защитную страницу даже из браузера "
                    f"(HTTP {status}). IP/сеть заблокированы ServicePipe. "
                    "Нужна разрешённая сеть или легальный VPN.",
                    status=status,
                    url=full_url,
                )
            if status == 429 or 500 <= status < 600:
                last_error = ApiError(
                    f"Временная ошибка 5ka.ru: HTTP {status}",
                    status=status,
                    url=full_url,
                )
                logger.warning(
                    "Playwright: %s -> HTTP %s, повтор %s/%s",
                    full_url,
                    status,
                    attempt,
                    attempts,
                )
                if attempt < attempts:
                    await asyncio.sleep(2.0 * attempt)
                    continue
                raise last_error
            if status == 0:
                raise TransportError(
                    "fetch вернул status=0 (CORS/сетевая ошибка). "
                    "Проверьте, что 5ka.ru открывается в этом браузере."
                )
            if status >= 400:
                logger.error(
                    "Playwright: %s -> HTTP %s: %s",
                    full_url,
                    status,
                    " ".join(body[:300].split()),
                )
                raise ApiError(
                    f"5ka.ru ответил HTTP {status}: {body[:300]}",
                    status=status,
                    url=full_url,
                )

            try:
                payload = json.loads(body)
            except json.JSONDecodeError as exc:
                logger.error(
                    "Playwright: %s -> HTTP %s, ответ не JSON: %s",
                    full_url,
                    status,
                    " ".join(body[:300].split()),
                )
                raise ApiError(
                    f"5ka.ru вернул не-JSON: {body[:300]}",
                    status=status,
                    url=full_url,
                ) from exc

            logger.debug(
                "Playwright: %s -> HTTP %s OK (cookies: %s)",
                full_url,
                status,
                self._cookies_status,
            )
            return payload

        raise TransportError(f"Не удалось получить {full_url}: {last_error}")
