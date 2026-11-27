"""Private subprocess entry. Imports the selected plugin only in this process."""

import hashlib
import sys
from collections.abc import Sequence
from importlib.util import module_from_spec, spec_from_file_location
from inspect import isasyncgenfunction, iscoroutinefunction, signature
from pathlib import Path
from threading import Event, Thread
from time import sleep

from engine import Command
from engine.serialization import command_to_dict
from game_session import Bot, BotRegistry, SearchRequest

from .bot_protocol import (
    BOT_API_VERSION, MAX_SOURCE, POLL_INTERVAL, BotProcessError, fields, parameter_data,
    read_message, read_observation, write_message,
)


class _PluginFailure(Exception):
    pass


def _check_search(bot: Bot) -> None:
    search = bot.search
    for callable_ in (search, search.__call__):
        if iscoroutinefunction(callable_) or isasyncgenfunction(callable_):
            raise _PluginFailure("search_interface")
    try:
        parameters = signature(search)
    except (TypeError, ValueError):
        return  # Some native callables have no inspectable signature.
    try:
        parameters.bind(None)
    except TypeError as error:
        raise _PluginFailure("search_interface") from error


def _load(path: Path, digest: str) -> Bot:
    try:
        with path.open("rb") as stream:
            source = stream.read(MAX_SOURCE + 1)
    except OSError as error:
        raise _PluginFailure("source") from error
    if len(source) > MAX_SOURCE or hashlib.sha256(source).hexdigest() != digest:
        raise _PluginFailure("changed")
    try:
        spec = spec_from_file_location("_regal_external_bot", path)
        if spec is None:
            raise _PluginFailure("import")
        module = module_from_spec(spec)
        sys.modules[spec.name] = module
        exec(compile(source, str(path), "exec"), module.__dict__)
    except ModuleNotFoundError as error:
        raise _PluginFailure("dependency") from error
    except BaseException as error:
        raise _PluginFailure("import") from error
    try:
        if type(module.BOT_API_VERSION) is not int or module.BOT_API_VERSION != BOT_API_VERSION:
            raise ValueError
        bot = module.create_bot()
        BotRegistry().register(bot)
        if not bot.name.isprintable():
            raise ValueError
    except ModuleNotFoundError as error:
        raise _PluginFailure("dependency") from error
    except BaseException as error:
        raise _PluginFailure("factory") from error
    _check_search(bot)
    return bot


def _listen_for_cancel(directory: Path, cancelled: Event) -> None:
    marker = directory / "cancel"
    while directory.exists() and not marker.exists():
        sleep(POLL_INTERVAL)
    cancelled.set()


def _search(directory: Path, bot: Bot, request: dict) -> list[dict]:
    if request["bot_id"] != bot.bot_id:
        raise _PluginFailure("changed")
    try:
        observation, depth, seconds = read_observation(request["observation"]), request["depth"], request["seconds"]
        if observation.side.value != request["side"] or observation.state.turn != request["turn"]:
            raise BotProcessError("Invalid observation identity.")
        for name, parameter, value in (("depth", bot.depth, depth), ("time", bot.time, seconds)):
            if parameter is None and value is not None:
                raise BotProcessError("Unexpected search parameter.")
            if parameter is not None:
                parameter.validate(name, value)
    except (ValueError, TypeError, BotProcessError) as error:
        raise _PluginFailure("protocol") from error
    cancelled = Event()
    Thread(target=_listen_for_cancel, args=(directory, cancelled), daemon=True).start()
    try:
        commands = bot.search(SearchRequest(observation, depth, seconds, cancelled))
    except BaseException as error:
        raise _PluginFailure("search") from error
    if not isinstance(commands, Sequence) or isinstance(commands, (str, bytes, bytearray)):
        raise _PluginFailure("commands")
    try:
        if len(commands) > observation.command_limit or any(not isinstance(command, Command) for command in commands):
            raise ValueError
        return [command_to_dict(command) for command in commands]
    except BaseException as error:
        raise _PluginFailure("commands") from error


def _respond(directory: Path, request: dict) -> None:
    fields(request, "id", "mode", "path", "digest", "bot_id", "side", "turn", "observation", "depth", "seconds")
    identity = {key: request[key] for key in ("id", "side", "turn")}
    try:
        bot = _load(Path(request["path"]), request["digest"])
        if request["mode"] == "probe":
            result = {"bot_id": bot.bot_id, "name": bot.name, "depth": parameter_data(bot.depth),
                      "time": parameter_data(bot.time)}
        elif request["mode"] == "search":
            result = _search(directory, bot, request)
        else:
            raise _PluginFailure("protocol")
    except _PluginFailure as error:
        write_message(directory / "response.json", identity | {"status": "error", "result": error.args[0]})
    else:
        write_message(directory / "response.json", identity | {"status": "ok", "result": result})


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        return 2
    try:
        directory = Path(args[0])
        _respond(directory, read_message(directory / "request.json"))
    except (OSError, ValueError, BotProcessError):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
