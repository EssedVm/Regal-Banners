"""Piece lifecycle transitions and end-of-turn game result."""

from dataclasses import replace

from .models import FlagStatus, GameResult, GameState, Piece, PieceType, RuleSettings, SideTotals, Square
from .rules import DEFAULT_PROMOTION, PIECE_STATS, PROMOTION_HEAL


def moved_piece(piece: Piece, target: Square) -> Piece:
    return replace(piece, position=target, has_moved_since_deploy=True, castling_right=False)


def removed_piece(piece: Piece, available_turn: int) -> Piece:
    return replace(piece, position=None, hp=0, current_type=piece.base_type,
                   max_hp=PIECE_STATS[piece.base_type].hp, available_turn=available_turn,
                   castling_right=False, pawn_double_bonus_turn=None)


def deployed_piece(piece: Piece, target: Square) -> Piece:
    hp = PIECE_STATS[piece.base_type].hp
    return replace(piece, position=target, hp=hp, max_hp=hp, current_type=piece.base_type,
                   available_turn=None, has_moved_since_deploy=False, castling_right=False,
                   pawn_double_bonus_turn=None)


def promoted_piece(piece: Piece, requested: PieceType | None) -> Piece:
    maximum = PIECE_STATS[PieceType.PAWN].hp
    return replace(piece, current_type=requested or DEFAULT_PROMOTION, max_hp=maximum,
                   hp=min(piece.hp + PROMOTION_HEAL, maximum), pawn_double_bonus_turn=None)


def restart_from_position(state: GameState) -> GameState:
    """Start a new game with the position and relative clocks of a checkpoint."""
    next_turn = state.next_turn
    turn = 1 if next_turn % 2 else 2
    shift = next_turn - turn
    pieces = {
        piece.piece_id: replace(
            piece,
            available_turn=None if piece.available_turn is None else max(1, piece.available_turn - shift),
            pawn_double_bonus_turn=(None if piece.pawn_double_bonus_turn is None
                                    else piece.pawn_double_bonus_turn - shift),
        )
        for piece in state.pieces.values()
    }
    scored = sum(flag.status is FlagStatus.SCORED for flag in state.flags.values())
    return replace(
        state, turn=turn, pieces=pieces, death_count=0, deaths_by_side=SideTotals(), result=None,
        flag_clock_offset=state.flag_clock_offset + shift,
        inherited_king_points=state.score.white + state.score.black - scored,
        en_passant_windows=tuple(replace(window, valid_on_turn=turn)
                                 for window in state.en_passant_windows if window.valid_on_turn == next_turn),
    )


def evaluate_game_end(completed_turn: int, death_count: int, score: SideTotals,
                      rules: RuleSettings = RuleSettings()) -> GameResult | None:
    """Compare scores after a completed turn if either end threshold was reached."""
    if completed_turn < rules.max_turns and death_count < rules.max_deaths:
        return None
    if score.white == score.black:
        return GameResult.DRAW
    return GameResult.WHITE if score.white > score.black else GameResult.BLACK
