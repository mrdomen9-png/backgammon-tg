"""Юнит-тесты правил длинных нард.

Тесты не используют сеть, БД и случайность: бросок фиксируется
через ``GameState.set_roll``.  Позиции собираются helper-функциями,
чтобы каждый сценарий читался как диаграмма.
"""

from __future__ import annotations

import pytest

from game.rules import (
    DiceAlreadyRolled,
    GameState,
    IllegalMove,
    Move,
    Player,
    apply_move,
    check_win,
    get_legal_moves,
    pass_turn_if_no_moves,
    roll_dice,
)


def white_head() -> list[int]:
    return [1] * 15


def black_head() -> list[int]:
    return [24] * 15


def black_home() -> list[int]:
    """15 чёрных на пункте 1 — не конфликтуют с белыми в доме 19..24."""
    return [1] * 15


def black_points(*points: int) -> list[int]:
    """15 чёрных шашек: перечисленные пункты + остаток на голове."""
    result = list(points)
    assert len(result) <= 15
    return result + [24] * (15 - len(result))


def assert_no_bear_off(moves: list[Move]) -> None:
    assert all(not move.is_bear_off for move in moves), [
        move for move in moves if move.is_bear_off
    ]


def test_initial_position_and_win() -> None:
    state = GameState.initial()

    assert state.points[0] == 15
    assert state.points[23] == -15
    assert state.turn is Player.WHITE
    assert state.rolled is False
    assert check_win(state) is None
    assert get_legal_moves(state) == []


def test_roll_dice_and_double() -> None:
    state = GameState.initial()

    assert roll_dice(state, forced=(4, 4)) == (4, 4)
    assert state.rolled is True
    assert state.remaining_dice == (4, 4, 4, 4)

    with pytest.raises(DiceAlreadyRolled):
        roll_dice(state, forced=(1, 2))


def test_cannot_land_on_point_with_two_opponent_checkers() -> None:
    # Белые все на голове, чёрные две шашки заняли пункт 4.
    state = GameState.from_checkers(white_head(), black_points(4, 4))
    state.set_roll((3, 3))

    assert get_legal_moves(state) == []


def test_point_with_even_one_opponent_checker_is_closed() -> None:
    # Явная проверка: одна чужая шашка на пункте 4 закрывает его,
    # хотя альтернативный ход на 6 тем же броском остаётся доступен.
    state = GameState.from_checkers(white_head(), black_points(4))
    state.set_roll((3, 5))

    moves = get_legal_moves(state)
    assert Move(Player.WHITE, 1, 4, 3) not in moves
    assert Move(Player.WHITE, 1, 6, 5) in moves


def test_only_one_checker_from_head_per_turn() -> None:
    state = GameState.initial()
    state.set_roll((3, 4))

    first_moves = get_legal_moves(state)
    assert {move.from_point for move in first_moves} == {1}
    assert {move.to_point for move in first_moves} == {4, 5}

    state = apply_move(state, Move(Player.WHITE, 1, 4, 3))
    second_moves = get_legal_moves(state)

    # Второй раз с головы в этом ходу нельзя, ходим той же шашкой.
    assert all(move.from_point != 1 for move in second_moves)
    assert second_moves == [Move(Player.WHITE, 4, 8, 4)]


def test_second_player_may_take_two_from_head_on_special_double() -> None:
    state = GameState.from_checkers(
        white_head(),
        black_head(),
        turn=Player.BLACK,
        turn_number=2,
        black_first_turn=True,
    )
    state.set_roll((4, 4))

    first = Move(Player.BLACK, 24, 20, 4)
    assert first in get_legal_moves(state)

    state = apply_move(state, first)
    # Исключение действует весь первый ход чёрных: вторая шашка разрешена.
    assert Move(Player.BLACK, 24, 20, 4) in get_legal_moves(state)


def test_second_player_exception_does_not_apply_to_other_doubles() -> None:
    state = GameState.from_checkers(
        white_head(),
        black_head(),
        turn=Player.BLACK,
        turn_number=2,
        black_first_turn=True,
    )
    state.set_roll((5, 5))

    state = apply_move(state, Move(Player.BLACK, 24, 19, 5))
    # Дубль 5-5 не входит в исключение: вторая шашка с головы запрещена.
    assert Move(Player.BLACK, 24, 19, 5) not in get_legal_moves(state)


def test_first_player_cannot_take_two_from_head_on_double() -> None:
    state = GameState.initial()
    state.set_roll((4, 4))

    state = apply_move(state, Move(Player.WHITE, 1, 5, 4))
    assert Move(Player.WHITE, 1, 5, 4) not in get_legal_moves(state)


def test_six_prime_without_opponent_ahead_is_forbidden() -> None:
    # У белых 10 шашек на пункте 3 и по одной на 10..14.
    # Ход 3 -> 9 кубиком 6 создаёт непрерывный забор 9..14.
    # Все чёрные стоят за забором (пункты 15..24), то есть впереди
    # по ходу движения чёрных (к пункту 1) никого нет — забор запрещён.
    white = [3] * 10 + [10, 11, 12, 13, 14]
    black = [15, 15, 16, 16, 17, 17, 18, 18, 19, 19, 20, 20, 21, 21, 22]
    state = GameState.from_checkers(white, black)
    state.set_roll((6, 3))

    assert Move(Player.WHITE, 3, 9, 6) not in get_legal_moves(state)


def test_six_prime_is_allowed_when_opponent_is_ahead() -> None:
    # Та же позиция, но одна чёрная шашка уже прошла забор и стоит
    # на пункте 1 — то есть впереди по направлению движения чёрных.
    white = [3] * 10 + [10, 11, 12, 13, 14]
    black = [1, 15, 16, 16, 17, 17, 18, 18, 19, 19, 20, 20, 21, 21, 22]
    state = GameState.from_checkers(white, black)
    state.set_roll((6, 3))

    assert Move(Player.WHITE, 3, 9, 6) in get_legal_moves(state)


def test_six_prime_rule_is_symmetric_for_black() -> None:
    # Чёрные строят забор 11..16 ходом 22 -> 16.  Белые идут к 24,
    # поэтому «впереди» для них — пункты больше 16.
    black = [22] * 10 + [11, 12, 13, 14, 15]
    white_behind = [1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8]
    state = GameState.from_checkers(
        white_behind, black, turn=Player.BLACK, turn_number=2
    )
    state.set_roll((6, 3))
    assert Move(Player.BLACK, 22, 16, 6) not in get_legal_moves(state)

    white_ahead = [1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 17]
    state = GameState.from_checkers(white_ahead, black, turn=Player.BLACK, turn_number=2)
    state.set_roll((6, 3))
    assert Move(Player.BLACK, 22, 16, 6) in get_legal_moves(state)


def test_full_move_cannot_jump_through_two_blocked_intermediate_points() -> None:
    # У белых одна шашка на 1; пункты 4 и 5 заняты двумя чёрными.
    # Сумма 3+4=7 формально достижима, но оба промежуточных пункта
    # закрыты — ходить нечем, «полного хода» не существует.
    state = GameState.from_checkers([1], black_points(4, 4, 5, 5))
    state.set_roll((3, 4))

    assert get_legal_moves(state) == []


def test_first_step_without_legal_continuation_is_not_offered() -> None:
    # У белых две шашки на голове и одна на 10.  Кубики 3 и 4.
    # Ход 1->4 сам по себе возможен, но после него кубик 4 некуда
    # сыграть: 4->8 и 10->14 закрыты.  При этом 10->13 оставляет
    # возможность снять шашку с головы кубиком 4, то есть полный ход
    # существует.  Значит, 1->4 не должен предлагаться вообще.
    state = GameState.from_checkers([1, 1, 10], black_points(8, 8, 14, 14))
    state.set_roll((3, 4))

    moves = get_legal_moves(state)
    assert Move(Player.WHITE, 1, 4, 3) not in moves
    assert Move(Player.WHITE, 10, 13, 3) in moves

    # apply_move валидирует не только геометрию шага, но и то, что
    # после него оставшиеся кубики можно доиграть.
    with pytest.raises(IllegalMove):
        apply_move(state, Move(Player.WHITE, 1, 4, 3))
    assert state.points[3] == 0  # исходное состояние не испорчено


def test_turn_uses_both_dice_when_possible() -> None:
    state = GameState.from_checkers([1], black_head())
    state.set_roll((3, 4))

    first_moves = get_legal_moves(state)
    assert Move(Player.WHITE, 1, 4, 3) in first_moves
    assert Move(Player.WHITE, 1, 5, 4) in first_moves

    state = apply_move(state, Move(Player.WHITE, 1, 4, 3))
    assert get_legal_moves(state) == [Move(Player.WHITE, 4, 8, 4)]

    state = apply_move(state, Move(Player.WHITE, 4, 8, 4))
    assert state.turn is Player.BLACK
    assert state.points[7] == 1
    assert state.dice is None


def test_larger_die_must_be_played_when_only_one_die_can_be_used() -> None:
    # 1->4 (3) и 1->6 (5) по отдельности возможны, но после любого
    # из них второй кубик упирается в занятый пункт 9.  Значит, играем 5.
    state = GameState.from_checkers([1], black_points(9, 9))
    state.set_roll((3, 5))

    assert get_legal_moves(state) == [Move(Player.WHITE, 1, 6, 5)]


def test_smaller_die_is_played_if_larger_is_blocked() -> None:
    # 1->6 кубиком 5 закрыто, 1->4 кубиком 3 возможно; после него
    # кубик 5 упирается в 9, поэтому ход только меньшим числом.
    state = GameState.from_checkers([1], black_points(6, 6, 9, 9))
    state.set_roll((3, 5))

    assert get_legal_moves(state) == [Move(Player.WHITE, 1, 4, 3)]


def test_double_uses_up_to_four_moves() -> None:
    state = GameState.initial()
    state.set_roll((3, 3))

    state = apply_move(state, Move(Player.WHITE, 1, 4, 3))
    state = apply_move(state, Move(Player.WHITE, 4, 7, 3))
    state = apply_move(state, Move(Player.WHITE, 7, 10, 3))
    state = apply_move(state, Move(Player.WHITE, 10, 13, 3))

    assert state.turn is Player.BLACK
    assert state.turn_number == 2
    assert state.points[12] == 1
    assert state.points[0] == 14


def test_bearing_off_exact_points_have_priority() -> None:
    white = [19] * 10 + [20, 21, 22, 23, 24]
    state = GameState.from_checkers(white, black_home())
    state.set_roll((3, 6))

    bear_moves = {(move.from_point, move.die) for move in get_legal_moves(state) if move.is_bear_off}

    # Кубик 3 — только с точного пункта 22, кубик 6 — только с 19.
    assert bear_moves == {(22, 3), (19, 6)}


def test_bearing_off_from_higher_point_when_exact_is_empty() -> None:
    white = [19] * 9 + [20, 21, 23, 24, 24]
    state = GameState.from_checkers(white, black_home())
    state.set_roll((3, 3))

    bear_sources = {move.from_point for move in get_legal_moves(state) if move.is_bear_off}

    # Точного пункта 22 нет, поэтому кубиком 3 можно выбросить с 23 или 24.
    assert bear_sources == {23, 24}


def test_bearing_off_from_smaller_point_is_forbidden() -> None:
    # Одна шашка на 21, 14 выброшено.  Все в доме, но кубик 3 требует
    # пункт 22; с меньшего (21) выбрасывать нельзя.
    state = GameState.from_checkers([21], black_home())
    state.set_roll((3, 3))

    assert_no_bear_off(get_legal_moves(state))


def test_bearing_off_requires_all_checkers_in_home() -> None:
    # 14 шашек в доме, одна ещё на 18 — выбрасывать нельзя.
    white = [18] + [19] * 9 + [20, 21, 22, 23, 24]
    state = GameState.from_checkers(white, black_home())
    state.set_roll((6, 6))

    assert_no_bear_off(get_legal_moves(state))


def test_bearing_off_last_checker_wins() -> None:
    state = GameState.from_checkers([24], black_home())
    state.set_roll((1, 3))

    assert Move(Player.WHITE, 24, None, 1) in get_legal_moves(state)
    state = apply_move(state, Move(Player.WHITE, 24, None, 1))

    assert state.winner is Player.WHITE
    assert check_win(state) is Player.WHITE
    assert state.borne_off[Player.WHITE] == 15


def test_bearing_off_last_checker_from_higher_point_wins() -> None:
    # Точного пункта 19 нет, кубик 6 разрешает выбросить с 24.
    state = GameState.from_checkers([24], black_home())
    state.set_roll((6, 1))

    state = apply_move(state, Move(Player.WHITE, 24, None, 6))

    assert state.winner is Player.WHITE
    assert check_win(state) is Player.WHITE


def test_state_serialization_roundtrip() -> None:
    state = GameState.initial()
    state.set_roll((3, 4))
    state = apply_move(state, Move(Player.WHITE, 1, 4, 3))

    restored = GameState.from_dict(state.to_dict())

    assert restored.to_dict() == state.to_dict()
    assert restored.points == state.points
    assert restored.remaining_dice == (4,)
    assert restored.turn is Player.WHITE


def test_apply_move_is_immutable_for_snapshots() -> None:
    state = GameState.initial()
    state.set_roll((3, 4))
    snapshot = state.to_dict()

    new_state = apply_move(state, Move(Player.WHITE, 1, 4, 3))

    assert new_state is not state
    assert new_state.points[3] == 1
    assert state.to_dict() == snapshot  # исходное состояние не изменилось
    assert state.points[3] == 0


def test_wrong_turn_or_illegal_move_is_rejected() -> None:
    state = GameState.initial()
    state.set_roll((3, 4))

    with pytest.raises(IllegalMove):
        # Белая шашка не может пойти навстречу движению.
        apply_move(state, Move(Player.WHITE, 1, 2, 1))

    with pytest.raises(IllegalMove):
        apply_move(state, Move(Player.BLACK, 24, 21, 3))


def test_turn_passes_automatically_when_no_moves() -> None:
    state = GameState.from_checkers(white_head(), black_points(4, 4))
    state.set_roll((3, 3))

    assert pass_turn_if_no_moves(state) is True
    assert state.turn is Player.BLACK
    assert state.rolled is False
