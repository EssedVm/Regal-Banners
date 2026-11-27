"""Versioned JSON snapshots and verified replay for the public engine API."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import MISSING, InitVar, dataclass, field, fields, is_dataclass, replace
from enum import StrEnum
from functools import cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import UnionType
from typing import TypeVar, get_args, get_origin, get_type_hints

from .api import new_game, resolve_turn
from .lifecycle import evaluate_game_end
from .models import (
    Command, EnPassantWindow, Event, Flag, FlagStatus, GameResult, GameState,
    InvalidCommandsError, Piece, PieceType, Side, SideTotals, TurnResult,
)
from .rules import (
    BOARD_SQUARES, CENTER_SQUARES, DEPLOY_DELAY, FIRST_FLAG_TURN, FLAG_LIMIT, MAX_TURNS,
    PROMOTION_TYPES, displacement, forward, in_home, new_pieces,
)

FORMAT_VERSION = 2
RULES_VERSION = "1.2"
LEGACY_HEADER = (1, "1.1")
T = TypeVar("T")


class DataFormatError(ValueError):
    """A JSON document does not represent a supported engine record."""


class ReplayMismatchError(ValueError):
    """Recorded commands, events, or final state disagree with re-execution."""


@dataclass(frozen=True, slots=True)
class RecordedTurn:
    turn: int
    white_commands: tuple[Command, ...]
    black_commands: tuple[Command, ...]
    events: tuple[Event, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "white_commands", tuple(self.white_commands))
        object.__setattr__(self, "black_commands", tuple(self.black_commands))
        object.__setattr__(self, "events", tuple(self.events))


@dataclass(frozen=True, slots=True)
class Replay:
    """Starting snapshot, locked orders, events, and expected final snapshot."""

    initial_state: GameState
    turns: tuple[RecordedTurn, ...]
    final_state: GameState

    def __post_init__(self) -> None:
        object.__setattr__(self, "turns", tuple(self.turns))


@dataclass(frozen=True, slots=True)
class VerifiedReplay:
    """A recording with validated endpoints and its reconstructed turn results."""

    replay: Replay
    results: tuple[TurnResult, ...] = field(init=False)
    _legacy: InitVar[bool] = field(default=False, kw_only=True)

    def __post_init__(self, _legacy: bool) -> None:
        replay = self.replay
        _check_native(GameState, replay.initial_state, "replay.initial_state")
        _check_state(replay.initial_state)
        if replay.final_state is not replay.initial_state:
            _check_native(GameState, replay.final_state, "replay.final_state")
            _check_state(replay.final_state)
        _check_native(tuple[RecordedTurn, ...], replay.turns, "replay.turns")
        results = _verify_replay(replay, legacy=_legacy)
        if _legacy:
            turns = tuple(replace(turn, events=result.events)
                          for turn, result in zip(replay.turns, results, strict=True))
            object.__setattr__(self, "replay", replace(replay, turns=turns))
        object.__setattr__(self, "results", results)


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
    legacy = type(raw.get("version")) is int and (raw["version"], raw.get("rules_version")) == LEGACY_HEADER
    for key, expected in _envelope(kind).items():
        if legacy and key in ("version", "rules_version"):
            continue
        if type(raw.get(key)) is not type(expected) or raw.get(key) != expected:
            raise DataFormatError(f"Unsupported {kind}.{key}: {raw.get(key)!r}; expected {expected!r}.")
    _require_keys(raw, fields | _envelope(kind).keys(), kind)
    return raw


def state_to_dict(state: GameState) -> dict[str, object]:
    """Encode every field needed to resume a game or a simulation branch."""
    return {
        **_envelope("state"),
        "turn": state.turn,
        "pieces": _encode(tuple(state.pieces.values())),
        "flags": _encode(tuple(state.flags.values())),
        "score": _encode(state.score),
        "death_count": state.death_count,
        "deaths_by_side": _encode(state.deaths_by_side),
        "next_flag_id": state.next_flag_id,
        "en_passant_windows": _encode(state.en_passant_windows),
        "result": _encode(state.result),
        "flag_clock_offset": state.flag_clock_offset,
        "inherited_king_points": state.inherited_king_points,
    }


def state_from_dict(value: object) -> GameState:
    """Parse a supported state document and check its board and lifecycle invariants."""
    fields = {
        "turn", "pieces", "flags", "score", "death_count", "deaths_by_side", "next_flag_id",
        "en_passant_windows", "result",
    }
    legacy = _object(value, "state").get("version") == 1
    if not legacy:
        fields |= {"flag_clock_offset", "inherited_king_points"}
    raw = _read_envelope(value, "state", fields)
    pieces = _record_array(Piece, raw["pieces"], "state.pieces")
    flags = _record_array(Flag, raw["flags"], "state.flags")
    piece_map = {piece.piece_id: piece for piece in pieces}
    flag_map = {flag.flag_id: flag for flag in flags}
    if len(pieces) != len(piece_map) or len(flags) != len(flag_map):
        raise DataFormatError("Duplicate piece or flag ID.")
    state = GameState(
        turn=_integer(raw, "turn"), pieces=piece_map, flags=flag_map,
        score=_record(SideTotals, raw["score"], "state.score"), death_count=_integer(raw, "death_count"),
        deaths_by_side=_record(SideTotals, raw["deaths_by_side"], "state.deaths_by_side"),
        next_flag_id=_integer(raw, "next_flag_id"),
        en_passant_windows=_record_array(EnPassantWindow, raw["en_passant_windows"], "state.en_passant_windows"),
        result=None if raw["result"] is None else GameResult(_read_value(GameResult, raw["result"], "state.result")),
        flag_clock_offset=0 if legacy else _integer(raw, "flag_clock_offset"),
        inherited_king_points=0 if legacy else _integer(raw, "inherited_king_points"),
    )
    _check_state(state)
    return state


def _integer(raw: dict[str, object], key: str, prefix: str = "state") -> int:
    value = raw[key]
    if type(value) is not int:
        raise DataFormatError(f"{prefix}.{key} must be an integer.")
    return value


def _check_state(state: GameState) -> None:
    if type(state.turn) is not int or not 1 <= state.turn <= MAX_TURNS:
        raise DataFormatError("Turn is outside the supported range.")
    completed = state.turn if state.terminal else state.turn - 1
    if (state.flag_clock_offset < 0 or state.flag_clock_offset % 2 or state.inherited_king_points < 0
            or (state.inherited_king_points and not state.flag_clock_offset)):
        raise DataFormatError("Invalid inherited game clocks or score.")
    if state.death_count != state.deaths_by_side.white + state.deaths_by_side.black or min(
        state.deaths_by_side.white, state.deaths_by_side.black, state.score.white, state.score.black,
    ) < 0:
        raise DataFormatError("Invalid score or death counts.")
    if state.result is not evaluate_game_end(completed, state.death_count, state.score):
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
            minimum = 1 if state.flag_clock_offset else DEPLOY_DELAY + 1
            if (piece.hp != 0 or piece.available_turn is None
                    or not minimum <= piece.available_turn <= completed + DEPLOY_DELAY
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
        if (piece is None or piece.base_type is not PieceType.PAWN or window.valid_on_turn != state.turn
                or state.turn % 2 or state.terminal or piece.position != window.landing_square
                or window.skipped_square not in BOARD_SQUARES or window.landing_square not in BOARD_SQUARES
                or displacement(window.skipped_square, window.landing_square) != (0, forward(piece.owner))
                or window.skipped_square in skipped or window.pawn_id in pawns):
            raise DataFormatError(f"Invalid en passant window for piece {window.pawn_id}.")
        skipped.add(window.skipped_square)
        pawns.add(window.pawn_id)


def _check_flags(state: GameState, completed: int) -> None:
    if (state.next_flag_id != len(state.flags) + 1 or
            any(not 0 < flag_id < state.next_flag_id for flag_id in state.flags) or
            (state.flags and completed + state.flag_clock_offset < FIRST_FLAG_TURN)):
        raise DataFormatError("Invalid flag history or next flag ID.")
    reserved: set[str] = set()
    ground: set[str] = set()
    carriers: set[int] = set()
    for flag_id, flag in state.flags.items():
        valid = flag.flag_id == flag_id and isinstance(flag.status, FlagStatus) and flag.spawn_square in CENTER_SQUARES
        if flag.status is not FlagStatus.SCORED:
            valid = valid and flag.spawn_square not in reserved
            reserved.add(flag.spawn_square)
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
    scored = len(state.flags) - len(reserved)
    baseline = scored + state.inherited_king_points
    if len(reserved) > FLAG_LIMIT or not baseline <= state.score.white + state.score.black <= baseline + state.death_count:
        raise DataFormatError("Flag count and score are inconsistent.")


def new_replay(initial_state: GameState | None = None) -> Replay:
    """Start a recording at the standard opening or a supplied checkpoint."""
    state = initial_state if initial_state is not None else new_game()
    return Replay(state, (), state)


def record_turn(
    replay: Replay, white_commands: Sequence[Command], black_commands: Sequence[Command],
) -> tuple[Replay, TurnResult]:
    """Resolve a turn and return the extended immutable recording and the turn result."""
    result = resolve_turn(replay.final_state, white_commands, black_commands)
    accepted = sorted(result.command_results, key=lambda item: item.command.piece_id)
    recorded = RecordedTurn(
        replay.final_state.turn,
        tuple(item.command for item in accepted if item.side is Side.WHITE),
        tuple(item.command for item in accepted if item.side is Side.BLACK),
        result.events,
    )
    return Replay(replay.initial_state, (*replay.turns, recorded), result.state), result


def replay_game(replay: Replay) -> GameState:
    """Re-execute the orders and verify every event and the complete final state."""
    verify_replay(replay)
    return replay.final_state


def verify_replay(replay: Replay) -> tuple[TurnResult, ...]:
    """Verify a recording and return the reconstructed snapshots and results."""
    return _verify_replay(replay, legacy=False)


def _verify_replay(replay: Replay, *, legacy: bool) -> tuple[TurnResult, ...]:
    state = replay.initial_state
    results = []
    for recorded in replay.turns:
        if recorded.turn != state.turn or state.terminal:
            raise ReplayMismatchError(f"Unexpected recorded turn {recorded.turn}; current turn is {state.turn}.")
        try:
            result = resolve_turn(state, recorded.white_commands, recorded.black_commands)
        except InvalidCommandsError as error:
            raise ReplayMismatchError(f"Invalid commands at turn {state.turn}: {error}") from error
        events = result.events
        if legacy:
            events = tuple(replace(event, impact_square=None, target_occupant_id=None)
                           if event.impact_square is not None else event for event in events)
        if events != recorded.events:
            raise ReplayMismatchError(f"Events differ at turn {state.turn}.")
        state = result.state
        results.append(result)
    if state != replay.final_state:
        raise ReplayMismatchError("The replay's final state differs from the recorded final state.")
    return tuple(results)


def replay_to_dict(replay: Replay) -> dict[str, object]:
    """Encode the starting state, both sides' commands, events, and final state."""
    return {**_envelope("replay"), "initial_state": state_to_dict(replay.initial_state),
            "turns": _encode(replay.turns), "final_state": state_to_dict(replay.final_state)}


def replay_from_dict(value: object) -> Replay:
    """Parse a replay document, verifying and upgrading legacy event metadata."""
    replay, legacy = _parse_replay(value)
    return VerifiedReplay(replay, _legacy=True).replay if legacy else replay


def _parse_replay(value: object) -> tuple[Replay, bool]:
    raw = _read_envelope(value, "replay", {"initial_state", "turns", "final_state"})
    legacy = raw["version"] == 1
    header = (raw["version"], raw["rules_version"])
    for name in ("initial_state", "final_state"):
        snapshot = _object(raw[name], name)
        if (snapshot.get("version"), snapshot.get("rules_version")) != header:
            raise DataFormatError(f"Replay and {name} have different version headers.")
    turns: list[RecordedTurn] = []
    for index, item in enumerate(_array(raw["turns"], "replay.turns")):
        path = f"replay.turns[{index}]"
        row = _object(item, path)
        _require_keys(row, {"turn", "white_commands", "black_commands", "events"}, path)
        turns.append(RecordedTurn(
            _integer(row, "turn", path), _record_array(Command, row["white_commands"], f"{path}.white_commands"),
            _record_array(Command, row["black_commands"], f"{path}.black_commands"),
            _record_array(Event, row["events"], f"{path}.events"),
        ))
    return Replay(state_from_dict(raw["initial_state"]), tuple(turns), state_from_dict(raw["final_state"])), legacy


def _read_file(path: str | Path) -> object:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise DataFormatError(f"Invalid UTF-8 JSON in {path}: {error}") from error


def _write_file(path: str | Path, data: dict[str, object]) -> None:
    target = Path(path)
    name: str | None = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as stream:
            name = stream.name
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        Path(name).replace(target)
    finally:
        if name is not None:
            Path(name).unlink(missing_ok=True)


def save_state(state: GameState, path: str | Path) -> None:
    """Save a UTF-8 JSON snapshot, replacing the destination after the write succeeds."""
    _write_file(path, state_to_dict(state))


def load_state(path: str | Path) -> GameState:
    """Load a saved game snapshot from a UTF-8 JSON file."""
    return state_from_dict(_read_file(path))


def save_replay(replay: Replay, path: str | Path) -> None:
    """Save a full game recording as UTF-8 JSON."""
    _write_file(path, replay_to_dict(replay))


def load_replay(path: str | Path) -> Replay:
    """Load a replay recording from a UTF-8 JSON file."""
    return replay_from_dict(_read_file(path))


def load_recording(path: str | Path) -> Replay:
    """Read either a position or a replay based on its engine envelope."""
    replay, legacy = _read_recording(path)
    return VerifiedReplay(replay, _legacy=True).replay if legacy else replay


def load_verified_recording(path: str | Path) -> VerifiedReplay:
    """Read a position or a replay and reconstruct its results in one pass."""
    replay, legacy = _read_recording(path)
    return VerifiedReplay(replay, _legacy=legacy)


def _read_recording(path: str | Path) -> tuple[Replay, bool]:
    raw = _object(_read_file(path), "recording")
    if raw.get("format") == "regal-banners/state":
        return new_replay(state_from_dict(raw)), False
    if raw.get("format") == "regal-banners/replay":
        return _parse_replay(raw)
    raise DataFormatError(f"Unknown recording format: {raw.get('format')!r}.")
