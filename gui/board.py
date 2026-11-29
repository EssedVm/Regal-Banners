"""Scaled board, scrollable off-board sprites, and shared mouse gestures."""

from collections import defaultdict
from dataclasses import dataclass, replace
from math import copysign, gcd, hypot

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QToolTip, QWidget

from engine import Action, Piece, Side

from . import style as s
from .animation import BoardView, Frame, Mark, PieceView
from .controller import Controller
from .record import piece_text

LEFT = Qt.MouseButton.LeftButton


def centered(point: QPointF, size: float) -> QRectF:
    return QRectF(point.x() - size / 2, point.y() - size / 2, size, size)


@dataclass(frozen=True, slots=True)
class BoardGeometry:
    rect: QRectF
    black_down: bool

    @property
    def cell(self) -> float:
        return self.rect.width() / 8

    def square(self, point: QPointF) -> str | None:
        if not self.rect.contains(point):
            return None
        col = int((point.x() - self.rect.x()) / self.cell)
        row = int((point.y() - self.rect.y()) / self.cell)
        if not 0 <= col < 8 or not 0 <= row < 8:
            return None
        return self.coordinate(col, row)

    def coordinate(self, col: int, row: int) -> str:
        return f"{'hgfedcba'[col] if self.black_down else 'abcdefgh'[col]}{row + 1 if self.black_down else 8 - row}"

    def center(self, square: str) -> QPointF:
        col, row = ord(square[0]) - ord("a"), 8 - int(square[1])
        if self.black_down:
            col, row = 7 - col, 7 - row
        return QPointF(self.rect.x() + (col + 0.5) * self.cell, self.rect.y() + (row + 0.5) * self.cell)


def arrow_lanes(marks: list[Mark]) -> dict[Mark, tuple[float, int]]:
    """Assign parallel lanes to collinear paths sharing at least one lattice interval."""
    lines = defaultdict(list)
    for mark in marks:
        if mark.origin is None or mark.origin == mark.target:
            continue
        start, end = sorted((mark.origin, mark.target))
        x, y = ord(start[0]), int(start[1])
        dx, dy = ord(end[0]) - x, int(end[1]) - y
        steps = gcd(dx, dy)
        dx, dy = dx // steps, dy // steps
        along = x * dx + y * dy
        lines[dx, dy, x * dy - y * dx].append((along, along + steps * (dx * dx + dy * dy), mark))

    result = {}
    for intervals in lines.values():
        # Components that only meet at an endpoint use independent lanes.
        component = []
        ends = []
        for start, end, mark in sorted(intervals, key=lambda item: (item[0], item[1], item[2].piece_id)):
            if ends and start >= max(ends):
                _place_lanes(component, len(ends), result)
                component, ends = [], []
            lane = next((i for i, last in enumerate(ends) if last <= start), len(ends))
            if lane == len(ends):
                ends.append(end)
            else:
                ends[lane] = end
            component.append((mark, lane))
        _place_lanes(component, len(ends), result)
    return result


def _place_lanes(component, count, result):
    for mark, lane in component:
        offset = (lane - (count - 1) / 2) * min(.32, .78 / count)
        # The painter's normal reverses when the command runs in the opposite direction.
        result[mark] = (offset if mark.origin < mark.target else -offset, count)


class Gestures:
    def __init__(self, app: Controller, changed, ghost, promote) -> None:
        self.app = app
        self.changed = changed
        self.ghost = ghost
        self.promote = promote
        self.board: Board | None = None
        self.selected: int | None = None
        self._pressed: tuple[int | None, QPoint] | None = None
        self.dragging: int | None = None

    def select(self, piece_id: int | None) -> None:
        self.selected = piece_id
        self.changed()

    def reset(self) -> None:
        self.selected = self.dragging = self._pressed = None
        self.ghost(None, QPoint())
        QToolTip.hideText()

    def press(self, piece_id: int | None, point: QPoint) -> None:
        if self.app.editor is not None:
            self._pressed = piece_id, point

    def move(self, point: QPoint) -> None:
        if self._pressed is None or self.app.editor is None:
            return
        actor, start = self._pressed
        if (self.dragging is None and actor is not None
                and (point - start).manhattanLength() >= QApplication.startDragDistance()
                and self.app.mouse_targets(actor)):
            self.dragging = actor
            self.select(None)
            QToolTip.hideText()
        if self.dragging is not None:
            self.ghost(self.dragging, point)

    def release(self, piece_id: int | None, point: QPoint) -> None:
        if self._pressed is None:
            return
        actor = self.dragging
        self._pressed = self.dragging = None
        self.ghost(None, point)
        if self.app.editor is None:
            return
        target = self.board.geometry_for_board().square(QPointF(self.board.mapFromGlobal(point)))
        if actor is not None:
            self._target(actor, target)
        elif self.selected is not None and self._target(self.selected, target):
            pass
        elif piece_id is not None and self.app.mouse_selectable(piece_id):
            self.select(piece_id if piece_id != self.selected else None)
        else:
            self.select(None)

    def _target(self, piece_id: int, target: str | None) -> bool:
        choices = self.app.mouse_targets(piece_id).get(target, ())
        if not choices:
            return False
        self.select(None)
        if len(choices) > 1:
            point = self.board.geometry_for_board().center(target).toPoint()
            self.promote(self.board.mapToGlobal(point), choices)
        else:
            self.app.mouse_order(choices[0])
        return True


class PieceSurface(QWidget):
    def __init__(self, app: Controller, art: s.Artwork, gestures: Gestures) -> None:
        super().__init__()
        self.app = app
        self.art = art
        self.gestures = gestures
        self.setMouseTracking(True)
        self.frame: Frame | None = None
        self.marks: tuple[Mark, ...] = ()
        self._hover_id = None
        self._hover_point = QPoint()
        self._hover = QTimer(self, singleShot=True, interval=s.HOVER_MS)
        self._hover.timeout.connect(self._tooltip)

    def piece_at(self, point: QPointF) -> int | None:
        raise NotImplementedError

    def _tooltip(self) -> None:
        if (self._hover_id is not None and self.frame is None and not self.app.modal
                and self.gestures.dragging is None and self.app.config.get("board.tooltips")):
            state = self.app.match.shown
            QToolTip.showText(self._hover_point, piece_text(state, state.pieces[self._hover_id]), self)

    def hide_hover(self) -> None:
        if self._hover_id is not None:
            QToolTip.hideText()
        self._hover_id = None
        self._hover.stop()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == LEFT:
            self.hide_hover()
            self.gestures.press(self.piece_at(event.position()), event.globalPosition().toPoint())
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        point = event.globalPosition().toPoint()
        if event.buttons() & LEFT:
            self.gestures.move(point)
            return
        hover_id = self.piece_at(event.position())
        if hover_id != self._hover_id:
            self.hide_hover()
            self._hover_id = hover_id
            self._hover_point = point
            if hover_id is not None:
                self._hover.start()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == LEFT:
            self.gestures.release(self.piece_at(event.position()), event.globalPosition().toPoint())
            event.accept()

    def leaveEvent(self, event) -> None:
        self.hide_hover()

    def show_frame(self, frame: Frame | None, marks: tuple[Mark, ...]) -> None:
        self.frame, self.marks = frame, marks
        if frame is not None or not self.app.config.get("board.tooltips"):
            self.hide_hover()
        self.update()


class Board(PieceSurface):
    def geometry_for_board(self) -> BoardGeometry:
        margin = 24 if self.app.config.get("board.coordinates") else 4
        size = float(max(8, min(self.width() - margin - 7, self.height() - margin - 4)))
        left = (self.width() - size + margin - 7) / 2
        return BoardGeometry(QRectF(left, (self.height() - size - margin) / 2, size, size),
                             self.app.config.get("board.orientation") == "black")

    def piece_at(self, point: QPointF) -> int | None:
        square = self.geometry_for_board().square(point)
        piece = self.app.match.shown.board.get(square)
        return piece.piece_id if piece is not None else None

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        geometry = self.geometry_for_board()
        cell = geometry.cell
        shown = self.app.match.shown
        selected = shown.pieces.get(self.gestures.selected)
        for row in range(8):
            for col in range(8):
                square = geometry.coordinate(col, row)
                color = s.LIGHT_SQUARE if (row + col) % 2 == 0 else s.DARK_SQUARE
                if selected is not None and selected.position == square:
                    color = s.SELECTED
                painter.fillRect(centered(geometry.center(square), cell), color)
        if self.app.config.get("board.coordinates"):
            self._coordinates(painter, geometry)

        if self.frame is None:
            view = BoardView.from_state(shown)
            self._scene(painter, geometry, view)
            self._marks(painter, geometry, view, [(mark, 1.0) for mark in self.marks])
        else:
            self._frame(painter, geometry, self.frame)

        if selected is not None and self.frame is None:
            for target, choices in self.app.mouse_targets(selected.piece_id).items():
                color = s.ATTACK_TARGET if choices[0].action is Action.ATTACK else s.TARGET
                occupied = target in shown.board
                painter.setBrush(Qt.BrushStyle.NoBrush if occupied else color)
                painter.setPen(QPen(color, max(2, cell * 0.045)) if occupied else Qt.PenStyle.NoPen)
                painter.drawEllipse(centered(geometry.center(target), cell * (0.84 if occupied else 0.22)))

    def _coordinates(self, painter: QPainter, geometry: BoardGeometry) -> None:
        painter.setPen(s.MUTED)
        rect, cell = geometry.rect, geometry.cell
        align = Qt.AlignmentFlag.AlignCenter
        for index in range(8):
            file = geometry.coordinate(index, 7)[0]
            rank = geometry.coordinate(0, index)[1]
            painter.drawText(QRectF(rect.left() + index * cell, rect.bottom(), cell, 22), align, file)
            painter.drawText(QRectF(rect.left() - 22, rect.top() + index * cell, 19, cell), align, rank)

    def _ground(self, painter: QPainter, geometry: BoardGeometry, square: str, occupied: bool, opacity: float) -> None:
        cell = geometry.cell
        point = geometry.center(square)
        if occupied:
            point += QPointF(-0.27 * cell, 0.10 * cell)
        painter.setOpacity(opacity)
        self.art.flag(painter, centered(point, cell * (0.49 if occupied else 0.76)))
        painter.setOpacity(1)

    def _piece(self, painter: QPainter, geometry: BoardGeometry, point: QPointF, piece: PieceView,
               carrying: bool | float, opacity: float = 1) -> None:
        cell = geometry.cell
        painter.setOpacity(opacity)
        self.art.piece(painter, centered(point, s.PIECE_SCALE * cell), piece.owner, piece.current_type)
        if piece.hp < piece.max_hp:
            width = cell * 0.13
            x = point.x() - ((piece.max_hp - 1) * width * 1.17 + width) / 2
            for index in range(piece.max_hp):
                color = s.HP if index < piece.hp else s.EMPTY_HP
                painter.fillRect(QRectF(x + index * width * 1.17, point.y() + cell * .37, width, cell * .053), color)
        if carrying:
            painter.setOpacity(opacity * carrying)
            self.art.flag(painter, centered(point + QPointF(cell * .31, -cell * .30), cell * .35))
        painter.setOpacity(1)

    def _scene(self, painter: QPainter, geometry: BoardGeometry, view: BoardView, opacity: float = 1) -> None:
        board = view.board
        for square in sorted(view.ground_flags):
            self._ground(painter, geometry, square, square in board, opacity)
        for piece in board.values():
            self._piece(painter, geometry, geometry.center(piece.position), piece, piece.piece_id in view.carriers, opacity)

    def _frame(self, painter: QPainter, geometry: BoardGeometry, frame: Frame) -> None:
        segment, progress = frame.segment, frame.progress
        before, after = segment.before, segment.after
        if segment.dissolve:
            self._scene(painter, geometry, before if progress < 0.5 else after, abs(1 - 2 * progress))
            return
        occupied = frame.shown.board
        for square in sorted(before.ground_flags | after.ground_flags):
            visibility = (1 - progress) * (square in before.ground_flags) + progress * (square in after.ground_flags)
            self._ground(painter, geometry, square, square in occupied, visibility)
        for piece_id, old in before.pieces.items():
            new = after.pieces[piece_id]
            carried = (1 - progress) * (piece_id in before.carriers) + progress * (piece_id in after.carriers)
            if old.on_board and new.on_board:
                point = geometry.center(old.position) * (1 - progress) + geometry.center(new.position) * progress
                if old.current_type != new.current_type:
                    self._piece(painter, geometry, point, old, carried, 1 - progress)
                    self._piece(painter, geometry, point, new, carried, progress)
                else:
                    self._piece(painter, geometry, point, new if segment.immediate_damage or progress >= 0.5 else old, carried)
            elif old.on_board:
                if segment.immediate_damage and new.hp == 0:
                    old = replace(old, hp=0)
                self._piece(painter, geometry, geometry.center(old.position), old, carried, 1 - progress)
            elif new.on_board:
                self._piece(painter, geometry, geometry.center(new.position), new, carried, progress)
        marks = [(mark, 1.0) for mark in segment.marks]
        for mark in segment.fading:
            moving = mark.action in (Action.MOVE, Action.CASTLE, Action.PAWN_SWAP) and not mark.failed
            marks.append((mark, float(progress < 1) if moving else 1 - progress))
        self._marks(painter, geometry, before, marks)
        for ray in segment.rays:
            start, end = geometry.center(ray.origin), geometry.center(ray.target)
            length = progress if segment.extending else 1
            opacity = 1 if segment.extending else 1 - progress
            if segment.simultaneous_rays:
                length = min(1, 2 * progress)
                opacity = min(1, 2 * (1 - progress))
            painter.setOpacity(opacity)
            painter.setPen(QPen(s.ATTACK, max(2, geometry.cell * .09), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(start, start + (end - start) * length)
            painter.setOpacity(1)

    def _marks(self, painter: QPainter, geometry: BoardGeometry, view: BoardView,
               marks: list[tuple[Mark, float]]) -> None:
        lanes = arrow_lanes([mark for mark, opacity in marks if opacity > 0])
        for mark, opacity in marks:
            self._mark(painter, geometry, mark, view, opacity, *lanes.get(mark, (0, 1)))

    def _mark(self, painter: QPainter, geometry: BoardGeometry, mark: Mark, view: BoardView,
              opacity: float, lane: float, count: int) -> None:
        if opacity <= 0:
            return
        painter.setOpacity(opacity)
        cell = geometry.cell
        target = geometry.center(mark.target)
        color = s.FAILED if mark.failed else s.ATTACK if mark.action is Action.ATTACK else s.MOVE
        pen_style = Qt.PenStyle.DashLine if mark.failed else Qt.PenStyle.SolidLine
        width = .067 if count == 1 else min(.046, .48 / count)
        painter.setPen(QPen(color, cell * width, pen_style, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if mark.action is Action.DEPLOY:
            piece = view.pieces[mark.piece_id]
            painter.setOpacity(opacity * 0.5)
            self.art.piece(painter, centered(target, cell * 0.85), piece.owner, piece.base_type)
            if mark.failed:
                painter.drawRect(centered(target, cell * .72))
        elif mark.action is Action.PICK_FLAG:
            painter.setPen(QPen(s.FAILED if mark.failed else s.FLAG, cell * .052, pen_style))
            painter.drawEllipse(centered(target, cell * .78))
        else:
            origin = geometry.center(mark.origin)
            delta = target - origin
            length = hypot(delta.x(), delta.y())
            unit = delta / length
            normal = QPointF(-unit.y(), unit.x())
            if mark.action is Action.PAWN_SWAP and count == 2:
                lane = copysign(.28, lane)
            offset = normal * (cell * lane)
            start = origin + offset + unit * (cell * .13)
            end = target + offset - unit * (cell * .18)
            path = QPainterPath(start)
            if mark.action is Action.PAWN_SWAP:
                control = (start + end) / 2 + normal * (cell * copysign(.10, lane))
                path.quadTo(control, end)
                tangent = end - control
                unit = tangent / hypot(tangent.x(), tangent.y())
                normal = QPointF(-unit.y(), unit.x())
            else:
                path.lineTo(end)
            head = .20 if count == 1 else min(.15, .5 / count)
            base = end - unit * (cell * head)
            wing = normal * (cell * head * .60)
            path.moveTo(base + wing)
            path.lineTo(end)
            path.lineTo(base - wing)
            painter.drawPath(path)
        painter.setOpacity(1)


class Offboard(PieceSurface):
    def __init__(self, app: Controller, art: s.Artwork, gestures: Gestures, side: Side) -> None:
        super().__init__(app, art, gestures)
        self.side = side
        self.setMinimumWidth(s.OFFBOARD_CELL)

    def _entries(self) -> list[tuple[Piece | PieceView, int, float]]:
        if self.frame is None:
            state = self.app.match.shown
            return [(piece, state.next_turn, 1.0) for piece in state.pieces.values()
                    if piece.owner is self.side and not piece.on_board]
        frame = self.frame
        before, after, p = frame.segment.before, frame.segment.after, frame.progress
        if frame.segment.dissolve:
            return [(piece, frame.shown.next_turn, abs(1 - 2 * p)) for piece in frame.shown.pieces.values()
                    if piece.owner is self.side and not piece.on_board]
        entries = []
        for piece_id, old in before.pieces.items():
            new = after.pieces[piece_id]
            if old.owner is self.side and not (old.on_board and new.on_board):
                if old.on_board:
                    entries.append((new, after.next_turn, p))
                elif new.on_board:
                    entries.append((old, before.next_turn, 1 - p))
                else:
                    view = frame.shown
                    entries.append((view.pieces[piece_id], view.next_turn, 1.0))
        return entries

    def _columns(self) -> int:
        return max(1, self.width() // s.OFFBOARD_CELL)

    def _offset(self, count: int, columns: int) -> int:
        rows = (count + columns - 1) // columns
        return max(0, self.height() - rows * s.OFFBOARD_CELL) if self.side is Side.WHITE else 0

    def piece_at(self, point: QPointF) -> int | None:
        if not self.rect().contains(point.toPoint()):
            return None
        size, columns = s.OFFBOARD_CELL, self._columns()
        entries = self._entries()
        col, row = int(point.x()) // size, (int(point.y()) - self._offset(len(entries), columns)) // size
        index = row * columns + col
        return entries[index][0].piece_id if col < columns and 0 <= index < len(entries) else None

    def _update_height(self) -> None:
        count, columns = len(self._entries()), self._columns()
        self.setMinimumHeight(max(1, (count + columns - 1) // columns) * s.OFFBOARD_CELL)

    def resizeEvent(self, event) -> None:
        self._update_height()

    def show_frame(self, frame: Frame | None, marks: tuple[Mark, ...]) -> None:
        super().show_frame(frame, marks)
        self._update_height()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        deployments = {mark.piece_id for mark in self.marks if mark.action is Action.DEPLOY}
        cell, columns = s.OFFBOARD_CELL, self._columns()
        entries = self._entries()
        offset = self._offset(len(entries), columns)
        for index, (piece, next_turn, opacity) in enumerate(entries):
            x, y = cell * (index % columns), offset + cell * (index // columns)
            remaining = max(0, piece.available_turn - next_turn)
            rect = QRectF(x + 2, y + 2, cell - 4, cell - 4)
            painter.setOpacity(opacity)
            if self.gestures.selected == piece.piece_id:
                painter.fillRect(rect, s.SELECTED)
            if piece.piece_id in deployments:
                painter.setPen(QPen(s.MOVE, 1.2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(rect, 4, 4)
            painter.setOpacity(opacity * (0.40 if remaining else 1))
            self.art.piece(painter, QRectF(x + 9, y + 2, 39, 39), piece.owner, piece.base_type)
            painter.setOpacity(opacity)
            painter.setPen(s.MUTED)
            painter.drawText(QRectF(x, y + 40, cell, 15), Qt.AlignmentFlag.AlignCenter, str(remaining))
