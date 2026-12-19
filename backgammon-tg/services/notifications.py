"""Уведомления игрокам через Telegram Bot API.

API-процесс не зависит от polling-процесса бота: он отправляет сообщения
напрямую через HTTP Bot API.  Если BOT_TOKEN не задан (локальные тесты),
уведомление просто пишется в лог.
"""

from __future__ import annotations

import logging

import aiohttp

from config import get_settings

logger = logging.getLogger(__name__)


async def send_telegram_message(chat_id: int, text: str) -> bool:
    token = get_settings().bot_token
    if not token:
        logger.info("BOT_TOKEN не задан; сообщение для %s: %s", chat_id, text)
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                url,
                json={
                    "chat_id": chat_id,
                    "text": text,
                    "disable_web_page_preview": True,
                },
            ) as response:
                if response.status >= 400:
                    body = await response.text()
                    logger.warning(
                        "Telegram sendMessage %s: HTTP %s %s",
                        chat_id,
                        response.status,
                        body[:300],
                    )
                    return False
                return True
    except Exception:
        logger.exception("Не удалось отправить сообщение %s", chat_id)
        return False


async def notify_game_aborted(
    white_telegram_id: int | None,
    black_telegram_id: int | None,
    *,
    reason: str = "соперник не вернулся вовремя",
) -> None:
    text = (
        "Партия прервана: "
        f"{reason}. Рейтинг не изменён. "
        "Создайте новую игру командой /play."
    )
    for telegram_id in (white_telegram_id, black_telegram_id):
        if telegram_id:
            await send_telegram_message(telegram_id, text)


async def notify_game_finished(
    white_telegram_id: int | None,
    black_telegram_id: int | None,
    winner: str,
    rating_changes: dict[str, dict[str, int]] | None = None,
) -> None:
    for side, telegram_id in (
        ("white", white_telegram_id),
        ("black", black_telegram_id),
    ):
        if not telegram_id:
            continue
        text = f"Партия завершена. Победитель: {winner}."
        change = (rating_changes or {}).get(side)
        if change is not None:
            delta = change.get("delta", 0)
            sign = "+" if delta >= 0 else ""
            text += (
                f"\nВаш рейтинг: {change['after']} "
                f"({sign}{delta}, было {change['before']})."
            )
        await send_telegram_message(telegram_id, text)
