from dataclasses import replace

import pytest

from engine import (
    Action, Command, FlagStatus, Side, SideTotals, ValidationCode, get_command_placements,
    new_game, resolve_turn, restart_from_position, validate_commands, validate_draft,
)
from engine.models import EventType
from engine.serialization import (
    DataFormatError, new_replay, record_turn, replay_from_dict, replay_game, replay_to_dict,
    state_from_dict, state_to_dict,
)


def test_draft_only_defers_required_king_and_placements_include_partner(position, order, piece_id):
    start = position(11, {"e8": "e8", "e2": "e2"}, available={"e1": 11})
    draft = (order("e2", Action.MOVE, "e3"),)
    assert validate_draft(start, Side.WHITE, draft).valid
    assert [issue.code for issue in validate_commands(start, Side.WHITE, draft).issues] == [
        ValidationCode.REQUIRED_KING_DEPLOYMENT
    ]
    assert not validate_draft(start, Side.WHITE, (*draft, *draft)).valid
    castle = order("e1", Action.CASTLE, "g1")
    start = position(1, {"e1": "e1", "h1": "h1", "e8": "e8"})
    assert get_command_placements(start, castle) == ((piece_id("e1"), "g1"), (piece_id("h1"), "f1"))


def test_restart_preserves_first_flag_attempt_and_period():
    original = new_game()
    while original.turn < 8:
        original = resolve_turn(original, (), ()).state
    start = restart_from_position(original)
    assert start.turn == 2
    spawned = []
    for _ in range(13):
        after = resolve_turn(start, (), ())
        if new_flags := [event.target for event in after.events if event.kind is EventType.FLAG_SPAWNED]:
            spawned.append((start.turn, new_flags))
        start = after.state
    assert spawned == [(4, ["c4", "c5", "f4", "f5"])]


def test_restart_after_score_migrates_clocks_and_retains_compatible_replay(order, piece_id):
    by_turn = {
        1: (order("c2", Action.MOVE, "c4"),), 12: (order("c2", Action.PICK_FLAG),),
        13: (order("c2", Action.MOVE, "c3"),), 15: (order("c2", Action.MOVE, "c2"),),
        17: (order("d2", Action.MOVE, "d4"),), 20: (order("d2", Action.PICK_FLAG),),
        21: (order("d2", Action.MOVE, "d3"),), 23: (order("d2", Action.MOVE, "d2"),),
        25: (order("e2", Action.MOVE, "e4"),),
    }
    state = new_game()
    while state.turn < 26:
        state = resolve_turn(state, by_turn.get(state.turn, ()), ()).state
    pieces = dict(state.pieces)
    for coord, available in (("e8", 30), ("g1", 20)):
        key = piece_id(coord)
        pieces[key] = replace(pieces[key], position=None, hp=0, castling_right=False, available_turn=available)
    pieces[piece_id("c2")] = replace(pieces[piece_id("c2")], pawn_double_bonus_turn=27)
    source = replace(state, pieces=pieces, death_count=2, deaths_by_side=SideTotals(1, 1), score=SideTotals(3))
    assert state_from_dict(state_to_dict(source)) == source
    restarted = restart_from_position(source)
    assert restarted.turn == 2
    assert restarted.flags == source.flags and restarted.next_flag_id == source.next_flag_id
    assert any(flag.status is FlagStatus.SCORED for flag in restarted.flags.values())
    assert restarted.score == source.score and restarted.death_count == 0
    assert restarted.pieces[piece_id("e8")].available_turn == 6
    assert restarted.pieces[piece_id("g1")].available_turn <= restarted.turn
    assert restarted.en_passant_windows[0].valid_on_turn == 2
    assert restarted.pieces[piece_id("c2")].pawn_double_bonus_turn == 3
    assert state_from_dict(state_to_dict(restarted)) == restarted
    replay, result = record_turn(new_replay(restarted), (), ())
    assert [event.target for event in result.events if event.kind is EventType.FLAG_SPAWNED] == ["c4"]
    assert replay_game(replay_from_dict(replay_to_dict(replay))) == result.state


def test_restart_terminal_snapshot_uses_next_turn():
    state = new_game()
    while not state.terminal:
        state = resolve_turn(state, (), ()).state
    restarted = restart_from_position(state)
    assert (state.turn, state.next_turn, restarted.turn, restarted.flag_clock_offset) == (100, 101, 1, 100)
    assert not restarted.terminal and restarted.flags == state.flags
    assert state_from_dict(state_to_dict(restarted)) == restarted


@pytest.mark.parametrize(("version", "rules"), [(1, "1.1"), (2, "1.2")])
def test_reject_pre_grouped_flag_recordings(version, rules):
    document = replay_to_dict(new_replay())
    for item in (document, document["initial_state"], document["final_state"]):
        item.update(version=version, rules_version=rules)
    with pytest.raises(DataFormatError, match="Unsupported replay.version"):
        replay_from_dict(document)
    with pytest.raises(DataFormatError, match="Unsupported state.version"):
        state_from_dict(document["final_state"])
