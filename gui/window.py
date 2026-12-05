"""Qt window and lifecycle adapters for the presentation and command models."""

from pathlib import Path
from time import monotonic

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QScrollArea, QSizePolicy, QTextEdit, QVBoxLayout, QWidget,
)

from engine import Action, Side, get_command_limit

from . import style as s
from .animation import Frame, build_timeline
from .board import Board, Gestures, Offboard
from .console import Console
from .controller import Controller
from .hotkeys import HotkeyManager
from .record import notation, result_text, title_for_turn


class ConsoleInput(QLineEdit):
    def __init__(self, console: Console) -> None:
        super().__init__()
        self.console = console
        self.setAccessibleName("Console command")
        self.setFont(s.mono_font())
        self.returnPressed.connect(self.submit)
        self.reset_input()

    def reset_input(self) -> None:
        self.setText("")
        self.setModified(False)
        self._history_index = None
        self._typed = ""

    def submit(self) -> None:
        text = self.text()
        self.reset_input()
        self.console.submit(text)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if self.console.app.confirmation is not None and key == Qt.Key.Key_Escape:
            self.reset_input()
            self.console.submit("")
            return
        if self.console.app.confirmation is None and key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            history = self.console.input_history()
            if not history:
                return
            if self._history_index is None:
                self._typed = self.text()
                self._history_index = len(history)
            step = -1 if key == Qt.Key.Key_Up else 1
            self._history_index = max(0, min(self._history_index + step, len(history)))
            self.setText(self._typed if self._history_index == len(history) else history[self._history_index])
            return
        super().keyPressEvent(event)
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # QLineEdit may propagate Return after emitting returnPressed. The
            # command it just submitted may already have armed key capture.
            event.accept()


class Ghost(QWidget):
    def __init__(self, parent: QWidget, artwork: s.Artwork, controller: Controller) -> None:
        super().__init__(parent)
        self.art = artwork
        self.app = controller
        self.piece_id = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()

    def position(self, piece_id: int | None, point: QPoint, size: int) -> None:
        self.piece_id = piece_id
        if piece_id is None:
            self.hide()
            return
        self.resize(size, size)
        self.move(self.parentWidget().mapFromGlobal(point) - QPoint(size // 2, size // 2))
        self.show()
        self.raise_()
        self.update()

    def paintEvent(self, event) -> None:
        if self.piece_id is None:
            return
        piece = self.app.match.shown.pieces[self.piece_id]
        painter = QPainter(self)
        painter.setOpacity(.53)
        self.art.piece(painter, QRectF(self.rect()), piece.owner, piece.current_type)
        if any(flag.carrier_id == piece.piece_id for flag in self.app.match.shown.flags.values()):
            size = self.width() * .34
            self.art.flag(painter, QRectF(self.width() - size, 0, size, size))


class Promotion(QWidget):
    """Captures the entire client area so an outside click cannot place an order."""

    def __init__(self, parent: QWidget, artwork: s.Artwork, controller: Controller) -> None:
        super().__init__(parent)
        self.art = artwork
        self.app = controller
        self.previous_focus = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.choices = ()
        self.point = QPoint()
        self.armed = None
        self.hide()

    def open(self, point, choices) -> None:
        self.previous_focus = self.window().focusWidget()
        self.selected = 0
        self.choices = choices
        self.point = self.parentWidget().mapFromGlobal(point)
        self.armed = None
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.setFocus(Qt.FocusReason.PopupFocusReason)

    def dismiss(self) -> None:
        self.choices = ()
        self.armed = None
        self.hide()
        if self.previous_focus is not None:
            self.previous_focus.setFocus()
        self.previous_focus = None

    def panel(self) -> QRectF:
        width, height = s.PROMOTION_CELL * len(self.choices), s.PROMOTION_CELL
        x = max(4, min(self.point.x() - width / 2, self.width() - width - 4))
        y = self.point.y() + 9
        if y + height > self.height() - 4:
            y = max(4, self.point.y() - height - 9)
        return QRectF(x, y, width, height)

    def _index(self, point: QPointF) -> int | None:
        panel = self.panel()
        if panel.contains(point) and point.x() < panel.right():
            return int((point.x() - panel.left()) // s.PROMOTION_CELL)
        return None

    def paintEvent(self, event) -> None:
        if not self.choices:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        panel = self.panel()
        painter.setPen(s.MUTED)
        painter.setBrush(QColor(s.PANEL))
        painter.drawRoundedRect(panel, 5, 5)
        side = self.app.match.live.pieces[self.choices[0].piece_id].owner
        for index, command in enumerate(self.choices):
            cell = s.PROMOTION_CELL
            if index == self.selected:
                painter.fillRect(QRectF(panel.x() + index * cell + 2, panel.y() + 2, cell - 4, cell - 4), s.SELECTED)
            self.art.piece(painter, QRectF(panel.x() + index * cell + 4, panel.y() + 4, cell - 8, cell - 8),
                           side, command.promotion)

    def mousePressEvent(self, event) -> None:
        self.armed = self._index(event.position()) if event.button() == Qt.MouseButton.LeftButton else None
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        index = self._index(event.position())
        choice = self.choices[index] if index is not None and index == self.armed else None
        self.dismiss()
        if choice is not None:
            self.app.mouse_order(choice)
        event.accept()

    def focusNextPrevChild(self, forward: bool) -> bool:
        if not self.choices:
            return super().focusNextPrevChild(forward)
        self.selected = (self.selected + (1 if forward else -1)) % len(self.choices)
        self.update()
        return True

    def keyPressEvent(self, event) -> None:
        if event.isAutoRepeat():
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.dismiss()
        elif event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            choice = self.choices[self.selected]
            self.dismiss()
            self.app.mouse_order(choice)
        event.accept()


class Window(QMainWindow):
    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.app = controller
        self.console = Console(controller, self._choose_file, self._exit_confirmed)
        self.console.write("Type help for commands.")
        self.art = s.Artwork()
        self.setWindowTitle("Regal Banners")
        self.resize(*s.WINDOW_SIZE)
        self.setMinimumSize(*s.MINIMUM_WINDOW)
        self.setStyleSheet(s.STYLESHEET)
        self.root = QWidget(objectName="root")
        self.setCentralWidget(self.root)
        self.gestures = Gestures(self.app, self._redraw, self._ghost, self._promote)
        self.board = Board(self.app, self.art, self.gestures)
        self.board.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.board.setAccessibleName("Game board")
        self.gestures.board = self.board
        self.offboards = {side: Offboard(self.app, self.art, self.gestures, side) for side in Side}
        self._header = QLabel()
        self._departures = QLabel()
        self._players = {side: QLabel() for side in Side}
        for label in self._players.values():
            label.setTextFormat(Qt.TextFormat.PlainText)
        self._statuses = {side: QLabel() for side in Side}
        self._scores = {side: QLabel() for side in Side}
        self.output = QTextEdit(readOnly=True)
        self.output.setFont(s.mono_font())
        self.output.setAccessibleName("Console output")
        self.input = ConsoleInput(self.console)
        self.prompt = QLabel(font=s.mono_font())
        self.record = QListWidget()
        self.record.setAccessibleName("Game Record")
        self.record.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.record.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.record.itemClicked.connect(self._select_record)
        self._build()
        self.ghost = Ghost(self.root, self.art, self.app)
        self.promotion = Promotion(self.root, self.art, self.app)
        self.hotkeys = HotkeyManager(self)
        self.console.bind_hotkey = self.hotkeys.start
        self._scope = None
        self._lines = ()
        self._record_key = None
        self._listed_replay = None
        self._scene_key = None
        self._transition = None
        self._timeline = None
        self._started_at = 0.0
        self._frame = None
        self._closed = False
        self._exit_approved = False
        self.app.on_change = self.refresh
        self._timer = QTimer(self, interval=20)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()
        self.input.setFocus()

    def _build(self) -> None:
        root = QHBoxLayout(self.root)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(0)
        root.addWidget(left, 1)

        play = QWidget()
        columns = QHBoxLayout(play)
        columns.setContentsMargins(19, 13, 16, 7)
        columns.setSpacing(15)
        left_layout.addWidget(play, 1)
        field = QVBoxLayout()
        field.setSpacing(5)
        columns.addLayout(field, 1)
        header = QHBoxLayout()
        self._header.setStyleSheet("font-size: 17px; font-weight: 600;")
        self._departures.setStyleSheet(f"color: {s.TONES['normal']};")
        header.addWidget(self._header)
        header.addStretch()
        header.addWidget(self._departures)
        field.addLayout(header)
        field.addLayout(self._player_bar(Side.BLACK))
        field.addWidget(self.board, 1)
        field.addLayout(self._player_bar(Side.WHITE))

        bench = self.bench = QWidget()
        bench.setFixedWidth(self._bench_width())
        bench.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        bench_layout = QVBoxLayout(bench)
        bench_layout.setContentsMargins(4, 0, 0, 0)
        columns.addWidget(bench)
        heading = QLabel("Off-board", objectName="panelHeading")
        heading.setStyleSheet("font-size: 14px; font-weight: 600;")
        bench_layout.addWidget(heading)
        for side in (Side.BLACK, Side.WHITE):
            label = QLabel(side.title(), objectName="panelHeading")
            label.setStyleSheet("font-size: 11px;")
            bench_layout.addWidget(label)
            scroll = QScrollArea(widgetResizable=True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
            scroll.setMinimumHeight(58)
            scroll.setAlignment(Qt.AlignmentFlag.AlignBottom if side is Side.WHITE else Qt.AlignmentFlag.AlignTop)
            scroll.setWidget(self.offboards[side])
            scroll.viewport().setAutoFillBackground(False)
            self.offboards[side].setAutoFillBackground(False)
            bench_layout.addWidget(scroll, 1)
            if side is Side.BLACK:
                bench_layout.addSpacing(10)

        console = self.console_panel = QFrame(objectName="console")
        console.setMinimumHeight(122)
        console.setMaximumHeight(183)
        console_layout = QVBoxLayout(console)
        console_layout.setContentsMargins(13, 7, 13, 8)
        console_layout.setSpacing(3)
        console_layout.addWidget(self.output, 1)
        line = QHBoxLayout()
        line.addWidget(self.prompt)
        line.addWidget(self.input, 1)
        console_layout.addLayout(line)
        left_layout.addWidget(console, 0)

        sidebar = self.sidebar = QFrame(objectName="sidebar")
        sidebar.setMinimumWidth(190)
        sidebar.setMaximumWidth(285)
        sidebar.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(13, 14, 12, 8)
        sidebar_layout.setSpacing(11)
        record_heading = QLabel("Game Record")
        record_heading.setStyleSheet("font-size: 17px; font-weight: 600;")
        sidebar_layout.addWidget(record_heading)
        sidebar_layout.addWidget(self.record, 1)
        root.addWidget(sidebar)

    def _player_bar(self, side: Side):
        bar = QHBoxLayout()
        bar.setSpacing(11)
        self._players[side].setStyleSheet("font-weight: 600;")
        self._scores[side].setStyleSheet("font-size: 21px; font-weight: 600;")
        self._scores[side].setMinimumWidth(30)
        self._scores[side].setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._statuses[side].setStyleSheet(f"color: {s.TONES['normal']};")
        bar.addWidget(self._players[side])
        bar.addStretch()
        bar.addWidget(self._statuses[side])
        bar.addWidget(self._scores[side])
        return bar

    def _choose_file(self, operation: str, mode: str) -> Path | None:
        self.hotkeys.cancel()
        mask = "Regal Banners TOML (*.toml);;All files (*)"
        if operation == "load":
            start = self.app.config.directory("load") if mode == "default" else Path.home()
            filename, _ = QFileDialog.getOpenFileName(self, "Load a position or game", str(start), mask)
        else:
            directory = self.app.config.directory("save")
            start = directory if directory.is_dir() else Path.home()
            dialog = QFileDialog(self, f"Save {operation}", str(start / f"{operation}.toml"), mask)
            dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
            dialog.setDefaultSuffix("toml")
            filename = dialog.selectedFiles()[0] if dialog.exec() else ""
        return Path(filename) if filename else None

    def _select_record(self, item: QListWidgetItem) -> None:
        if self.app.modal:
            self._record_key = None
            self.refresh()
            return
        label = item.data(Qt.ItemDataRole.UserRole)
        selected = self.app.match.cursor is not None and label == self.app.match.label(self.app.match.cursor)
        self.console.write(self.app.view("live" if selected else str(label)))
        self.refresh()

    def _ghost(self, piece_id, point) -> None:
        self.ghost.position(piece_id, point, int(self.board.geometry_for_board().cell * s.PIECE_SCALE))

    def _promote(self, point, choices) -> None:
        self.hotkeys.cancel()
        self.board.hide_hover()
        for area in self.offboards.values():
            area.hide_hover()
        self.promotion.open(point, choices)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "bench"):
            self.bench.setFixedWidth(self._bench_width())
        if hasattr(self, "promotion") and self.promotion.isVisible():
            self.promotion.setGeometry(self.root.rect())
        if hasattr(self, "_record_key"):
            QTimer.singleShot(0, self._resize_record_rows)

    def _bench_width(self) -> int:
        return max(126, min(182, round(self.width() * .15)))

    def _redraw(self) -> None:
        self.board.update()
        for area in self.offboards.values():
            area.update()

    def _update_record(self) -> None:
        match = self.app.match
        key = (id(match.replay), match.cursor)
        if self._record_key == key:
            return
        self._record_key = key
        if self._listed_replay is not match.replay:
            self.record.clear()
            self._listed_replay = match.replay
            for turn in match.turns:
                row = QListWidgetItem()
                row.setData(Qt.ItemDataRole.UserRole, turn.number)
                content = QWidget()
                content.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                layout = QVBoxLayout(content)
                layout.setContentsMargins(7, 7, 7, 8)
                layout.setSpacing(4)
                layout.addWidget(QLabel(f"{turn.number}.", styleSheet="font-weight: 600;"))
                lines = notation(turn)
                for line in lines:
                    label = QLabel(line.text, wordWrap=True, styleSheet=f"color: {s.TONES[line.tone]};")
                    layout.addWidget(label)
                row.setData(Qt.ItemDataRole.AccessibleTextRole, f"Turn {turn.number} " + " ".join(line.text for line in lines))
                self.record.addItem(row)
                self.record.setItemWidget(row, content)
            self._resize_record_rows()
        if match.cursor is None:
            self.record.setCurrentRow(-1)
            self.record.scrollToBottom()
        elif match.cursor == 0:
            self.record.setCurrentRow(-1)
            self.record.scrollToTop()
        else:
            self.record.setCurrentRow(match.cursor - 1)
            self.record.scrollToItem(self.record.currentItem())

    def _resize_record_rows(self) -> None:
        width = max(120, self.record.viewport().width() - self.record.verticalScrollBar().sizeHint().width())
        for index in range(self.record.count()):
            row = self.record.item(index)
            layout = self.record.itemWidget(row).layout()
            height = layout.heightForWidth(width) if layout.hasHeightForWidth() else layout.sizeHint().height()
            row.setSizeHint(QSize(width, max(32, height)))

    def _update_console(self) -> None:
        self.prompt.setText(self.console.prompt)
        lines = self.console.lines()
        if lines == self._lines:
            return
        self._lines = lines
        self.output.clear()
        cursor = self.output.textCursor()
        for index, line in enumerate(lines):
            if index:
                cursor.insertBlock()
            char_format = QTextCharFormat()
            char_format.setForeground(QColor(s.TONES[line.tone]))
            cursor.insertText(line.text, char_format)
        self.output.moveCursor(QTextCursor.MoveOperation.End)

    def _update_board(self, frame: Frame | None) -> None:
        match = self.app.match
        marks = self.app.marks()
        shown = frame.shown if frame is not None else match.shown
        label = match.label(match.index) if match.cursor is not None else shown.turn
        title = title_for_turn(label)
        if match.cursor is not None:
            title = f"Viewing {title}"
        if shown.result is not None:
            title += f"  ·  {result_text(shown.result, shown.score)}"
        self._header.setText(title)
        self._departures.setText(f"Departures: {shown.death_count}/{shown.rules.max_deaths}")
        for side in Side:
            bot = match.bot(side)
            self._players[side].setText(f"{side.title()} · {bot.name if bot is not None else 'Human'}")
            self._scores[side].setText(str(shown.score[side]))
            status = ""
            if match.cursor is None and shown.result is None:
                if frame is not None:
                    status = "Resolving"
                elif self.app.editor is side:
                    status = f"Ordering · {len(match.draft())}/{get_command_limit(match.live, side)}"
                elif match.ready(side):
                    status = "Ready"
                elif match.thinking(side):
                    status = "Thinking"
                else:
                    status = "Waiting"
            self._statuses[side].setText(status)
            bench_marks = marks if self.app.editor is side else ()
            self.offboards[side].show_frame(frame, bench_marks)
        self.board.show_frame(frame, marks)

    def refresh(self) -> None:
        if self._closed:
            return
        app, match = self.app, self.app.match
        app.tick()
        if app.transition is not self._transition:
            self._transition = app.transition
            self._timeline = build_timeline(self._transition) if self._transition is not None else None
            self._started_at = monotonic()
            self._frame = None
        if self._timeline is not None:
            elapsed = (monotonic() - self._started_at) * 1000 * self._transition.speed
            if elapsed >= self._timeline.duration:
                app.finish_animation(self._transition)
                self._timeline = self._transition = self._frame = None
            else:
                self._frame = self._timeline.sample(elapsed, reverse=self._transition.reverse)

        scope = (id(match.live), app.editor, match.cursor, app.modal, app.confirmation is not None)
        if scope != self._scope:
            self._scope = scope
            self.input.reset_input()
            self.gestures.reset()
            if self.promotion.isVisible():
                self.promotion.dismiss()
            for area in (self.board, *self.offboards.values()):
                area.hide_hover()
        scene_key = (scope, id(match.replay), id(app.transition), app.marks(),
                     tuple(app.config.get(key) for key in app.config.schema if key.startswith("board.")),
                     tuple((match.bot(side), match.ready(side), match.thinking(side)) for side in Side))
        if self._frame is not None or self._scene_key != scene_key:
            self._scene_key = scene_key
            self._update_board(self._frame)
        self._update_record()
        self._update_console()

    def _exit_confirmed(self) -> str:
        self._exit_approved = True
        QTimer.singleShot(0, self.close)
        return "Exiting Regal Banners."

    def closeEvent(self, event) -> None:
        self.hotkeys.cancel()
        self._timer.stop()
        if not self._exit_approved:
            yes, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
            dialog = QMessageBox(QMessageBox.Icon.Question, "Exit Regal Banners", "Exit Regal Banners?", yes | no, self)
            dialog.setOption(QMessageBox.Option.DontUseNativeDialog)
            dialog.button(yes).setText("Yes")
            dialog.button(no).setText("No")
            dialog.setDefaultButton(no)
            answer = dialog.exec()
            dialog.deleteLater()
            if answer != yes:
                event.ignore()
                self._timer.start()
                return
        self._closed = True
        self.hotkeys.detach()
        self.app.close()
        super().closeEvent(event)
