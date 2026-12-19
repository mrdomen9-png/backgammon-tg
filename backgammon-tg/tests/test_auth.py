"""Проверка подписи Telegram WebApp initData."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlencode

import pytest

from api.main import _authenticate_websocket
from api.telegram_auth import AuthError, validate_init_data
from config import Settings

BOT_TOKEN = "123456:TEST_TOKEN_FOR_HMAC"


def make_init_data(
    *,
    user_id: int = 42,
    username: str = "alice",
    auth_date: int | None = None,
    token: str = BOT_TOKEN,
    tamper_hash: bool = False,
) -> str:
    data = {
        "auth_date": str(int(time.time()) if auth_date is None else auth_date),
        "query_id": "AAH-test-query",
        "user": json.dumps(
            {"id": user_id, "username": username, "first_name": "Alice"},
            separators=(",", ":"),
        ),
    }
    data_check = "\n".join(f"{key}={value}" for key, value in sorted(data.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    digest = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    if tamper_hash:
        digest = "0" * len(digest)
    return urlencode({**data, "hash": digest})


def test_valid_init_data() -> None:
    user = validate_init_data(make_init_data(), BOT_TOKEN)
    assert user.id == 42
    assert user.username == "alice"
    assert user.first_name == "Alice"


def test_field_order_in_query_does_not_matter() -> None:
    original = make_init_data()
    pairs = list(reversed(parse_qsl(original, keep_blank_values=True)))
    reordered = urlencode(pairs)
    user = validate_init_data(reordered, BOT_TOKEN)
    assert user.id == 42


def test_tampered_hash_is_rejected() -> None:
    with pytest.raises(AuthError):
        validate_init_data(make_init_data(tamper_hash=True), BOT_TOKEN)


def test_wrong_bot_token_is_rejected() -> None:
    with pytest.raises(AuthError):
        validate_init_data(make_init_data(), "999:OTHER")


def test_expired_init_data_is_rejected() -> None:
    with pytest.raises(AuthError):
        validate_init_data(
            make_init_data(auth_date=int(time.time()) - 100_000),
            BOT_TOKEN,
            max_age_seconds=3600,
        )


def test_default_auth_window_is_one_hour() -> None:
    # 30 минут назад — ещё принимается.
    fresh = validate_init_data(
        make_init_data(auth_date=int(time.time()) - 1800),
        BOT_TOKEN,
    )
    assert fresh.id == 42

    # 2 часа назад — уже просрочено по умолчанию.
    with pytest.raises(AuthError):
        validate_init_data(
            make_init_data(auth_date=int(time.time()) - 7200),
            BOT_TOKEN,
        )


def test_auth_date_from_future_rejected() -> None:
    with pytest.raises(AuthError):
        validate_init_data(
            make_init_data(auth_date=int(time.time()) + 600),
            BOT_TOKEN,
        )


def test_dev_auth_defaults_off_and_query_user_id_is_ignored() -> None:
    settings = Settings(
        bot_token=BOT_TOKEN,
        webapp_url="https://example.test",
        database_url="sqlite+aiosqlite:///:memory:",
    )
    assert settings.dev_auth is False

    websocket = SimpleNamespace(
        url=SimpleNamespace(query="user_id=123&username=attacker")
    )
    with pytest.raises(AuthError, match="initData"):
        _authenticate_websocket(websocket, settings)
