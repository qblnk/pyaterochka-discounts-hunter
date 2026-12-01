from __future__ import annotations

import hunter.config as config
from hunter.config import Settings


def test_settings_from_env_uses_defaults(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(config, "_PROJECT_ROOT", tmp_path)
    monkeypatch.delenv("PYATEROCHKA_SITE_URL", raising=False)
    monkeypatch.delenv("PYATEROCHKA_COOKIES_FILE", raising=False)

    settings = Settings.from_env()

    assert settings.site_url == "https://5ka.ru"
    assert settings.catalog_url == "https://5d.5ka.ru/api"
    assert settings.cookies_file is None
    assert settings.database_path.name == "hunter.sqlite3"


def test_relative_cookies_path_is_resolved_from_project_root(monkeypatch) -> None:
    monkeypatch.setenv(
        "PYATEROCHKA_COOKIES_FILE", "data/cookies/5ka.json"
    )

    settings = Settings.from_env()

    assert settings.cookies_file is not None
    assert settings.cookies_file.is_absolute()
    assert settings.cookies_file.parts[-3:] == (
        "data",
        "cookies",
        "5ka.json",
    )


def test_default_cookie_file_is_detected(monkeypatch, tmp_path) -> None:
    cookie = tmp_path / "data" / "cookies" / "5ka.json"
    cookie.parent.mkdir(parents=True)
    cookie.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(config, "_PROJECT_ROOT", tmp_path)
    monkeypatch.delenv("PYATEROCHKA_COOKIES_FILE", raising=False)

    settings = Settings.from_env()

    assert settings.cookies_file == cookie
