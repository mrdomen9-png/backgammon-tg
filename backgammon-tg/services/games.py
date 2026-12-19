"""Создание и обновление партий в БД."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from db.models import Game, User
from game.state import GameState

STATUS_WAITING = "waiting"
STATUS_ACTIVE = "active"
STATUS_FINISHED = "finished"
STATUS_ABORTED = "aborted"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def state_to_json(state: GameState) -> str:
    return json.dumps(state.to_dict(), ensure_ascii=False)


def state_from_game(game: Game) -> GameState:
    return GameState.from_dict(json.loads(game.state_json))


async def create_game(session: AsyncSession, white: User) -> Game:
    game = Game(
        id=uuid4().hex,
        white_id=white.id,
        status=STATUS_WAITING,
        state_json=state_to_json(GameState.initial()),
    )
    session.add(game)
    await session.flush()
    await session.refresh(game, attribute_names=["white"])
    return game


async def get_game(session: AsyncSession, game_id: str) -> Game | None:
    result = await session.execute(
        select(Game)
        .where(Game.id == game_id)
        .options(
            selectinload(Game.white),
            selectinload(Game.black),
            selectinload(Game.winner),
        )
    )
    return result.scalar_one_or_none()


async def list_active_games(session: AsyncSession) -> list[Game]:
    """Все активные партии — для восстановления таймеров после рестарта."""
    result = await session.execute(
        select(Game)
        .where(Game.status == STATUS_ACTIVE)
        .options(
            selectinload(Game.white),
            selectinload(Game.black),
            selectinload(Game.winner),
        )
        .order_by(Game.updated_at)
    )
    return list(result.scalars())


async def save_state(
    session: AsyncSession,
    game: Game,
    state: GameState,
    *,
    status: str | None = None,
    winner_id: int | None = None,
    abort_reason: str | None = None,
    started: bool = False,
    ended: bool = False,
) -> None:
    game.state_json = state_to_json(state)
    game.updated_at = _now()
    if status is not None:
        game.status = status
    if winner_id is not None:
        game.winner_id = winner_id
    if abort_reason is not None:
        game.abort_reason = abort_reason
    if started and game.started_at is None:
        game.started_at = _now()
    if ended:
        game.ended_at = _now()
    await session.flush()


async def finish_game(session: AsyncSession, game: Game, state: GameState, winner_id: int) -> None:
    await save_state(
        session,
        game,
        state,
        status=STATUS_FINISHED,
        winner_id=winner_id,
        ended=True,
    )


async def abort_game(
    session: AsyncSession, game: Game, state: GameState, reason: str
) -> None:
    await save_state(
        session,
        game,
        state,
        status=STATUS_ABORTED,
        abort_reason=reason,
        ended=True,
    )
