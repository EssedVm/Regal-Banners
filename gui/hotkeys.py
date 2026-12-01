"""Window-scoped Qt input routing. Game actions enter through Console.submit."""

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QWidget

from game_app.hotkeys import HOTKEYS, key_name

from .errors import error_text


Event = QEvent.Type
Key = Qt.Key
Mod = Qt.KeyboardModifier
_MODIFIERS = {
    Key.Key_Shift: Mod.ShiftModifier, Key.Key_Control: Mod.ControlModifier,
    Key.Key_Alt: Mod.AltModifier, Key.Key_Meta: Mod.MetaModifier, Key.Key_AltGr: Mod.GroupSwitchModifier,
}
_TABS = (Key.Key_Tab, Key.Key_Backtab)
_POINTER = {
    Event.MouseButtonPress, Event.MouseButtonRelease, Event.MouseButtonDblClick, Event.MouseMove,
    Event.Wheel, Event.ContextMenu, Event.TouchBegin, Event.TouchUpdate, Event.TouchEnd,
    Event.DragEnter, Event.DragMove, Event.Drop,
}


def event_key(event) -> str:
    code = event.key()
    allowed = Mod.KeypadModifier | _MODIFIERS.get(code, Mod.NoModifier)
    if code not in _TABS and event.modifiers().value & ~allowed.value:
        raise ValueError("Press a single key without other modifiers.")
    if 33 <= code <= 126:
        return key_name(chr(code))
    qt_name = Key(code).name
    return key_name(qt_name[4:] if qt_name.startswith("Key_") else None)


class HotkeyManager(QObject):
    def __init__(self, window) -> None:
        super().__init__(window)
        self.window = window
        self.config = window.app.config
        self.action = None
        self._previous_focus = None
        # A consumed press can change mode. Its repeats and release still belong to it.
        self._consumed = set()
        QApplication.instance().installEventFilter(self)

    def detach(self) -> None:
        QApplication.instance().removeEventFilter(self)

    def start(self, action: str) -> str:
        if not self.available():
            raise ValueError("Activate the game window before binding a hotkey.")
        self.action = action
        self._previous_focus = self.window.focusWidget()
        return f"Press a key to bind to '{action}'. Esc to cancel."

    def available(self) -> bool:
        return (QApplication.activeWindow() is self.window and not self.window.isMinimized()
                and QApplication.applicationState() == Qt.ApplicationState.ApplicationActive
                and QApplication.activeModalWidget() is None and QApplication.activePopupWidget() is None
                and not self.window.promotion.isVisible())

    def _finish(self) -> None:
        self.action = None
        if self._previous_focus is not None and self.window.focusWidget() is not self._previous_focus:
            self._previous_focus.setFocus()
        self._previous_focus = None

    def cancel(self) -> None:
        if self.action is not None:
            self.window.console.write(f"Hotkey binding for '{self.action}' cancelled.")
            self._finish()

    def _capture(self, event) -> None:
        if event.key() == Key.Key_Escape:
            self.cancel()
            return
        config_key = f"hotkey.{self.action}"
        previous = self.config.get(config_key)
        try:
            name = event_key(event)
            self.config.set(config_key, name)
        except (ValueError, OSError) as error:
            self.window.console.write(error_text(error), "error")
            return
        self.window.console.write(f"Hotkey '{self.action}' changed from {previous} to {name}.\nConfiguration saved.")
        self._finish()

    def _mouse_focus(self, event) -> None:
        window = self.window
        point = event.globalPosition().toPoint()
        if window.console_panel.rect().contains(window.console_panel.mapFromGlobal(point)):
            y = window.input.mapFromGlobal(point).y()
            if 0 <= y < window.input.height():
                window.input.setFocus(Qt.FocusReason.MouseFocusReason)
            elif window.input.hasFocus():
                window.board.setFocus(Qt.FocusReason.MouseFocusReason)
        elif window.input.hasFocus() and any(
            area.rect().contains(area.mapFromGlobal(point)) for area in (window.bench, window.sidebar)
        ):
            window.board.setFocus(Qt.FocusReason.MouseFocusReason)

    def _command(self, event) -> str | None:
        if self.window.input.hasFocus():
            return None
        try:
            name = event_key(event)
        except ValueError:
            return None
        for action, (_, command) in HOTKEYS.items():
            if self.config.get(f"hotkey.{action}") == name:
                return command
        return None

    def _keyboard(self, event) -> bool:
        code, kind = event.key(), event.type()
        if kind == Event.KeyRelease:
            consumed = code in self._consumed
            if not event.isAutoRepeat():
                self._consumed.discard(code)
            return consumed or self.action is not None
        if event.isAutoRepeat() and code in self._consumed:
            return True
        command = None
        if self.action is None and code not in _TABS:
            command = self._command(event)
            if command is None:
                return False
        if kind == Event.ShortcutOverride or event.isAutoRepeat():
            return True

        self._consumed.add(code)
        if self.action is not None:
            self._capture(event)
        elif code in _TABS:
            target = self.window.board if self.window.input.hasFocus() else self.window.input
            target.setFocus(Qt.FocusReason.TabFocusReason)
        else:
            self.window.console.submit(command)
        return True

    def eventFilter(self, receiver, event) -> bool:
        kind = event.type()
        if receiver is self.window and (kind in (Event.WindowDeactivate, Event.WindowBlocked, Event.Hide)
                                       or kind == Event.WindowStateChange and self.window.isMinimized()):
            self.cancel()
            self._consumed.clear()
            return False
        if kind not in (Event.ShortcutOverride, Event.KeyPress, Event.KeyRelease, Event.InputMethod) and kind not in _POINTER:
            return False
        if self.action and kind in _POINTER and receiver is self.window.windowHandle() and self.available():
            return True
        if not isinstance(receiver, QWidget) or receiver.window() is not self.window or not self.available():
            return False
        if kind in _POINTER:
            if self.action:
                return True
            if kind == Event.MouseButtonPress:
                self._mouse_focus(event)
            return False
        if kind == Event.InputMethod:
            return self.action is not None
        if self._keyboard(event):
            event.accept()
            return True
        return False
