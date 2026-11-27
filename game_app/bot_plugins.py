"""Discover external Bot files and supervise their one-task worker processes."""

import ast
import hashlib
import logging
import os
import secrets
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic

from engine import Command
from engine.serialization import command_from_dict
from game_session import Bot, BotRegistry, SearchRequest

from .bot_protocol import (
    BOT_API_VERSION, CANCEL_GRACE, DEFAULT_SEARCH_TIMEOUT, ERRORS, MAX_SOURCE, POLL_INTERVAL,
    PROBE_TIMEOUT, WORKER_ARGUMENT, BotProcessError, fields, observation_data, read_parameter,
    read_message, write_message,
)


def _plugin_digest(path: Path) -> str:
    with path.open("rb") as stream:
        source = stream.read(MAX_SOURCE + 1)
    if len(source) > MAX_SOURCE:
        raise BotProcessError("Plugin source exceeds 1 MiB.")
    syntax = ast.parse(source, filename=str(path))
    versions = [node.value for node in syntax.body
                if isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "BOT_API_VERSION"]
    if (len(versions) != 1 or not isinstance(versions[0], ast.Constant)
            or type(versions[0].value) is not int or versions[0].value != BOT_API_VERSION):
        raise BotProcessError(f"Expected a literal BOT_API_VERSION = {BOT_API_VERSION}.")
    return hashlib.sha256(source).hexdigest()


def _spawn(directory: Path) -> subprocess.Popen:
    argv = [sys.executable]
    env = None
    if getattr(sys, "frozen", False):
        argv.append(WORKER_ARGUMENT)
    else:
        argv.extend(("-B", "-P", "-m", "game_app.bot_worker"))
        app_root = str(Path(__file__).resolve().parents[1])
        env = os.environ | {"PYTHONPATH": os.pathsep.join(filter(None, (app_root, os.getenv("PYTHONPATH"))))}
    return subprocess.Popen(
        [*argv, str(directory)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _reap(process: subprocess.Popen, directory: Path) -> None:
    if process.poll() is not None:
        return
    try:
        (directory / "cancel").touch()
    except OSError:
        pass
    try:
        process.wait(CANCEL_GRACE)
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            process.wait(CANCEL_GRACE)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def _exchange(request: dict, cancelled: Event, timeout: float) -> object:
    deadline = monotonic() + timeout
    with TemporaryDirectory(prefix="regal-bot-") as temporary:
        directory = Path(temporary)
        if cancelled.is_set():
            raise BotProcessError("Bot task cancelled.")
        write_message(directory / "request.json", request)
        process = _spawn(directory)

        try:
            while True:
                if cancelled.is_set():
                    raise BotProcessError("Bot task cancelled.")
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise BotProcessError("Bot task timed out.")
                try:
                    exit_code = process.wait(timeout=min(POLL_INTERVAL, remaining))
                except subprocess.TimeoutExpired:
                    continue
                break
            if cancelled.is_set():
                raise BotProcessError("Bot task cancelled.")
            if exit_code != 0:
                raise BotProcessError(f"Bot worker exited with status {exit_code}.")
            try:
                response = fields(read_message(directory / "response.json"), "id", "side", "turn", "status", "result")
            except FileNotFoundError as error:
                raise BotProcessError("Bot worker did not return a response.") from error
            if any(type(response[key]) is not type(request[key]) or response[key] != request[key]
                   for key in ("id", "side", "turn")):
                raise BotProcessError("Bot response does not match the task.")
            if response["status"] == "ok":
                return response["result"]
            if response["status"] == "error" and isinstance(response["result"], str):
                raise BotProcessError(ERRORS.get(response["result"], "Invalid Bot worker error."))
            raise BotProcessError("Invalid Bot worker response status.")
        finally:
            _reap(process, directory)


def _request(path: Path, digest: str, bot_id: str | None = None, search: SearchRequest | None = None) -> dict:
    observation = search.observation if search is not None else None
    return {
        "id": secrets.token_hex(16), "mode": "probe" if search is None else "search",
        "path": str(path), "digest": digest, "bot_id": bot_id,
        "side": observation.side.value if observation is not None else None,
        "turn": observation.state.turn if observation is not None else None,
        "observation": observation_data(observation) if observation is not None else None,
        "depth": search.depth if search is not None else None,
        "seconds": search.seconds if search is not None else None,
    }


@dataclass(frozen=True, slots=True)
class _ExternalSearch:
    path: Path
    digest: str
    bot_id: str
    log: logging.Logger

    def __call__(self, search: SearchRequest) -> tuple[Command, ...]:
        request = _request(self.path, self.digest, self.bot_id, search)
        timeout = search.seconds if search.seconds is not None else DEFAULT_SEARCH_TIMEOUT
        try:
            reply = _exchange(request, search.cancelled, timeout)
            if not isinstance(reply, list) or len(reply) > search.observation.command_limit:
                raise BotProcessError("Expected a list of Bot commands within the command limit.")
            try:
                return tuple(command_from_dict(value) for value in reply)
            except ValueError as error:
                raise BotProcessError("Invalid Bot command fields.") from error
        except (OSError, BotProcessError) as error:
            message = str(error) if isinstance(error, BotProcessError) else type(error).__name__
            self.log.warning("Bot %s task %s failed: %s", self.bot_id, request["id"], message)
            raise BotProcessError(message) from error


@dataclass(frozen=True, slots=True)
class Discovery:
    bots: tuple[Bot, ...]
    issues: tuple[str, ...]


def discover_bots(directory: Path, reserved_ids: frozenset[str], cancelled: Event, log: logging.Logger) -> Discovery:
    """Probe regular Python files in stable order, isolating each failure."""
    try:
        paths = sorted((path for path in directory.iterdir() if path.suffix.lower() == ".py" and path.is_file()),
                       key=lambda path: (path.name.casefold(), path.name))
    except OSError as error:
        message = f"Could not scan Bot directory {str(directory)!r}: {type(error).__name__}."
        log.warning("%s", message)
        return Discovery((), (message,))
    registry = BotRegistry()
    issues = []
    for path in paths:
        if cancelled.is_set():
            break
        try:
            digest = _plugin_digest(path)
            metadata = fields(_exchange(_request(path, digest), cancelled, PROBE_TIMEOUT),
                              "bot_id", "name", "depth", "time")
            bot_id = metadata["bot_id"]
            if not isinstance(bot_id, str):
                raise BotProcessError("Invalid Bot ID.")
            if bot_id in reserved_ids or any(bot.bot_id == bot_id for bot in registry.available()):
                raise BotProcessError(f"Duplicate Bot ID: {bot_id!r}.")
            bot = Bot(bot_id, metadata["name"], _ExternalSearch(path, digest, bot_id, log),
                      read_parameter(metadata["depth"]), read_parameter(metadata["time"]))
            try:
                registry.register(bot)
            except ValueError as error:
                raise BotProcessError("Invalid Bot metadata.") from error
        except (OSError, BotProcessError, ValueError, SyntaxError, RecursionError) as error:
            if cancelled.is_set():
                break
            detail = str(error) if isinstance(error, BotProcessError) else type(error).__name__
            message = f"Bot file {path.name!r}: {detail}"
            log.warning("%s", message)
            issues.append(message)
        else:
            log.info("Registered Bot %s from %r.", bot.bot_id, path.name)
    return Discovery(registry.available(), tuple(issues))
