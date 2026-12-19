"""FastAPI: отдача Mini App, REST и WebSocket-синхронизация партий."""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import parse_qsl

from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.ext.asyncio import AsyncSession

from api.hub import GameHub, HubError, LiveGame
from api.telegram_auth import AuthError, TelegramUser, validate_init_data
from config import Settings, get_settings
from db.session import dispose_db, get_db, init_db, session_scope
from game.state import Player
from services import games as games_repo
from services.users import get_or_create_user

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
WEBAPP_DIR = BASE_DIR / "webapp"


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    configure_logging(settings.log_level)
    await init_db(settings.database_url)
    app.state.hub = GameHub(settings)
    restored = await app.state.hub.restore_active_games()
    logger.info(
        "API запущен, БД: %s, восстановлено партий: %s",
        settings.database_url,
        restored,
    )
    try:
        yield
    finally:
        await app.state.hub.shutdown()
        await dispose_db()
        logger.info("API остановлен")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="Long Backgammon Mini App", lifespan=lifespan)
    app.state.settings = settings
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
        allow_credentials=False,
    )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/games/{game_id}")
    async def game_info(game_id: str, session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
        game = await games_repo.get_game(session, game_id)
        if game is None:
            raise HTTPException(status_code=404, detail="Партия не найдена")
        state = games_repo.state_from_game(game)
        black_name = None
        if game.black is not None:
            black_name = game.black.username or game.black.first_name or "чёрные"
        return {
            "game_id": game.id,
            "status": game.status,
            "players": {
                "white": {
                    "name": game.white.username or game.white.first_name or "белые",
                },
                "black": {"name": black_name},
            },
            "state": state.to_dict(),
            "winner": state.winner.value if state.winner else None,
        }

    @app.post("/api/dev/games")
    async def dev_create_game(
        telegram_id: int,
        username: str | None = None,
    ) -> dict[str, Any]:
        """Только для локальной отладки: создаёт игру без Telegram-бота."""
        if not settings.dev_auth:
            raise HTTPException(status_code=404, detail="Not found")
        async with session_scope() as session:
            user = await get_or_create_user(session, telegram_id, username=username)
            game = await games_repo.create_game(session, user)
            await session.flush()
            return {
                "game_id": game.id,
                "white": {"telegram_id": user.telegram_id, "username": user.username},
                "ws_url": f"/ws/{game.id}",
                "dev_auth": True,
            }

    @app.websocket("/ws/{game_id}")
    async def game_socket(websocket: WebSocket, game_id: str) -> None:
        hub: GameHub = app.state.hub
        await websocket.accept()

        try:
            tg_user = _authenticate_websocket(websocket, settings)
        except AuthError as exc:
            await hub.send_error(websocket, "auth_failed", str(exc))
            await websocket.close(code=4401)
            return

        user = None
        live: LiveGame | None = None
        role: Player | None = None
        try:
            async with session_scope() as session:
                user = await get_or_create_user(
                    session,
                    tg_user.id,
                    username=tg_user.username,
                    first_name=tg_user.first_name,
                )
                game = await games_repo.get_game(session, game_id)
                if game is None:
                    await hub.send_error(websocket, "game_not_found", "Партия не найдена")
                    await websocket.close(code=4404)
                    return
                live = await hub.get_or_load(session, game)
                role = await hub.attach(live, websocket, user, game, session)
        except WebSocketDisconnect:
            return
        except Exception:
            logger.exception("Ошибка подключения к партии %s", game_id)
            await hub.send_error(websocket, "internal_error", "Не удалось подключиться")
            await websocket.close(code=1011)
            return

        assert live is not None
        await hub.broadcast_state(live)

        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    message = json.loads(raw)
                except json.JSONDecodeError:
                    await hub.send_error(websocket, "bad_json", "Ожидался JSON")
                    continue

                msg_type = message.get("type")
                if msg_type == "ping":
                    await websocket.send_json({"type": "pong"})
                    continue
                if msg_type in {"sync", "get_legal_moves"}:
                    await hub.send_state(websocket, live, role)
                    continue
                if role is None:
                    await hub.send_error(
                        websocket, "spectator", "Зритель не может ходить"
                    )
                    continue

                try:
                    if msg_type == "roll":
                        forced = None
                        if settings.dev_auth and message.get("dice"):
                            dice = message["dice"]
                            if isinstance(dice, (list, tuple)) and len(dice) == 2:
                                forced = (int(dice[0]), int(dice[1]))
                        await hub.roll(live, role, forced=forced)
                    elif msg_type == "move":
                        payload = message.get("move", message)
                        if not isinstance(payload, dict):
                            raise HubError("bad_move", "Некорректный формат хода")
                        await hub.move(live, role, payload)
                    else:
                        await hub.send_error(
                            websocket, "unknown_type", f"Неизвестный тип: {msg_type}"
                        )
                except HubError as exc:
                    await hub.send_error(websocket, exc.code, exc.message)
        except WebSocketDisconnect:
            pass
        except Exception:
            logger.exception("Ошибка WebSocket партии %s", game_id)
        finally:
            if live is not None:
                await hub.detach(live, websocket, role)

    # Mini App: index.html в корне, статика отдельно.
    if WEBAPP_DIR.exists():
        assets = WEBAPP_DIR / "assets"
        if assets.exists():
            app.mount("/assets", StaticFiles(directory=assets), name="assets")
        app.mount("/static", StaticFiles(directory=WEBAPP_DIR), name="webapp-static")

        @app.get("/")
        async def index() -> FileResponse:
            return FileResponse(WEBAPP_DIR / "index.html")

        @app.get("/app")
        async def app_redirect() -> RedirectResponse:
            return RedirectResponse("/")
    else:

        @app.get("/")
        async def root() -> JSONResponse:
            return JSONResponse(
                {
                    "name": "Long Backgammon API",
                    "docs": "/docs",
                    "webapp": "ещё не собран (Этап 3)",
                }
            )

    return app


def _authenticate_websocket(
    websocket: WebSocket, settings: Settings
) -> TelegramUser:
    query = dict(parse_qsl(websocket.url.query, keep_blank_values=True))

    if settings.dev_auth:
        raw_user_id = query.get("user_id")
        if raw_user_id:
            try:
                return TelegramUser(
                    id=int(raw_user_id),
                    username=query.get("username") or f"dev{raw_user_id}",
                    first_name=query.get("username") or f"Dev {raw_user_id}",
                )
            except ValueError as exc:
                raise AuthError("Некорректный dev user_id") from exc

    init_data = query.get("initData") or query.get("init_data") or ""
    if not init_data:
        raise AuthError(
            "Нет initData. Откройте приложение через Telegram"
        )
    return validate_init_data(
        init_data,
        settings.bot_token,
        max_age_seconds=settings.init_data_max_age,
    )


app = create_app()
