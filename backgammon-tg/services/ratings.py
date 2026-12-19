"""Рейтинг Эло для одиночных партий (K = 32)."""

from __future__ import annotations

K_FACTOR = 32


def expected_score(rating: int, opponent_rating: int) -> float:
    """Ожидаемый результат игрока: 1/(1+10^((Ropp-R)/400))."""
    return 1.0 / (1.0 + 10.0 ** ((opponent_rating - rating) / 400.0))


def elo_ratings(
    white_rating: int,
    black_rating: int,
    *,
    white_won: bool,
    k: int = K_FACTOR,
) -> tuple[int, int]:
    """Вернуть новые целые рейтинги белых и чёрных после партии.

    Эло считается независимо для обоих игроков.  Результат округляется
    до целого; для стартовых 1500/1500 победа даёт +16 / -16.
    """
    expected_white = expected_score(white_rating, black_rating)
    expected_black = 1.0 - expected_white
    score_white = 1.0 if white_won else 0.0
    score_black = 1.0 - score_white

    new_white = round(white_rating + k * (score_white - expected_white))
    new_black = round(black_rating + k * (score_black - expected_black))
    return int(new_white), int(new_black)
