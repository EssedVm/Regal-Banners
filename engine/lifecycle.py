"""Piece lifecycle transitions and end-of-turn game result."""

from dataclasses import replace

from .models import GameResult, Piece, PieceType, SideTotals, Square
from .rules import DEPLOY_DELAY, MAX_DEATHS, MAX_TURNS, PIECE_STATS, PROMOTION_HEAL


def moved_piece(piece: Piece, target: Square) -> Piece:
    return replace(piece, position=target, has_moved_since_deploy=True, castling_right=False)


def removed_piece(piece: Piece, turn: int) -> Piece:
    return replace(piece, position=None, hp=0, current_type=piece.base_type,
                   max_hp=PIECE_STATS[piece.base_type].hp, available_turn=turn + DEPLOY_DELAY,
                   castling_right=False, pawn_double_bonus_turn=None)


def deployed_piece(piece: Piece, target: Square) -> Piece:
    hp = PIECE_STATS[piece.base_type].hp
    return replace(piece, position=target, hp=hp, max_hp=hp, current_type=piece.base_type,
                   available_turn=None, has_moved_since_deploy=False, castling_right=False,
                   pawn_double_bonus_turn=None)


def promoted_piece(piece: Piece, requested: PieceType | None) -> Piece:
    maximum = PIECE_STATS[PieceType.PAWN].hp
    return replace(piece, current_type=requested or PieceType.QUEEN, max_hp=maximum,
                   hp=min(piece.hp + PROMOTION_HEAL, maximum), pawn_double_bonus_turn=None)


def evaluate_game_end(completed_turn: int, death_count: int, score: SideTotals) -> GameResult | None:
    """Compare scores after a completed turn if either end threshold was reached."""
    if completed_turn < MAX_TURNS and death_count < MAX_DEATHS:
        return None
    if score.white == score.black:
        return GameResult.DRAW
    return GameResult.WHITE if score.white > score.black else GameResult.BLACK
