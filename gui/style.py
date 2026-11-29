"""Desktop palette, sizing, and bundled SVG rendering."""

from importlib.resources import files

from PySide6.QtCore import QByteArray, QRectF
from PySide6.QtGui import QColor, QFontDatabase, QPainter
from PySide6.QtSvg import QSvgRenderer

from engine import PieceType, Side

LIGHT_SQUARE = QColor("#e8e7db")
DARK_SQUARE = QColor("#a6ae9c")
SELECTED = QColor("#d9bf76")
TARGET = QColor(43, 63, 46, 124)
ATTACK_TARGET = QColor(109, 61, 66, 180)
MOVE = QColor(52, 99, 117, 180)
ATTACK = QColor(174, 66, 58, 192)
FAILED = QColor(76, 79, 76, 175)
FLAG = QColor("#927023")
HP = QColor("#406746")
EMPTY_HP = QColor("#8c8e80")
INK = QColor("#29342e")
MUTED = QColor("#53625a")
LINE = "#cfd1c8"
BACKGROUND = "#f7f7f3"
PANEL = "#fcfcf8"
TONES = {"normal": "#33403a", "input": "#303f46", "success": "#396648", "error": "#934039",
         "confirm": "#80601f", "departure": "#934039", "flag": "#80601f", "score": "#396648"}

WINDOW_SIZE = (1200, 800)
MINIMUM_WINDOW = (760, 575)
HOVER_MS = 500
PIECE_SCALE = 0.91
OFFBOARD_CELL = 57
PROMOTION_CELL = 55

STYLESHEET = f"""
QMainWindow, QWidget#root {{ background: {BACKGROUND}; color: #29342e; }}
QFrame#sidebar {{ border-left: 1px solid {LINE}; background: {PANEL}; }}
QFrame#console {{ border-top: 1px solid {LINE}; background: {PANEL}; }}
QTextEdit, QLineEdit, QListWidget, QScrollArea {{ border: 0; background: transparent; color: #29342e; }}
QLineEdit {{ padding: 3px 5px; selection-background-color: #d8e2d4; selection-color: #25352b; }}
QListWidget::item {{ border-bottom: 1px solid #eee; }}
QListWidget::item:selected {{ background: #dce5d9; color: #29342e; }}
QLabel#panelHeading {{ color: #53625a; }}
"""


def mono_font():
    return QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)


class Artwork:
    def __init__(self) -> None:
        assets = files("gui").joinpath("assets")
        names = {f"{side.lower()}-{kind.lower()}" for side in Side for kind in PieceType} | {"flag"}
        self.renderers = {}
        for name in sorted(names):
            renderer = QSvgRenderer(QByteArray(assets.joinpath(f"{name}.svg").read_bytes()))
            if not renderer.isValid():
                raise RuntimeError(f"Invalid bundled artwork: {name}.svg")
            self.renderers[name] = renderer

    def piece(self, painter: QPainter, rect: QRectF, side: Side, kind: PieceType) -> None:
        self.renderers[f"{side.lower()}-{kind.lower()}"].render(painter, rect)

    def flag(self, painter: QPainter, rect: QRectF) -> None:
        self.renderers["flag"].render(painter, rect)
