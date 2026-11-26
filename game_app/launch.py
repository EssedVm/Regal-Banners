"""Dispatch the frozen executable before importing the Qt frontend."""

import sys

from .bot_protocol import WORKER_ARGUMENT


def main() -> int:
    if sys.argv[1:2] == [WORKER_ARGUMENT]:
        from .bot_worker import main as run_worker

        return run_worker(sys.argv[2:])
    from gui.__main__ import main as run_gui

    return run_gui()
