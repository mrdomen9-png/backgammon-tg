"""Пользователи: регистрация и статистика."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import User
from services.ratings import elo_ratings


def display_name(user: User | None) -> str:
    if user is None:
        return "—"
    if user.username:
        return f"@{user.username}"
    if user.first_name:
        return user.first_name
    return str(user.telegram_id)


async def get_user_by_telegram_id(
    session: AsyncSession, telegram_id: int
) -> User | None:
    result = await session.execute(select(User).where(User.telegram_id == telegram_id))
    return result.scalar_one_or_none()


async def get_or_create_user(
    session: AsyncSession,
    telegram_id: int,
    *,
    username: str | None = None,
    first_name: str | None = None,
) -> User:
    """Найти пользователя или зарегистрировать его с рейтингом 1500."""
    user = await get_user_by_telegram_id(session, telegram_id)
    if user is None:
        user = User(
            telegram_id=telegram_id,
            username=username,
            first_name=first_name,
            rating=1500,
        )
        session.add(user)
        try:
            await session.flush()
        except IntegrityError:
            # Параллельная регистрация того же telegram_id.
            await session.rollback()
            user = await get_user_by_telegram_id(session, telegram_id)
            if user is None:
                raise
        return user

    changed = False
    if username is not None and user.username != username:
        user.username = username
        changed = True
    if first_name is not None and user.first_name != first_name:
        user.first_name = first_name
        changed = True
    if changed:
        await session.flush()
    return user


async def get_top_users(session: AsyncSession, limit: int = 10) -> list[User]:
    """Топ игроков по рейтингу (для команды /top)."""
    result = await session.execute(
        select(User)
        .order_by(User.rating.desc(), User.wins.desc(), User.telegram_id.asc())
        .limit(limit)
    )
    return list(result.scalars())


async def record_finished_game(
    session: AsyncSession,
    white_id: int,
    black_id: int | None,
    winner_id: int | None,
) -> dict[str, dict[str, int]] | None:
    """Обновить рейтинг Эло, число партий и побед после завершённой партии.

    Возвращает изменения вида
    ``{"white": {"before": 1500, "after": 1516, "delta": 16}, ...}``,
    чтобы API мог отправить обоим игрокам сообщение с новым рейтингом.
    Для aborted партии эта функция не вызывается.
    """
    if black_id is None or winner_id is None:
        return None
    user_ids = [white_id, black_id]
    result = await session.execute(select(User).where(User.id.in_(user_ids)))
    users = {user.id: user for user in result.scalars()}
    white = users.get(white_id)
    black = users.get(black_id)
    if white is None or black is None:
        return None
    if winner_id not in (white_id, black_id):
        return None

    before_white = white.rating
    before_black = black.rating
    after_white, after_black = elo_ratings(
        before_white,
        before_black,
        white_won=winner_id == white_id,
    )
    white.rating = after_white
    black.rating = after_black
    white.games_played += 1
    black.games_played += 1
    winner = users[winner_id]
    winner.wins += 1
    await session.flush()

    return {
        "white": {
            "before": before_white,
            "after": after_white,
            "delta": after_white - before_white,
        },
        "black": {
            "before": before_black,
            "after": after_black,
            "delta": after_black - before_black,
        },
    }
