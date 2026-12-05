"""Lossless position and order notation, interpreted against the turn-start snapshot."""

import re
from collections.abc import Iterator
from dataclasses import replace
from itertools import batched

from .commands import castle_targets, king_for
from .lifecycle import evaluate_game_end
from .models import (
    Action, Command, EnPassantWindow, Flag, FlagStatus, GameState, PieceType, RuleSettings, Side, SideTotals,
)
from .rules import forward, new_pieces
from .state_codec import DataFormatError, _require_keys, validate_state


_POSITION_KEYS = {
    "completed_turn", "score", "deaths", "scored_flag_baseline", "flag_clock_offset",
    "pieces", "moved", "castling_rights", "double_step_bonus", "en_passant", "flags",
}
_PIECE = re.compile(r"([KQRBNP])([0-9])([a-h][1-8]|[1-9][0-9]*)")
_FLAG = re.compile(r"([c-f][45])(?:G([a-h][1-8])|C([1-9][0-9]*)|(P|S))")
_SYMBOL = {Action.MOVE: "-", Action.ATTACK: "x", Action.PAWN_SWAP: "~"}
_BY_SYMBOL = {symbol: action for action, symbol in _SYMBOL.items()}
_COORDINATE = re.compile(r"([a-h][1-8])(?:([-x~])([a-h][1-8])|(\+))")
_DEPLOY = re.compile(r"#([1-9][0-9]*)@([a-h][1-8])")


def _rows(entries: Iterator[str]) -> str:
    return "\n".join(" ".join(row) for row in batched(entries, 8))


def _flag_token(flag: Flag) -> str:
    match flag.status:
        case FlagStatus.GROUND:
            detail = f"G{flag.position}"
        case FlagStatus.CARRIED:
            detail = f"C{flag.carrier_id}"
        case FlagStatus.PENDING_RETURN:
            detail = "P"
        case FlagStatus.SCORED:
            detail = "S"
    return f"{flag.flag_id}. {flag.spawn_square}{detail}"


def encode_position(state: GameState) -> dict[str, object]:
    """Encode variable attributes; mappings and windows already have canonical ID order."""
    validate_state(state)
    pieces = state.pieces.values()
    return {
        "completed_turn": state.next_turn - 1,
        "score": [state.score.white, state.score.black],
        "deaths": [state.deaths_by_side.white, state.deaths_by_side.black],
        "scored_flag_baseline": state.scored_flag_baseline,
        "flag_clock_offset": state.flag_clock_offset,
        "pieces": _rows(f"{p.piece_id}. {p.current_type}{p.hp}{p.position or p.available_turn}" for p in pieces),
        "moved": [p.piece_id for p in pieces if p.has_moved_since_deploy],
        "castling_rights": [p.piece_id for p in pieces if p.castling_right],
        "double_step_bonus": [p.piece_id for p in pieces if p.pawn_double_bonus_turn is not None],
        "en_passant": [w.pawn_id for w in state.en_passant_windows],
        "flags": _rows(_flag_token(f) for f in state.flags.values()),
    }


def _natural(value: object, field: str) -> int:
    if type(value) is not int or value < 0:
        raise DataFormatError(f"position.{field} requires nonnegative integers.")
    return value


def _number(token: str, field: str) -> int:
    try:
        return int(token)
    except ValueError as error:
        raise DataFormatError(f"Invalid integer in {field}.") from error


def _totals(raw: dict, field: str) -> SideTotals:
    pair = raw[field]
    if not isinstance(pair, list) or len(pair) != 2:
        raise DataFormatError(f"position.{field} requires [white, black].")
    return SideTotals(*(_natural(value, field) for value in pair))


def _ids(raw: dict, field: str) -> set[int]:
    values = raw[field]
    if not isinstance(values, list) or any(type(i) is not int or not 1 <= i <= 32 for i in values):
        raise DataFormatError(f"position.{field} requires piece IDs 1..32.")
    unique = set(values)
    if len(unique) != len(values):
        raise DataFormatError(f"Duplicate piece ID in position.{field}.")
    return unique


def _entries(raw: dict, field: str, syntax: re.Pattern) -> Iterator[tuple[int, re.Match]]:
    value = raw[field]
    if not isinstance(value, str):
        raise DataFormatError(f"position.{field} must be a string.")
    tokens = value.split()
    if len(tokens) % 2:
        raise DataFormatError(f"Incomplete entry in position.{field}: {tokens[-1]!r}")
    seen = set()
    for label, token in batched(tokens, 2):
        if not re.fullmatch(r"[1-9][0-9]*\.", label) or not (match := syntax.fullmatch(token)):
            raise DataFormatError(f"Invalid position.{field} entry {label} {token}")
        identity = _number(label[:-1], f"position.{field}")
        if identity in seen:
            raise DataFormatError(f"Duplicate ID {identity} in position.{field}.")
        seen.add(identity)
        yield identity, match


def decode_position(raw: dict, rules: RuleSettings) -> GameState:
    _require_keys(raw, _POSITION_KEYS, "position")
    completed = _natural(raw["completed_turn"], "completed_turn")
    score, deaths = _totals(raw, "score"), _totals(raw, "deaths")
    total = deaths.white + deaths.black
    result = evaluate_game_end(completed, total, score, rules)
    moved, rights, bonus, windows = (_ids(raw, k) for k in ("moved", "castling_rights", "double_step_bonus", "en_passant"))
    originals = new_pieces()
    pieces = {}
    for i, token in _entries(raw, "pieces", _PIECE):
        if i not in originals:
            raise DataFormatError(f"Unknown piece ID {i}.")
        kind, hp, location = token.groups()
        offboard = location.isdecimal()
        pieces[i] = replace(
            originals[i], current_type=PieceType(kind), hp=int(hp),
            position=None if offboard else location,
            available_turn=_number(location, f"piece {i} available_turn") if offboard else None,
            has_moved_since_deploy=i in moved, castling_right=i in rights,
            pawn_double_bonus_turn=completed + 1 + completed % 2 if i in bonus else None,
        )
    if pieces.keys() != originals.keys():
        raise DataFormatError(f"Missing position.pieces IDs: {sorted(originals.keys() - pieces.keys())}")
    flags = {}
    for i, token in _entries(raw, "flags", _FLAG):
        spawn, ground, carrier, inactive = token.groups()
        if ground:
            flag = Flag(i, spawn, FlagStatus.GROUND, position=ground)
        elif carrier:
            flag = Flag(i, spawn, FlagStatus.CARRIED, carrier_id=_number(carrier, f"flag {i} carrier"))
        else:
            flag = Flag(i, spawn, FlagStatus.SCORED if inactive == "S" else FlagStatus.PENDING_RETURN)
        flags[i] = flag
    en_passant = []
    for i in sorted(windows):
        p = pieces[i]
        if p.position is None:
            raise DataFormatError(f"Off-board piece {i} in position.en_passant.")
        skipped = p.position[0] + str(int(p.position[1]) - forward(p.owner))
        en_passant.append(EnPassantWindow(i, skipped, p.position, completed + 1))
    state = GameState(turn=completed + int(result is None), rules=rules, result=result, pieces=pieces,
                      flags=flags, next_flag_id=len(flags) + 1, en_passant_windows=tuple(en_passant),
                      score=score, death_count=total, deaths_by_side=deaths,
                      scored_flag_baseline=_natural(raw["scored_flag_baseline"], "scored_flag_baseline"),
                      flag_clock_offset=_natural(raw["flag_clock_offset"], "flag_clock_offset"))
    validate_state(state)
    return state


def encode_command(state: GameState, command: Command) -> str:
    piece = state.pieces[command.piece_id]
    match command.action:
        case Action.DEPLOY:
            text = f"#{piece.piece_id}@{command.target}"
        case Action.CASTLE:
            text = "O-O-O" if command.target == castle_targets(piece.owner)[0] else "O-O"
        case Action.PICK_FLAG:
            text = f"{piece.position}+"
        case _:
            text = f"{piece.position}{_SYMBOL[command.action]}{command.target}"
    return text if command.promotion is None else f"{text}={command.promotion}"


def decode_command(state: GameState, side: Side, token: str) -> Command:
    """Decode intent. The resolver validates the two complete submissions together."""
    invalid = f"Invalid {side.value} order at turn {state.turn}: {token!r}"
    raw, separator, suffix = token.partition("=")
    if separator and suffix not in ("Q", "R", "B", "N"):
        raise DataFormatError(invalid)
    promotion = PieceType(suffix) if separator else None
    if raw in ("O-O", "O-O-O"):
        target = castle_targets(side)[0 if raw == "O-O-O" else 1]
        return Command(king_for(state, side).piece_id, Action.CASTLE, target, promotion)
    if match := _DEPLOY.fullmatch(raw):
        return Command(_number(match[1], f"{side.value} deployment at turn {state.turn}"), Action.DEPLOY, match[2], promotion)
    match = _COORDINATE.fullmatch(raw)
    if match is None or (piece := state.board.get(match[1])) is None or piece.owner is not side:
        raise DataFormatError(invalid)
    action = Action.PICK_FLAG if match[4] else _BY_SYMBOL[match[2]]
    return Command(piece.piece_id, action, match[3], promotion)


def decode_orders(state: GameState, side: Side, line: str) -> tuple[Command, ...]:
    if line.strip() == "--":
        return ()
    commands = (decode_command(state, side, token.strip()) for token in line.split(","))
    return tuple(sorted(commands, key=lambda cmd: cmd.piece_id))
