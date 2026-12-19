"""Чистая игровая логика длинных нард.

Модуль не зависит от сети, БД и Telegram.  Все правила, включая
обязательность полного хода и правило головы, проверяются здесь.
Клиенту доверять нельзя: сервер обязан принимать ходы только из
``get_legal_moves``.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Iterable, Iterator

from .state import (
    CHECKERS_PER_PLAYER,
    HOME_START_PROGRESS,
    OFF_PROGRESS,
    POINTS_COUNT,
    GameState,
    Move,
    Player,
    point_at_progress,
    progress,
)

__all__ = [
    "GameState",
    "Move",
    "Player",
    "RulesError",
    "IllegalMove",
    "DiceAlreadyRolled",
    "GameOver",
    "roll_dice",
    "get_legal_moves",
    "apply_move",
    "check_win",
    "pass_turn_if_no_moves",
]

# Дубли, дающие второму игроку право снять две шашки с головы на первом ходу.
_SECOND_PLAYER_HEAD_DOUBLES = {(3, 3), (4, 4), (6, 6)}

_SYSTEM_RNG = random.SystemRandom()


class RulesError(ValueError):
    """Нарушение правил или некорректный вызов API."""


class IllegalMove(RulesError):
    """Ход не входит в список легальных ходов."""


class DiceAlreadyRolled(RulesError):
    """Попытка бросить кубики повторно в рамках одного хода."""


class GameOver(RulesError):
    """Действие после завершения партии."""


@dataclass(frozen=True, slots=True)
class _TurnOutcome:
    """Итог одного доигранного варианта хода (для полного перебора)."""

    used: int
    win: bool
    first_move: Move | None


def roll_dice(
    state: GameState,
    *,
    rng: random.Random | None = None,
    forced: tuple[int, int] | None = None,
) -> tuple[int, int]:
    """Бросить два кубика и записать бросок в состояние.

    ``forced`` и ``rng`` нужны для тестов и воспроизводимых партий;
    в продакшене достаточно вызвать ``roll_dice(state)``.
    """
    if state.winner is not None:
        raise GameOver("Партия уже завершена")
    if state.rolled or state.remaining_dice:
        raise DiceAlreadyRolled("Кубики уже брошены в этом ходу")

    if forced is not None:
        if len(forced) != 2 or any(not 1 <= value <= 6 for value in forced):
            raise RulesError(f"Некорректный принудительный бросок: {forced!r}")
        dice = (int(forced[0]), int(forced[1]))
    else:
        generator = rng or _SYSTEM_RNG
        dice = (generator.randint(1, 6), generator.randint(1, 6))

    state.set_roll(dice)
    return dice


def _head_limit(state: GameState) -> int:
    """Сколько шашек разрешено снять с головы за этот ход.

    Обычно одна.  Исключение из ТЗ: первый ход второго игрока (чёрных)
    при дубле 3-3, 4-4 или 6-6 — можно снять две.
    """
    if (
        state.turn is Player.BLACK
        and state.black_first_turn
        and state.dice in _SECOND_PLAYER_HEAD_DOUBLES
    ):
        return 2
    return 1


def _all_checkers_home(points: list[int], player: Player) -> bool:
    """Все шашки игрока (кроме уже выброшенных) стоят в доме."""
    sign = player.sign
    for point in range(1, POINTS_COUNT + 1):
        if points[point - 1] * sign > 0 and progress(player, point) < HOME_START_PROGRESS:
            return False
    return True


def _can_bear_off(points: list[int], player: Player, source_point: int, die: int) -> bool:
    """Можно ли выбросить шашку с ``source_point`` кубиком ``die``.

    Правило выброса:
    * только когда все оставшиеся шашки в доме;
    * при точном совпадении пункта и кубика — с этого пункта;
    * если точного пункта нет — с более близкого к выходу пункта
      (больший прогресс), но не с более далёкого.
    """
    if not _all_checkers_home(points, player):
        return False

    source_progress = progress(player, source_point)
    if not HOME_START_PROGRESS <= source_progress <= POINTS_COUNT:
        return False

    exact_progress = OFF_PROGRESS - die
    exact_point = point_at_progress(player, exact_progress)
    exact_occupied = points[exact_point - 1] * player.sign > 0

    if exact_occupied:
        # Если есть шашка на точном пункте, выбрасывать можно только её.
        return source_progress == exact_progress
    # Точного пункта нет: разрешён только более близкий к выходу пункт.
    return source_progress > exact_progress


def _creates_forbidden_prime(points: list[int], player: Player, dest_point: int) -> bool:
    """Проверить запрет забора из 6+ своих шашек подряд.

    Забор запрещён, если впереди него *по ходу движения соперника* нет
    ни одной шашки соперника: иначе все чужие шашки оказались бы заперты.
    Соперник движется навстречу, поэтому «впереди по его ходу» — это
    прогресс строителя меньше начала забора.

    Проверяется непрерывный участок, в который попала только что
    поставленная шашка.
    """
    occupied = [False] * (POINTS_COUNT + 1)
    for point in range(1, POINTS_COUNT + 1):
        if points[point - 1] * player.sign > 0:
            occupied[progress(player, point)] = True

    dest_progress = progress(player, dest_point)
    start = dest_progress
    end = dest_progress
    while start > 1 and occupied[start - 1]:
        start -= 1
    while end < POINTS_COUNT and occupied[end + 1]:
        end += 1

    if end - start + 1 < 6:
        return False

    # Ищем хотя бы одну шашку соперника, которая уже прошла забор
    # (находится впереди по направлению движения соперника).
    opponent_sign = -player.sign
    for point in range(1, POINTS_COUNT + 1):
        if points[point - 1] * opponent_sign > 0 and progress(player, point) < start:
            return False
    return True


def _step_options(
    state: GameState,
    points: list[int],
    die: int,
    head_moves: int,
    head_limit: int,
) -> Iterator[tuple[Move, list[int], int, int]]:
    """Все допустимые одиночные шаги одним кубиком.

    Возвращает ``(move, new_points, new_off, new_head_moves)``.
    Функция не знает про обязательность использования всех кубиков —
    это учитывается перебором полного хода в ``get_legal_moves``.
    """
    player = state.turn
    sign = player.sign
    opponent_sign = -sign
    my_off = state.borne_off[player]

    for source in range(1, POINTS_COUNT + 1):
        if points[source - 1] * sign <= 0:
            continue

        # Правило головы: за ход с головы уходит ограниченное число шашек.
        if source == player.head_point and head_moves >= head_limit:
            continue

        target_progress = progress(player, source) + die

        if target_progress > POINTS_COUNT:
            # Выброс.  _can_bear_off сам проверит «все в доме» и точность.
            if not _can_bear_off(points, player, source, die):
                continue
            new_points = points.copy()
            new_points[source - 1] -= sign
            yield (
                Move(player=player, from_point=source, to_point=None, die=die),
                new_points,
                my_off + 1,
                head_moves + (1 if source == player.head_point else 0),
            )
            continue

        target = point_at_progress(player, target_progress)
        # В длинных нардах нет взятия: любая шашка соперника закрывает пункт.
        if points[target - 1] * opponent_sign > 0:
            continue

        new_points = points.copy()
        new_points[source - 1] -= sign
        new_points[target - 1] += sign

        if _creates_forbidden_prime(new_points, player, target):
            continue

        yield (
            Move(player=player, from_point=source, to_point=target, die=die),
            new_points,
            my_off,
            head_moves + (1 if source == player.head_point else 0),
        )


def _enumerate_turn_outcomes(state: GameState) -> list[_TurnOutcome]:
    """Перебрать все полные варианты хода текущими кубиками.

    Учитываются порядок кубиков, дубли (4 одинаковых хода), правило
    головы, блокировка, забор и выброс.  Выход за доску завершает
    перебор — партия выиграна.
    """
    points = state.points.copy()
    my_off = state.borne_off[state.turn]
    head_limit = _head_limit(state)
    outcomes: list[_TurnOutcome] = []

    def dfs(
        board: list[int],
        off: int,
        dice_left: tuple[int, ...],
        head_moves: int,
        first_move: Move | None,
        used: int,
    ) -> None:
        if off >= CHECKERS_PER_PLAYER:
            outcomes.append(_TurnOutcome(used=used, win=True, first_move=first_move))
            return
        if not dice_left:
            outcomes.append(_TurnOutcome(used=used, win=False, first_move=first_move))
            return

        played = False
        seen_dice: set[int] = set()
        for index, die in enumerate(dice_left):
            if die in seen_dice:
                continue
            seen_dice.add(die)
            next_dice = dice_left[:index] + dice_left[index + 1 :]
            for move, new_board, new_off, new_head_moves in _step_options(
                state, board, die, head_moves, head_limit
            ):
                played = True
                dfs(
                    new_board,
                    new_off,
                    next_dice,
                    new_head_moves,
                    first_move or move,
                    used + 1,
                )

        if not played:
            # Кубики ещё остались, но ходов нет — ход заканчивается.
            outcomes.append(_TurnOutcome(used=used, win=False, first_move=first_move))

    dfs(points, my_off, tuple(state.remaining_dice), state.head_moves_this_turn, None, 0)
    return outcomes


def get_legal_moves(state: GameState) -> list[Move]:
    """Все допустимые первые шаги текущего хода.

    Учитывается обязательность: если можно использовать оба кубика,
    возвращаются только ходы, которые позволяют доиграть ход полностью.
    Если доступен только один кубик, а сыграть можно любой из двух —
    остаётся только больший.  Для дубля — максимально возможное число
    ходов из четырёх.
    """
    if state.winner is not None or not state.rolled or not state.remaining_dice:
        return []

    outcomes = _enumerate_turn_outcomes(state)
    if not outcomes:
        return []

    # Победа важнее любой «обязательности»: выигрышный ход разрешён.
    winning = {outcome.first_move for outcome in outcomes if outcome.win and outcome.first_move}
    if winning:
        return _sorted_moves(winning)

    playable = [outcome for outcome in outcomes if outcome.first_move is not None]
    if not playable:
        return []

    max_used = max(outcome.used for outcome in playable)
    candidates = {
        outcome.first_move
        for outcome in playable
        if outcome.used == max_used and outcome.first_move is not None
    }

    # «Если можно любое, но не оба — играется большее».
    # Для не-дубля max_used == 1 означает, что оба кубика за ход
    # использовать нельзя.  Если больший кубик вообще играбелен,
    # меньшим ходить запрещено.
    if (
        state.dice is not None
        and state.dice[0] != state.dice[1]
        and max_used == 1
    ):
        larger = max(state.dice)
        playable_dice = {move.die for move in candidates if move is not None}
        if larger in playable_dice:
            candidates = {move for move in candidates if move is not None and move.die == larger}

    return _sorted_moves(candidates)


def _sorted_moves(moves: Iterable[Move | None]) -> list[Move]:
    result = [move for move in moves if move is not None]
    return sorted(
        result,
        key=lambda move: (
            move.from_point,
            POINTS_COUNT + 1 if move.to_point is None else move.to_point,
            move.die,
        ),
    )


def apply_move(state: GameState, move: Move) -> GameState:
    """Применить проверенный ход и вернуть **новое** состояние.

    Исходный ``state`` не изменяется: это важно для снапшотов,
    отката хода и конкурентных WebSocket-сессий.  Ход должен быть
    одним из ``get_legal_moves(state)``; иначе выбрасывается
    ``IllegalMove``.  Если кубики закончились или легального
    продолжения больше нет, в новом состоянии ход уже передан
    сопернику.
    """
    if state.winner is not None:
        raise GameOver("Партия уже завершена")
    if not state.rolled:
        raise RulesError("Сначала нужно бросить кубики")
    if move.player is not state.turn:
        raise IllegalMove(f"Сейчас ход {state.turn.value}, а не {move.player.value}")

    legal = get_legal_moves(state)
    if move not in legal:
        raise IllegalMove(f"Ход {move} недопустим")

    # Все проверки пройдены — дальше работаем только с копией.
    new_state = state.copy()
    player = new_state.turn
    sign = player.sign
    source = move.from_point
    if new_state.points[source - 1] * sign <= 0:
        raise IllegalMove("На исходном пункте нет шашки игрока")

    new_state.points[source - 1] -= sign

    if move.is_bear_off:
        new_state.borne_off[player] += 1
    else:
        target = move.to_point
        assert target is not None
        if new_state.points[target - 1] * (-sign) > 0:
            raise IllegalMove("Целевой пункт занят соперником")
        new_state.points[target - 1] += sign

    new_state.remaining_dice = _remove_one_die(new_state.remaining_dice, move.die)
    new_state.moves_this_turn += 1
    if source == player.head_point:
        new_state.head_moves_this_turn += 1

    winner = check_win(new_state)
    if winner is not None:
        new_state.winner = winner
        new_state.rolled = False
        new_state.remaining_dice = ()
        return new_state

    if not new_state.remaining_dice or not get_legal_moves(new_state):
        _finish_turn(new_state)

    return new_state


def _remove_one_die(dice: tuple[int, ...], die: int) -> tuple[int, ...]:
    """Удалить одно вхождение значения кубика (дубль = четыре копии)."""
    result = list(dice)
    try:
        result.remove(die)
    except ValueError as exc:
        raise IllegalMove(f"Кубик {die} не найден среди оставшихся {dice}") from exc
    return tuple(result)


def _finish_turn(state: GameState) -> None:
    """Завершить ход, передать очередь и подготовить следующий бросок."""
    if state.turn is Player.BLACK:
        # Первый ход чёрных (второго игрока) больше не наступит.
        state.black_first_turn = False
    state.turn = state.turn.opponent
    state.turn_number += 1
    state.dice = None
    state.rolled = False
    state.remaining_dice = ()
    state.head_moves_this_turn = 0
    state.moves_this_turn = 0


def pass_turn_if_no_moves(state: GameState) -> bool:
    """Передать ход, если после броска нет ни одного легального шага.

    Изменяет переданное состояние (в WebSocket-слое используется копия).
    Возвращает ``True``, если ход был передан.  Нужно серверу, чтобы
    партия не зависала при «пустом» броске.
    """
    if state.winner is not None or not state.rolled:
        return False
    if get_legal_moves(state):
        return False
    _finish_turn(state)
    return True


def check_win(state: GameState) -> Player | None:
    """Победитель, если кто-то выбросил все 15 шашек, иначе ``None``."""
    if state.winner is not None:
        return state.winner
    for player in Player:
        if state.borne_off[player] >= CHECKERS_PER_PLAYER:
            return player
    return None
