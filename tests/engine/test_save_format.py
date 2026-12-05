"""The hand-written TOML contract, round trips, integrity and atomic publication."""

import os
import subprocess
import sys
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from engine import (
    Action, Command, EnPassantWindow, Flag, FlagStatus, GameResult, PieceType, RuleSettings,
    Side, SideTotals, get_legal_commands, get_observation, new_game, resolve_turn, restart_from_position,
)
from engine.notation import decode_command, decode_position, encode_command, encode_position
from engine.integrity import history_hash
from engine.serialization import (
    DataFormatError, ReplayMismatchError, load_state, load_verified_recording, new_replay, record_turn,
    save_replay, save_state,
)
from game_app.bot_protocol import observation_data, read_observation


def custom_state():
    state = new_game(RuleSettings(first_flag_turn=0, max_turns=250))
    pieces = dict(state.pieces)
    pieces[10] = replace(pieces[10], position="a3", has_moved_since_deploy=True)
    pieces[13] = replace(pieces[13], position="e7", current_type=PieceType.QUEEN, has_moved_since_deploy=True)
    pieces[29] = replace(pieces[29], position=None, hp=0, available_turn=103, has_moved_since_deploy=True)
    pieces[1] = replace(pieces[1], castling_right=False)
    pieces[12] = replace(pieces[12], pawn_double_bonus_turn=121)
    pieces[25] = replace(pieces[25], position="a5", has_moved_since_deploy=True)
    flags = {1: Flag(1, "c4", FlagStatus.GROUND, "f4"), 2: Flag(2, "c5", FlagStatus.CARRIED, carrier_id=10),
             3: Flag(3, "f4", FlagStatus.PENDING_RETURN), 4: Flag(4, "f5", FlagStatus.SCORED)}
    return replace(state, pieces=pieces, turn=120, flags=flags, scored_flag_baseline=1, flag_clock_offset=6,
                   en_passant_windows=(EnPassantWindow(13, "e6", "e7", 120), EnPassantWindow(25, "a6", "a5", 120)))


def test_custom_position_roundtrip_and_bot_observation(tmp_path):
    state = custom_state()
    for start in (state, restart_from_position(state)):
        position = encode_position(start)
        assert decode_position(position, start.rules) == start
        assert position["en_passant"] == [13, 25] and position["double_step_bonus"] == [12]
        assert 29 in position["moved"] and 1 not in position["castling_rights"]
        assert "13. Q4e7" in position["pieces"]
        save_state(start, tmp_path / "position.toml")
        assert load_state(tmp_path / "position.toml") == start
        for side in Side:
            obs = get_observation(start, side)
            assert read_observation(observation_data(obs)) == obs
    assert "29. P0103" in encode_position(state)["pieces"]
    assert restart_from_position(state).pieces[29].available_turn == 1


def test_all_order_spellings_are_lossless():
    even = custom_state()
    odd = replace(even, turn=121, en_passant_windows=())
    actions = set()
    for before in (even, odd):
        for side in Side:
            for cmd in get_legal_commands(before, side, include_ignored_promotions=True):
                actions.add(cmd.action)
                assert decode_command(before, side, encode_command(before, cmd)) == cmd
    assert actions == set(Action)
    assert decode_command(even, Side.WHITE, "d2+=Q") != decode_command(even, Side.WHITE, "d2+")
    assert decode_command(even, Side.WHITE, "d2+=Q").target is None


@pytest.mark.parametrize(("flags", "kings"), [(0, 0), (0, 1), (1, 0), (1, 1)])
def test_zero_score_restarts_and_new_scoring(flags, kings):
    # Custom snapshot accepted by the engine, including a zero-shift restart with prior points.
    start = new_game(RuleSettings(first_flag_turn=0, max_turns=2))
    pieces = dict(start.pieces)
    for i, square in ((5, "e4"), (21, "e5"), (10, "a3")):
        pieces[i] = replace(pieces[i], position=square, castling_right=False)
    history = dict(start.flags)
    if flags:
        history[1] = Flag(1, "c4", FlagStatus.SCORED)
    history[2] = Flag(2, "c5", FlagStatus.CARRIED, carrier_id=10)
    start = replace(start, turn=2, score=SideTotals(flags + kings), flags=history, pieces=pieces,
                    deaths_by_side=SideTotals(0, kings), death_count=kings)
    assert decode_position(encode_position(start), start.rules) == start
    restarted = restart_from_position(start)
    assert restarted == restart_from_position(restarted)
    assert restarted.score == restarted.deaths_by_side == SideTotals() and restarted.death_count == 0
    assert restarted.flags == history and restarted.scored_flag_baseline == flags and restarted.flag_clock_offset == 0
    won = resolve_turn(restarted, [Command(5, Action.ATTACK, "e5")], ()).state
    assert won.result is GameResult.WHITE and won.score == SideTotals(1)
    branch = restart_from_position(won)
    assert branch.score == SideTotals() and branch.scored_flag_baseline == flags
    delivery = resolve_turn(branch, [Command(10, Action.PAWN_SWAP, "a2")], ()).state
    assert delivery.flags[2].status is FlagStatus.SCORED and delivery.score == SideTotals(1)
    assert restart_from_position(delivery).scored_flag_baseline == flags + 1


def test_protocol_example_and_final_state_cli(tmp_path, capsys):
    from engine.cli import main
    doc = Path(__file__).resolve().parents[2] / "docs/SAVE_FORMAT.md"
    example = doc.read_text(encoding="utf-8").split("```toml\n", 1)[1].split("```", 1)[0]
    path = tmp_path / "game.toml"
    path.write_text(example, encoding="utf-8")
    verified = load_verified_recording(path)
    assert len(verified.results) == 2 and verified.replay.final_state.board["e4"].piece_id == 13
    assert history_hash(verified.replay.initial_state, verified.results) == (
        "68adabf751fc4f9890f02d98097bd4bdfdcb2413aaaf2afb35a3b695aad79854"
    )
    assert main(["show", str(path)]) == 0 and "Turn 3" in capsys.readouterr().out
    assert main(["legal", "WHITE", "--state", str(path), "--piece", "13"]) == 0
    assert '"target": "e5"' in capsys.readouterr().out
    assert main(["turn", str(path), "--white", "[]", "--black", "[]", "--record", str(path)]) == 0
    assert len(load_verified_recording(path).results) == 3


def test_hash_formatting_editing_and_process_seed(tmp_path):
    start = new_game()
    replay, _ = record_turn(new_replay(start), [Command(1, Action.MOVE, "a5"), Command(2, Action.MOVE, "c3")], ())
    path = tmp_path / "game.toml"
    save_replay(replay, path)
    original = path.read_text(encoding="utf-8")
    assert original.endswith('\n') and len(tomllib.loads(original)["integrity"]["history_hash"]) == 64
    changed_layout = original.replace("a1-a5, b1-c3", "b1-c3,   a1-a5").replace("[rules]", "[rules]  # layout")
    path.write_text(changed_layout, encoding="utf-8")
    assert load_verified_recording(path).replay == replay
    # A blocked rook's inert promotion changes history but leaves even the final snapshot identical.
    edited = changed_layout.replace("a1-a5", "a1-a5=Q")
    path.write_text(edited, encoding="utf-8")
    with pytest.raises(ReplayMismatchError, match="history_hash"):
        load_verified_recording(path)
    path.write_text(edited.split("history_hash =")[0], encoding="utf-8")
    changed = load_verified_recording(path).replay
    assert changed != replay and changed.final_state == replay.final_state
    save_replay(changed, path)
    expected = path.read_bytes()
    assert expected != original.encode()
    program = ("from engine.serialization import load_verified_recording, save_replay; import sys; "
               "save_replay(load_verified_recording(sys.argv[1]).replay, sys.argv[1])")
    for seed in ("1", "2026"):
        subprocess.run([sys.executable, "-c", program, str(path)], check=True,
                       cwd=Path(__file__).resolve().parents[2], env=os.environ | {"PYTHONHASHSEED": seed})
        assert path.read_bytes() == expected
    path.write_text(expected.decode().replace("flag_clock_offset = 0", "flag_clock_offset = 2"), encoding="utf-8")
    with pytest.raises(ReplayMismatchError):
        load_verified_recording(path)


@pytest.mark.parametrize(("before", "after"), [
    ('"regal-banners"', '"unknown"'), ('"1.4"', '"1.3"'), ("max_commands = 8", ""),
    ("max_commands = 8", "max_commands = true"), ("moved = []", "unknown = []"),
    ("moved = []", "moved = [2, 2]"), ("en_passant = []", "en_passant = [99]"),
    ("double_step_bonus = []", "double_step_bonus = [1]"), ("score = [0, 0]", "score = [0]"),
    ("completed_turn = 0", "completed_turn = -1"), ("1. R3a1", "2. R3a1"), ("1. R3a1", ""),
    ("25. P4a7", "25. Q018"), ("flag_clock_offset = 0", "flag_clock_offset = 1"),
    ("scored_flag_baseline = 0", "scored_flag_baseline = 1"), ('flags = ""', 'flags = "2. c4S"'),
    ('flags = ""', 'flags = "1. c4P12"'), ("1. --", "2. --"), ("1. --", "1. --, e2-e4"),
    ("1. --", "1. e2-e4zzz"), ("1. --", "1. e7-e5"), ("1. --", "1. e2xe4"),
    ("1. --\n   --", "1. --"), ("2. --", "1. --"), ("2. --", "3. --"),
    ("2. --\n   --", "2. --\n   --\n3. --\n   --"),
])
def test_invalid_documents_without_hash(tmp_path, before, after):
    replay = new_replay(new_game(RuleSettings(max_turns=2)))
    for _ in range(2):
        replay, _ = record_turn(replay, (), ())
    path = tmp_path / "bad.toml"
    save_replay(replay, path)
    text = path.read_text(encoding="utf-8").split("[integrity]")[0]
    assert before in text
    path.write_text(text.replace(before, after, 1), encoding="utf-8")
    with pytest.raises(DataFormatError):
        load_verified_recording(path)


@pytest.mark.parametrize("entry", ['history_hash = 3', 'history_hash = "abcd"', 'history_hash = "' + "F" * 64 + '"',
                                    'unknown_key = "bad"'])
def test_malformed_integrity(tmp_path, entry):
    path = tmp_path / "invalid.toml"
    save_state(new_game(), path)
    text = path.read_text(encoding="utf-8").split("history_hash =")[0]
    path.write_text(text + entry, encoding="utf-8")
    with pytest.raises(DataFormatError, match="integrity"):
        load_verified_recording(path)


def test_terminal_start_and_atomicity(tmp_path, monkeypatch):
    start = new_game(RuleSettings(max_turns=2))
    for _ in range(2):
        start = resolve_turn(start, (), ()).state
    path = tmp_path / "end.toml"
    save_state(start, path)
    verified = load_verified_recording(path)
    assert verified.replay.initial_state == verified.replay.final_state == start and verified.results == ()
    saved = path.read_bytes()
    def fail(source, destination):
        raise OSError("replace failed")
    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(OSError):
        save_state(new_game(), path)
    assert path.read_bytes() == saved and list(tmp_path.iterdir()) == [path]
