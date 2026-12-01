"""Исключения домена.

Важно разделять «сеть недоступна», «сайт отдал защитную страницу» и
«API ответил ошибкой»: от этого зависят стратегия retry и сообщение
пользователю.
"""

from __future__ import annotations


class HunterError(Exception):
    """Базовое исключение проекта."""


class TransportError(HunterError):
    """Сетевая ошибка: таймаут, обрыв соединения, DNS и т.п."""


class ApiError(HunterError):
    """API вернул неожиданный HTTP-статус или не-JSON."""

    def __init__(self, message: str, *, status: int | None = None, url: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.url = url


class AccessBlockedError(ApiError):
    """Сайт показал защитную страницу (ServicePipe/антибот/VPN-блок).

    Это не ошибка авторизации и не повод долбить сайт ретраями. Код не
    пытается обходить защиту: он лишь сообщает о проблеме и предлагает
    запустить программу из разрешённой сети.
    """


class NotFoundError(HunterError):
    """Магазин, категория или товар не найдены."""
