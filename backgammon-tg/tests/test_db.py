"""Тесты БД: регистрация и создание партии."""

from __future__ import annotations

import pytest

from db.session import dispose_db, init_db, session_scope
from game.state import GameState
from services.games import create_game, get_game, state_from_game
from services.users import get_or_create_user, get_top_users, record_finished_game


@pytest.mark.asyncio
async def test_user_registration_and_game_creation() -> None:
    await init_db("sqlite+aiosqlite:///:memory:")
    try:
        async with session_scope() as session:
            user = await get_or_create_user(
                session, 777, username="tester", first_name="Test"
            )
            assert user.rating == 1500
            assert user.games_played == 0
            assert user.wins == 0

            game = await create_game(session, user)
            assert game.status == "waiting"
            state = state_from_game(game)
            assert state.points[0] == 15
            assert state.points[23] == -15
            assert isinstance(state, GameState)
            game_id = game.id

        async with session_scope() as session:
            loaded = await get_game(session, game_id)
            assert loaded is not None
            assert loaded.white.telegram_id == 777
            assert loaded.black_id is None
    finally:
        await dispose_db()


@pytest.mark.asyncio
async def test_finished_game_updates_rating_and_counters() -> None:
    await init_db("sqlite+aiosqlite:///:memory:")
    try:
        async with session_scope() as session:
            white = await get_or_create_user(session, 801, username="white")
            black = await get_or_create_user(session, 802, username="black")
            white_id, black_id = white.id, black.id

        changes = None
        async with session_scope() as session:
            changes = await record_finished_game(session, white_id, black_id, white_id)

        assert changes == {
            "white": {"before": 1500, "after": 1516, "delta": 16},
            "black": {"before": 1500, "after": 1484, "delta": -16},
        }
        async with session_scope() as session:
            white = await get_or_create_user(session, 801)
            black = await get_or_create_user(session, 802)
            assert white.games_played == 1
            assert black.games_played == 1
            assert white.wins == 1
            assert black.wins == 0
            assert white.rating == 1516
            assert black.rating == 1484
    finally:
        await dispose_db()


@pytest.mark.asyncio
async def test_top_users_orders_by_rating() -> None:
    await init_db("sqlite+aiosqlite:///:memory:")
    try:
        async with session_scope() as session:
            low = await get_or_create_user(session, 901, username="low")
            mid = await get_or_create_user(session, 902, username="mid")
            high = await get_or_create_user(session, 903, username="high")
            low.rating = 1400
            mid.rating = 1600
            high.rating = 1700

        async with session_scope() as session:
            top = await get_top_users(session, 10)
            assert [user.telegram_id for user in top] == [903, 902, 901]
    finally:
        await dispose_db()


@pytest.mark.asyncio
async def test_top_users_empty_database_returns_empty_list() -> None:
    await init_db("sqlite+aiosqlite:///:memory:")
    try:
        async with session_scope() as session:
            assert await get_top_users(session, 10) == []
    finally:
        await dispose_db()


@pytest.mark.asyncio
async def test_top_users_sql_limit_returns_at_most_ten() -> None:
    await init_db("sqlite+aiosqlite:///:memory:")
    try:
        async with session_scope() as session:
            for index in range(12):
                user = await get_or_create_user(
                    session, 1000 + index, username=f"u{index}"
                )
                user.rating = 2000 - index

        async with session_scope() as session:
            top = await get_top_users(session)  # limit=10 по умолчанию
            assert len(top) == 10
            assert top[0].telegram_id == 1000
            assert top[-1].telegram_id == 1009
    finally:
        await dispose_db()
