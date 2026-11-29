"""Launch the desktop application from Python or the installed entry point."""

import logging
import sys
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtWidgets import QApplication

from engine import new_game
from game_app.bootstrap import data_directory_parser, initialize_application
from game_app.bot_plugins import discover_bots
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
    registry = registry if registry is not None else BotRegistry()
    controller = Controller(Match(registry, state=new_game(startup.config.rules)), startup.config)
    window = Window(controller)
    for error in startup.issues:
        window.console.write(f"Startup initialization failed. {error_text(error)}", "error")
    log = logging.Logger("regal-banners.bots", level=logging.INFO)
    try:
        handler = logging.FileHandler(paths.logs_dir / "bots.log", encoding="utf-8", errors="backslashreplace")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    except OSError as error:
        handler = logging.NullHandler()
        window.console.write(f"Could not open the Bot log. {error_text(error)}", "error")
    log.addHandler(handler)
    cancelled = Event()
    loader = ThreadPoolExecutor(max_workers=1, thread_name_prefix="regal-bot-discovery")
    reserved = frozenset(bot.bot_id for bot in registry.available())
    discovery = loader.submit(discover_bots, startup.config.directory("bot"), reserved, cancelled, log)
    timer = QTimer(window)

    def register_bots() -> None:
        if not discovery.done():
            return
        timer.stop()
        try:
            result = discovery.result()
        except Exception:
            log.error("Bot discovery failed unexpectedly.")
            window.console.write("Bot discovery failed. See the Bot log for details.", "error")
            return
        for issue in result.issues:
            window.console.write(issue, "error")
        for bot in result.bots:
            try:
                registry.register(bot)
            except ValueError:
                window.console.write(f"Bot ID {bot.bot_id} is already registered.", "error")

    timer.timeout.connect(register_bots)
    timer.start(50)
    window.refresh()
    window.show()
    window.input.setFocus()
    try:
        return app.exec()
    finally:
        timer.stop()
        controller.close()
        cancelled.set()
        loader.shutdown(wait=True, cancel_futures=True)
        handler.close()


if __name__ == "__main__":
    raise SystemExit(main())
