from dataclasses import replace

import pytest

from engine import (
    Action, Command, FlagStatus, Side, SideTotals, ValidationCode, get_command_placements,
    new_game, resolve_turn, restart_from_position, validate_commands, validate_draft,
)
from engine.models import EventType
from engine.serialization import (
    ReplayMismatchError, new_replay, record_turn, replay_from_dict, replay_game, replay_to_dict,
    state_from_dict, state_to_dict, verify_replay,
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
    assert spawned == [(4, ["c4", "c5", "f4", "f5"]), (12, ["d4", "d5", "e4", "e5"])]


def test_restart_after_score_migrates_clocks_and_retains_compatible_replay(order, piece_id):
    by_turn = {
        1: (order("c2", Action.MOVE, "c4"),), 12: (order("c2", Action.PICK_FLAG),),
        13: (order("c2", Action.MOVE, "c3"),), 15: (order("c2", Action.MOVE, "c2"),),
        17: (order("c2", Action.MOVE, "c4"),), 20: (order("c2", Action.PICK_FLAG),),
        21: (order("c2", Action.MOVE, "c3"),), 23: (order("c2", Action.MOVE, "c2"),),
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


def legacy(data):
    groups = [data, data["initial_state"], data["final_state"]]
    for item in groups:
        item.update(version=1, rules_version="1.1")
        item.pop("flag_clock_offset", None)
        item.pop("inherited_king_points", None)
    for turn in data["turns"]:
        for event in turn["events"]:
            event.pop("impact_square")
            event.pop("target_occupant_id")
    return data


def test_legacy_replay_checks_results_before_upgrading_event_metadata(order, piece_id):
    replay, _ = record_turn(new_replay(), (), ())
    replay, result = record_turn(replay, (order("c1", Action.ATTACK, "c5"),), ())
    attack = next(event for event in result.events if event.kind is EventType.ATTACK)
    assert attack.target == "c5" and attack.impact_square == "c2" and attack.target_occupant_id == piece_id("c2")
    doc = legacy(replay_to_dict(replay))
    converted = replay_from_dict(doc)
    assert converted == replay
    assert verify_replay(converted)[1] == result
    assert state_from_dict(doc["final_state"]) == result.state

    first_turn = doc["turns"][0]
    first_turn["white_commands"] = [
        {"piece_id": piece_id("b1"), "action": "MOVE", "target": "c3"},
        {"piece_id": piece_id("c2"), "action": "MOVE", "target": "c3"},
    ]
    with pytest.raises(ReplayMismatchError, match="Invalid commands at turn 1"):
        replay_from_dict(doc)
