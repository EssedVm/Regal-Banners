import os
import sys
from dataclasses import replace
from time import monotonic

import pytest

pytest.importorskip("PySide6")
if sys.platform.startswith("linux") and not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QMessageBox, QVBoxLayout, QWidget

from engine import Action, Flag, FlagStatus, PieceType, Side, SideTotals, new_game
from game_app.config import Config
from game_session import Match, MatchError
from gui.animation import BoardView
from gui.controller import Controller
from gui.style import OFFBOARD_CELL, PROMOTION_CELL
from gui.window import Window


LEFT = Qt.MouseButton.LeftButton


@pytest.fixture(scope="module")
def qt():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qt, tmp_path):
    config = Config(tmp_path / "config.toml")
    config.set("animation.enabled", "false")
    main = Window(Controller(Match(), config))
    main.show()
    qt.processEvents()
    yield main
    main._exit_approved = True
    main.close()
    qt.processEvents()


def command(window, text):
    window.input.setText(text)
    QTest.keyClick(window.input, Qt.Key.Key_Return)


def center(window, square):
    return window.board.geometry_for_board().center(square).toPoint()


def click(window, square):
    QTest.mouseClick(window.board, LEFT, pos=center(window, square))


def drag(widget, start, end):
    QTest.mousePress(widget, LEFT, pos=start)
    QTest.mouseMove(widget, start + QPoint(15, 12))
    QTest.mouseMove(widget, end)
    QTest.mouseRelease(widget, LEFT, pos=end)


def test_first_window_uses_initialized_configuration(qt, tmp_path, monkeypatch):
    from gui import __main__ as entry

    data = tmp_path / "Game Data"
    data.mkdir()
    source = data / "config.toml"
    source.write_text('config_version = 1\n[board]\norientation = "black"\n[rules]\n'
                      'king_respawn_turns = 3\nmax_deaths = 12\nfirst_flag_turn = 0\n', encoding="utf-8")
    observed = {}

    def create_window(controller):
        assert controller.match.live.rules.king_respawn_turns == 3
        assert len(controller.match.live.flags) == 4
        assert controller.config.get("board.orientation") == "black"
        assert all((data / name).is_dir() for name in ("bot", "saves", "logs"))
        window = Window(controller)

        def inspect_first_window():
            observed["orientation"] = window.board.geometry_for_board().coordinate(0, 0)
            observed["assets"] = len(window.art.renderers)
            observed["departures"] = window._departures.text()
            window._exit_approved = True
            window.close()

        QTimer.singleShot(0, inspect_first_window)
        return window

    monkeypatch.setattr(entry, "QApplication", lambda argv: qt)
    monkeypatch.setattr(entry, "Window", create_window)
    monkeypatch.chdir(tmp_path)
    assert entry.main(argv=["--data-dir", str(data)]) == 0
    assert observed == {"orientation": "h1", "assets": 13, "departures": "Departures: 0/12"}


def test_real_gui_discovers_selects_and_runs_an_external_bot(qt, tmp_path, monkeypatch):
    from gui import __main__ as entry

    bots = tmp_path / "players"
    bots.mkdir()
    (tmp_path / "config.toml").write_text(
        'config_version = 1\n[bot]\ndirectory = "players"\n[animation]\nenabled = false\n', encoding="utf-8",
    )
    (bots / "fixture.py").write_text(
        'from engine import Action, Command\nfrom game_session import Bot\nBOT_API_VERSION = 1\n'
        'def search(request):\n'
        '    if request.observation.state.turn == 1:\n'
        '        pawn = request.observation.state.board["e7"]\n'
        '        return [Command(pawn.piece_id, Action.MOVE, "e5")]\n'
        '    return []\n'
        'def create_bot():\n    return Bot("fixture", "Fixture Bot", search)\n', encoding="utf-8",
    )
    observed = []

    def create_window(controller):
        window = Window(controller)
        wait = QTimer(window)
        deadline = monotonic() + 8
        stage = 0

        def check_window():
            nonlocal stage
            if monotonic() >= deadline:
                window._exit_approved = True
                window.close()
                return
            match = controller.match
            if stage == 0 and match.registry.available():
                command(window, "bots")
                observed.append("fixture · Fixture Bot" in window.output.toPlainText())
                assert match.bot(Side.BLACK) is None
                command(window, "player black fixture")
                command(window, "yes")
                command(window, "order e2 e4")
                command(window, "commit")
                stage = 1
            if stage == 1 and match.live.turn == 2:
                observed.append(match.live.board["e5"].owner is Side.BLACK)
                window._exit_approved = True
                window.close()

        wait.timeout.connect(check_window)
        wait.start(30)
        return window

    monkeypatch.setattr(entry, "QApplication", lambda argv: qt)
    monkeypatch.setattr(entry, "Window", create_window)
    assert entry.main(argv=["--data-dir", str(tmp_path)]) == 0
    assert observed == [True, True]
    log = (tmp_path / "logs" / "bots.log").read_text(encoding="utf-8")
    assert "Registered Bot fixture" in log and "e2 e4" not in log


def test_click_drag_toggle_privacy_and_record_navigation(window, monkeypatch):
    match = window.app.match
    validated = []
    set_draft = match.set_draft

    def track_validation(orders):
        validated.append(orders)
        set_draft(orders)

    monkeypatch.setattr(match, "set_draft", track_validation)
    assert len(window.art.renderers) == 13
    click(window, "e2")
    assert window.gestures.selected == match.live.board["e2"].piece_id
    click(window, "e4")
    click_order, = match.draft()
    assert validated[-1] == (click_order,)
    command(window, "order remove e2")
    drag(window.board, center(window, "e2"), center(window, "e4"))
    assert match.draft() == (click_order,)
    drag(window.board, center(window, "e2"), center(window, "e4"))
    assert not match.draft()
    command(window, "order e2 e4")
    assert validated[-1] == (click_order,)
    command(window, "order e2 e4")
    assert match.draft() == (click_order,)
    command(window, "order e2 e6")
    command(window, "commit")
    assert match.editor is Side.BLACK and "e2 e6" not in window.output.toPlainText()
    assert not window.board.marks and window._statuses[Side.WHITE].text() == "Ready"
    QTest.keyClick(window.input, Qt.Key.Key_Up)
    assert "e2" not in window.input.text()
    assert window.board.geometry_for_board().coordinate(0, 0) == "a8"
    command(window, "order e7 e5")
    command(window, "commit")
    assert match.live.turn == 2 and window.record.count() == 1
    rect = window.record.visualItemRect(window.record.item(0))
    QTest.mouseClick(window.record.viewport(), LEFT, pos=rect.center())
    assert match.cursor == 1 and window.prompt.text() == "view>"
    QTest.mouseClick(window.record.viewport(), LEFT, pos=rect.center())
    assert match.cursor is None
    assert match.editor is Side.WHITE and window.record.currentRow() == -1


def test_promotion_cancel_and_deployment_use_shared_gestures(window, qt):
    state = new_game()
    pawn, knight = state.board["a2"], state.board["g1"]
    pieces = dict(state.pieces)
    pieces[pawn.piece_id] = replace(pawn, position="a6", has_moved_since_deploy=True)
    pieces[knight.piece_id] = replace(knight, position=None, hp=0, available_turn=11)
    window.app.match.new(replace(state, turn=11, pieces=pieces, death_count=1, deaths_by_side=SideTotals(1)))
    window.resize(*window.minimumSize().toTuple())
    qt.processEvents()
    window.refresh()
    command(window, "order a6 a7 R")
    saved, = window.app.match.draft()
    click(window, "a6")
    click(window, "a7")
    assert window.promotion.isVisible() and len(window.promotion.choices) == 4
    assert window.promotion.rect().contains(window.promotion.panel().toRect())
    QTest.mouseClick(window.promotion, LEFT, pos=QPoint(2, 2))
    assert not window.promotion.isVisible() and window.app.match.draft() == (saved,)
    click(window, "a6")
    click(window, "a7")
    panel = window.promotion.panel()
    n = QPoint(int(panel.left()) + 3 * PROMOTION_CELL + 10, int(panel.center().y()))
    QTest.mouseClick(window.promotion, LEFT, pos=n)
    assert window.app.match.draft()[0].promotion is PieceType.KNIGHT
    click(window, "a6")
    click(window, "a7")
    QTest.mouseClick(window.promotion, LEFT, pos=n)
    assert not window.app.match.draft()
    command(window, "order a6 a7")
    assert window.app.match.draft()[0].promotion is None
    click(window, "a6")
    click(window, "a7")
    panel = window.promotion.panel()
    QTest.mouseClick(window.promotion, LEFT, pos=QPoint(int(panel.left()) + 10, int(panel.center().y())))
    assert not window.app.match.draft()
    coordinate_order = window.app.command_for(knight.piece_id, "g1", None)
    assert coordinate_order.action is Action.MOVE
    with pytest.raises(MatchError, match="off the board"):
        window.app.edit(coordinate_order)
    assert not window.app.match.draft()
    offboard = window.offboards[Side.WHITE]
    off_center = QPoint(OFFBOARD_CELL // 2, offboard.height() - OFFBOARD_CELL // 2)
    assert offboard.piece_at(QPointF(off_center)) == knight.piece_id
    QTest.mouseClick(offboard, LEFT, pos=off_center)
    click(window, "g1")
    deploy, = window.app.match.draft()
    assert deploy.action is Action.DEPLOY and window.offboards[Side.WHITE].marks
    command(window, "order clear")
    board_end = offboard.mapFromGlobal(window.board.mapToGlobal(center(window, "g1")))
    drag(offboard, off_center, board_end)
    assert window.app.match.draft() == (deploy,)


def test_pickup_by_click_and_drag_and_esc_confirmation(window):
    state = new_game()
    piece = state.board["d2"]
    pieces = dict(state.pieces)
    pieces[piece.piece_id] = replace(piece, position="d4")
    flag = Flag(1, "c4", FlagStatus.GROUND, "d4")
    window.app.match.new(replace(state, turn=20, pieces=pieces, flags={1: flag}, next_flag_id=2))
    window.refresh()
    click(window, "d4")
    click(window, "d4")
    pickup, = window.app.match.draft()
    assert pickup.action is Action.PICK_FLAG
    drag(window.board, center(window, "d4"), center(window, "d4"))
    assert not window.app.match.draft()
    drag(window.board, center(window, "d4"), center(window, "d4"))
    assert window.app.match.draft() == (pickup,)
    command(window, "new")
    QTest.keyClick(window.input, Qt.Key.Key_Escape)
    assert window.app.confirmation is None and window.app.match.draft() == (pickup,)


def test_control_console_can_try_pickup_without_a_mouse_candidate(window):
    window.app.match.new(replace(new_game(), turn=2))
    window.refresh()
    click(window, "e2")
    click(window, "e2")
    assert not window.app.match.draft()
    command(window, "order e2")
    pickup, = window.app.match.draft()
    assert pickup.action is Action.PICK_FLAG
    command(window, "commit")
    command(window, "commit")
    assert not window.app.match.turns[0].result.command_results[0].success


def test_window_forward_and_reverse_playback_display_views(window, qt, monkeypatch):
    clock = 0.0
    monkeypatch.setattr("gui.window.monotonic", lambda: clock)
    window.app.config.set("animation.enabled", "true")
    command(window, "order e2 e4")
    command(window, "commit")
    command(window, "commit")
    turn, = window.app.match.turns
    assert window.app.match.live is turn.after
    assert window.board.frame.shown == BoardView.from_state(turn.before)
    clock += .4
    window.refresh()
    qt.processEvents()
    assert not window.board.grab().isNull()
    clock += 1
    window.refresh()
    assert window.board.frame is None
    command(window, "view first")
    assert window.board.frame.shown == BoardView.from_state(turn.after)
    clock += 1
    window.refresh()
    assert window.board.frame is None
    assert window.app.match.live is turn.after and window.app.match.shown is turn.before


def test_full_local_game_scores_finishes_and_undoes(window):
    command(window, "order c2 c4")
    orders = {12: "order c4", 13: "order c4 c3", 15: "order c3 c2"}
    for turn in range(1, 101):
        assert window.app.editor is Side.WHITE
        if turn in orders:
            command(window, orders[turn])
        command(window, "commit")
        assert window.app.editor is Side.BLACK and len(window.app.match.turns) == turn - 1
        command(window, "commit")
        assert len(window.app.match.turns) == turn
    assert window.app.match.live.result == "WHITE"
    assert "White wins" in window._header.text() and window.record.count() == 100
    assert window.app.match.live.score.white == 1
    command(window, "order a2 a3")
    assert "unavailable" in window.output.toPlainText()
    command(window, "view 15")
    assert window._scores[Side.WHITE].text() == "1"
    command(window, "takeback")
    command(window, "yes")
    assert window.app.match.live.turn == 100 and not window.app.match.live.terminal
    assert window.record.count() == 99 and window.app.editor is Side.WHITE


def test_carrier_selected_without_attack_targets(window):
    state = new_game()
    piece = state.board["b1"]
    state = replace(state, turn=20, pieces=dict(state.pieces) | {piece.piece_id: replace(piece, position="d4")},
                    flags={1: Flag(1, "c4", FlagStatus.CARRIED, carrier_id=piece.piece_id)}, next_flag_id=2)
    window.app.match.new(state)
    window.refresh()
    click(window, "d4")
    assert window.gestures.selected == piece.piece_id
    assert not window.app.mouse_targets(piece.piece_id) and not window.app.match.draft()
    click(window, "d4")
    assert window.gestures.selected is None


def test_exit_and_window_close_require_confirmation(window, qt):
    asked = []

    def decline():
        dialog = qt.activeModalWidget()
        asked.append((dialog.windowTitle(), dialog.text(), dialog.defaultButton().text()))
        QTest.keyClick(dialog, Qt.Key.Key_Return)

    QTimer.singleShot(0, decline)
    assert not window.close()
    assert asked == [("Exit Regal Banners", "Exit Regal Banners?", "No")]
    command(window, "exit")
    command(window, "no")
    assert window.isVisible() and window.app.editor is Side.WHITE
    command(window, "exit")
    command(window, "yes")
    qt.processEvents()
    assert window._closed and not window.isVisible()


def test_arrow_lanes_separate_shared_intervals_only():
    from gui.animation import Mark
    from gui.board import arrow_lanes

    for a, b, c, d in (("a1", "e5", "f6", "b2"), ("a3", "d3", "c3", "h3"),
                       ("d1", "d5", "d5", "d1"), ("b1", "c3", "c3", "b1")):
        first = Mark(1, Action.MOVE, a, b)
        second = Mark(2, Action.ATTACK, c, d)
        lanes = arrow_lanes([first, second])
        offsets = [lanes[m][0] * (1 if m.origin < m.target else -1) for m in (first, second)]
        assert offsets[0] == -offsets[1] != 0
        assert lanes[first][1] == lanes[second][1] == 2
    marks = [Mark(1, Action.MOVE, "a1", "d4"), Mark(2, Action.ATTACK, "d4", "e5"),
             Mark(3, Action.MOVE, "b4", "e1")]
    assert all(lane == (0, 1) for lane in arrow_lanes(marks).values())


def test_window_closes_after_dialog_yes(window, qt):
    QTimer.singleShot(0, lambda: qt.activeModalWidget().button(QMessageBox.StandardButton.Yes).click())
    assert window.close() and window._closed


def active_game(window):
    window.activateWindow()
    QApplication.processEvents()
    assert QTest.qWaitForWindowActive(window)


def keypress(window, key, *, repeat=False, modifiers=Qt.KeyboardModifier.NoModifier, text=""):
    event = QKeyEvent(QEvent.Type.KeyPress, key, modifiers, text, repeat)
    QApplication.sendEvent(window.focusWidget(), event)


def test_hotkeys_share_console_dispatch_and_live_checks(window, monkeypatch):
    active_game(window)
    key = Qt.Key
    command(window, "order e2 e4")
    QTest.keyClick(window.input, key.Key_Tab)
    submitted = []
    submit = window.console.submit

    def track(text):
        submitted.append(text)
        submit(text)

    monkeypatch.setattr(window.console, "submit", track)
    QTest.keyPress(window.board, key.Key_Shift)
    assert not window.app.match.draft() and submitted == ["order clear"]
    keypress(window, key.Key_Shift, repeat=True)
    QTest.keyRelease(window.board, key.Key_Shift)
    QTest.keyClick(window.board, key.Key_F10)
    keypress(window, key.Key_A, modifiers=Qt.KeyboardModifier.ControlModifier)
    QTest.keyPress(window.board, key.Key_Space)
    keypress(window, key.Key_Space, repeat=True)
    QTest.keyRelease(window.board, key.Key_Space)
    assert window.app.editor is Side.BLACK
    QTest.keyClick(window.board, key.Key_A)
    assert window.app.match.cursor == 0
    QTest.keyClick(window.board, key.Key_Space)
    rejected = window.console.lines()[-1]
    assert rejected.tone == "error" and window.app.match.cursor == 0
    submit("commit")
    assert window.console.lines()[-1] == rejected
    QTest.keyClick(window.board, key.Key_D)
    assert window.app.editor is Side.BLACK
    assert submitted == ["order clear", "commit", "back", "commit", "forward"]


def test_tab_mouse_focus_and_unsubmitted_text(window):
    active_game(window)
    key = Qt.Key
    assert window.input.hasFocus()
    QTest.keyClicks(window.input, "a d")
    QTest.keyClick(window.input, key.Key_Shift)
    window.app.config.set("animation.enabled", "true")
    command_text = window.input.text()
    click(window, "e2")
    assert window.input.hasFocus() and command_text == "a d"
    QTest.keyPress(window.input, key.Key_Tab)
    keypress(window, key.Key_Tab, repeat=True)
    QTest.keyRelease(window.board, key.Key_Tab)
    click(window, "e4")
    window.refresh()
    assert window.board.hasFocus() and len(window.app.match.draft()) == 1
    QTest.keyClick(window.board, key.Key_Tab)
    assert window.input.hasFocus() and window.input.text() == command_text
    for target in (window.bench, window.output.viewport(), window.sidebar, window.record.viewport()):
        QTest.mouseClick(target, LEFT)
        assert not window.input.hasFocus()
        QTest.mouseClick(window.prompt, LEFT)
        assert window.input.hasFocus()
    QTest.keyClick(window.input, key.Key_Tab)
    QTest.mouseClick(window.input, LEFT)
    assert window.input.hasFocus() and window.input.text() == command_text
    assert window.app.match.cursor is None and window.app.editor is Side.WHITE


def test_capture_consumes_keys_mouse_repeats_and_persists(window):
    active_game(window)
    key = Qt.Key
    config = window.app.config
    original = config.file.read_bytes()
    window.input.setText("config set hotkey.commit")
    QTest.keyPress(window.input, key.Key_Return)
    assert "Press a key to bind to 'commit'. Esc to cancel." in window.output.toPlainText()
    keypress(window, key.Key_Return, repeat=True)
    QTest.keyRelease(window.input, key.Key_Return)
    click(window, "e2")
    assert window.gestures.selected is None
    for invalid, message in ((key.Key_Tab, "reserved"), (key.Key_D, "bound to both"),
                             (key.Key_unknown, "single key")):
        keypress(window, invalid, text="d")
        assert message in window.console.lines()[-1].text and window.hotkeys.action == "commit"
        assert window.input.text() == "" and config.file.read_bytes() == original
    QTest.keyPress(window.focusWidget(), key.Key_Return)
    keypress(window, key.Key_Return, repeat=True)
    QTest.keyRelease(window.focusWidget(), key.Key_Return)
    assert "changed from Space to Enter" in window.console.lines()[-1].text
    assert window.input.hasFocus() and window.hotkeys.action is None
    assert window.app.editor is Side.WHITE and config.get("hotkey.commit") == "Enter"
    restarted = Config(config.file)
    restarted.initialize()
    assert restarted.get("hotkey.commit") == "Enter"
    QTest.keyClick(window.input, key.Key_Tab)
    QTest.keyClick(window.board, key.Key_Space)
    assert window.app.editor is Side.WHITE
    QTest.keyClick(window.board, key.Key_Enter)
    assert window.app.editor is Side.BLACK
    command_text = "config set hotkey.commit"
    window.console.submit(command_text)
    QTest.keyClick(window.board, key.Key_Return)
    assert window.board.hasFocus() and window.app.editor is Side.BLACK
    assert "changed from Enter to Enter" in window.console.lines()[-1].text


def test_hotkey_reload_reset_and_failed_changes(window, monkeypatch):
    active_game(window)
    key = Qt.Key
    config = window.app.config
    command(window, "config set hotkey.back F2")
    QTest.keyClick(window.input, key.Key_Tab)
    config.file.write_text('[hotkey]\nback = "F3"\n', encoding="utf-8")
    window.console.submit("config reload")
    QTest.keyClick(window.board, key.Key_F2)
    assert window.app.match.cursor is None
    QTest.keyClick(window.board, key.Key_F3)
    assert window.app.match.cursor == 0
    QTest.keyClick(window.board, key.Key_D)
    window.console.submit("config reset hotkey.back")
    window.console.submit("config set hotkey.forward F4")
    window.console.submit("config reset all")
    window.console.submit("yes")
    original = config.file.read_bytes()
    with monkeypatch.context() as patch:
        def fail(*args, **kwargs):
            raise PermissionError(13, "write failed")
        patch.setattr(config, "_replace", fail)
        window.console.submit("config set hotkey.back")
        QTest.keyClick(window.board, key.Key_F5)
        assert "Access denied" in window.console.lines()[-1].text and config.file.read_bytes() == original
        QTest.keyClick(window.board, key.Key_Escape)
    assert window.board.hasFocus() and "cancelled" in window.console.lines()[-1].text
    config.file.write_text('[hotkey]\nback = "d"\n', encoding="utf-8")
    window.console.submit("config reload")
    assert "bound to both" in window.console.lines()[-1].text
    QTest.keyClick(window.board, key.Key_F5)
    assert window.app.match.cursor is None
    QTest.keyClick(window.board, key.Key_A)
    assert window.app.match.cursor == 0
    QTest.keyClick(window.board, key.Key_D)
    assert window.app.match.cursor is None


@pytest.mark.parametrize("console_mode", [True, False])
def test_deactivation_and_modal_restore_input_mode(window, qt, console_mode):
    active_game(window)
    key = Qt.Key
    if not console_mode:
        QTest.keyClick(window.input, key.Key_Tab)
    original = window.app.config.file.read_bytes()
    for modal in (False, True):
        window.console.submit("config set hotkey.commit")
        assert window.hotkeys.action == "commit"
        other = QDialog(window) if modal else QWidget()
        if modal:
            other.setModal(True)
        layout = QVBoxLayout(other)
        first, second = QLineEdit(), QLineEdit()
        layout.addWidget(first)
        layout.addWidget(second)
        other.show()
        other.activateWindow()
        qt.processEvents()
        assert QTest.qWaitForWindowActive(other)
        assert window.hotkeys.action is None
        first.setFocus()
        QTest.keyClick(first, key.Key_Tab)
        QTest.keyClicks(second, "a d")
        assert second.hasFocus() and second.text() == "a d"
        other.close()
        active_game(window)
        assert window.input.hasFocus() == console_mode
        assert window.app.editor is Side.WHITE and window.app.config.file.read_bytes() == original
        assert window.hotkeys.action is None


@pytest.mark.parametrize("confirm", [Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter])
def test_promotion_keyboard_cycle_and_restore_game_focus(window, confirm):
    active_game(window)
    state = new_game()
    pawn = state.board["a2"]
    pieces = dict(state.pieces) | {pawn.piece_id: replace(pawn, position="a6", has_moved_since_deploy=True)}
    window.app.match.new(replace(state, turn=11, pieces=pieces))
    window.refresh()
    QTest.keyClick(window.input, Qt.Key.Key_Tab)
    click(window, "a6")
    click(window, "a7")
    panel = window.promotion
    assert panel.hasFocus() and panel.selected == 0
    QTest.keyClick(panel, Qt.Key.Key_A)
    for index in (1, 2, 3, 0, 1):
        QTest.keyClick(panel, Qt.Key.Key_Tab)
        assert panel.hasFocus() and panel.selected == index
    chosen = panel.choices[1]
    QTest.keyClick(panel, confirm)
    assert not panel.isVisible() and window.board.hasFocus()
    assert window.app.match.draft() == (chosen,) and window.app.match.cursor is None


def test_minimizing_cancels_capture_and_restoring_keeps_draft_text(window, qt):
    active_game(window)
    window.input.setText("inspect flags")
    config = window.app.config
    original = config.file.read_bytes()
    window.console.submit("config set hotkey.commit")
    window.showMinimized()
    qt.processEvents()
    assert not window.hotkeys.available() and window.hotkeys.action is None
    window.showNormal()
    active_game(window)
    assert window.input.hasFocus() and window.input.text() == "inspect flags"
    assert config.file.read_bytes() == original
    assert "cancelled" in window.output.toPlainText() or "cancelled" in window.console.lines()[-1].text


def test_saved_binding_dispatches_in_fresh_window(window):
    active_game(window)
    command(window, "config set hotkey.commit")
    QTest.keyClick(window.input, Qt.Key.Key_F6)
    config = Config(window.app.config.file)
    config.initialize()
    fresh = Window(Controller(Match(), config))
    try:
        fresh.show()
        active_game(fresh)
        assert fresh.input.hasFocus()
        QTest.keyClick(fresh.input, Qt.Key.Key_Tab)
        QTest.keyClick(fresh.board, Qt.Key.Key_Space)
        assert fresh.app.editor is Side.WHITE
        QTest.keyClick(fresh.board, Qt.Key.Key_F6)
        assert fresh.app.editor is Side.BLACK
    finally:
        fresh._exit_approved = True
        fresh.close()
