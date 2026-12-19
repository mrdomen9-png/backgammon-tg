"""Тесты инвайт-кнопок бота (без обращения к Telegram)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import bot.main as bot_main
from config import Settings
from db.session import dispose_db, init_db, session_scope
from services.users import get_or_create_user


def make_settings() -> Settings:
    return Settings(
        bot_token="123:test",
        webapp_url="https://example.test",
        database_url="sqlite+aiosqlite:///:memory:",
        dev_auth=False,
    )


def test_private_invite_uses_webapp_button(monkeypatch) -> None:
    monkeypatch.setattr(bot_main, "get_settings", make_settings)
    keyboard = bot_main._invite_keyboard("private", "my_bot", "abc123")
    first = keyboard.inline_keyboard[0][0]
    assert first.web_app is not None
    assert first.web_app.url == "https://example.test?game_id=abc123"
    second = keyboard.inline_keyboard[1][0]
    assert second.url == "https://t.me/my_bot?startapp=abc123"


def test_group_invite_uses_direct_link_fallback(monkeypatch) -> None:
    monkeypatch.setattr(bot_main, "get_settings", make_settings)
    keyboard = bot_main._invite_keyboard("supergroup", "my_bot", "abc123")
    button = keyboard.inline_keyboard[0][0]
    # web_app-кнопки Telegram запрещены в группах, используем deep link.
    assert button.web_app is None
    assert button.url == "https://t.me/my_bot?startapp=abc123"
    assert button.text == "Присоединиться"


def test_webapp_url_keeps_existing_query(monkeypatch) -> None:
    monkeypatch.setattr(
        bot_main,
        "get_settings",
        lambda: Settings(
            bot_token="123:test",
            webapp_url="https://example.test/app?x=1",
            database_url="sqlite+aiosqlite:///:memory:",
        ),
    )
    assert (
        bot_main._webapp_url("abc123")
        == "https://example.test/app?x=1&game_id=abc123"
    )


@pytest.mark.asyncio
async def test_top_empty_database_message() -> None:
    await init_db("sqlite+aiosqlite:///:memory:")
    answers: list[str] = []

    class FakeMessage:
        from_user = None

        async def answer(self, text: str) -> None:
            answers.append(text)

    try:
        await bot_main.cmd_top(FakeMessage())
        assert answers == ["Топ пока пуст — сыграйте первую партию."]
    finally:
        await dispose_db()


@pytest.mark.asyncio
async def test_top_lists_players_by_rating() -> None:
    await init_db("sqlite+aiosqlite:///:memory:")
    answers: list[str] = []

    class FakeMessage:
        from_user = SimpleNamespace(id=1, username="me", first_name="Me")

        async def answer(self, text: str) -> None:
            answers.append(text)

    try:
        async with session_scope() as session:
            me = await get_or_create_user(session, 1, username="me")
            low = await get_or_create_user(session, 2, username="low")
            high = await get_or_create_user(session, 3, username="high")
            low.rating = 1200
            high.rating = 1800
            me.rating = 1500

        await bot_main.cmd_top(FakeMessage())
        assert answers
        text = answers[0]
        assert "Топ-10" in text
        assert text.index("high") < text.index("me") < text.index("low")
        assert "1800" in text
    finally:
        await dispose_db()
