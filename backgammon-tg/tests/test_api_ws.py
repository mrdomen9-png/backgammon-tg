"""Интеграционный тест: два игрока, зритель и авто-прерывание."""

from __future__ import annotations

import time

from fastapi.testclient import TestClient

from api.main import create_app
from config import Settings


def make_settings(disconnect_timeout: float = 0.05) -> Settings:
    return Settings(
        bot_token="",
        webapp_url="http://testserver",
        database_url="sqlite+aiosqlite:///:memory:",
        disconnect_timeout=disconnect_timeout,
        dev_auth=True,
        log_level="WARNING",
    )


def test_static_mini_app_is_served() -> None:
    app = create_app(make_settings())
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        index = client.get("/")
        assert index.status_code == 200
        assert "Длинные нарды" in index.text
        assert 'id="board-canvas"' in index.text
        assert client.get("/static/board.js").status_code == 200
        assert client.get("/static/style.css").status_code == 200


def test_two_players_spectator_and_disconnect_abort() -> None:
    app = create_app(make_settings())
    with TestClient(app) as client:
        created = client.post(
            "/api/dev/games",
            params={"telegram_id": 101, "username": "white"},
        )
        assert created.status_code == 200
        game_id = created.json()["game_id"]

        with client.websocket_connect(
            f"/ws/{game_id}?user_id=101&username=white"
        ) as ws_white:
            first = ws_white.receive_json()
            assert first["you"] == "white"
            assert first["status"] == "waiting"
            # Пока соперник не подключился, партия ещё не активна.
            assert first["can_roll"] is False

            with client.websocket_connect(
                f"/ws/{game_id}?user_id=202&username=black"
            ) as ws_black:
                second = ws_black.receive_json()
                assert second["you"] == "black"
                assert second["status"] == "active"

                white_update = ws_white.receive_json()
                assert white_update["status"] == "active"
                assert white_update["can_roll"] is True
                assert white_update["players"]["black"]["connected"] is True

                # Чёрные не могут бросать, пока ход белых.
                ws_black.send_json({"type": "roll"})
                wrong_turn = ws_black.receive_json()
                assert wrong_turn["type"] == "error"
                assert wrong_turn["code"] == "not_your_turn"

                # Белые бросают фиксированные кубики (dev-режим).
                ws_white.send_json({"type": "roll", "dice": [3, 4]})
                rolled_white = ws_white.receive_json()
                rolled_black = ws_black.receive_json()
                assert rolled_white["state"]["rolled"] is True
                assert rolled_black["state"]["dice"] == [3, 4]
                assert rolled_white["legal_moves"]

                # Сервер не доверяет клиенту и не зависит от того,
                # запрашивал ли клиент get_legal_moves: нелегальный шаг
                # отклоняется сразу после броска.
                ws_white.send_json(
                    {"type": "move", "move": {"from": 1, "to": 2, "die": 1}}
                )
                illegal = ws_white.receive_json()
                assert illegal["type"] == "error"
                assert illegal["code"] == "illegal_move"

                ws_white.send_json({"type": "get_legal_moves"})
                legal_update = ws_white.receive_json()
                assert legal_update["type"] == "state"
                assert legal_update["legal_moves"] == rolled_white["legal_moves"]

                ws_black.send_json({"type": "sync"})
                sync_state = ws_black.receive_json()
                assert sync_state["you"] == "black"
                assert {"turn", "dice", "remaining_dice"} <= set(
                    sync_state["state"].keys()
                )

                move = rolled_white["legal_moves"][0]
                ws_white.send_json(
                    {
                        "type": "move",
                        "move": {
                            "from": move["from"],
                            "to": move["to"],
                            "die": move["die"],
                        },
                    }
                )
                moved_white = ws_white.receive_json()
                moved_black = ws_black.receive_json()
                assert moved_white["state"]["points"][move["to"] - 1] == 1
                assert moved_black["state"]["points"][move["to"] - 1] == 1

                persisted = client.get(f"/api/games/{game_id}")
                assert persisted.status_code == 200
                assert persisted.json()["state"]["points"][move["to"] - 1] == 1

                # Третий клиент — зритель; его ход отклоняется.
                with client.websocket_connect(
                    f"/ws/{game_id}?user_id=303&username=viewer"
                ) as ws_viewer:
                    viewer_state = ws_viewer.receive_json()
                    assert viewer_state["you"] == "spectator"
                    assert viewer_state["can_roll"] is False
                    assert viewer_state["legal_moves"] == []
                    assert viewer_state["state"]["points"] == moved_black["state"]["points"]

                    ws_white.receive_json()
                    ws_black.receive_json()

                    ws_viewer.send_json({"type": "roll"})
                    error = ws_viewer.receive_json()
                    assert error["type"] == "error"
                    assert error["code"] == "spectator"

                    ws_viewer.send_json(
                        {
                            "type": "move",
                            "move": {"from": 1, "to": 4, "die": 3},
                        }
                    )
                    move_error = ws_viewer.receive_json()
                    assert move_error["type"] == "error"
                    assert move_error["code"] == "spectator"

                    ws_viewer.send_json({"type": "get_legal_moves"})
                    viewer_legal = ws_viewer.receive_json()
                    assert viewer_legal["type"] == "state"
                    assert viewer_legal["legal_moves"] == []

                    # Зритель получает broadcast и после следующего хода,
                    # а не только при подключении.
                    second_move = moved_white["legal_moves"][0]
                    ws_white.send_json(
                        {
                            "type": "move",
                            "move": {
                                "from": second_move["from"],
                                "to": second_move["to"],
                                "die": second_move["die"],
                            },
                        }
                    )
                    after_white = ws_white.receive_json()
                    after_black = ws_black.receive_json()
                    after_viewer = ws_viewer.receive_json()
                    assert after_viewer["state"] == after_white["state"]
                    assert after_viewer["state"] == after_black["state"]
                    assert after_viewer["state"]["turn"] == "black"
                    assert after_viewer["state"]["dice"] is None

                    # Отключаем белых: через 50 мс партия должна стать aborted.
                    ws_white.close()
                    aborted = ws_black.receive_json()
                    assert aborted["type"] == "game_aborted"
                    assert aborted["status"] == "aborted"

        info = client.get(f"/api/games/{game_id}")
        assert info.status_code == 200
        assert info.json()["status"] == "aborted"


def test_reconnect_cancels_abort_timer() -> None:
    app = create_app(make_settings(disconnect_timeout=0.6))
    with TestClient(app) as client:
        game_id = client.post(
            "/api/dev/games",
            params={"telegram_id": 501, "username": "white"},
        ).json()["game_id"]

        with client.websocket_connect(
            f"/ws/{game_id}?user_id=501&username=white"
        ) as ws_white:
            ws_white.receive_json()
            with client.websocket_connect(
                f"/ws/{game_id}?user_id=502&username=black"
            ) as ws_black:
                ws_black.receive_json()
                ws_white.receive_json()
                ws_white.close()
                time.sleep(0.05)

                with client.websocket_connect(
                    f"/ws/{game_id}?user_id=501&username=white"
                ) as ws_white_again:
                    reconnected = ws_white_again.receive_json()
                    assert reconnected["you"] == "white"
                    assert reconnected["status"] == "active"
                    # Держим сокет открытым дольше исходного таймера:
                    # если бы он не отменился, партия стала бы aborted.
                    time.sleep(0.8)
                    info = client.get(f"/api/games/{game_id}")
                    assert info.json()["status"] == "active"
