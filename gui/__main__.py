"""Launch the desktop application from Python or the installed entry point."""

import sys
from collections.abc import Sequence

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

from game_app.bootstrap import data_directory_parser, initialize_application
from game_app.paths import APP_NAME, AppPaths
from game_session import BotRegistry, Match

from .controller import Controller
from .errors import error_text
from .window import Window


def main(registry: BotRegistry | None = None, *, argv: Sequence[str] | None = None) -> int:
    parser = data_directory_parser("Launch Regal Banners.")
    args, qt_args = parser.parse_known_args(argv)
    try:
        paths = AppPaths.select(args.data_dir)
    except (OSError, ValueError, RuntimeError) as error:
        parser.error(str(error))
    startup = initialize_application(paths)
    app = QApplication([sys.argv[0], *qt_args])
    QCoreApplication.setApplicationName(APP_NAME)
    window = Window(Controller(Match(registry), startup.config))
    for error in startup.issues:
        window.console.write(f"Startup initialization failed. {error_text(error)}", "error")
    window.refresh()
    window.show()
    window.input.setFocus()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
