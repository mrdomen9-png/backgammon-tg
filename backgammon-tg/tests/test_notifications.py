"""Уведомления: оба игрока должны получить сообщение."""

from __future__ import annotations

import pytest

from services import notifications


@pytest.mark.asyncio
async def test_abort_notifies_both_players(monkeypatch) -> None:
    calls: list[tuple[int, str]] = []

    async def fake_send(chat_id: int, text: str) -> bool:
        calls.append((chat_id, text))
        return True

    monkeypatch.setattr(notifications, "send_telegram_message", fake_send)
    await notifications.notify_game_aborted(10, 20)

    assert [chat_id for chat_id, _ in calls] == [10, 20]
    assert all("Рейтинг не изменён" in text for _, text in calls)


@pytest.mark.asyncio
async def test_finish_message_mentions_winner(monkeypatch) -> None:
    calls: list[tuple[int, str]] = []

    async def fake_send(chat_id: int, text: str) -> bool:
        calls.append((chat_id, text))
        return True

    monkeypatch.setattr(notifications, "send_telegram_message", fake_send)
    await notifications.notify_game_finished(10, 20, "alice")

    assert [chat_id for chat_id, _ in calls] == [10, 20]
    assert all("alice" in text for _, text in calls)


@pytest.mark.asyncio
async def test_finish_message_contains_personal_rating_change(monkeypatch) -> None:
    calls: list[tuple[int, str]] = []

    async def fake_send(chat_id: int, text: str) -> bool:
        calls.append((chat_id, text))
        return True

    monkeypatch.setattr(notifications, "send_telegram_message", fake_send)
    await notifications.notify_game_finished(
        10,
        20,
        "alice",
        {
            "white": {"before": 1500, "after": 1516, "delta": 16},
            "black": {"before": 1500, "after": 1484, "delta": -16},
        },
    )

    assert "1516 (+16" in calls[0][1]
    assert "1484 (-16" in calls[1][1]
