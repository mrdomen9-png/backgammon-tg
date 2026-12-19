"""Чистая математика Эло (K = 32)."""

from __future__ import annotations

from services.ratings import K_FACTOR, elo_ratings, expected_score


def test_equal_ratings_win_gives_16() -> None:
    assert expected_score(1500, 1500) == 0.5
    assert K_FACTOR == 32
    assert elo_ratings(1500, 1500, white_won=True) == (1516, 1484)
    assert elo_ratings(1500, 1500, white_won=False) == (1484, 1516)


def test_favorite_gains_less_than_underdog() -> None:
    favorite_win = elo_ratings(1600, 1400, white_won=True)
    underdog_win = elo_ratings(1200, 1600, white_won=True)
    assert favorite_win == (1608, 1392)
    assert underdog_win == (1229, 1571)
    assert elo_ratings(1600, 1400, white_won=False) == (1576, 1424)


def test_round_does_not_raise_and_keeps_sum_within_one() -> None:
    # При разных рейтингах независимое округление может дать сумму
    # рейтингов ±1 от исходной — это нормально, но не ошибка.
    white, black = elo_ratings(1553, 1427, white_won=True)
    assert isinstance(white, int)
    assert isinstance(black, int)
    assert abs((white + black) - (1553 + 1427)) <= 1
    assert abs(white - 1553) <= K_FACTOR
    assert abs(black - 1427) <= K_FACTOR
