"""Проверка Telegram WebApp initData.

Схема: https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from urllib.parse import parse_qsl


class AuthError(ValueError):
    """initData отсутствует, просрочен или подпись неверна."""


@dataclass(frozen=True)
class TelegramUser:
    id: int
    username: str | None = None
    first_name: str | None = None
    last_name: str | None = None


def _secret_key(bot_token: str) -> bytes:
    """Первый HMAC: key="WebAppData", message=bot_token.

    В нотации Telegram это ``secret_key = HMAC_SHA256(bot_token, "WebAppData")``,
    где первым аргументом показаны данные, а вторым — ключ.  В Python
    ``hmac.new(key, msg)`` порядок обратный, поэтому ключ здесь явно
    ``b"WebAppData"``, а сообщение — токен бота.
    """
    return hmac.new(
        b"WebAppData",
        bot_token.encode("utf-8"),
        hashlib.sha256,
    ).digest()


def _signature(data_check_string: str, secret_key: bytes) -> str:
    """Второй HMAC: key=secret_key, message=data_check_string."""
    return hmac.new(
        secret_key,
        data_check_string.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def validate_init_data(
    init_data: str,
    bot_token: str,
    *,
    max_age_seconds: int = 3600,
) -> TelegramUser:
    if not init_data:
        raise AuthError("initData отсутствует")
    if not bot_token:
        raise AuthError("BOT_TOKEN не настроен на сервере")

    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=False)
    except ValueError as exc:
        raise AuthError("Некорректный initData") from exc

    data = dict(pairs)
    # hash — единственное поле, которое не входит в data_check_string.
    received_hash = data.pop("hash", None)
    if not received_hash:
        raise AuthError("В initData нет hash")

    # Все оставшиеся поля, строго отсортированные по имени, через \n.
    data_check_string = "\n".join(f"{key}={value}" for key, value in sorted(data.items()))
    calculated_hash = _signature(data_check_string, _secret_key(bot_token))

    if not hmac.compare_digest(calculated_hash, received_hash):
        raise AuthError("Неверная подпись initData")

    try:
        auth_date = int(data.get("auth_date", "0"))
    except ValueError as exc:
        raise AuthError("Некорректный auth_date") from exc

    now = int(time.time())
    if auth_date <= 0 or now - auth_date > max_age_seconds:
        raise AuthError("initData просрочен")
    if auth_date > now + 300:
        raise AuthError("auth_date из будущего")

    raw_user = data.get("user")
    if not raw_user:
        raise AuthError("В initData нет user")
    try:
        payload = json.loads(raw_user)
        user_id = int(payload["id"])
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise AuthError("Некорректный user в initData") from exc

    return TelegramUser(
        id=user_id,
        username=payload.get("username"),
        first_name=payload.get("first_name"),
        last_name=payload.get("last_name"),
    )
