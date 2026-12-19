"""WebSocket-хаб: активные партии, роли и синхронизация.

В памяти хранится только «живое» состояние.  После каждого изменения
оно сохраняется в SQLite, поэтому API можно перезапустить, а игроки —
переподключиться.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from fastapi import WebSocket
from sqlalchemy.ext.asyncio import AsyncSession

from config import Settings
from db.models import Game, User
from db.session import session_scope
from game.rules import (
    GameOver,
    IllegalMove,
    RulesError,
    apply_move,
    check_win,
    get_legal_moves,
    pass_turn_if_no_moves,
    roll_dice,
)
from game.state import GameState, Move, Player
from services import games as games_repo
from services import notifications
from services.users import display_name, record_finished_game

logger = logging.getLogger(__name__)


class HubError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class LiveGame:
    id: str
    state: GameState
    status: str
    white_user_id: int
    white_telegram_id: int
    white_name: str
    black_user_id: int | None = None
    black_telegram_id: int | None = None
    black_name: str | None = None
    connections: dict[Player, set[WebSocket]] = field(
        default_factory=lambda: {Player.WHITE: set(), Player.BLACK: set()}
    )
    spectators: set[WebSocket] = field(default_factory=set)
    disconnect_tasks: dict[Player, asyncio.Task[None]] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def role_for(self, user_id: int) -> Player | None:
        if user_id == self.white_user_id:
            return Player.WHITE
        if self.black_user_id is not None and user_id == self.black_user_id:
            return Player.BLACK
        return None

    def is_connected(self, player: Player) -> bool:
        return bool(self.connections[player])


class GameHub:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._games: dict[str, LiveGame] = {}
        self._load_lock = asyncio.Lock()

    async def get_or_load(
        self, session: AsyncSession, game: Game
    ) -> LiveGame:
        async with self._load_lock:
            live = self._games.get(game.id)
            if live is not None:
                return live

            live = self._make_live(game)
            # Защита от старых/неконсистентных записей.
            if live.black_user_id is not None and live.status == games_repo.STATUS_WAITING:
                live.status = games_repo.STATUS_ACTIVE
                game.status = games_repo.STATUS_ACTIVE
                await session.flush()
            self._games[game.id] = live
            return live

    def _make_live(self, game: Game) -> LiveGame:
        """Собрать LiveGame из строки БД без обращения к ленивым связям."""
        state = games_repo.state_from_game(game)
        live = LiveGame(
            id=game.id,
            state=state,
            status=game.status,
            white_user_id=game.white_id,
            white_telegram_id=game.white.telegram_id,
            white_name=display_name(game.white),
            black_user_id=game.black_id,
            black_telegram_id=game.black.telegram_id if game.black else None,
            black_name=display_name(game.black) if game.black else None,
        )
        if live.black_user_id is not None and live.status == games_repo.STATUS_WAITING:
            live.status = games_repo.STATUS_ACTIVE
        if live.state.winner is not None and live.status == games_repo.STATUS_ACTIVE:
            live.status = games_repo.STATUS_FINISHED
        return live

    async def restore_active_games(self) -> int:
        """Восстановить таймеры дисконнекта после рестарта API.

        Для каждой active-партии, в которой сейчас нет ни одного
        подключённого игрока, заново запускается таймер на
        ``DISCONNECT_TIMEOUT`` секунд.  Если игроки не вернулись —
        сработает обычный ``aborted`` с уведомлением обоим.
        """
        async with session_scope() as session:
            games = await games_repo.list_active_games(session)

        restored = 0
        async with self._load_lock:
            for game in games:
                live = self._games.get(game.id)
                if live is None:
                    live = self._make_live(game)
                    self._games[game.id] = live

                if live.status != games_repo.STATUS_ACTIVE:
                    continue
                if any(live.connections[player] for player in Player):
                    # Хаб уже знает о подключённом игроке — не трогаем.
                    continue

                # «Заново»: старые таймеры (если были) снимаем.
                for player in Player:
                    old_task = live.disconnect_tasks.pop(player, None)
                    if old_task is not None:
                        old_task.cancel()
                for player in Player:
                    self._schedule_abort(live, player)
                restored += 1

        logger.info("Восстановлены таймеры для %s active-партий", restored)
        return restored

    async def attach(
        self,
        live: LiveGame,
        websocket: WebSocket,
        user: User,
        game: Game,
        session: AsyncSession,
    ) -> Player | None:
        """Подключить сокет и вернуть роль (None — зритель).

        Второй уникальный пользователь занимает место чёрных.  Все
        последующие — зрители; сервер отклонит их ходы.
        """
        async with live.lock:
            role = live.role_for(user.id)

            if (
                role is None
                and live.black_user_id is None
                and live.status in {games_repo.STATUS_WAITING, games_repo.STATUS_ACTIVE}
                and user.id != live.white_user_id
            ):
                live.black_user_id = user.id
                live.black_telegram_id = user.telegram_id
                live.black_name = display_name(user)
                live.status = games_repo.STATUS_ACTIVE
                game.black_id = user.id
                game.status = games_repo.STATUS_ACTIVE
                if game.started_at is None:
                    game.started_at = datetime.now(timezone.utc)
                await session.flush()
                role = Player.BLACK

            if role is None:
                live.spectators.add(websocket)
            else:
                live.connections[role].add(websocket)
                task = live.disconnect_tasks.pop(role, None)
                if task is not None:
                    task.cancel()

            if live.status == games_repo.STATUS_ACTIVE:
                # Если один из игроков вообще не подключён (например,
                # создатель ещё не открыл Mini App или API перезапустился),
                # запускаем для него тот же таймер, что и при отключении.
                # Существующий таймер не перезапускаем.
                for player in Player:
                    if not live.connections[player] and player not in live.disconnect_tasks:
                        self._schedule_abort(live, player)

            logger.info(
                "WS attach game=%s user=%s role=%s total=%s",
                live.id,
                user.telegram_id,
                role.value if role else "spectator",
                len(live.connections[Player.WHITE])
                + len(live.connections[Player.BLACK])
                + len(live.spectators),
            )
            return role

    def _schedule_abort(self, live: LiveGame, player: Player) -> None:
        """Запустить таймер, если у игрока нет активных сокетов."""
        if live.status != games_repo.STATUS_ACTIVE or live.connections[player]:
            return
        old_task = live.disconnect_tasks.pop(player, None)
        if old_task is not None:
            old_task.cancel()
        live.disconnect_tasks[player] = asyncio.create_task(
            self._abort_after_timeout(live, player),
            name=f"abort:{live.id}:{player.value}",
        )

    async def detach(
        self, live: LiveGame, websocket: WebSocket, role: Player | None
    ) -> None:
        async with live.lock:
            if role is None:
                live.spectators.discard(websocket)
                return

            live.connections[role].discard(websocket)
            if live.connections[role] or live.status != games_repo.STATUS_ACTIVE:
                return

            self._schedule_abort(live, role)
            logger.info(
                "Игрок %s отключился от %s; таймер %.0f c",
                role.value,
                live.id,
                self.settings.disconnect_timeout,
            )

    async def _abort_after_timeout(self, live: LiveGame, role: Player) -> None:
        try:
            await asyncio.sleep(self.settings.disconnect_timeout)
        except asyncio.CancelledError:
            return

        async with live.lock:
            if live.status != games_repo.STATUS_ACTIVE or live.connections[role]:
                return

            live.status = games_repo.STATUS_ABORTED
            other_tasks = [
                task
                for player, task in live.disconnect_tasks.items()
                if player is not role
            ]
            live.disconnect_tasks.clear()

            reason = "соперник не вернулся вовремя"
            try:
                async with session_scope() as session:
                    game = await games_repo.get_game(session, live.id)
                    if game is not None:
                        await games_repo.abort_game(session, game, live.state, reason)
            except Exception:
                logger.exception("Не удалось сохранить aborted для %s", live.id)

        for task in other_tasks:
            task.cancel()

        await self.broadcast_state(
            live, event="game_aborted", extra={"reason": reason}
        )
        await notifications.notify_game_aborted(
            live.white_telegram_id,
            live.black_telegram_id,
        )
        logger.info("Партия %s прервана: %s", live.id, reason)

    async def roll(
        self,
        live: LiveGame,
        player: Player,
        *,
        forced: tuple[int, int] | None = None,
    ) -> None:
        async with live.lock:
            self._ensure_player_turn(live, player)
            if live.state.rolled:
                raise HubError("already_rolled", "Кубики уже брошены")
            if live.state.winner is not None:
                raise HubError("game_over", "Партия уже завершена")

            new_state = live.state.copy()
            try:
                roll_dice(
                    new_state,
                    forced=forced if self.settings.dev_auth else None,
                )
            except RulesError as exc:
                raise HubError("bad_roll", str(exc)) from exc
            # Если ходов нет вообще, сервер сам передаёт очередь.
            pass_turn_if_no_moves(new_state)
            live.state = new_state
            await self._save_state(live)

        await self.broadcast_state(live)

    async def move(
        self, live: LiveGame, player: Player, payload: dict[str, Any]
    ) -> None:
        try:
            move = Move(
                player=player,
                from_point=int(payload.get("from", payload.get("from_point"))),
                to_point=(
                    None
                    if payload.get("to", payload.get("to_point")) is None
                    else int(payload.get("to", payload.get("to_point")))
                ),
                die=int(payload["die"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise HubError("bad_move", "Некорректный формат хода") from exc

        winner: Player | None = None
        rating_changes: dict[str, dict[str, int]] | None = None
        async with live.lock:
            self._ensure_player_turn(live, player)
            if not live.state.rolled:
                raise HubError("not_rolled", "Сначала бросьте кубики")
            if live.state.winner is not None:
                raise HubError("game_over", "Партия уже завершена")

            try:
                new_state = apply_move(live.state, move)
            except (IllegalMove, RulesError, GameOver) as exc:
                raise HubError("illegal_move", str(exc)) from exc

            live.state = new_state
            winner = check_win(new_state)
            if winner is not None:
                live.status = games_repo.STATUS_FINISHED
                winner_id = (
                    live.white_user_id
                    if winner is Player.WHITE
                    else live.black_user_id
                )
                rating_changes = await self._save_state(
                    live,
                    status=games_repo.STATUS_FINISHED,
                    winner_id=winner_id,
                    ended=True,
                )
            else:
                await self._save_state(live)

        await self.broadcast_state(
            live, event="game_over" if winner is not None else "state"
        )
        if winner is not None:
            winner_name = (
                live.white_name if winner is Player.WHITE else (live.black_name or "чёрные")
            )
            await notifications.notify_game_finished(
                live.white_telegram_id,
                live.black_telegram_id,
                winner_name,
                rating_changes,
            )
            logger.info("Партия %s завершена, победитель %s", live.id, winner_name)

    async def _save_state(
        self,
        live: LiveGame,
        *,
        status: str | None = None,
        winner_id: int | None = None,
        ended: bool = False,
    ) -> dict[str, dict[str, int]] | None:
        rating_changes: dict[str, dict[str, int]] | None = None
        try:
            async with session_scope() as session:
                game = await games_repo.get_game(session, live.id)
                if game is None:
                    logger.warning("Партия %s исчезла из БД", live.id)
                    return None
                await games_repo.save_state(
                    session,
                    game,
                    live.state,
                    status=status,
                    winner_id=winner_id,
                    started=True,
                    ended=ended,
                )
                if (
                    ended
                    and status == games_repo.STATUS_FINISHED
                    and winner_id is not None
                ):
                    rating_changes = await record_finished_game(
                        session,
                        live.white_user_id,
                        live.black_user_id,
                        winner_id,
                    )
        except Exception:
            logger.exception("Не удалось сохранить состояние партии %s", live.id)
            raise
        return rating_changes

    def _ensure_player_turn(self, live: LiveGame, player: Player) -> None:
        if live.status != games_repo.STATUS_ACTIVE:
            raise HubError("game_not_active", "Партия ещё не активна или уже завершена")
        if live.state.turn is not player:
            raise HubError("not_your_turn", "Сейчас ход соперника")

    def _base_payload(self, live: LiveGame, event: str) -> dict[str, Any]:
        return {
            "type": event,
            "game_id": live.id,
            "status": live.status,
            "state": live.state.to_dict(),
            "players": {
                "white": {
                    "name": live.white_name,
                    "connected": live.is_connected(Player.WHITE),
                },
                "black": {
                    "name": live.black_name or "—",
                    "connected": live.is_connected(Player.BLACK),
                },
            },
        }

    def _payload_for(
        self, live: LiveGame, event: str, role: Player | None
    ) -> dict[str, Any]:
        payload = self._base_payload(live, event)
        legal_moves = (
            get_legal_moves(live.state)
            if live.status == games_repo.STATUS_ACTIVE and role is live.state.turn
            else []
        )
        payload.update(
            {
                "you": role.value if role else "spectator",
                "legal_moves": [move.to_dict() for move in legal_moves],
                "can_roll": bool(
                    role is not None
                    and live.status == games_repo.STATUS_ACTIVE
                    and role is live.state.turn
                    and not live.state.rolled
                    and live.state.winner is None
                ),
                "can_move": bool(
                    role is not None
                    and live.status == games_repo.STATUS_ACTIVE
                    and role is live.state.turn
                    and live.state.rolled
                    and live.state.winner is None
                ),
            }
        )
        return payload

    async def send_error(
        self, websocket: WebSocket, code: str, message: str
    ) -> None:
        await websocket.send_json(
            {"type": "error", "code": code, "message": message}
        )

    async def send_state(
        self, websocket: WebSocket, live: LiveGame, role: Player | None
    ) -> None:
        await websocket.send_json(self._payload_for(live, "state", role))

    async def broadcast_state(
        self,
        live: LiveGame,
        *,
        event: str = "state",
        extra: dict[str, Any] | None = None,
    ) -> None:
        payloads = {
            ws: self._payload_for(live, event, role)
            for role, sockets in live.connections.items()
            for ws in sockets
        }
        for ws in live.spectators:
            payloads[ws] = self._payload_for(live, event, None)

        for ws, payload in payloads.items():
            if extra:
                payload.update(extra)
            try:
                await ws.send_json(payload)
            except Exception:
                logger.debug("Не удалось отправить состояние в сокет", exc_info=True)

    async def shutdown(self) -> None:
        for live in list(self._games.values()):
            for task in list(live.disconnect_tasks.values()):
                task.cancel()
        self._games.clear()
