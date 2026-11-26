import json
import logging
import sys
from pathlib import Path
from threading import Event
from time import monotonic, sleep

import pytest

from engine import Action, Command, Side, get_observation
from game_app import bot_plugins
from game_app.bot_protocol import BotProcessError
from game_session import Match, SearchRequest


GOOD = """
from engine import Action, Command, Side
from game_session import Bot

BOT_API_VERSION = 1

def search(request):
    observation = request.observation
    assert request.depth is None
    if observation.required_deployment:
        return [observation.required_deployment]
    if observation.state.turn == 1:
        origin, target = ("e2", "e4") if observation.side is Side.WHITE else ("e7", "e5")
        return [Command(observation.state.board[origin].piece_id, Action.MOVE, target)]
    return []

def create_bot():
    return Bot("fixture", "External test fixture", search)
"""


def plugin(directory: Path, name: str, code: str) -> None:
    (directory / name).write_text(code, encoding="utf-8")


def discover(directory, reserved=()):
    return bot_plugins.discover_bots(directory, frozenset(reserved), Event(), logging.getLogger("test-bots"))


def await_search(match, side, timeout=8):
    deadline = monotonic() + timeout
    while match.thinking(side):
        if monotonic() >= deadline:
            pytest.fail("External Bot did not finish")
        messages = match.poll()
        if messages:
            return messages
        sleep(0.01)
    return ()


def test_discovery_is_ordered_and_each_failure_is_isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(bot_plugins, "PROBE_TIMEOUT", 1.8)
    plugin(tmp_path, "01.py", GOOD)
    plugin(tmp_path, "02.py", GOOD.replace("External test fixture", "Duplicate"))
    plugin(tmp_path, "03.py", GOOD.replace("fixture", "reserved"))
    plugin(tmp_path, "04.py", "BOT_API_VERSION = 2")
    plugin(tmp_path, "05.py", "BOT_API_VERSION = 1\n(")
    plugin(tmp_path, "06.py", "BOT_API_VERSION = 1\nimport regal_dependency_does_not_exist")
    plugin(tmp_path, "07.py", GOOD.replace("return Bot(", "return dict("))
    plugin(tmp_path, "08.py", "BOT_API_VERSION = 1\nfrom time import sleep\nsleep(60)")
    plugin(tmp_path, "09.py", GOOD.replace('"fixture"', '"second"'))
    (tmp_path / "subfolder").mkdir()
    plugin(tmp_path / "subfolder", "hidden.py", GOOD.replace('"fixture"', '"hidden"'))

    result = discover(tmp_path, ("reserved",))
    assert [(bot.bot_id, bot.name) for bot in result.bots] == [
        ("fixture", "External test fixture"), ("second", "External test fixture"),
    ]
    assert [issue.split(": ", 1)[0] for issue in result.issues] == [
        f"Bot file '{number:02}.py'" for number in range(2, 9)
    ]
    assert [detail for detail in ("Duplicate Bot ID", "BOT_API_VERSION", "SyntaxError",
                                  "unavailable module", "Invalid create_bot", "timed out")
            if any(detail in issue for issue in result.issues)] == [
        "Duplicate Bot ID", "BOT_API_VERSION", "SyntaxError", "unavailable module", "Invalid create_bot", "timed out",
    ]


def test_real_worker_gets_only_observation_and_advances_a_valid_round(tmp_path, monkeypatch, caplog):
    plugin(tmp_path, "含 空格.py", GOOD)
    request_messages = []
    exchange = bot_plugins._exchange

    def monitor(request, *args):
        request_messages.append(request)
        return exchange(request, *args)

    monkeypatch.setattr(bot_plugins, "_exchange", monitor)
    monkeypatch.chdir(tmp_path)
    bot, = discover(tmp_path).bots
    match = Match()
    try:
        match.set_draft((Command(13, Action.MOVE, "e3"),))
        match.change_player(Side.BLACK, bot)
        assert not await_search(match, Side.BLACK)
        assert match.ready(Side.BLACK) and match.live.turn == 1
        request = request_messages[-1]
        assert set(request) == {"id", "mode", "path", "digest", "bot_id", "side", "turn",
                                "observation", "depth", "seconds"}
        assert set(request["observation"]) == {"state", "side", "command_limit", "required_deployment"}
        assert '"target": "e3"' not in json.dumps(request) and "e2→e3" not in caplog.text
        match.commit()
        turn = match.settle()
        assert turn.after.turn == 2 and turn.after.board["e5"].owner is Side.BLACK
    finally:
        match.close()


@pytest.mark.parametrize("body", [
    "import os; os._exit(17)",
    'raise RuntimeError("secret comparison e2-e4 should not appear")',
    'return ["not a Command"]',
    'return [Command(99, Action.MOVE, "e4")]',
])
def test_failed_worker_never_locks_or_settles(tmp_path, body, caplog):
    code = GOOD[:GOOD.index("def search")] + "def search(request):\n    " + body + GOOD[GOOD.index("\ndef create_bot"):]
    plugin(tmp_path, "bad.py", code)
    bot, = discover(tmp_path).bots
    match = Match()
    try:
        match.change_player(Side.BLACK, bot)
        assert await_search(match, Side.BLACK)
        assert not match.ready(Side.BLACK) and match.live.turn == 1
        assert "secret comparison" not in caplog.text
        match.change_player(Side.BLACK, None)
        match.commit()
        match.commit()
        assert match.settle().after.turn == 2
    finally:
        match.close()


def test_hard_timeout_for_uncooperative_bot_then_repeat(tmp_path, monkeypatch, caplog):
    code = GOOD.replace("from game_session import Bot", "from game_session import Bot, SearchParameter")
    code = code.replace("    observation =",
                        '    from pathlib import Path\n    from time import sleep\n'
                        '    gate = Path(__file__).with_suffix(".failed")\n'
                        '    if not gate.exists():\n        gate.touch()\n        sleep(60)\n'
                        '    observation =')
    code = code.replace("fixture\", search)", "fixture\", search, time=SearchParameter(1.5, 1, 2))")
    plugin(tmp_path, "hang.py", code)
    started = []
    spawn = bot_plugins._spawn

    def monitor(*args):
        started.append(spawn(*args))
        return started[-1]

    monkeypatch.setattr(bot_plugins, "_spawn", monitor)
    bot, = discover(tmp_path).bots
    match = Match()
    try:
        match.change_player(Side.BLACK, bot)
        assert await_search(match, Side.BLACK)
        assert "timed out" in caplog.text and (tmp_path / "hang.failed").exists()
        assert all(process.poll() is not None for process in started)
        assert not match.ready(Side.BLACK) and match.repeat(Side.BLACK)
        assert not await_search(match, Side.BLACK) and match.ready(Side.BLACK)
    finally:
        match.close()


@pytest.mark.parametrize("change", ["replace", "new", "takeback", "switch", "close"])
def test_invalidating_tasks_reaps_process_and_discards_result(tmp_path, monkeypatch, change):
    code = GOOD.replace("    observation =",
                        '    from pathlib import Path\n'
                        '    Path(__file__).with_suffix(".started").touch()\n'
                        '    request.cancelled.wait(5)\n'
                        '    Path(__file__).with_suffix(".cancelled").touch()\n'
                        '    observation =')
    plugin(tmp_path, "wait.py", code)
    started = []
    spawn = bot_plugins._spawn

    def monitor(*args):
        started.append(spawn(*args))
        return started[-1]

    monkeypatch.setattr(bot_plugins, "_spawn", monitor)
    bot, = discover(tmp_path).bots
    match = Match()
    try:
        match.commit()
        match.commit()
        match.settle()
        match.change_player(Side.BLACK, bot)
        deadline = monotonic() + 5
        marker = tmp_path / "wait.started"
        while not marker.exists() and monotonic() < deadline:
            sleep(0.01)
        assert marker.exists()
        if change == "replace":
            match.replace(match.replay)
        elif change == "switch":
            match.change_player(Side.BLACK, None)
        else:
            getattr(match, change)()
        match.close()
        marker = tmp_path / "wait.cancelled"
        while not marker.exists() and monotonic() < deadline:
            sleep(0.01)
        assert marker.exists()
        while any(process.poll() is None for process in started) and monotonic() < deadline:
            sleep(0.01)
        assert all(process.poll() is not None for process in started)
        assert not match.poll() and not match.ready(Side.BLACK)
    finally:
        match.close()


def test_worker_reply_identity_and_status_are_verified(tmp_path, monkeypatch):
    program = """
import sys
from pathlib import Path
from game_app.bot_protocol import read_message, write_message
directory = Path(sys.argv[1])
data = read_message(directory / "request.json")
write_message(directory / "response.json",
              {"id": "previous", "side": data["side"], "turn": data["turn"], "status": "ok", "result": []})
"""

    def bad_worker(directory):
        return bot_plugins.subprocess.Popen([sys.executable, "-B", "-c", program, str(directory)])

    monkeypatch.setattr(bot_plugins, "_spawn", bad_worker)
    match = Match()
    try:
        request = SearchRequest(get_observation(match.live, Side.WHITE), None, None, Event())
        with pytest.raises(BotProcessError, match="does not match"):
            bot_plugins._exchange(bot_plugins._request(tmp_path / "plugin.py", "a", "fixture", request), Event(), 3)
    finally:
        match.close()
