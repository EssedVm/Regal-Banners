"""Flag location transitions and deterministic return and refresh order."""

from collections.abc import Mapping
from dataclasses import replace

from .models import Flag, FlagStatus, Piece, RuleSettings, Square
from .rules import FLAG_GROUPS, GROUP_FOR_SQUARE


def ground_flags(flags: Mapping[int, Flag]) -> dict[Square, Flag]:
    return {flag.position: flag for flag in flags.values()
            if flag.status is FlagStatus.GROUND and flag.position is not None}


def carried_flags(flags: Mapping[int, Flag]) -> dict[int, Flag]:
    return {flag.carrier_id: flag for flag in flags.values()
            if flag.status is FlagStatus.CARRIED and flag.carrier_id is not None}


def pickup(flag: Flag, carrier_id: int) -> Flag:
    return replace(flag, status=FlagStatus.CARRIED, position=None, carrier_id=carrier_id)


def drop(flag: Flag, square: Square, existing: Mapping[Square, Flag]) -> Flag:
    if square in existing:
        return replace(flag, status=FlagStatus.PENDING_RETURN, carrier_id=None, position=None)
    return replace(flag, status=FlagStatus.GROUND, carrier_id=None, position=square)


def score_flag(flag: Flag) -> Flag:
    return replace(flag, status=FlagStatus.SCORED, position=None, carrier_id=None)


def blocked_flag_squares(flags: Mapping[int, Flag], pieces: Mapping[int, Piece]) -> set[Square]:
    return set(ground_flags(flags)) | {
        position for piece_id in carried_flags(flags) if (position := pieces[piece_id].position) is not None
    }


def pending_returns(flags: Mapping[int, Flag], pieces: Mapping[int, Piece]) -> tuple[Flag, ...]:
    blocked = blocked_flag_squares(flags, pieces)
    returns: list[Flag] = []
    for flag in sorted(flags.values(), key=lambda item: item.flag_id):
        if flag.status is FlagStatus.PENDING_RETURN and flag.spawn_square not in blocked:
            returns.append(replace(flag, status=FlagStatus.GROUND, position=flag.spawn_square))
            blocked.add(flag.spawn_square)
    return tuple(returns)


def spawned_flags(turn: int, next_flag_id: int, flags: Mapping[int, Flag],
                  pieces: Mapping[int, Piece], rules: RuleSettings) -> tuple[Flag, ...]:
    since_first = turn - rules.first_flag_turn
    if since_first < 0 or since_first % rules.flag_refresh_interval:
        return ()
    latest: dict[tuple[Square, Square], Flag] = {}
    for flag in flags.values():
        group = GROUP_FOR_SQUARE[flag.spawn_square]
        if group not in latest or flag.flag_id > latest[group].flag_id:
            latest[group] = flag
    blocked = blocked_flag_squares(flags, pieces)
    eligible = []
    for group in FLAG_GROUPS:
        previous = latest.get(group)
        if previous is not None and previous.status is not FlagStatus.SCORED:
            continue
        secondary, primary = group
        square = primary if previous is not None and previous.spawn_square == secondary else secondary
        if square not in blocked:
            eligible.append(square)
    return tuple(Flag(next_flag_id + i, square, FlagStatus.GROUND, square)
                 for i, square in enumerate(sorted(eligible)))
