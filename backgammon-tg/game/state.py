"""Состояние партии в длинные нарды.

Система координат
-----------------
Пункты пронумерованы 1..24.  В ``GameState.points`` белые шашки хранятся
положительными числами, чёрные — отрицательными.  Такая знаковая модель
удобна для проверки занятости пункта, но принципиально не допускает
смешанных пунктов: в длинных нардах шашки не бьются, поэтому пункт,
на котором стоит хотя бы одна шашка соперника, закрыт.

Для игровой логики удобнее «прогресс» — расстояние от головы по
направлению движения:

* белые идут 1 -> 24, прогресс = номер пункта;
* чёрные идут 24 -> 1, прогресс = 25 - номер пункта.

У обоих игроков прогресс 1 — голова, 19..24 — дом, 25 — выброс за доску.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable

CHECKERS_PER_PLAYER = 15
POINTS_COUNT = 24
HEAD_PROGRESS = 1
HOME_START_PROGRESS = 19
OFF_PROGRESS = 25


class Player(str, Enum):
    """Идентификатор игрока. str-наследование удобно для JSON и БД."""

    WHITE = "white"
    BLACK = "black"

    @property
    def opponent(self) -> "Player":
        return Player.BLACK if self is Player.WHITE else Player.WHITE

    @property
    def sign(self) -> int:
        """Знак шашек этого игрока в ``GameState.points``."""
        return 1 if self is Player.WHITE else -1

    @property
    def head_point(self) -> int:
        """Пункт, на котором стоят все 15 шашек в начале партии."""
        return 1 if self is Player.WHITE else 24

    @property
    def home_points(self) -> range:
        """Пункты дома в возрастающем порядке (не по направлению движения)."""
        return range(1, 7) if self is Player.BLACK else range(19, 25)


def progress(player: Player, point: int) -> int:
    """Вернуть прогресс пункта для игрока (1..24)."""
    _validate_point(point)
    return point if player is Player.WHITE else OFF_PROGRESS - point


def point_at_progress(player: Player, value: int) -> int:
    """Обратное преобразование прогресса в номер пункта (1..24)."""
    if not 1 <= value <= POINTS_COUNT:
        raise ValueError(f"Прогресс должен быть в диапазоне 1..24, получено {value}")
    return value if player is Player.WHITE else OFF_PROGRESS - value


def _validate_point(point: int) -> None:
    if not isinstance(point, int) or not 1 <= point <= POINTS_COUNT:
        raise ValueError(f"Номер пункта должен быть целым в диапазоне 1..24, получено {point!r}")


@dataclass(frozen=True, slots=True)
class Move:
    """Один шаг шашкой, соответствующий одному кубику.

    ``to_point is None`` означает выброс.  ``die`` — значение кубика,
    которым сделан именно этот шаг (не сумма двух кубиков).
    """

    player: Player
    from_point: int
    to_point: int | None
    die: int

    def __post_init__(self) -> None:
        _validate_point(self.from_point)
        if self.to_point is not None:
            _validate_point(self.to_point)
        if not 1 <= self.die <= 6:
            raise ValueError(f"Кубик должен быть в диапазоне 1..6, получено {self.die}")

    @property
    def is_bear_off(self) -> bool:
        return self.to_point is None

    def to_dict(self) -> dict[str, object]:
        return {
            "player": self.player.value,
            "from": self.from_point,
            "to": self.to_point,
            "die": self.die,
            "bear_off": self.is_bear_off,
        }


def _initial_points() -> list[int]:
    points = [0] * POINTS_COUNT
    points[0] = CHECKERS_PER_PLAYER
    points[-1] = -CHECKERS_PER_PLAYER
    return points


@dataclass
class GameState:
    """Полное состояние одной партии.

    Класс изменяемый: ``roll_dice`` и ``apply_move`` обновляют его на месте,
    потому что сигнатура ``roll_dice(state) -> tuple[int, int]`` не позволяет
    вернуть новое состояние.  Для снимка/истории используйте ``clone()``.
    """

    points: list[int] = field(default_factory=_initial_points)
    turn: Player = Player.WHITE
    dice: tuple[int, int] | None = None
    rolled: bool = False
    remaining_dice: tuple[int, ...] = ()
    head_moves_this_turn: int = 0
    moves_this_turn: int = 0
    turn_number: int = 1
    # Исключение для первого хода второго игрока при дубле 3-3/4-4/6-6.
    black_first_turn: bool = True
    borne_off: dict[Player, int] = field(
        default_factory=lambda: {Player.WHITE: 0, Player.BLACK: 0}
    )
    winner: Player | None = None

    def __post_init__(self) -> None:
        if len(self.points) != POINTS_COUNT:
            raise ValueError(f"Ожидалось 24 пункта, получено {len(self.points)}")
        for value in self.points:
            if not isinstance(value, int):
                raise ValueError("Количество шашек в пункте должно быть целым")
        if not isinstance(self.turn, Player):
            self.turn = Player(self.turn)
        if self.winner is not None and not isinstance(self.winner, Player):
            self.winner = Player(self.winner)

        # Нормализуем кубики: состояние могут собрать вручную из JSON/тестов.
        self.remaining_dice = tuple(int(value) for value in self.remaining_dice)
        if self.dice is not None:
            if len(self.dice) != 2 or any(not 1 <= value <= 6 for value in self.dice):
                raise ValueError(f"Ожидались два кубика 1..6, получено {self.dice!r}")
            self.dice = (int(self.dice[0]), int(self.dice[1]))
            if self.rolled and not self.remaining_dice:
                self.remaining_dice = (
                    (self.dice[0],) * 4 if self.dice[0] == self.dice[1] else self.dice
                )
        if any(not 1 <= value <= 6 for value in self.remaining_dice):
            raise ValueError(f"Некорректные оставшиеся кубики: {self.remaining_dice!r}")

        # Ключи словаря могут прийти строками из БД/JSON — нормализуем.
        self.borne_off = {
            Player.WHITE: int(self.borne_off.get(Player.WHITE, self.borne_off.get("white", 0))),
            Player.BLACK: int(self.borne_off.get(Player.BLACK, self.borne_off.get("black", 0))),
        }
        for player in Player:
            if not 0 <= self.borne_off[player] <= CHECKERS_PER_PLAYER:
                raise ValueError(f"Некорректное число выброшенных шашек: {self.borne_off[player]}")

        self._validate_checker_count()

        if self.winner is None:
            for player in Player:
                if self.borne_off[player] >= CHECKERS_PER_PLAYER:
                    self._finish_with_winner(player)

    def _validate_checker_count(self) -> None:
        for player in Player:
            on_board = sum(
                count if (player is Player.WHITE and count > 0)
                else -count if (player is Player.BLACK and count < 0)
                else 0
                for count in self.points
            )
            if on_board + self.borne_off[player] != CHECKERS_PER_PLAYER:
                raise ValueError(
                    f"У {player.value} должно быть 15 шашек (на доске + выброшено), "
                    f"получено {on_board} + {self.borne_off[player]}"
                )

    def _finish_with_winner(self, player: Player) -> None:
        self.winner = player
        self.rolled = False
        self.remaining_dice = ()

    @classmethod
    def initial(cls) -> "GameState":
        """Новая партия: 15 белых на пункте 1, 15 чёрных на пункте 24."""
        return cls()

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "GameState":
        """Восстановить состояние из ``to_dict()`` (БД/WebSocket)."""
        raw_dice = data.get("dice")
        raw_winner = data.get("winner")
        raw_borne = data.get("borne_off") or {}
        return cls(
            points=[int(value) for value in data["points"]],  # type: ignore[index]
            turn=Player(str(data.get("turn", Player.WHITE.value))),
            dice=(
                (int(raw_dice[0]), int(raw_dice[1]))  # type: ignore[index]
                if raw_dice
                else None
            ),
            rolled=bool(data.get("rolled", False)),
            remaining_dice=tuple(int(value) for value in data.get("remaining_dice", [])),  # type: ignore[arg-type]
            head_moves_this_turn=int(data.get("head_moves_this_turn", 0)),
            moves_this_turn=int(data.get("moves_this_turn", 0)),
            turn_number=int(data.get("turn_number", 1)),
            black_first_turn=bool(data.get("black_first_turn", True)),
            borne_off={
                Player.WHITE: int(
                    raw_borne.get(Player.WHITE, raw_borne.get("white", 0))  # type: ignore[union-attr]
                ),
                Player.BLACK: int(
                    raw_borne.get(Player.BLACK, raw_borne.get("black", 0))  # type: ignore[union-attr]
                ),
            },
            winner=Player(str(raw_winner)) if raw_winner else None,
        )

    @classmethod
    def from_checkers(
        cls,
        white: Iterable[int],
        black: Iterable[int],
        *,
        turn: Player = Player.WHITE,
        black_first_turn: bool = True,
        turn_number: int = 1,
    ) -> "GameState":
        """Собрать состояние из списков пунктов (удобно для тестов).

        Недостающие до 15 шашки считаются выброшенными.  Если у игрока
        выброшены все 15, он объявляется победителем.
        """
        white_points = list(white)
        black_points = list(black)
        if len(white_points) > CHECKERS_PER_PLAYER or len(black_points) > CHECKERS_PER_PLAYER:
            raise ValueError("У игрока не может быть больше 15 шашек")
        points = [0] * POINTS_COUNT
        for point in white_points:
            _validate_point(point)
            if points[point - 1] < 0:
                raise ValueError(f"Пункт {point} занят чёрной шашкой — смешанный пункт невозможен")
            points[point - 1] += 1
        for point in black_points:
            _validate_point(point)
            if points[point - 1] > 0:
                raise ValueError(f"Пункт {point} занят белой шашкой — смешанный пункт невозможен")
            points[point - 1] -= 1
        state = cls(
            points=points,
            turn=Player(turn),
            black_first_turn=black_first_turn,
            turn_number=turn_number,
            borne_off={
                Player.WHITE: CHECKERS_PER_PLAYER - len(white_points),
                Player.BLACK: CHECKERS_PER_PLAYER - len(black_points),
            },
        )
        return state

    def clone(self) -> "GameState":
        """Глубокая копия состояния (доска + все счётчики)."""
        return GameState(
            points=self.points.copy(),
            turn=self.turn,
            dice=self.dice,
            rolled=self.rolled,
            remaining_dice=self.remaining_dice,
            head_moves_this_turn=self.head_moves_this_turn,
            moves_this_turn=self.moves_this_turn,
            turn_number=self.turn_number,
            black_first_turn=self.black_first_turn,
            borne_off=dict(self.borne_off),
            winner=self.winner,
        )

    def copy(self) -> "GameState":
        """Псевдоним ``clone`` для снимков состояния в WebSocket-слое."""
        return self.clone()

    def count_at(self, point: int, player: Player | None = None) -> int:
        """Количество шашек в пункте (всех или указанного игрока)."""
        _validate_point(point)
        value = self.points[point - 1]
        if player is Player.WHITE:
            return max(value, 0)
        if player is Player.BLACK:
            return max(-value, 0)
        return abs(value)

    def head_count(self, player: Player) -> int:
        return self.count_at(player.head_point, player)

    def own_on_board(self, player: Player) -> int:
        return sum(self.count_at(point, player) for point in range(1, POINTS_COUNT + 1))

    def all_checkers_home(self, player: Player) -> bool:
        """Все оставшиеся шашки игрока находятся в его доме."""
        for point in range(1, POINTS_COUNT + 1):
            if self.count_at(point, player) and progress(player, point) < HOME_START_PROGRESS:
                return False
        return True

    def set_roll(self, dice: tuple[int, int]) -> None:
        """Зафиксировать бросок без ГСЧ (для тестов/воспроизведения)."""
        if self.winner is not None:
            raise ValueError("Партия уже завершена")
        if len(dice) != 2 or any(not 1 <= value <= 6 for value in dice):
            raise ValueError(f"Ожидались два кубика 1..6, получено {dice!r}")
        self.dice = (int(dice[0]), int(dice[1]))
        self.rolled = True
        if self.dice[0] == self.dice[1]:
            self.remaining_dice = (self.dice[0],) * 4
        else:
            self.remaining_dice = self.dice
        self.head_moves_this_turn = 0
        self.moves_this_turn = 0

    def to_dict(self) -> dict[str, object]:
        """Сериализуемое представление для WebSocket/API."""
        return {
            "points": self.points.copy(),
            "turn": self.turn.value,
            "dice": list(self.dice) if self.dice else None,
            "rolled": self.rolled,
            "remaining_dice": list(self.remaining_dice),
            "head_moves_this_turn": self.head_moves_this_turn,
            "moves_this_turn": self.moves_this_turn,
            "turn_number": self.turn_number,
            "black_first_turn": self.black_first_turn,
            "borne_off": {player.value: self.borne_off[player] for player in Player},
            "winner": self.winner.value if self.winner else None,
        }
