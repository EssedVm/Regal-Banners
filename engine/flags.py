"""Flag location transitions and deterministic return and refresh order."""

from collections.abc import Mapping
from dataclasses import replace

from .models import Flag, FlagStatus, Piece, Square
from .rules import CENTER_SQUARES, FIRST_FLAG_TURN, FLAG_LIMIT, FLAG_REFRESH_INTERVAL, SECONDARY_CENTER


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
                  pieces: Mapping[int, Piece]) -> tuple[Flag, ...]:
    if turn < FIRST_FLAG_TURN or (turn - FIRST_FLAG_TURN) % FLAG_REFRESH_INTERVAL:
        return ()
    reserved = {flag.spawn_square for flag in flags.values() if flag.status is not FlagStatus.SCORED}
    blocked = blocked_flag_squares(flags, pieces) | reserved
    eligible = (square for square in CENTER_SQUARES if square not in blocked
                and (turn != FIRST_FLAG_TURN or square in SECONDARY_CENTER))
    return tuple(
        Flag(next_flag_id + offset, square, FlagStatus.GROUND, square)
        for offset, square in enumerate(eligible) if offset < FLAG_LIMIT - len(reserved)
    )
