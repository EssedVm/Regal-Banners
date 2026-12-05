import sys
from dataclasses import replace
from pathlib import Path
from queue import Queue
from threading import Event
from time import monotonic, sleep

import pytest

from engine import Action, Command, Flag, FlagStatus, RuleSettings, Side, SideTotals, new_game
from engine import serialization
from engine.serialization import load_replay, load_state, new_replay, record_turn, save_replay
from game_app.config import Config
from game_session import Bot, BotRegistry, Match, SearchParameter
from gui.animation import BoardView, timeline_for_turn
from gui.console import COMMANDS, Console, tokenize
from gui.controller import Controller
from gui.record import notation


def wait_for(predicate, controller, seconds=2):
    deadline = monotonic() + seconds
    while not predicate() and monotonic() < deadline:
        controller.tick()
        sleep(.003)
    assert predicate()


@pytest.fixture
def game(tmp_path):
    config = Config(tmp_path / "config.toml")
    config.set("animation.enabled", "false")
    app = Controller(Match(), config)
    choices: list[Path | None] = []
    console = Console(app, lambda operation, mode: choices.pop(0))
    app.tick()
    yield app, console, choices
    app.close()


def text(console):
    return "\n".join(line.text for line in console.lines())


def test_registry_help_and_windows_tokenization(game):
    _, console, _ = game
    assert tokenize(r'CoNfIg set save.directory "C:\Chess Games\Season 2\"') == [
        "CoNfIg", "set", "save.directory", "C:\\Chess Games\\Season 2\\"
    ]
    for command in COMMANDS:
        console.submit(f"HELP {command.upper()}")
        assert "Usage:" in console.lines()[-1].text and "Example:" in console.lines()[-1].text
    console.submit('config set save.directory "C:\\Chess Games\\Season 2"')
    assert console.app.config.get("save.directory") == r"C:\Chess Games\Season 2"
    console.submit('config set save.directory "unfinished')
    assert console.lines()[-1].text.startswith("Usage: config")
    console.submit("boop")
    assert "Type help" in console.lines()[-1].text
    for command in ("order", "view", "forward 0", "back -2", "depth purple", "load missing", "save game position"):
        console.submit(command)
        assert console.lines()[-1].text.startswith("Usage:")


def test_draft_replacement_atomic_and_live_privacy(game):
    app, console, _ = game
    before = app.match.live
    console.submit("order e2 e4")
    assert len(app.marks()) == 1
    console.submit("order E2 e3")
    assert "replaced" in console.lines()[-1].text
    console.submit("order e2 e5")
    assert "not a valid move shape" in console.lines()[-1].text
    old = app.match.draft()
    assert old[0].target == "e3"
    console.submit("order e2 e3")
    assert "unchanged" in console.lines()[-1].text and app.match.draft() == old
    console.submit("view last")
    assert not app.marks() and "e2 e5" not in text(console) and console.prompt == "view>"
    console.submit("order list")
    assert "unavailable" in console.lines()[-1].text
    console.submit("view live")
    assert app.match.draft() == old and "order e2 e5" in console.input_history()
    console.submit("commit")
    assert app.match.live is before and app.match.ready(Side.WHITE)
    assert app.editor is Side.BLACK and not app.marks()
    assert "order e2 e5" not in console.input_history() and "e3" not in text(console)
    console.submit("order e7 e5")
    console.submit("commit")
    assert app.match.live.turn == 2 and len(app.match.turns) == 1 and app.editor is Side.WHITE
    console.submit("inspect 1")
    assert "e3" in text(console) and "e5" in text(console)


def test_required_deploy_once_per_stage(game):
    app, console, _ = game
    before = new_game()
    king = before.board["e1"]
    pieces = dict(before.pieces)
    pieces[king.piece_id] = replace(king, position=None, hp=0, available_turn=11, castling_right=False)
    app.match.new(replace(before, turn=11, pieces=pieces, death_count=1,
                          deaths_by_side=SideTotals(1), score=SideTotals(black=1)))
    app.tick()
    assert app.match.draft() == (Command(king.piece_id, Action.DEPLOY, "e1"),)
    console.submit("order clear")
    console.submit("back")
    console.submit("view live")
    assert not app.match.draft()
    console.submit("commit")
    assert "must deploy" in console.lines()[-1].text and app.editor is Side.WHITE
    console.submit(f"order deploy {king.piece_id} e1")
    assert "(1/4)" in console.lines()[-1].text
    console.submit("commit")
    console.submit("commit")
    assert app.match.live.board["e1"].piece_id == king.piece_id
    console.submit("save game")
    saved, = app.config.directory("save").glob("game_*.toml")
    assert "#5@e1" in saved.read_text(encoding="utf-8")
    assert load_replay(saved) == app.match.replay


def test_history_confirmation_scopes_and_round_rebasing(game):
    app, console, _ = game
    for _ in range(3):
        console.submit("commit")
        console.submit("commit")
    live = app.match.live
    console.submit("back")
    assert app.match.shown is live and app.match.cursor == 3
    console.submit("back 2")
    assert app.match.cursor == 1 and app.match.shown.turn == 2
    console.submit("view 99")
    assert app.match.cursor == 1
    console.submit("new current")
    console.submit("maybe")
    assert app.confirmation and app.match.live is live
    console.submit("")
    assert app.confirmation is None and app.match.cursor == 1
    console.submit("takeback")
    console.submit("yes")
    assert app.match.live.turn == 3 and app.match.cursor is None and len(app.match.turns) == 2
    console.submit("view 1")
    console.submit("new current")
    console.submit("Y")
    assert app.match.live.turn == 2 and app.match.initial_label == 1 and not app.match.turns
    console.submit("view 1")
    assert app.match.cursor == 0
    console.submit("forward 20")
    assert app.match.cursor is None and app.editor is Side.WHITE
    console.submit("new")
    app.match.new()  # Simulate the confirmation target becoming stale.
    console.submit("yes")
    assert "expired" in console.lines()[-1].text


def test_save_position_and_game_restore_distinct_positions(game, tmp_path):
    app, console, choices = game
    console.submit("order c2 c4")
    console.submit("commit")
    console.submit("commit")
    replay = app.match.replay
    console.submit("view first")
    console.submit("save position")
    console.submit("save game")
    console.submit("save")
    saves = app.config.directory("save")
    position, = saves.glob("position_*.toml")
    games = sorted(saves.glob("game_*.toml"))
    assert len(games) == 2 and load_state(position) == replay.initial_state
    assert load_replay(games[0]) == replay
    browse = tmp_path / "Space Folder.toml"
    choices.append(browse)
    console.submit("save game browse")
    assert load_replay(browse) == replay
    console.submit("view live")
    console.submit("order a2")
    pending = app.match.draft()
    assert len(pending) == 1
    bad = tmp_path / "broken.toml"
    bad.write_text("garbage", encoding="utf-8")
    choices.append(bad)
    console.submit("load browse")
    wait_for(lambda: app.loading is None, app)
    assert app.confirmation is None and app.match.replay is replay and "Could not load" in text(console)
    assert app.match.draft() == pending and len(app.match.turns) == 1
    choices.extend((None, position))
    console.submit("load")
    assert app.loading is None and app.match.replay is replay
    console.submit("load")
    wait_for(lambda: app.confirmation is not None, app)
    console.submit("no")
    assert app.match.replay is replay and app.match.draft() == pending and len(app.match.turns) == 1
    choices.append(position)
    console.submit("load")
    wait_for(lambda: app.confirmation is not None, app)
    console.submit("yes")
    assert not app.match.turns and app.match.live == replay.initial_state
    choices.append(browse)
    console.submit("load browse")
    wait_for(lambda: app.confirmation is not None, app)
    console.submit("yes")
    assert app.match.replay == replay and len(app.match.turns) == 1
    assert app.match.shown is app.match.live and app.match.turns[0].after == app.match.live
    assert app.match.cursor is None and not app.match.draft()


def test_score_replay_loads_for_log_history_and_animation(game, tmp_path, monkeypatch):
    app, console, choices = game
    opening = new_game()
    pawn = opening.board["c2"]
    start = replace(opening, turn=17, pieces=dict(opening.pieces) | {
        pawn.piece_id: replace(pawn, position="c3", has_moved_since_deploy=True),
    }, flags={1: Flag(1, "c4", FlagStatus.CARRIED, carrier_id=pawn.piece_id)}, next_flag_id=2)
    replay, result = record_turn(new_replay(start), (Command(pawn.piece_id, Action.MOVE, "c2"),), ())
    path = tmp_path / "Scored game.toml"
    save_replay(replay, path)

    verified_turns = []
    resolve_turn = serialization.resolve_turn

    def track_replay(state, white_commands, black_commands):
        verified_turns.append(state.turn)
        return resolve_turn(state, white_commands, black_commands)

    monkeypatch.setattr(serialization, "resolve_turn", track_replay)
    choices.append(path)
    console.submit("load browse")
    wait_for(lambda: app.confirmation is not None, app)
    assert verified_turns == [17]
    console.submit("yes")
    console.submit("inspect 17")
    assert verified_turns == [17]
    turn, = app.match.turns
    assert app.match.replay == replay and turn.result == result
    assert "+1 point" in text(console)
    assert any("delivered flag (+1)" in line.text for line in notation(turn))
    axis = timeline_for_turn(turn)
    assert axis.sample(0, reverse=True).shown == BoardView.from_state(app.match.live)
    assert axis.sample(axis.duration, reverse=True).shown == BoardView.from_state(start)
    console.submit("config set animation.enabled true")
    console.submit("view 16")
    assert app.transition is not None and app.match.shown == start
    console.submit("save position")
    saved, = app.config.directory("save").glob("position_*.toml")
    assert load_state(saved) == start
    console.submit("new current")
    console.submit("yes")
    assert app.match.live.score == SideTotals() and app.match.live.scored_flag_baseline == 0
    assert app.match.live.flags == start.flags and not app.match.turns


def test_loaded_terminal_position_navigation(game, tmp_path):
    app, console, choices = game
    replay = new_replay(new_game(RuleSettings(max_turns=2)))
    for _ in range(2):
        replay, _ = record_turn(replay, (), ())
    terminal = replay.final_state
    path = tmp_path / "terminal.toml"
    save_replay(new_replay(terminal), path)
    choices.append(path)
    console.submit("load")
    wait_for(lambda: app.confirmation is not None, app)
    console.submit("yes")
    for request, cursor in (("view first", 0), ("view last", 0), ("view 2", 0), ("forward", None), ("back", 0)):
        console.submit(request)
        assert app.match.shown == terminal and app.match.cursor == cursor
    console.submit("new current")
    console.submit("yes")
    assert not app.match.live.terminal and app.match.live.turn == 1 and not app.match.turns


def test_config_validation_atomic_and_recovery(game):
    app, console, _ = game
    config = app.config
    console.submit("config set animation.speed 2")
    console.submit("config set animation.speed nan")
    assert config.get("animation.speed") == 2
    console.submit("config set console.history_limit 0")
    assert config.get("console.history_limit") == 1000
    saved = Config(config.file)
    saved.initialize()
    assert saved.get("animation.speed") == 2
    config.file.write_text("[animation]\nspeed = -5\n", encoding="utf-8")
    console.submit("config reload")
    assert config.get("animation.speed") == 2
    config.file.write_text('[board]\norientation = "black"\n', encoding="utf-8")
    console.submit("config reload")
    assert config.get("board.orientation") == "black"
    console.submit("config reset all")
    console.submit("n")
    assert config.get("board.orientation") == "black"
    console.submit("config reset all")
    console.submit("yes")
    assert config.get("board.orientation") == "white"


def test_configuration_write_failure_preserves_memory_and_disk(game, monkeypatch):
    app, console, _ = game
    config = app.config
    snapshot = config.file.read_bytes()

    def fail_replace(source, target, *args):
        raise PermissionError(13, "localized system message", str(target))

    backend = "replace_windows" if sys.platform == "win32" else "replace_retaining"
    monkeypatch.setattr(f"game_app.config.{backend}", fail_replace)
    console.submit("config set animation.speed 3")
    assert console.lines()[-1].text.startswith("Error: Access denied")
    assert config.get("animation.speed") == 1 and config.file.read_bytes() == snapshot


def test_load_during_reverse_animation_replaces_only_after_confirmation(game, tmp_path):
    app, console, choices = game
    console.submit("order e2 e4")
    console.submit("commit")
    console.submit("commit")
    game_file = tmp_path / "Earlier game.toml"
    app.save("game", game_file)
    expected = app.match.replay
    console.submit("config set animation.enabled true")
    console.submit("takeback")
    console.submit("yes")
    undone = app.transition
    assert undone.reverse and app.match.live.turn == 1
    choices.append(game_file)
    console.submit("load browse")
    wait_for(lambda: app.confirmation is not None, app)
    assert app.transition is undone and app.match.live.turn == 1
    console.submit("yes")
    assert app.match.replay == expected and app.transition is not undone
    transition = app.transition
    app.finish_animation(undone)
    assert app.transition is transition


def test_bot_races_permissions_and_settings(game):
    app, console, _ = game
    received = Queue()
    release_old = Event()
    release_new = Event()

    def search(request):
        received.put(request)
        if request.observation.state.turn == 1 and request.observation.side is Side.BLACK:
            if request.depth == 1:
                release_old.wait(2)
                return [Command(13, Action.MOVE, "e4")]
            release_new.wait(2)
        return []

    app.match.registry.register(Bot("fixture", "Test fixture", search, SearchParameter(1, 1, 4),
                                    SearchParameter(2.0, .1, 10)))
    try:
        console.submit("player black fixture")
        console.submit("yes")
        initial = received.get(timeout=2)
        assert initial.observation.side is Side.BLACK and initial.depth == 1
        console.submit("order e2 e4")
        console.submit("depth black 5")
        assert app.match.parameter(Side.BLACK, "depth") == 1
        console.submit("depth black 2")
        console.submit("time black inf")
        console.submit("time black 3.5")
        assert initial.depth == 1 and initial.seconds == 2.0 and received.empty()
        console.submit("repeat black")
        updated = received.get(timeout=2)
        assert initial.cancelled.is_set() and (updated.depth, updated.seconds) == (2, 3.5)
        assert updated.observation.state is initial.observation.state
        assert not hasattr(updated, "opponent_orders")
        console.submit("commit")
        console.submit("view last")
        release_old.set()
        release_new.set()
        wait_for(lambda: app.match.ready(Side.BLACK), app)
        assert app.match.live.turn == 1 and app.match.cursor == 0
        console.submit("view live")
        assert app.match.live.turn == 2 and app.match.live.board["e4"].piece_id == 13
        assert "Bot search failed" not in text(console)
        console.submit("player white fixture")
        console.submit("yes")
        wait_for(lambda: all(app.match.ready(side) for side in Side), app)
        assert app.match.live.turn == 2
        console.submit("step")
        wait_for(lambda: app.match.live.turn == 3, app)
        wait_for(lambda: all(app.match.ready(side) for side in Side), app)
        assert app.match.live.turn == 3
        console.submit("view last")
        console.submit("run")
        assert app.match.live.turn == 3 and not app.match.running
        console.submit("view live")
        console.submit("config reset all")
        app.tick()
        assert app.match.live.turn == 3
        console.submit("n")
        console.submit("run")
        console.submit("pause")
        assert app.match.live.turn >= 4 and not app.match.running
    finally:
        release_old.set()
        release_new.set()


def test_bot_submission_during_confirmation_and_invalid_result(game):
    app, console, _ = game
    release = Event()
    requests = Queue()

    def search(request):
        requests.put(request)
        release.wait(2)
        return [Command(13, Action.MOVE, "e4")] if request.depth == 1 else []

    app.match.registry.register(Bot("fixture", "Test fixture", search, SearchParameter(1, 1, 2)))
    try:
        console.submit("player black fixture")
        console.submit("yes")
        requests.get(timeout=2)
        console.submit("commit")
        release.set()
        wait_for(lambda: not app.match.thinking(Side.BLACK), app)
        assert "Bot search failed" in text(console) and not app.match.ready(Side.BLACK)
        console.submit("depth black 2")
        release.clear()
        console.submit("repeat")
        requests.get(timeout=2)
        console.submit("new standard")
        release.set()
        wait_for(lambda: app.match.ready(Side.BLACK), app)
        assert not app.match.turns and app.confirmation is not None
        console.submit("n")
        assert app.match.live.turn == 2
    finally:
        release.set()


def test_special_target_projection_from_engine(game):
    app, console, _ = game
    before = new_game()
    # The original rook is still eligible, so the blocked path is allowed at submission.
    king = before.board["e1"]
    assert app.mouse_targets(king.piece_id)["g1"][0].action is Action.CASTLE
    console.submit("order e1 g1")
    assert sorted(mark.target for mark in app.marks()) == ["f1", "g1"]
    pieces = dict(before.pieces)
    pawn = before.board["a2"]
    other = before.board["b2"]
    pieces[pawn.piece_id] = replace(pawn, position="a3")
    pieces[other.piece_id] = replace(other, position="a2")
    state = replace(before, turn=11, pieces=pieces,
                    flags={1: Flag(1, "c4", FlagStatus.CARRIED, carrier_id=pawn.piece_id)}, next_flag_id=2)
    app.match.new(state)
    assert app.mouse_targets(pawn.piece_id)["a2"][0].action is Action.PAWN_SWAP
    console.submit("order a3 a2")
    assert {mark.piece_id for mark in app.marks()} == {pawn.piece_id, other.piece_id}


def test_rule_edits_apply_only_to_new_standard_games(game):
    app, console, _ = game
    original = app.match.live
    for key, value in (("king_absent_penalty", 0), ("max_commands", 1), ("king_respawn_turns", 2),
                       ("first_flag_turn", 0), ("flag_refresh_interval", 3), ("max_turns", 2), ("max_deaths", 1)):
        console.submit(f"config set rules.{key} {value}")
    assert app.match.live is original
    before = app.config.file.read_bytes()
    for key, value in (("king_absent_penalty", 1), ("max_commands", 0), ("piece_respawn_turns", 0),
                       ("first_flag_turn", -1), ("flag_refresh_interval", 0), ("max_turns", 1), ("max_deaths", 0)):
        console.submit(f"config set rules.{key} {value}")
        assert console.lines()[-1].tone == "error"
        assert app.config.file.read_bytes() == before
    console.submit("new current")
    console.submit("yes")
    assert app.match.live.rules == original.rules
    console.submit("new standard")
    console.submit("yes")
    assert app.match.live.rules == app.config.rules
    assert app.match.live.rules.max_commands == 1
    assert len(app.match.live.flags) == 4 and app.match.live.rules.max_turns == 2
