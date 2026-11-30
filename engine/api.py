"""Rules engine entry points for GUI, bot, and developer tools."""

from .commands import (
    get_command_limit, get_command_placements, get_legal_commands, get_piece_legal_commands,
    get_required_deployment, validate_commands, validate_draft,
)
from .flags import spawned_flags
from .lifecycle import evaluate_game_end, restart_from_position
from .models import GameResult, GameState, Observation, PieceType, RuleSettings, Side
from .resolver import resolve_turn
from .rules import PIECE_STATS, PieceStats, new_pieces

__all__ = [
    "evaluate_game_end", "get_command_limit", "get_game_result", "get_legal_commands",
    "get_observation", "get_piece_legal_commands", "get_piece_stats", "get_required_deployment", "new_game",
    "get_command_placements", "resolve_turn", "restart_from_position", "validate_commands", "validate_draft",
]


def new_game(rules: RuleSettings = RuleSettings()) -> GameState:
    """Create the standard starting state, with turn one ready for submission."""
    pieces = new_pieces()
    opening_flags = spawned_flags(0, 1, {}, pieces, rules)
    return GameState(1, pieces, {flag.flag_id: flag for flag in opening_flags},
                     next_flag_id=1 + len(opening_flags), rules=rules)


def get_observation(state: GameState, side: Side) -> Observation:
    """Return all public game information and the requesting side's constraints."""
    return Observation(state, side, get_command_limit(state, side), get_required_deployment(state, side))


def get_game_result(state: GameState) -> GameResult | None:
    """Return the result of a finished game, or None during play."""
    return state.result


def get_piece_stats(piece_type: PieceType) -> PieceStats:
    """Return the published base statistics for a kind of piece."""
    return PIECE_STATS[piece_type]
