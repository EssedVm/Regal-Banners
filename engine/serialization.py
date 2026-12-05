"""Immutable runtime replays and the unified TOML disk interface."""

import re
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass, field, fields
from pathlib import Path
from tempfile import NamedTemporaryFile

from .api import new_game, resolve_turn
from .models import Command, Event, GameState, InvalidCommandsError, RuleSettings, Side, TurnResult
from .state_codec import (
    FORMAT_VERSION, RULES_VERSION, DataFormatError, _check_native, _require_keys, _object,
    command_from_dict, command_to_dict, event_from_dict, event_to_dict, state_from_dict,
    state_to_dict, validate_state,
)
from .notation import decode_orders, decode_position, encode_command, encode_position
from .integrity import history_hash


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

    def __post_init__(self) -> None:
        replay = self.replay
        validate_state(replay.initial_state)
        if replay.final_state is not replay.initial_state:
            validate_state(replay.final_state)
        _check_native(tuple[RecordedTurn, ...], replay.turns, "replay.turns")
        results = verify_replay(replay)
        object.__setattr__(self, "results", results)

    @classmethod
    def from_orders(cls, start: GameState, orders: str) -> "VerifiedReplay":
        """Build trusted history only by validating its start and executing each submission."""
        validate_state(start)
        state = start
        turns = []
        results = []
        lines = orders.strip().splitlines()
        if len(lines) % 2:
            raise DataFormatError("replay.orders: missing black orders line.")
        for white_line, black_line in zip(lines[::2], lines[1::2], strict=True):
            match = re.fullmatch(r"([0-9]+)\.\s+(.+)", white_line.strip())
            if state.terminal or match is None or match[1].lstrip("0") != str(state.turn):
                raise DataFormatError(f"Unexpected orders at turn {state.turn}: {white_line!r}")
            white = decode_orders(state, Side.WHITE, match[2])
            black = decode_orders(state, Side.BLACK, black_line)
            try:
                result = resolve_turn(state, white, black)
            except InvalidCommandsError as error:
                raise DataFormatError(f"Invalid orders at turn {state.turn} ({white_line} / {black_line}): {error}") from error
            turns.append(RecordedTurn(state.turn, white, black, result.events))
            results.append(result)
            state = result.state
        validate_state(state)
        verified = object.__new__(cls)
        object.__setattr__(verified, "replay", Replay(start, tuple(turns), state))
        object.__setattr__(verified, "results", tuple(results))
        return verified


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
    state = replay.initial_state
    results = []
    for recorded in replay.turns:
        if recorded.turn != state.turn or state.terminal:
            raise ReplayMismatchError(f"Unexpected recorded turn {recorded.turn}; current turn is {state.turn}.")
        try:
            result = resolve_turn(state, recorded.white_commands, recorded.black_commands)
        except InvalidCommandsError as error:
            raise ReplayMismatchError(f"Invalid commands at turn {state.turn}: {error}") from error
        if result.events != recorded.events:
            raise ReplayMismatchError(f"Events differ at turn {state.turn}.")
        state = result.state
        results.append(result)
    if state != replay.final_state:
        raise ReplayMismatchError("The replay's final state differs from the recorded final state.")
    return tuple(results)


def _string_field(key: str, value: str) -> str:
    # The notation alphabet contains no quotes, backslashes or TOML delimiters.
    return f"{key} = '''\n{value}\n'''" if value else f'{key} = ""'


def _document(verified: VerifiedReplay) -> str:
    replay = verified.replay
    start = replay.initial_state
    lines = ['format = "regal-banners"', f'rules_version = "{RULES_VERSION}"', "", "[rules]"]
    for field in fields(start.rules):
        lines.append(f"{field.name} = {getattr(start.rules, field.name)}")
    lines.extend(("", "[position]"))
    for key, value in encode_position(start).items():
        if isinstance(value, str):
            lines.append(_string_field(key, value))
        elif isinstance(value, list):
            lines.append(f"{key} = [{', '.join(map(str, value))}]")
        else:
            lines.append(f"{key} = {value}")
    before = start
    orders = []
    for turn, result in zip(replay.turns, verified.results, strict=True):
        for prefix, commands in ((f"{turn.turn}. ", turn.white_commands), ("   ", turn.black_commands)):
            ordered = sorted(commands, key=lambda item: item.piece_id)
            orders.append(prefix + (", ".join(encode_command(before, c) for c in ordered) or "--"))
        before = result.state
    lines.extend(("", "[replay]", _string_field("orders", "\n".join(orders)), "", "[integrity]",
                  f'history_hash = "{history_hash(start, verified.results)}"', ""))
    return "\n".join(lines)


def save_replay(replay: Replay, path: str | Path) -> None:
    data = _document(VerifiedReplay(replay))
    target = Path(path)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=target.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
        temporary.replace(target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def save_state(state: GameState, path: str | Path) -> None:
    save_replay(new_replay(state), path)


def load_verified_recording(path: str | Path) -> VerifiedReplay:
    try:
        source = Path(path).read_text(encoding="utf-8")
    except UnicodeError as error:
        raise DataFormatError(f"Invalid UTF-8 in {path}: {error}") from error
    if source.lstrip().startswith("{"):
        raise DataFormatError("Legacy JSON saves are unsupported. Expected a TOML recording.")
    try:
        raw = tomllib.loads(source)
    except ValueError as error:
        raise DataFormatError(f"Invalid UTF-8 TOML in {path}: {error}") from error
    required = {"format", "rules_version", "rules", "position", "replay"}
    _require_keys(raw, required | ({"integrity"} & raw.keys()), "recording")
    if raw["format"] != "regal-banners":
        raise DataFormatError(f"Unsupported recording format: {raw['format']!r}.")
    if raw["rules_version"] != RULES_VERSION:
        raise DataFormatError(f"Unsupported recording rules_version: {raw['rules_version']!r}.")
    settings = _object(raw["rules"], "rules")
    _require_keys(settings, {f.name for f in fields(RuleSettings)}, "rules")
    try:
        rules = RuleSettings(**settings)
    except ValueError as error:
        raise DataFormatError(str(error)) from error
    position = decode_position(_object(raw["position"], "position"), rules)
    replay = _object(raw["replay"], "replay")
    _require_keys(replay, {"orders"}, "replay")
    if not isinstance(replay["orders"], str):
        raise DataFormatError("replay.orders must be a string.")
    integrity = _object(raw.get("integrity", {}), "integrity")
    _require_keys(integrity, {"history_hash"} & integrity.keys(), "integrity")
    expected = integrity.get("history_hash")
    if "history_hash" in integrity and (not isinstance(expected, str) or not re.fullmatch("[0-9a-f]{64}", expected)):
        raise DataFormatError("integrity.history_hash requires 64 lowercase hexadecimal characters.")
    verified = VerifiedReplay.from_orders(position, replay["orders"])
    if expected is not None and expected != history_hash(position, verified.results):
        raise ReplayMismatchError("integrity.history_hash differs from the reconstructed history.")
    return verified


def load_replay(path: str | Path) -> Replay:
    return load_verified_recording(path).replay


def load_state(path: str | Path) -> GameState:
    return load_replay(path).final_state
