import os
import sys
from dataclasses import replace

import pytest

pytest.importorskip("PySide6")
if sys.platform.startswith("linux") and not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from engine import Action, Flag, FlagStatus, PieceType, Side, new_game
from game_session import Match
from gui.config import Config
from gui.controller import Controller
from gui.style import OFFBOARD_CELL, PROMOTION_CELL
from gui.window import Window


LEFT = Qt.MouseButton.LeftButton


@pytest.fixture(scope="module")
def qt():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qt, tmp_path):
    config = Config(tmp_path / "config.toml", tmp_path / "saves")
    config.set("animation.enabled", "false")
    main = Window(Controller(Match(), config))
    main.show()
    qt.processEvents()
    yield main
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


def test_click_drag_toggle_privacy_and_record_navigation(window):
    match = window.app.match
    assert len(window.art.renderers) == 13
    click(window, "e2")
    assert window.gestures.selected == match.live.board["e2"].piece_id
    click(window, "e4")
    click_order, = match.draft()
    command(window, "order remove e2")
    drag(window.board, center(window, "e2"), center(window, "e4"))
    assert match.draft() == (click_order,)
    drag(window.board, center(window, "e2"), center(window, "e4"))
    assert not match.draft()
    command(window, "order e2 e4")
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
    command(window, "view live")
    assert match.editor is Side.WHITE and window.record.currentRow() == -1


def test_promotion_cancel_and_deployment_use_shared_gestures(window, qt):
    state = new_game()
    pawn, knight = state.board["a2"], state.board["g1"]
    pieces = dict(state.pieces)
    pieces[pawn.piece_id] = replace(pawn, position="a6", has_moved_since_deploy=True)
    pieces[knight.piece_id] = replace(knight, position=None, hp=0, available_turn=1)
    window.app.match.new(replace(state, pieces=pieces))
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
    flag = Flag(1, "d4", FlagStatus.GROUND, "d4")
    window.app.match.new(replace(state, pieces=pieces, flags={1: flag}, turn=20))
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
