"""Ядро игры в длинные нарды (без сети и Telegram)."""

from .rules import (
    DiceAlreadyRolled,
    GameOver,
    IllegalMove,
    RulesError,
    apply_move,
    check_win,
    get_legal_moves,
    pass_turn_if_no_moves,
    roll_dice,
)
from .state import GameState, Move, Player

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
