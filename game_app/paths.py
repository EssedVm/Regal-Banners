"""Locate user data independently of the working directory and packaged resources."""

import os
import sys
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "Regal Banners"
SAVES_DIRECTORY = "saves"
BOT_DIRECTORY = "bot"


def _windows_local_appdata() -> Path | None:
    from ctypes import WinDLL, byref, c_long, c_void_p, wstring_at
    from uuid import UUID

    ole = WinDLL("ole32")
    ole.CoInitializeEx.argtypes = (c_void_p, c_long)
    ole.CoInitializeEx.restype = c_long
    ole.CoTaskMemFree.argtypes = (c_void_p,)
    ole.CoTaskMemFree.restype = None
    ole.CoUninitialize.argtypes = ()
    ole.CoUninitialize.restype = None
    initialized = ole.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
    if initialized < 0 and initialized != -2147417850:  # RPC_E_CHANGED_MODE: COM is already initialized.
        return None
    result = c_void_p()
    try:
        lookup = WinDLL("shell32").SHGetKnownFolderPath
        lookup.argtypes = (c_void_p, c_long, c_void_p, c_void_p)
        lookup.restype = c_long
        folder = UUID("F1B32785-6FBA-4FCF-9D55-7B8E7F157091")
        # KF_FLAG_DONT_VERIFY also returns locations that have yet to be created.
        if lookup(folder.bytes_le, 0x4000, None, byref(result)) == 0 and result.value:
            return Path(wstring_at(result))
        return None
    finally:
        ole.CoTaskMemFree(result)
        if initialized >= 0:
            ole.CoUninitialize()


def system_data_root() -> Path:
    """Return the per-user data location used by the Python installation."""
    if sys.platform == "win32":
        known = _windows_local_appdata()
        if known is not None and known.is_absolute():
            return known / APP_NAME
        location = os.environ.get("LOCALAPPDATA")
        fallback = Path.home() / "AppData" / "Local"
    elif sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        location = os.environ.get("XDG_DATA_HOME")
        fallback = Path.home() / ".local" / "share"
    base = Path(location) if location else fallback
    return (base if base.is_absolute() else fallback) / APP_NAME


@dataclass(frozen=True, slots=True)
class AppPaths:
    root: Path

    def __post_init__(self) -> None:
        root = self.root.expanduser()
        if not root.is_absolute():
            raise ValueError("The data directory must be an absolute path.")
        object.__setattr__(self, "root", root.resolve())

    @classmethod
    def select(cls, data_dir: Path | None = None) -> "AppPaths":
        if getattr(sys, "frozen", False):
            if data_dir is not None:
                raise ValueError("--data-dir is only available for Python installations.")
            return cls(Path(sys.executable).resolve().parent)
        return cls(data_dir if data_dir is not None else system_data_root())

    @property
    def config_file(self) -> Path:
        return self.root / "config.toml"

    @property
    def bot_dir(self) -> Path:
        return self.root / BOT_DIRECTORY

    @property
    def saves_dir(self) -> Path:
        return self.root / SAVES_DIRECTORY

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"
