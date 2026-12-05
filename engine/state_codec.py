"""Typed internal records, state invariants and Bot/CLI dictionary codecs."""

from collections.abc import Mapping
from dataclasses import MISSING, fields, is_dataclass
from enum import StrEnum
from functools import cache
from types import UnionType
from typing import TypeVar, get_args, get_origin, get_type_hints

from .lifecycle import evaluate_game_end
from .models import (
    Command, EnPassantWindow, Event, Flag, FlagStatus, GameResult, GameState,
    Piece, PieceType, RuleSettings, Side, SideTotals,
)
from .rules import (
    BOARD_SQUARES, FLAG_LIMIT, GROUP_FOR_SQUARE,
    PROMOTION_TYPES, displacement, forward, in_home, new_pieces,
)

FORMAT_VERSION = 4
RULES_VERSION = "1.4"
T = TypeVar("T")


class DataFormatError(ValueError):
    """Input does not represent a supported engine record."""


def _encode(value: object) -> object:
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, tuple):
        return [_encode(item) for item in value]
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: _encode(getattr(value, field.name)) for field in fields(value)}
    return value


def _object(value: object, path: str) -> dict[str, object]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise DataFormatError(f"{path} must be an object.")
    return value


def _array(value: object, path: str) -> list[object]:
    if not isinstance(value, list):
        raise DataFormatError(f"{path} must be an array.")
    return value


def _require_keys(value: dict[str, object], keys: set[str], path: str) -> None:
    if missing := keys - value.keys():
        raise DataFormatError(f"{path} is missing {', '.join(sorted(missing))}.")
    if extra := value.keys() - keys:
        raise DataFormatError(f"{path} has unknown fields {', '.join(sorted(extra))}.")


def _read_value(kind: type, value: object, path: str) -> object:
    if get_origin(kind) is UnionType:
        member, none_type = get_args(kind)
        assert none_type is type(None)
        return None if value is None else _read_value(member, value, path)
    if issubclass(kind, StrEnum):
        if type(value) is str:
            try:
                return kind(value)
            except ValueError:
                pass
        raise DataFormatError(f"{path} has unknown {kind.__name__} value {value!r}.")
    if is_dataclass(kind):
        return _record(kind, value, path)
    if type(value) is not kind:
        raise DataFormatError(f"{path} must have type {kind.__name__}.")
    return value


@cache
def _record_fields(kind: type) -> tuple[dict[str, type], frozenset[str]]:
    return get_type_hints(kind), frozenset(
        field.name for field in fields(kind) if field.default is MISSING and field.default_factory is MISSING
    )


def _check_native(kind: type, value: object, path: str) -> None:
    """Check in-memory records against the same field types used to parse JSON."""
    origin = get_origin(kind)
    if origin is UnionType:
        if value is not None:
            _check_native(get_args(kind)[0], value, path)
        return
    if origin is Mapping:
        if not isinstance(value, Mapping):
            raise DataFormatError(f"{path} must be a mapping.")
        key_type, item_type = get_args(kind)
        for key, item in value.items():
            _check_native(key_type, key, f"{path} key")
            _check_native(item_type, item, f"{path}[{key}]")
        return
    if type(value) is not (origin or kind):
        raise DataFormatError(f"{path} must have type {(origin or kind).__name__}.")
    if origin is tuple:
        item_type = get_args(kind)[0]
        for index, item in enumerate(value):
            _check_native(item_type, item, f"{path}[{index}]")
    elif is_dataclass(kind):
        types, _ = _record_fields(kind)
        for name, member in types.items():
            _check_native(member, getattr(value, name), f"{path}.{name}")


def _record(kind: type[T], value: object, path: str) -> T:
    raw = _object(value, path)
    types, required = _record_fields(kind)
    _require_keys(raw, set(required | (types.keys() & raw.keys())), path)
    return kind(**{key: _read_value(types[key], item, f"{path}.{key}") for key, item in raw.items()})


def _record_array(kind: type[T], value: object, path: str) -> tuple[T, ...]:
    return tuple(_record(kind, item, f"{path}[{index}]") for index, item in enumerate(_array(value, path)))


def command_to_dict(command: Command) -> dict[str, object]:
    """Encode a command as a JSON-ready object."""
    return _object(_encode(command), "command")


def command_from_dict(value: object) -> Command:
    """Parse a command object. Use validate_commands for the position-specific rules."""
    return _record(Command, value, "command")


def event_to_dict(event: Event) -> dict[str, object]:
    """Encode a structured event as a JSON-ready object."""
    return _object(_encode(event), "event")


def event_from_dict(value: object) -> Event:
    """Parse one structured event object."""
    return _record(Event, value, "event")


def _envelope(kind: str) -> dict[str, object]:
    return {"format": f"regal-banners/{kind}", "version": FORMAT_VERSION, "rules_version": RULES_VERSION}


def _read_envelope(value: object, kind: str, fields: set[str]) -> dict[str, object]:
    raw = _object(value, kind)
    for key, expected in _envelope(kind).items():
        if type(raw.get(key)) is not type(expected) or raw.get(key) != expected:
            raise DataFormatError(f"Unsupported {kind}.{key}: {raw.get(key)!r}; expected {expected!r}.")
    _require_keys(raw, fields | _envelope(kind).keys(), kind)
    return raw


def state_to_dict(state: GameState) -> dict[str, object]:
    """Encode every field needed to resume a game or a simulation branch."""
    return {
        **_envelope("state"),
        "turn": state.turn,
        "rules": _encode(state.rules),
        "pieces": _encode(tuple(state.pieces.values())),
        "flags": _encode(tuple(state.flags.values())),
        "score": _encode(state.score),
        "death_count": state.death_count,
        "deaths_by_side": _encode(state.deaths_by_side),
        "next_flag_id": state.next_flag_id,
        "en_passant_windows": _encode(state.en_passant_windows),
        "result": _encode(state.result),
        "flag_clock_offset": state.flag_clock_offset,
        "scored_flag_baseline": state.scored_flag_baseline,
    }


def state_from_dict(value: object) -> GameState:
    """Parse a supported state document and check its board and lifecycle invariants."""
    fields = {
        "turn", "pieces", "flags", "score", "death_count", "deaths_by_side", "next_flag_id",
        "en_passant_windows", "result", "flag_clock_offset", "scored_flag_baseline", "rules",
    }
    raw = _read_envelope(value, "state", fields)
    pieces = _record_array(Piece, raw["pieces"], "state.pieces")
    flags = _record_array(Flag, raw["flags"], "state.flags")
    piece_map = {piece.piece_id: piece for piece in pieces}
    flag_map = {flag.flag_id: flag for flag in flags}
    if len(pieces) != len(piece_map) or len(flags) != len(flag_map):
        raise DataFormatError("Duplicate piece or flag ID.")
    settings = _object(raw["rules"], "state.rules")
    _require_keys(settings, set(_record_fields(RuleSettings)[0]), "state.rules")
    try:
        rules = _record(RuleSettings, settings, "state.rules")
    except ValueError as error:
        raise DataFormatError(str(error)) from error
    state = GameState(
        rules=rules, turn=_integer(raw, "turn"), pieces=piece_map, flags=flag_map,
        score=_record(SideTotals, raw["score"], "state.score"), death_count=_integer(raw, "death_count"),
        deaths_by_side=_record(SideTotals, raw["deaths_by_side"], "state.deaths_by_side"),
        next_flag_id=_integer(raw, "next_flag_id"),
        en_passant_windows=_record_array(EnPassantWindow, raw["en_passant_windows"], "state.en_passant_windows"),
        result=None if raw["result"] is None else GameResult(_read_value(GameResult, raw["result"], "state.result")),
        flag_clock_offset=_integer(raw, "flag_clock_offset"),
        scored_flag_baseline=_integer(raw, "scored_flag_baseline"),
    )
    _check_state(state)
    return state


def _integer(raw: dict[str, object], key: str, prefix: str = "state") -> int:
    value = raw[key]
    if type(value) is not int:
        raise DataFormatError(f"{prefix}.{key} must be an integer.")
    return value


def validate_state(state: GameState) -> None:
    """Validate native snapshots as strictly as incoming typed documents."""
    _check_native(GameState, state, "state")
    _check_state(state)


def _check_state(state: GameState) -> None:
    if type(state.turn) is not int or not 1 <= state.turn <= state.rules.max_turns:
        raise DataFormatError("Turn is outside the supported range.")
    completed = state.turn if state.terminal else state.turn - 1
    if state.flag_clock_offset < 0 or state.flag_clock_offset % 2:
        raise DataFormatError("flag_clock_offset must be a nonnegative even integer.")
    if state.death_count != state.deaths_by_side.white + state.deaths_by_side.black or min(
        state.deaths_by_side.white, state.deaths_by_side.black, state.score.white, state.score.black,
    ) < 0:
        raise DataFormatError("Invalid score or death counts.")
    if state.result is not evaluate_game_end(completed, state.death_count, state.score, state.rules):
        raise DataFormatError("Game result does not match the completed turn, death count, and score.")
    original = new_pieces()
    if state.pieces.keys() != original.keys():
        raise DataFormatError("The original 32 piece IDs must be present.")
    occupied: set[str] = set()
    for piece_id, piece in state.pieces.items():
        initial = original[piece_id]
        if (piece.piece_id != piece_id or piece.owner is not initial.owner or piece.base_type is not initial.base_type
                or piece.initial_square != initial.initial_square):
            raise DataFormatError(f"Piece {piece_id} has an invalid permanent identity.")
        if (piece.max_hp != initial.max_hp or not isinstance(piece.current_type, PieceType)
                or (piece.current_type is not piece.base_type and not (piece.promoted and piece.current_type in PROMOTION_TYPES))):
            raise DataFormatError(f"Piece {piece_id} has invalid attributes.")
        if piece.position is None:
            delay = state.rules.respawn_delay(piece)
            minimum = 1 if state.flag_clock_offset else delay + 1
            if (piece.hp != 0 or piece.available_turn is None
                    or not minimum <= piece.available_turn <= completed + delay
                    or piece.promoted or piece.castling_right or piece.pawn_double_bonus_turn is not None):
                raise DataFormatError(f"Piece {piece_id} has invalid off-board state.")
            continue
        if piece.position not in BOARD_SQUARES or piece.position in occupied:
            raise DataFormatError(f"Piece {piece_id} has an invalid or occupied position.")
        occupied.add(piece.position)
        if (piece.available_turn is not None or not 1 <= piece.hp <= piece.max_hp
                or (piece.current_type is PieceType.PAWN and in_home(piece.position, piece.owner.opponent))):
            raise DataFormatError(f"Piece {piece_id} has invalid on-board state.")
        if piece.castling_right and (not initial.castling_right or piece.has_moved_since_deploy or piece.position != piece.initial_square):
            raise DataFormatError(f"Piece {piece_id} has invalid castling history.")
        bonus = piece.pawn_double_bonus_turn
        if bonus is not None and (piece.current_type is not PieceType.PAWN or bonus % 2 != 1
                                  or not completed < bonus <= completed + 2):
            raise DataFormatError(f"Piece {piece_id} has an invalid pawn bonus turn.")
    _check_flags(state, completed)
    skipped: set[str] = set()
    pawns: set[int] = set()
    for window in state.en_passant_windows:
        piece = state.pieces.get(window.pawn_id)
        if (piece is None or piece.base_type is not PieceType.PAWN or window.valid_on_turn != state.next_turn
                or state.next_turn % 2 or piece.position != window.landing_square
                or window.skipped_square not in BOARD_SQUARES or window.landing_square not in BOARD_SQUARES
                or displacement(window.skipped_square, window.landing_square) != (0, forward(piece.owner))
                or window.skipped_square in skipped or window.pawn_id in pawns):
            raise DataFormatError(f"Invalid en passant window for piece {window.pawn_id}.")
        skipped.add(window.skipped_square)
        pawns.add(window.pawn_id)


def _check_flags(state: GameState, completed: int) -> None:
    if (state.next_flag_id != len(state.flags) + 1 or
            any(not 0 < flag_id < state.next_flag_id for flag_id in state.flags) or
            (state.flags and completed + state.flag_clock_offset < state.rules.first_flag_turn)):
        raise DataFormatError("Invalid flag history or next flag ID.")
    latest: dict[tuple[str, str], Flag] = {}
    active = 0
    ground: set[str] = set()
    carriers: set[int] = set()
    for flag_id, flag in state.flags.items():
        group = GROUP_FOR_SQUARE.get(flag.spawn_square)
        if group is None:
            raise DataFormatError(f"Flag {flag_id} has an invalid spawn square.")
        previous = latest.get(group)
        valid = (flag.flag_id == flag_id and isinstance(flag.status, FlagStatus)
                 and (flag.spawn_square == group[0] if previous is None else
                      previous.status is FlagStatus.SCORED and flag.spawn_square != previous.spawn_square))
        latest[group] = flag
        active += flag.status is not FlagStatus.SCORED
        if flag.status is FlagStatus.GROUND:
            valid = valid and flag.position in BOARD_SQUARES and flag.position not in ground and flag.carrier_id is None
            if flag.position is not None:
                ground.add(flag.position)
        elif flag.status is FlagStatus.CARRIED:
            piece = state.pieces.get(flag.carrier_id) if flag.carrier_id is not None else None
            valid = (valid and flag.position is None and piece is not None and piece.position is not None
                     and piece.piece_id not in carriers and not in_home(piece.position, piece.owner))
            if piece is not None:
                carriers.add(piece.piece_id)
        else:
            valid = valid and flag.position is None and flag.carrier_id is None
        if not valid:
            raise DataFormatError(f"Flag {flag.flag_id} has an invalid position, carrier or spawn square.")
    scored = len(state.flags) - active
    if not 0 <= state.scored_flag_baseline <= scored:
        raise DataFormatError("Invalid scored_flag_baseline for flag history.")
    deliveries = scored - state.scored_flag_baseline
    if active > FLAG_LIMIT or not deliveries <= state.score.white + state.score.black <= deliveries + state.death_count:
        raise DataFormatError("Flag count and score are inconsistent.")
