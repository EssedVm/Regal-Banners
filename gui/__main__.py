"""Launch the desktop application from Python or the installed entry point."""

import sys
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QStandardPaths
from PySide6.QtWidgets import QApplication

from game_session import BotRegistry, Match

from .config import Config
from .controller import Controller
from .errors import error_text
from .window import Window


def main(registry: BotRegistry | None = None) -> int:
    app = QApplication(sys.argv)
    QCoreApplication.setApplicationName("Regal Banners")
    data = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))
    config = Config(data / "config.toml", data / "saves")
    window = Window(Controller(Match(registry), config))
    try:
        config.initialize()
        (data / "saves").mkdir(parents=True, exist_ok=True)
    except (OSError, ValueError) as error:
        window.console.write(f"Using default settings. {error_text(error)}", "error")
    window.refresh()
    window.show()
    window.input.setFocus()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
