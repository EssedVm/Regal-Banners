"""Board geometry and fixed parameters from the rules."""

from dataclasses import dataclass
from types import MappingProxyType

from .models import Piece, PieceType, RuleSettings, Side, Square

FILES = "abcdefgh"
RANKS = "12345678"
SQUARES = tuple(file + rank for file in FILES for rank in RANKS)
BOARD_SQUARES = frozenset(SQUARES)
BACK_RANK = (
    PieceType.ROOK, PieceType.KNIGHT, PieceType.BISHOP, PieceType.QUEEN,
    PieceType.KING, PieceType.BISHOP, PieceType.KNIGHT, PieceType.ROOK,
)
DEFAULT_PROMOTION = PieceType.QUEEN
PROMOTION_TYPES = (DEFAULT_PROMOTION, PieceType.ROOK, PieceType.BISHOP, PieceType.KNIGHT)
PROMOTION_HEAL = 3
# Defaults retained for callers that import the standard game's constants.
_DEFAULT_RULES = RuleSettings()
MAX_TURNS = _DEFAULT_RULES.max_turns
MAX_DEATHS = _DEFAULT_RULES.max_deaths
DEPLOY_PRIORITY = -2
CASTLE_PRIORITY = 2
PAWN_SWAP_PRIORITY = 1
# Each pair starts with the secondary square, the first birthplace for its group.
FLAG_GROUPS = (("c4", "d4"), ("f4", "e4"), ("c5", "d5"), ("f5", "e5"))
GROUP_FOR_SQUARE = MappingProxyType({square: pair for pair in FLAG_GROUPS for square in pair})
FIRST_FLAG_TURN = _DEFAULT_RULES.first_flag_turn
FLAG_REFRESH_INTERVAL = _DEFAULT_RULES.flag_refresh_interval
FLAG_LIMIT = len(FLAG_GROUPS)
SCORE_PER_FLAG = 1
SCORE_PER_KING = 1


@dataclass(frozen=True, slots=True)
class PieceStats:
    hp: int
    damage: int
    priority: int


PIECE_STATS = MappingProxyType({
    PieceType.KING: PieceStats(1, 4, 3),
    PieceType.QUEEN: PieceStats(3, 1, -1),
    PieceType.ROOK: PieceStats(3, 1, 0),
    PieceType.BISHOP: PieceStats(3, 1, 0),
    PieceType.KNIGHT: PieceStats(3, 1, 2),
    PieceType.PAWN: PieceStats(4, 2, 1),
})
PRIORITIES = (*sorted({stats.priority for stats in PIECE_STATS.values()}, reverse=True),
              DEPLOY_PRIORITY)


def back_rank(side: Side) -> str:
    return "1" if side is Side.WHITE else "8"


def pawn_rank(side: Side) -> str:
    return "2" if side is Side.WHITE else "7"


def in_home(square: Square, side: Side) -> bool:
    return square[1] in (back_rank(side), pawn_rank(side))


def forward(side: Side) -> int:
    return 1 if side is Side.WHITE else -1


def new_pieces() -> dict[int, Piece]:
    pieces: dict[int, Piece] = {}
    for side in Side:
        for rank, lineup in ((back_rank(side), BACK_RANK), (pawn_rank(side), (PieceType.PAWN,) * 8)):
            for file, piece_type in zip(FILES, lineup, strict=True):
                piece_id = len(pieces) + 1
                square = file + rank
                hp = PIECE_STATS[piece_type].hp
                pieces[piece_id] = Piece(
                    piece_id, side, piece_type, piece_type, square, square, hp, hp,
                    castling_right=piece_type in (PieceType.KING, PieceType.ROOK),
                )
    return pieces


def displacement(origin: Square, target: Square) -> tuple[int, int]:
    return ord(target[0]) - ord(origin[0]), int(target[1]) - int(origin[1])


def move_geometry(piece: Piece, origin: Square, target: Square, carrying: bool, turn: int) -> bool:
    dx, dy = displacement(origin, target)
    if piece.current_type is PieceType.PAWN:
        step = forward(piece.owner)
        if dx != 0:
            return False
        if carrying:
            return dy == -step
        if dy == step:
            return True
        initial_double = origin[1] == pawn_rank(piece.owner) and not piece.has_moved_since_deploy
        return dy == 2 * step and (initial_double or piece.pawn_double_bonus_turn == turn)
    if carrying and piece.current_type is not PieceType.KNIGHT and max(abs(dx), abs(dy)) > 1:
        return False
    return geometry(piece.current_type, dx, dy)


def attack_geometry(piece: Piece, origin: Square, target: Square) -> bool:
    dx, dy = displacement(origin, target)
    piece_type = piece.current_type
    if piece_type is PieceType.PAWN:
        return abs(dx) == 1 and dy == forward(piece.owner)
    if piece_type is PieceType.ROOK:
        piece_type = PieceType.BISHOP
    elif piece_type is PieceType.BISHOP:
        piece_type = PieceType.ROOK
    return geometry(piece_type, dx, dy)


def geometry(piece_type: PieceType, dx: int, dy: int) -> bool:
    horizontal, vertical = abs(dx), abs(dy)
    distance = max(horizontal, vertical)
    if distance == 0:
        return False
    if piece_type is PieceType.KING:
        return distance == 1
    if piece_type is PieceType.KNIGHT:
        return (horizontal, vertical) in ((1, 2), (2, 1))
    orthogonal = horizontal == 0 or vertical == 0
    diagonal = horizontal == vertical
    if piece_type is PieceType.ROOK:
        return orthogonal
    if piece_type is PieceType.BISHOP:
        return diagonal
    return orthogonal or diagonal  # Queen


def between(origin: Square, target: Square) -> tuple[Square, ...]:
    """Intermediate squares on a straight ray. Jumps have no intermediate squares."""
    dx, dy = displacement(origin, target)
    if dx and dy and abs(dx) != abs(dy):
        return ()
    sx, sy = (dx > 0) - (dx < 0), (dy > 0) - (dy < 0)
    return tuple(chr(ord(origin[0]) + sx * step) + str(int(origin[1]) + sy * step)
                 for step in range(1, max(abs(dx), abs(dy))))


def deployment_squares(piece: Piece) -> tuple[Square, ...]:
    if piece.base_type is PieceType.PAWN:
        return tuple(file + pawn_rank(piece.owner) for file in FILES)
    return (piece.initial_square,)


def deployment_available(piece: Piece, turn: int) -> bool:
    return piece.position is None and piece.available_turn is not None and piece.available_turn <= turn
