"""Locate user data independently of the working directory and packaged resources."""

import os
import sys
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "Regal Banners"
SAVES_DIRECTORY = "saves"
BOT_DIRECTORY = "bot"


def system_data_root() -> Path:
    """Return the per-user data location used by the Python installation."""
    if sys.platform == "win32":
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
