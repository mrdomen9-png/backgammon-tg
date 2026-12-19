"""Конфигурация приложения.

Все секреты берутся из окружения или .env.  В коде токена быть не должно.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


def _load_dotenv() -> None:
    """Минимальный загрузчик .env, чтобы не тянуть лишнюю зависимость."""
    path = Path(".env")
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


def _env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, "1" if default else "0").strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    bot_token: str
    webapp_url: str
    database_url: str
    disconnect_timeout: float = 120.0
    dev_auth: bool = False
    log_level: str = "INFO"
    init_data_max_age: int = 3600

    @property
    def is_configured(self) -> bool:
        return bool(self.bot_token and self.webapp_url)

    @property
    def sqlite_path(self) -> Path | None:
        prefix = "sqlite+aiosqlite:///"
        if not self.database_url.startswith(prefix):
            return None
        raw = self.database_url[len(prefix) :]
        if raw.startswith(":memory:"):
            return None
        return Path(raw)


def _build_settings() -> Settings:
    _load_dotenv()
    return Settings(
        bot_token=os.getenv("BOT_TOKEN", "").strip(),
        webapp_url=os.getenv("WEBAPP_URL", "http://localhost:8000").rstrip("/"),
        database_url=os.getenv(
            "DATABASE_URL", "sqlite+aiosqlite:///./data/backgammon.db"
        ),
        disconnect_timeout=float(os.getenv("DISCONNECT_TIMEOUT", "120")),
        dev_auth=_env_bool("DEV_AUTH", False),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        init_data_max_age=int(os.getenv("INIT_DATA_MAX_AGE", "3600")),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return _build_settings()
