"""Восстановление таймеров active-партий после рестарта API."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

from api.hub import GameHub
from api.main import create_app
from config import Settings
from db.session import dispose_db, init_db, session_scope
from game.state import GameState, Player
from fastapi.testclient import TestClient
from services import games as games_repo
from services import notifications
from services.users import get_or_create_user


@pytest.mark.asyncio
async def test_restore_active_game_aborts_after_timeout(monkeypatch) -> None:
    await init_db("sqlite+aiosqlite:///:memory:")
    try:
        async with session_scope() as session:
            white = await get_or_create_user(session, 901, username="white")
            black = await get_or_create_user(session, 902, username="black")
            game = await games_repo.create_game(session, white)
            game.black_id = black.id
            game.status = games_repo.STATUS_ACTIVE
            game.state_json = json.dumps(GameState.initial().to_dict())
            game_id = game.id

        notified: list[tuple[int | None, int | None]] = []

        async def fake_notify(
            white_telegram_id: int | None, black_telegram_id: int | None
        ) -> None:
            notified.append((white_telegram_id, black_telegram_id))

        monkeypatch.setattr(notifications, "notify_game_aborted", fake_notify)

        settings = Settings(
            bot_token="",
            webapp_url="http://testserver",
            database_url="sqlite+aiosqlite:///:memory:",
            disconnect_timeout=0.05,
            dev_auth=True,
        )
        hub = GameHub(settings)
        restored = await hub.restore_active_games()

        assert restored == 1
        live = hub._games[game_id]
        assert live.status == games_repo.STATUS_ACTIVE
        assert set(live.disconnect_tasks) == {Player.WHITE, Player.BLACK}

        await asyncio.sleep(0.15)

        async with session_scope() as session:
            saved = await games_repo.get_game(session, game_id)
            assert saved is not None
            assert saved.status == games_repo.STATUS_ABORTED
            white = await get_or_create_user(session, 901)
            black = await get_or_create_user(session, 902)
            assert white.rating == 1500
            assert black.rating == 1500
            assert white.games_played == 0
            assert black.games_played == 0

        assert notified == [(901, 902)]
        await hub.shutdown()
    finally:
        await dispose_db()


def test_api_startup_restores_active_game() -> None:
    db_file = Path("test_restore_tmp.db")
    db_file.unlink(missing_ok=True)
    database_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"

    async def seed() -> str:
        await init_db(database_url)
        try:
            async with session_scope() as session:
                white = await get_or_create_user(session, 1001, username="white")
                black = await get_or_create_user(session, 1002, username="black")
                game = await games_repo.create_game(session, white)
                game.black_id = black.id
                game.status = games_repo.STATUS_ACTIVE
                game.state_json = json.dumps(GameState.initial().to_dict())
                return game.id
        finally:
            await dispose_db()

    game_id = asyncio.run(seed())
    settings = Settings(
        bot_token="",
        webapp_url="http://testserver",
        database_url=database_url,
        disconnect_timeout=0.05,
        dev_auth=True,
        log_level="WARNING",
    )

    try:
        with TestClient(create_app(settings)) as client:
            # restore_active_games() уже выполнен в lifespan.
            time.sleep(0.2)
            response = client.get(f"/api/games/{game_id}")
            assert response.status_code == 200
            assert response.json()["status"] == "aborted"
    finally:
        for suffix in ("", "-wal", "-shm"):
            Path(f"{db_file}{suffix}").unlink(missing_ok=True)
