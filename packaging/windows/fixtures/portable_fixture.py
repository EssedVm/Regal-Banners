"""Release acceptance fixture. Copy into bot/ after extracting the ZIP."""

import bisect
import collections
import collections.abc
import dataclasses
import enum
import functools
import heapq
import itertools
import math
import operator
import random
import statistics
import sys
import time
import typing

from engine import Action, Command, Side
from game_session import Bot, SearchParameter

BOT_API_VERSION = 2


def search(request):
    assert getattr(sys, "frozen", False) and sys.executable.endswith("Regal Banners.exe")
    assert "PySide6.QtWidgets" not in sys.modules
    observation = request.observation
    if request.depth == 2:
        time.sleep(60)  # Exercise the host's timeout and forced cleanup.
    if observation.required_deployment:
        return (observation.required_deployment,)
    if observation.state.turn == 1 and observation.side is Side.BLACK:
        return (Command(observation.state.board["e7"].piece_id, Action.MOVE, "e5"),)
    return ()


def create_bot():
    return Bot("portable_fixture", "Portable test fixture", search,
               depth=SearchParameter(1, 1, 2), time=SearchParameter(2.0, 1, 5))
