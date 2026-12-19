"""Асинхронное подключение к SQLite через SQLAlchemy."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from config import get_settings
from db.models import Base

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None
_current_url: str | None = None


async def init_db(database_url: str | None = None, *, echo: bool = False) -> None:
    """Создать движок и таблицы. Вызывается на старте API и бота."""
    global _engine, _session_factory, _current_url
    url = database_url or get_settings().database_url

    if _engine is not None and _current_url == url:
        return
    if _engine is not None:
        await _engine.dispose()

    sqlite_path = None
    sqlite_prefix = "sqlite+aiosqlite:///"
    if url.startswith(sqlite_prefix):
        raw_path = url[len(sqlite_prefix) :]
        if not raw_path.startswith(":memory:"):
            sqlite_path = Path(raw_path)
    if sqlite_path is not None:
        sqlite_path.parent.mkdir(parents=True, exist_ok=True)

    kwargs: dict[str, object] = {"echo": echo, "future": True}
    if url.startswith("sqlite+aiosqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if ":memory:" in url:
            # Одно общее соединение для тестов/in-memory.
            kwargs["poolclass"] = StaticPool

    _engine = create_async_engine(url, **kwargs)
    _session_factory = async_sessionmaker(_engine, expire_on_commit=False)
    _current_url = url

    async with _engine.begin() as conn:
        if url.startswith("sqlite"):
            await conn.exec_driver_sql("PRAGMA foreign_keys=ON")
            await conn.exec_driver_sql("PRAGMA journal_mode=WAL")
        await conn.run_sync(Base.metadata.create_all)


async def dispose_db() -> None:
    global _engine, _session_factory, _current_url
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None
    _current_url = None


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    if _session_factory is None:
        raise RuntimeError("База данных не инициализирована: вызовите init_db()")
    return _session_factory


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_db() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency."""
    async with session_scope() as session:
        yield session
