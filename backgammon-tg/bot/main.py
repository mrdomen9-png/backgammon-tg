"""Telegram-бот: регистрация, создание партий и инвайты."""

from __future__ import annotations

import html
import logging
from urllib.parse import urlencode

from aiogram import Bot, Dispatcher, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatType, ParseMode
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

from config import get_settings
from db.session import dispose_db, init_db, session_scope
from services import games as games_repo
from services.users import get_or_create_user, get_top_users, get_user_by_telegram_id

logger = logging.getLogger(__name__)
router = Router()
_bot_username: str | None = None


async def _username(bot: Bot) -> str:
    global _bot_username
    if _bot_username is None:
        me = await bot.get_me()
        _bot_username = me.username or ""
    return _bot_username


def _webapp_url(game_id: str) -> str:
    base = get_settings().webapp_url
    separator = "&" if "?" in base else "?"
    return f"{base}{separator}{urlencode({'game_id': game_id})}"


def _invite_deeplink(username: str, game_id: str) -> str:
    return f"https://t.me/{username}?startapp={game_id}"


def _invite_keyboard(
    chat_type: str, username: str, game_id: str
) -> InlineKeyboardMarkup:
    deep_link = _invite_deeplink(username, game_id)
    settings = get_settings()
    if (
        (chat_type == ChatType.PRIVATE or chat_type == "private")
        and settings.webapp_url.startswith("https://")
    ):
        # web_app-кнопки Telegram разрешены только в личных чатах
        # и требуют HTTPS.
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="Открыть игру",
                        web_app=WebAppInfo(url=_webapp_url(game_id)),
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="Пригласить друга",
                        url=deep_link,
                    )
                ],
            ]
        )
    # В группах web_app-кнопка недоступна по правилам Bot API, поэтому
    # используем ссылку t.me/...?startapp=... — она открывает Mini App.
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Присоединиться", url=deep_link)]
        ]
    )


async def _register(message: Message):
    if message.from_user is None:
        return None
    async with session_scope() as session:
        return await get_or_create_user(
            session,
            message.from_user.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )


@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject, bot: Bot) -> None:
    await _register(message)

    payload = (command.args or "").strip()
    if payload.startswith("game_"):
        game_id = payload[5:]
        async with session_scope() as session:
            game = await games_repo.get_game(session, game_id)
        if game is None:
            await message.answer("Игра не найдена. Создайте новую: /play")
            return
        username = await _username(bot)
        await message.answer(
            "Приглашение в длинные нарды. Нажмите кнопку ниже.",
            reply_markup=_invite_keyboard(message.chat.type, username, game.id),
        )
        return

    await message.answer(
        "Длинные нарды один на один.\n\n"
        "• /play — создать игру и получить ссылку-приглашение\n"
        "• /stats — рейтинг и статистика\n"
        "• /top — топ-10 игроков по Эло\n\n"
        "В группе /play создаст игру и опубликует кнопку «Присоединиться»."
    )


@router.message(Command("play"))
async def cmd_play(message: Message, bot: Bot) -> None:
    user = await _register(message)
    if user is None:
        await message.answer("Не удалось определить пользователя.")
        return

    async with session_scope() as session:
        game = await games_repo.create_game(session, user)
        game_id = game.id

    username = await _username(bot)
    deep_link = _invite_deeplink(username, game_id)
    if message.chat.type == ChatType.PRIVATE or message.chat.type == "private":
        text = (
            "Игра создана.\n\n"
            f"Ссылка для друга:\n{html.escape(deep_link)}\n\n"
            "Откройте Mini App кнопкой ниже."
        )
    else:
        text = (
            "Игра создана. Присоединиться можно кнопкой ниже.\n"
            f"{html.escape(deep_link)}"
        )
    await message.answer(
        text,
        reply_markup=_invite_keyboard(message.chat.type, username, game_id),
        disable_web_page_preview=True,
    )


@router.message(Command("stats"))
async def cmd_stats(message: Message) -> None:
    await _register(message)
    if message.from_user is None:
        return
    async with session_scope() as session:
        user = await get_user_by_telegram_id(session, message.from_user.id)
    if user is None:
        await message.answer("Пользователь не найден. Нажмите /start.")
        return
    await message.answer(
        "Ваша статистика:\n"
        f"Рейтинг: <b>{user.rating}</b>\n"
        f"Партий: <b>{user.games_played}</b>\n"
        f"Побед: <b>{user.wins}</b>"
    )


@router.message(Command("top"))
async def cmd_top(message: Message) -> None:
    await _register(message)
    async with session_scope() as session:
        users = await get_top_users(session, 10)
    if not users:
        await message.answer("Топ пока пуст — сыграйте первую партию.")
        return

    lines = ["🏆 Топ-10 игроков по Эло:"]
    for index, user in enumerate(users, start=1):
        name = (
            f"@{user.username}"
            if user.username
            else (user.first_name or f"id{user.telegram_id}")
        )
        lines.append(
            f"{index}. {html.escape(name)} — <b>{user.rating}</b> "
            f"(побед: {user.wins})"
        )
    await message.answer("\n".join(lines))


async def main() -> None:
    settings = get_settings()
    if not settings.bot_token:
        raise RuntimeError("BOT_TOKEN не задан. Создайте .env по примеру .env.example")
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    await init_db(settings.database_url)

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    global _bot_username
    me = await bot.get_me()
    _bot_username = me.username or ""
    dp = Dispatcher()
    dp.include_router(router)

    try:
        await bot.delete_webhook(drop_pending_updates=True)
        logger.info("Бот @%s запущен", _bot_username)
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
        await dispose_db()


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
