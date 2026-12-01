from __future__ import annotations

import json
import time

from curl_cffi.requests import AsyncSession

from hunter.api.transport import HttpTransport, load_cookie_file
from hunter.config import Settings


def test_load_json_cookie_export(tmp_path) -> None:
    path = tmp_path / "cookies.json"
    path.write_text(
        json.dumps(
            [
                {
                    "name": "spid",
                    "value": "abc123",
                    "domain": ".5ka.ru",
                    "path": "/",
                    "expirationDate": 0,
                },
                {
                    "name": "session",
                    "value": "xyz",
                    "domain": "5d.5ka.ru",
                    "path": "/api",
                    "expirationDate": time.time() + 3600,
                },
            ]
        ),
        encoding="utf-8",
    )

    records = load_cookie_file(path)

    assert {record.name for record in records} == {"spid", "session"}
    assert {record.domain for record in records} == {".5ka.ru", ".5d.5ka.ru"}


def test_load_netscape_cookie_export(tmp_path) -> None:
    path = tmp_path / "cookies.txt"
    path.write_text(
        "# Netscape HTTP Cookie File\n"
        "#HttpOnly_.5ka.ru\tTRUE\t/\tFALSE\t0\tspid\tabc123\n"
        "5d.5ka.ru\tFALSE\t/\tFALSE\t0\tsession\txyz\n",
        encoding="utf-8",
    )

    records = load_cookie_file(path)

    assert len(records) == 2
    assert {record.name for record in records} == {"spid", "session"}


def test_json_cookie_flags_are_preserved(tmp_path) -> None:
    path = tmp_path / "cookies.json"
    path.write_text(
        json.dumps(
            [
                {
                    "name": "session",
                    "value": "xyz",
                    "domain": ".5ka.ru",
                    "path": "/",
                    "secure": True,
                    "httpOnly": True,
                    "sameSite": "lax",
                }
            ]
        ),
        encoding="utf-8",
    )

    record = load_cookie_file(path)[0]

    assert record.secure is True
    assert record.http_only is True
    assert record.same_site == "Lax"


async def test_http_transport_loads_cookies_from_file(tmp_path) -> None:
    path = tmp_path / "5ka.json"
    path.write_text(
        json.dumps(
            [
                {
                    "name": "spid",
                    "value": "abc",
                    "domain": ".5ka.ru",
                    "path": "/",
                    "secure": True,
                    "httpOnly": True,
                    "sameSite": "lax",
                },
                {
                    "name": "session",
                    "value": "xyz",
                    "domain": ".5d.5ka.ru",
                    "path": "/",
                },
            ]
        ),
        encoding="utf-8",
    )
    transport = HttpTransport(Settings(cookies_file=path))
    transport._session = AsyncSession()  # noqa: SLF001
    try:
        count = await transport._load_cookies(force=True)  # noqa: SLF001
        assert count == 2
        assert "загружено 2" in transport.cookies_status
        names = {cookie.name for cookie in transport._session.cookies.jar}
        assert names == {"spid", "session"}
    finally:
        await transport.close()


async def test_http_transport_reports_missing_cookie_file(tmp_path) -> None:
    transport = HttpTransport(Settings(cookies_file=tmp_path / "missing.json"))
    transport._session = AsyncSession()  # noqa: SLF001
    try:
        count = await transport._load_cookies(force=True)  # noqa: SLF001
        assert count == 0
        assert "не найден" in transport.cookies_status
    finally:
        await transport.close()


def test_foreign_and_expired_cookies_are_skipped(tmp_path) -> None:
    path = tmp_path / "cookies.json"
    path.write_text(
        json.dumps(
            [
                {"name": "evil", "value": "1", "domain": ".example.com"},
                {
                    "name": "old",
                    "value": "1",
                    "domain": ".5ka.ru",
                    "expires": time.time() - 60,
                },
                {"name": "fresh", "value": "1", "domain": ".5ka.ru"},
            ]
        ),
        encoding="utf-8",
    )

    records = load_cookie_file(path)

    assert [record.name for record in records] == ["fresh"]
