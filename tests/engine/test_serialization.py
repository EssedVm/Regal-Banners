import json
from dataclasses import replace

import pytest

from engine import Action as A, EventType as E, GameResult as G, new_game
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
