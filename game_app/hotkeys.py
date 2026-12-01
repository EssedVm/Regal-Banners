"""Portable single-key names and console bindings shared with Qt-free configuration."""

from string import ascii_uppercase, digits, punctuation


# action: (default key, console command)
HOTKEYS = {
    "commit": ("Space", "commit"),
    "clear": ("Shift", "order clear"),
    "back": ("A", "back"),
    "forward": ("D", "forward"),
}

NAMED_KEYS = (
    "Space", "Enter", "Shift", "Ctrl", "Alt", "Meta", "AltGr", "CapsLock", "NumLock", "ScrollLock",
    "Backspace", "Delete", "Insert", "Home", "End", "Left", "Up", "Right", "Down", "PageUp", "PageDown",
    "Pause", "Print", "Menu", *(f"F{n}" for n in range(1, 36)),
)
_NAMES = {key.lower(): key for key in (*NAMED_KEYS, *ascii_uppercase, *digits, *punctuation)}
_NAMES.update({"return": "Enter", "control": "Ctrl"})


def key_name(value: object) -> str:
    name = value.lower() if isinstance(value, str) and value.isascii() else ""
    if name in ("tab", "backtab", "esc", "escape"):
        raise ValueError(f"{value} is reserved.")
    if name not in _NAMES:
        raise ValueError("Expected a supported single key.")
    return _NAMES[name]
