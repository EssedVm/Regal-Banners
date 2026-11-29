"""Public interface for the Regal Banners rules engine."""

from .api import (
    evaluate_game_end, get_command_limit, get_command_placements, get_game_result, get_legal_commands,
    get_observation, get_piece_legal_commands, get_piece_stats, get_required_deployment, new_game, resolve_turn,
    restart_from_position, validate_commands, validate_draft,
)
from .models import (
    Action, Command, CommandResult, EnPassantWindow, Event, EventType, FailureReason, Flag,
    FlagStatus, GameResult, GameState, InvalidCommandsError, Observation, Piece, PieceType,
    RuleSettings, Side, SideTotals, Square, TurnResult, TurnType, ValidationCode, ValidationIssue, ValidationResult,
)
from .rules import DEFAULT_PROMOTION, MAX_DEATHS, PROMOTION_TYPES, PieceStats, between

__all__ = [
    "Action", "Command", "CommandResult", "DEFAULT_PROMOTION", "EnPassantWindow", "Event", "EventType", "FailureReason",
    "Flag", "FlagStatus", "GameResult", "GameState", "InvalidCommandsError", "Observation",
    "MAX_DEATHS", "PROMOTION_TYPES", "Piece", "PieceStats", "PieceType", "RuleSettings", "Side", "SideTotals", "Square",
    "TurnResult", "TurnType", "ValidationCode",
    "ValidationIssue", "ValidationResult", "evaluate_game_end", "get_command_limit", "get_game_result",
    "between", "get_legal_commands", "get_observation", "get_piece_legal_commands", "get_piece_stats", "get_required_deployment",
    "get_command_placements", "new_game", "resolve_turn", "restart_from_position", "validate_commands", "validate_draft",
]
