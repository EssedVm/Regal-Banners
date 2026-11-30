"""Immutable values shared by the engine, callers, and replay code."""

from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Mapping, TypeAlias

Square: TypeAlias = str


class Side(StrEnum):
    """The two sides in turn submission order."""

    WHITE = "WHITE"
    BLACK = "BLACK"

    @property
    def opponent(self) -> "Side":
        return Side.BLACK if self is Side.WHITE else Side.WHITE


class PieceType(StrEnum):
    """Base and current piece types, using board symbols."""

    KING = "K"
    QUEEN = "Q"
    ROOK = "R"
    BISHOP = "B"
    KNIGHT = "N"
    PAWN = "P"


class Action(StrEnum):
    """All command types."""

    MOVE = "MOVE"
    ATTACK = "ATTACK"
    PICK_FLAG = "PICK_FLAG"
    DEPLOY = "DEPLOY"
    CASTLE = "CASTLE"
    PAWN_SWAP = "PAWN_SWAP"


class TurnType(StrEnum):
    MOVE = "MOVE"
    ACTION = "ACTION"


class GameResult(StrEnum):
    WHITE = "WHITE"
    BLACK = "BLACK"
    DRAW = "DRAW"


class FlagStatus(StrEnum):
    GROUND = "GROUND"
    CARRIED = "CARRIED"
    PENDING_RETURN = "PENDING_RETURN"
    SCORED = "SCORED"


@dataclass(frozen=True, slots=True)
class SideTotals:
    """A pair of counters addressable by side."""

    white: int = 0
    black: int = 0

    def __getitem__(self, side: Side) -> int:
        if side is Side.WHITE:
            return self.white
        if side is Side.BLACK:
            return self.black
        raise ValueError(f"Unknown side: {side!r}")


@dataclass(frozen=True, slots=True)
class Piece:
    """Permanent piece identity and the current deployment cycle."""

    piece_id: int
    owner: Side
    base_type: PieceType
    current_type: PieceType
    initial_square: Square
    position: Square | None
    hp: int
    max_hp: int
    available_turn: int | None = None
    has_moved_since_deploy: bool = False
    castling_right: bool = False
    pawn_double_bonus_turn: int | None = None

    @property
    def on_board(self) -> bool:
        return self.position is not None

    @property
    def promoted(self) -> bool:
        return self.base_type is PieceType.PAWN and self.current_type is not PieceType.PAWN


@dataclass(frozen=True, slots=True)
class Flag:
    """Position is stored for ground flags and derived from carriers otherwise."""

    flag_id: int
    spawn_square: Square
    status: FlagStatus
    position: Square | None = None
    carrier_id: int | None = None


@dataclass(frozen=True, slots=True)
class EnPassantWindow:
    pawn_id: int
    skipped_square: Square
    landing_square: Square
    valid_on_turn: int


@dataclass(frozen=True, slots=True)
class Command:
    """One submitted order. CASTLE targets the king destination."""

    piece_id: int
    action: Action
    target: Square | None = None
    promotion: PieceType | None = None


@dataclass(frozen=True, slots=True)
class RuleSettings:
    king_respawn_turns: int = 5
    piece_respawn_turns: int = 10
    max_commands: int = 8
    king_absent_penalty: int = 4
    first_flag_turn: int = 10
    flag_refresh_interval: int = 8
    max_turns: int = 100
    max_deaths: int = 64

    def __post_init__(self) -> None:
        for name in ("king_respawn_turns", "piece_respawn_turns", "max_commands", "flag_refresh_interval", "max_deaths"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"rules.{name} must be a positive integer.")
        if type(self.first_flag_turn) is not int or self.first_flag_turn < 0:
            raise ValueError("rules.first_flag_turn must be a nonnegative integer.")
        if type(self.max_turns) is not int or self.max_turns < 2:
            raise ValueError("rules.max_turns must be an integer of at least 2.")
        if type(self.king_absent_penalty) is not int or not 0 <= self.king_absent_penalty < self.max_commands:
            raise ValueError("rules.king_absent_penalty must be a nonnegative integer below rules.max_commands.")

    def respawn_delay(self, piece: Piece) -> int:
        return self.king_respawn_turns if piece.base_type is PieceType.KING else self.piece_respawn_turns


@dataclass(frozen=True, slots=True)
class GameState:
    """Complete public game snapshot at the start, or terminal end, of a turn."""

    turn: int
    pieces: Mapping[int, Piece]
    flags: Mapping[int, Flag] = field(default_factory=dict)
    score: SideTotals = SideTotals()
    death_count: int = 0
    deaths_by_side: SideTotals = SideTotals()
    next_flag_id: int = 1
    en_passant_windows: tuple[EnPassantWindow, ...] = ()
    result: GameResult | None = None
    flag_clock_offset: int = 0
    inherited_king_points: int = 0
    rules: RuleSettings = RuleSettings()

    def __post_init__(self) -> None:
        object.__setattr__(self, "pieces", MappingProxyType(dict(sorted(self.pieces.items()))))
        object.__setattr__(self, "flags", MappingProxyType(dict(sorted(self.flags.items()))))
        object.__setattr__(self, "en_passant_windows", tuple(sorted(
            self.en_passant_windows, key=lambda window: window.pawn_id
        )))

    @property
    def turn_type(self) -> TurnType:
        return TurnType.MOVE if self.turn % 2 else TurnType.ACTION

    @property
    def terminal(self) -> bool:
        return self.result is not None

    @property
    def next_turn(self) -> int:
        """The next turn number, even when this snapshot ends a game."""
        return self.turn + int(self.terminal)

    @property
    def board(self) -> Mapping[Square, Piece]:
        """Read-only map of occupied squares to pieces."""
        return MappingProxyType({
            piece.position: piece for piece in self.pieces.values() if piece.position is not None
        })

    def flag_position(self, flag_id: int) -> Square | None:
        """Return a flag's board position, including the position of its carrier."""
        flag = self.flags[flag_id]
        return self.pieces[flag.carrier_id].position if flag.carrier_id is not None else flag.position


@dataclass(frozen=True, slots=True)
class Observation:
    """Public board and the requesting side's current submission constraints."""

    state: GameState
    side: Side
    command_limit: int
    required_deployment: Command | None


class ValidationCode(StrEnum):
    GAME_OVER = "GAME_OVER"
    COMMAND_LIMIT = "COMMAND_LIMIT"
    INVALID_COMMAND = "INVALID_COMMAND"
    INVALID_ACTION = "INVALID_ACTION"
    UNKNOWN_PIECE = "UNKNOWN_PIECE"
    WRONG_SIDE = "WRONG_SIDE"
    WRONG_TURN_TYPE = "WRONG_TURN_TYPE"
    INVALID_TARGET = "INVALID_TARGET"
    INVALID_PROMOTION = "INVALID_PROMOTION"
    PIECE_OFF_BOARD = "PIECE_OFF_BOARD"
    DEPLOYMENT_UNAVAILABLE = "DEPLOYMENT_UNAVAILABLE"
    ALREADY_CARRYING = "ALREADY_CARRYING"
    CARRIER_CANNOT_ATTACK = "CARRIER_CANNOT_ATTACK"
    INVALID_CASTLE = "INVALID_CASTLE"
    INVALID_PAWN_SWAP = "INVALID_PAWN_SWAP"
    DOUBLE_STEP_BLOCKED = "DOUBLE_STEP_BLOCKED"
    PIECE_ALREADY_ORDERED = "PIECE_ALREADY_ORDERED"
    DUPLICATE_DESTINATION = "DUPLICATE_DESTINATION"
    REQUIRED_KING_DEPLOYMENT = "REQUIRED_KING_DEPLOYMENT"


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    code: ValidationCode
    message: str
    command_index: int | None = None
    piece_id: int | None = None


@dataclass(frozen=True, slots=True)
class ValidationResult:
    issues: tuple[ValidationIssue, ...] = ()

    @property
    def valid(self) -> bool:
        return not self.issues


class FailureReason(StrEnum):
    PIECE_REMOVED = "PIECE_REMOVED"
    PATH_BLOCKED = "PATH_BLOCKED"
    TARGET_OCCUPIED = "TARGET_OCCUPIED"
    DESTINATION_CONFLICT = "DESTINATION_CONFLICT"
    SWAP_PARTNER_FAILED = "SWAP_PARTNER_FAILED"
    SPECIAL_REQUIREMENTS_CHANGED = "SPECIAL_REQUIREMENTS_CHANGED"
    NO_ENEMY_TARGET = "NO_ENEMY_TARGET"
    NO_GROUND_FLAG = "NO_GROUND_FLAG"
    MULTIPLE_FRIENDLY_CANDIDATES = "MULTIPLE_FRIENDLY_CANDIDATES"
    OCCUPATION_TIE = "OCCUPATION_TIE"
    OCCUPATION_OUTRANKED = "OCCUPATION_OUTRANKED"


class EventType(StrEnum):
    COMMAND_ACCEPTED = "COMMAND_ACCEPTED"
    COMMAND_SUCCEEDED = "COMMAND_SUCCEEDED"
    COMMAND_FAILED = "COMMAND_FAILED"
    PIECE_MOVED = "PIECE_MOVED"
    ATTACK = "ATTACK"
    DAMAGE = "DAMAGE"
    PIECE_REMOVED = "PIECE_REMOVED"
    PIECE_DEPLOYED = "PIECE_DEPLOYED"
    OCCUPIED = "OCCUPIED"
    OCCUPATION_FAILED = "OCCUPATION_FAILED"
    FLAG_PICKED = "FLAG_PICKED"
    FLAG_DROPPED = "FLAG_DROPPED"
    FLAG_SCORED = "FLAG_SCORED"
    FLAG_RETURNED = "FLAG_RETURNED"
    FLAG_SPAWNED = "FLAG_SPAWNED"
    PAWN_PROMOTED = "PAWN_PROMOTED"
    KING_REMOVED = "KING_REMOVED"
    SCORE_CHANGED = "SCORE_CHANGED"
    GAME_ENDED = "GAME_ENDED"


@dataclass(frozen=True, slots=True)
class Event:
    """A typed turn event. Priority identifies the action batch when applicable."""

    kind: EventType
    turn: int
    priority: int | None = None
    side: Side | None = None
    piece_id: int | None = None
    target_piece_id: int | None = None
    flag_id: int | None = None
    origin: Square | None = None
    target: Square | None = None
    command: Command | None = None
    reason: FailureReason | None = None
    amount: int | None = None
    hp_before: int | None = None
    hp_after: int | None = None
    score_after: int | None = None
    available_turn: int | None = None
    piece_type: PieceType | None = None
    flag_status: FlagStatus | None = None
    result: GameResult | None = None
    impact_square: Square | None = None
    target_occupant_id: int | None = None


@dataclass(frozen=True, slots=True)
class CommandResult:
    side: Side
    command: Command
    priority: int
    reason: FailureReason | None = None

    @property
    def success(self) -> bool:
        return self.reason is None


@dataclass(frozen=True, slots=True)
class TurnResult:
    state: GameState
    events: tuple[Event, ...]
    command_results: tuple[CommandResult, ...]

    @property
    def terminal(self) -> bool:
        return self.state.terminal

    @property
    def result(self) -> GameResult | None:
        return self.state.result


class InvalidCommandsError(ValueError):
    """A rejected pair of submissions, with independent validation results."""

    def __init__(self, white: ValidationResult, black: ValidationResult) -> None:
        self.white = white
        self.black = black
        super().__init__(" | ".join(
            f"{side.value}: " + ", ".join(issue.message for issue in result.issues)
            for side, result in ((Side.WHITE, white), (Side.BLACK, black)) if not result.valid
        ))
