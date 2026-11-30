import json
from dataclasses import replace

import pytest

from engine import Action as A, EventType as E, GameResult as G, RuleSettings, Side, SideTotals, get_command_limit, new_game, restart_from_position
from engine.cli import main
from engine.serialization import (
    FORMAT_VERSION, DataFormatError, ReplayMismatchError, command_from_dict, command_to_dict, event_from_dict, event_to_dict,
    load_replay, load_state, new_replay, record_turn, replay_from_dict, replay_game, replay_to_dict,
    save_replay, save_state, state_from_dict, state_to_dict,
)


def test_state_command_and_event_round_trips_preserve_transient_data(tmp_path, order):
    replay = new_replay()
    command = order("e2", A.MOVE, "e4")
    assert command_from_dict(json.loads(json.dumps(command_to_dict(command)))) == command
    replay, result = record_turn(replay, [command], [])
    assert result.state.en_passant_windows
    path = tmp_path / "对局.json"
    save_state(result.state, path)
    assert load_state(path) == result.state
    for event in result.events:
        assert event_from_dict(json.loads(json.dumps(event_to_dict(event)))) == event
    save_state(replay.initial_state, path)
    assert load_state(path) == new_game()
    assert sorted(child.name for child in tmp_path.iterdir()) == [path.name]


def test_full_recording_from_opening_to_terminal_and_tampering(tmp_path, order):
    replay = new_replay()
    first_white = [order("e2", A.MOVE, "e4"), order("b1", A.MOVE, "c3")]
    replay, _ = record_turn(replay, first_white, [order("d7", A.MOVE, "d5")])
    assert replay.turns[0].white_commands == tuple(reversed(first_white))
    replay, _ = record_turn(replay, [order("e2", A.ATTACK, "d5")], [order("d7", A.ATTACK, "e4")])
    while not replay.final_state.terminal:
        replay, _ = record_turn(replay, [], [])
    path = tmp_path / "replay.json"
    save_replay(replay, path)
    loaded = load_replay(path)
    assert loaded == replay and len(loaded.turns) == 100
    assert replay_game(loaded) == loaded.final_state and loaded.final_state.result is G.DRAW
    assert loaded.turns[-1].events[-1].kind is E.GAME_ENDED
    changed = replace(loaded.turns[0], events=loaded.turns[0].events[:-1])
    with pytest.raises(ReplayMismatchError, match="Events differ at turn 1"):
        replay_game(replace(loaded, turns=(changed, *loaded.turns[1:])))
    with pytest.raises(ReplayMismatchError, match="final state differs"):
        replay_game(replace(loaded, final_state=loaded.initial_state))
    changed = replace(loaded.turns[0], turn=2)
    with pytest.raises(ReplayMismatchError, match="Unexpected recorded turn 2"):
        replay_game(replace(loaded, turns=(changed, *loaded.turns[1:])))


@pytest.mark.parametrize(("edit", "message"), [
    (lambda doc: doc.update(version=FORMAT_VERSION + 1), r"Unsupported state.version"),
    (lambda doc: doc["rules"].update(king_respawn_turns=0), "positive integer"),
    (lambda doc: doc["rules"].update(king_absent_penalty=8), "below rules.max_commands"),
    (lambda doc: doc["rules"].pop("max_commands"), "missing max_commands"),
    (lambda doc: doc["rules"].pop("first_flag_turn"), "missing first_flag_turn"),
    (lambda doc: doc.update(turn=True), r"turn must be an integer"),
    (lambda doc: doc.update(death_count=1), "Invalid score or death counts"),
    (lambda doc: doc["pieces"][1].update(position="a1"), "invalid or occupied position"),
    (lambda doc: doc["pieces"][1].update(hp=30), "invalid on-board state"),
    (lambda doc: doc["pieces"].append(doc["pieces"][0]), "Duplicate piece or flag ID"),
    (lambda doc: doc["pieces"][1].update(owner="PURPLE"), "unknown Side value"),
])
def test_state_decoder_rejects_malformed_documents(edit, message):
    data = state_to_dict(new_game())
    edit(data)
    with pytest.raises(DataFormatError, match=message):
        state_from_dict(data)


def test_invalid_json_and_replay_versions_are_reported(tmp_path):
    path = tmp_path / "state.json"
    path.write_text('{"turn": }', encoding="utf-8")
    with pytest.raises(DataFormatError, match="Invalid UTF-8 JSON"):
        load_state(path)
    with pytest.raises(DataFormatError, match="unknown Action"):
        command_from_dict({"piece_id": 1, "action": "REST"})
    replay = replay_to_dict(new_replay())
    replay["rules_version"] = "1.0"
    with pytest.raises(DataFormatError, match=r"Unsupported replay.rules_version"):
        replay_from_dict(replay)


def test_cli_new_legal_turn_show_and_replay(tmp_path, capsys, order):
    snapshot, next_state, recording = (str(tmp_path / name) for name in ("start.json", "next.json", "replay.json"))
    assert main(["new", "--save", snapshot]) == 0
    assert "Turn 1" in capsys.readouterr().out
    command = order("e2", A.MOVE, "e4")
    assert main(["legal", "white", "--state", snapshot, "--piece", str(command.piece_id)]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["command_limit"] == 8 and command_to_dict(command) in output["commands"]
    white = tmp_path / "white.json"
    white.write_text(json.dumps([command_to_dict(command)]), encoding="utf-8")
    assert main(["turn", snapshot, "--white", f"@{white}", "--black", "[]", "--save", next_state, "--record", recording]) == 0
    assert '"kind": "PIECE_MOVED"' in capsys.readouterr().out
    assert main(["show", next_state]) == 0 and "Turn 2" in capsys.readouterr().out
    assert main(["turn", next_state, "--white", "[]", "--black", "[]", "--save", next_state, "--record", recording]) == 0
    capsys.readouterr()
    assert main(["replay", recording]) == 0 and "Verified 2 turns." in capsys.readouterr().out
    assert load_state(next_state) == load_replay(recording).final_state


def test_custom_rules_survive_casualties_saves_replay_and_restart(tmp_path, order):
    rules = RuleSettings(king_respawn_turns=2, piece_respawn_turns=17, max_commands=6, king_absent_penalty=5)
    start = new_game(rules)
    pieces = dict(start.pieces)
    for origin, target in (("e1", "e4"), ("e8", "e5"), ("b2", "b4"), ("b8", "c5")):
        piece = start.board[origin]
        pieces[piece.piece_id] = replace(piece, position=target, castling_right=False,
                                         hp=2 if origin == "b8" else piece.hp)
    start = replace(start, turn=14, pieces=pieces)
    replay, result = record_turn(new_replay(start), [order("e1", A.ATTACK, "e5"), order("b2", A.ATTACK, "c5")], [])
    after = result.state
    assert get_command_limit(after, Side.WHITE) == 6 and get_command_limit(after, Side.BLACK) == 1
    assert after.pieces[start.board["e5"].piece_id].available_turn == 16
    assert after.pieces[start.board["c5"].piece_id].available_turn == 31
    path = tmp_path / "checkpoint.json"
    save_state(after, path)
    assert load_state(path) == after
    save_replay(replay, path)
    assert replay_game(load_replay(path)) == after
    assert restart_from_position(after).rules == rules


@pytest.mark.parametrize(("birthplaces", "statuses"), [
    (["d4"], ["GROUND"]),
    (["c4", "d4"], ["GROUND", "GROUND"]),
    (["c4", "c4"], ["SCORED", "GROUND"]),
])
def test_snapshot_rejects_impossible_group_history(birthplaces, statuses):
    data = state_to_dict(new_game())
    data.update(turn=27, next_flag_id=len(statuses) + 1)
    data["flags"] = [
        dict(flag_id=i, spawn_square=square, status=status, carrier_id=None,
             position=square if status == "GROUND" else None)
        for i, (square, status) in enumerate(zip(birthplaces, statuses, strict=True), 1)
    ]
    data["score"]["white"] = statuses.count("SCORED")
    with pytest.raises(DataFormatError, match="spawn square"):
        state_from_dict(data)


@pytest.mark.parametrize("first", [0, 1])
def test_custom_flag_clock_through_delivery_and_restart(first, order):
    state = new_game(RuleSettings(first_flag_turn=first, flag_refresh_interval=3))
    assert len(state.flags) == (4 if first == 0 else 0)
    assert state_from_dict(state_to_dict(state)) == state
    commands = {1: [order("c2", A.MOVE, "c4")], 2: [order("c2", A.PICK_FLAG)],
                3: [order("c2", A.MOVE, "c3")], 5: [order("c2", A.MOVE, "c2")]}
    replay = new_replay(state)
    for turn in range(1, 6):
        replay, result = record_turn(replay, commands.get(turn, []), [])
        births = [e.target for e in result.events if e.kind is E.FLAG_SPAWNED]
        assert births == (["c4", "c5", "f4", "f5"] if turn == first else [])
    assert replay.final_state.score.white == 1
    branch = new_replay(restart_from_position(state_from_dict(state_to_dict(replay.final_state))))
    for turn in range(6, 8):
        replay, original = record_turn(replay, [], [])
        branch, restarted = record_turn(branch, [], [])
        for result in (original, restarted):
            births = [e.target for e in result.events if e.kind is E.FLAG_SPAWNED]
            assert births == (["d4"] if turn == 6 + first else [])
    assert replay_game(replay_from_dict(replay_to_dict(branch))) == branch.final_state


def test_odd_final_turn_preserves_double_step_and_can_restart(order):
    replay = new_replay(new_game(RuleSettings(max_turns=3, first_flag_turn=4)))
    for commands in ([], [], [order("e2", A.MOVE, "e4")]):
        replay, _ = record_turn(replay, commands, [])
    after = replay_game(replay_from_dict(replay_to_dict(replay)))
    assert after.turn == 3 and after.result is G.DRAW and not after.flags
    assert after.en_passant_windows[0].valid_on_turn == 4
    restarted = restart_from_position(after)
    assert restarted.turn == 2 and restarted.en_passant_windows[0].valid_on_turn == 2
    branch, _ = record_turn(new_replay(restarted), [], [])
    assert len(branch.final_state.flags) == 4 and not branch.final_state.terminal
    assert replay_game(replay_from_dict(replay_to_dict(branch))) == branch.final_state


def test_custom_limits_can_exceed_standard_game():
    rules = RuleSettings(max_turns=102, max_deaths=68)
    state = replace(new_game(rules), turn=100, death_count=65, deaths_by_side=SideTotals(33, 32))
    replay = new_replay(state)
    for turn in range(100, 103):
        replay, result = record_turn(replay, [], [])
        assert result.state.terminal == (turn == 102)
        assert state_from_dict(state_to_dict(result.state)) == result.state


def test_departure_limit_allows_simultaneous_deaths_and_final_flag_refresh(order):
    state = new_game(RuleSettings(max_deaths=1, first_flag_turn=2))
    pieces = dict(state.pieces)
    for origin, square in (("e1", "e4"), ("e8", "e5")):
        king = state.board[origin]
        pieces[king.piece_id] = replace(king, position=square, castling_right=False)
    replay = new_replay(replace(state, pieces=pieces, turn=2))
    replay, result = record_turn(replay, [order("e1", A.ATTACK, "e5")], [order("e8", A.ATTACK, "e4")])
    after = replay_game(replay_from_dict(replay_to_dict(replay)))
    assert after.death_count == 2 and after.score == SideTotals(1, 1)
    assert after.turn == 2 and after.result is G.DRAW and len(after.flags) == 4
    assert result.events[-1].kind is E.GAME_ENDED


def test_format_three_replay_uses_its_historical_rules():
    replay = new_replay(new_game(RuleSettings(max_commands=6)))
    for _ in range(10):
        replay, _ = record_turn(replay, [], [])
    data = replay_to_dict(replay)
    data["version"] = 3
    for snapshot in (data["initial_state"], data["final_state"]):
        snapshot["version"] = 3
        for key in ("first_flag_turn", "flag_refresh_interval", "max_turns", "max_deaths"):
            del snapshot["rules"][key]
    loaded = replay_from_dict(data)
    assert replay_game(loaded) == replay.final_state and len(loaded.final_state.flags) == 4
    assert replay_to_dict(loaded)["version"] == FORMAT_VERSION
