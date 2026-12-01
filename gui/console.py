"""Command registry, input parsing, and per-audience console history."""

import re
from collections import deque
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Callable

from engine import DEFAULT_PROMOTION, PROMOTION_TYPES, Action, Command, PieceType, Side
from game_app.config import display
from game_app.hotkeys import HOTKEYS
from game_session import MatchError

from .controller import Controller
from .errors import error_text
from .record import piece_text, reason_text, turn_log


class UsageError(ValueError):
    pass


def tokenize(line: str) -> list[str]:
    """Read space-delimited words and double-quoted values, preserving backslashes."""
    pattern = r'"([^"]*)"|([^\s"]+)'
    position = 0
    tokens = []
    while position < len(line):
        if line[position].isspace():
            position += 1
            continue
        match = re.match(pattern, line[position:])
        if not match:
            raise UsageError("Use double quotes around arguments containing spaces.")
        position += match.end()
        if position < len(line) and not line[position].isspace():
            raise UsageError("Separate arguments with spaces.")
        tokens.append(match.group(1) if match.group(1) is not None else match.group(2))
    return tokens


def number(raw: str, *, zero: bool = False) -> int:
    if not re.fullmatch(r"[0-9]+", raw):
        raise UsageError
    try:
        value = int(raw)
    except ValueError as error:
        raise UsageError from error
    if value == 0 and not zero:
        raise UsageError
    return value


def square(raw: str) -> str:
    normalized = raw.lower()
    if not re.fullmatch("[a-h][1-8]", normalized):
        raise UsageError
    return normalized


def side_arg(raw: str) -> Side:
    try:
        return Side(raw.upper())
    except ValueError as error:
        raise UsageError from error


@dataclass(frozen=True, slots=True)
class CommandSpec:
    handler: str
    usage: str
    description: str
    details: str
    example: str
    private: bool = False


COMMANDS = {
    "exit": CommandSpec("exit", "exit", "Exit Regal Banners.", "Requires confirmation.", "exit"),
    "new": CommandSpec("new", "new [standard|current]", "Start a new game.",
                       "Defaults to standard. Current restarts from the displayed position. Requires confirmation.", "new current"),
    "view": CommandSpec("view", "view <turn|first|last|live>", "Choose a recorded position or return to live play.",
                        "A number is a recorded turn label. First begins at the initial position. No confirmation.", "view 12"),
    "forward": CommandSpec("forward", "forward [n]", "Browse forward through history.",
                           "Defaults to one positive step. One step beyond the latest position returns to live play. No confirmation.", "forward 2"),
    "back": CommandSpec("back", "back [n]", "Browse backward through history.",
                        "Defaults to one positive step. The first step from live play selects the latest position. No confirmation.", "back"),
    "inspect": CommandSpec("inspect", "inspect [turn] | inspect piece <square> | inspect id <piece_id> | inspect flags",
                           "Show a public turn, piece, or flag log.", "Defaults to the observed or latest recorded turn. No confirmation.", "inspect id 13"),
    "takeback": CommandSpec("takeback", "takeback", "Undo the latest completed turn.",
                            "Targets the live game even while observing. Requires confirmation.", "takeback"),
    "order": CommandSpec("order", f"order <from> <to> [{'|'.join(PROMOTION_TYPES)}] | order <square> | "
                         "order deploy <piece_id> <to>\n"
                         "       order remove <square|piece_id> | order clear | order list", "Edit or list your secret orders.",
                         "Live human ordering only. A single square picks up a flag. "
                         f"Promotion defaults to {DEFAULT_PROMOTION}. No confirmation.", "order e2 e4", True),
    "commit": CommandSpec("commit", "commit", "Lock your secret orders.",
                          "Live human ordering only. An empty set is accepted if legal. No confirmation.", "commit", True),
    "repeat": CommandSpec("repeat", "repeat [white|black]", "Restart Bot searches.",
                          "Defaults to all current Bots. Only in live play outside animation. No confirmation.", "repeat black"),
    "bots": CommandSpec("bots", "bots", "List available Bots.",
                        "Shows each registered Bot's name and capabilities. No confirmation.", "bots"),
    "player": CommandSpec("player", "player [white|black] [human|bot_id]", "Query or change player types.",
                          "Defaults to both sides. Changes require live mode, no animation, and confirmation.", "player black human"),
    "depth": CommandSpec("depth", "depth [white|black] [value]", "Query or set Bot search depth.",
                         "Defaults to both sides. New positive integer values apply on the next search. No confirmation.", "depth black 5"),
    "time": CommandSpec("time", "time [white|black] [seconds]", "Query or set Bot search time.",
                        "Defaults to both sides. New finite positive seconds apply on the next search. No confirmation.", "time white 2.5"),
    "run": CommandSpec("run", "run", "Start continuous Bot self-play.",
                       "Requires two Bots, live play and no active animation. No confirmation.", "run"),
    "pause": CommandSpec("pause", "pause", "Stop automatic Bot settlement.",
                         "Requires two Bots. Keeps in-progress searches and the current animation. No confirmation.", "pause"),
    "step": CommandSpec("step", "step", "Settle one turn of Bot self-play.",
                        "Requires two Bots, paused live play, and no active animation or pending step. No confirmation.", "step"),
    "save": CommandSpec("save", "save [position|game] [default|browse]", "Save a position or the live game.",
                        "Defaults to game and default. Position saves the displayed snapshot. Browse opens a save dialog.", "save position browse"),
    "load": CommandSpec("load", "load [default|browse]", "Validate and load a saved file.",
                        "Default opens the configured directory. Requires confirmation after validation.", "load"),
    "config": CommandSpec("configure", "config | config get <key> | config set <key> <value>\n"
                          "       config set hotkey.<action> | config reset <key|all> | config reload", "Read or change local settings.",
                          "No arguments lists all settings. Quote paths containing spaces. Reset all requires confirmation.", "config set animation.speed 2.0"),
    "help": CommandSpec("help", "help [command]", "Show command help.",
                        "Defaults to all commands. No confirmation.", "help order"),
}


@dataclass(frozen=True, slots=True)
class Line:
    text: str
    tone: str = "normal"
    input: bool = False


class Console:
    def __init__(self, controller: Controller, choose: Callable[[str, str], Path | None],
                 exit_confirmed: Callable[[], str] | None = None,
                 bind_hotkey: Callable[[str], str] | None = None) -> None:
        self.app = controller
        self.choose = choose
        self.exit_confirmed = exit_confirmed
        self.bind_hotkey = bind_hotkey
        self._logs = {audience: deque() for audience in (None, *Side)}
        self._sequence = 0
        controller.notify = self.write
        controller.on_round_reset = self.clear_private
        controller.on_player_reset = self.clear_side

    def _limit(self) -> int:
        return int(self.app.config.get("console.history_limit"))

    def _trim(self) -> None:
        for log in self._logs.values():
            excess = sum(line.input for _, line in log) - self._limit()
            while excess > 0:
                _, line = log.popleft()
                excess -= line.input
            output_limit = max(30, self._limit() * 4)
            while len(log) > output_limit:
                log.popleft()

    def write(self, message: str, tone: str = "normal", side: Side | None = None, *, input: bool = False) -> None:
        self._sequence += 1
        prefix = "Error: " if tone == "error" else ""
        self._logs[side].append((self._sequence, Line(prefix + message, tone, input)))
        self._trim()

    def clear_side(self, side: Side) -> None:
        self._logs[side].clear()

    def clear_private(self) -> None:
        for side in Side:
            self.clear_side(side)

    @property
    def prompt(self) -> str:
        return "view>" if self.app.match.cursor is not None else ">>>"

    def lines(self) -> tuple[Line, ...]:
        self._trim()
        side = self.app.editor
        public = self._logs[None]
        return tuple(line for _, line in (sorted((*public, *self._logs[side])) if side is not None else public))

    def input_history(self) -> tuple[str, ...]:
        return tuple(line.text.partition(" ")[2] for line in self.lines() if line.input)

    def submit(self, raw: str) -> None:
        text = raw.strip()
        app = self.app
        if app.confirmation is not None:
            try:
                message, tone = app.respond(text.lower())
                self.write(message, tone)
            except (ValueError, OSError) as error:
                self.write(error_text(error), "error")
        elif text:
            self._dispatch(text)
        app.tick()
        app.on_change()

    def _dispatch(self, raw: str) -> None:
        app = self.app
        if app.modal:
            self.write("Wait for file selection or validation to finish.", "error")
            return
        editor = app.editor
        try:
            name, *args = tokenize(raw)
        except UsageError as error:
            if editor is not None:
                self.write(f"{self.prompt} {raw}", "input", editor, input=True)
            first = raw.split(maxsplit=1)[0].strip('"').lower()
            spec = COMMANDS.get(first)
            self.write(f"Usage: {spec.usage}" if spec else str(error), "normal", editor)
            return
        name = name.lower()
        spec = COMMANDS.get(name)
        sensitive = spec is None or spec.private
        private = editor if sensitive else None
        # Keep even malformed order text off the public console outside live ordering.
        if not sensitive or private is not None:
            self.write(f"{self.prompt} {raw}", "input", private, input=True)
        if spec is None:
            self.write("Unknown command. Type help for available commands.", "error", private)
            return
        try:
            handler = getattr(self, spec.handler)
            result = handler(args)
        except UsageError:
            self.write(f"Usage: {spec.usage}", "normal", private)
        except (ValueError, OSError) as error:
            self.write(error_text(error), "error", private)
        else:
            if result:
                self.write(result, "success" if name in ("order", "commit", "save") else "normal",
                           private if name == "order" else None)

    def _options(self, args: list[str], *allowed: str) -> str:
        if len(args) > 1 or (args and args[0].lower() not in allowed):
            raise UsageError
        return args[0].lower() if args else allowed[0]

    def help(self, args: list[str]) -> str:
        if not args:
            return "\n".join(f"{name:<10} {spec.description}" for name, spec in COMMANDS.items())
        name = self._options(args, *COMMANDS)
        spec = COMMANDS[name]
        return f"Usage: {spec.usage}\n{spec.description} {spec.details}\nExample: {spec.example}"

    def exit(self, args: list[str]) -> None:
        if args:
            raise UsageError
        if self.exit_confirmed is None:
            raise MatchError("No application window is attached.")
        self.app.request("Exit Regal Banners?", self.exit_confirmed)

    def new(self, args: list[str]) -> None:
        mode = self._options(args, "standard", "current")
        source = self.app.match.shown if mode == "current" else None
        self.app.request(f"Start a new game from {'the displayed position' if source is not None else 'the standard opening'}? "
                         "Current history and pending orders will be discarded.", partial(self.app.new, source))

    def view(self, args: list[str]) -> str:
        if len(args) != 1:
            raise UsageError
        requested = args[0].lower()
        if requested not in ("first", "last", "live"):
            requested = str(number(requested, zero=True))
        return self.app.view(requested)

    def _step_size(self, args: list[str]) -> int:
        if len(args) > 1:
            raise UsageError
        return number(args[0]) if args else 1

    def forward(self, args: list[str]) -> str:
        return self.app.walk(self._step_size(args))

    def back(self, args: list[str]) -> str:
        return self.app.walk(-self._step_size(args))

    def inspect(self, args: list[str]) -> str:
        match = self.app.match
        shown = match.shown
        if not args:
            return turn_log(match.turns[match.index - 1]) if match.index else "No turn record available."
        topic = args[0].lower()
        if len(args) == 2 and topic == "piece":
            coordinate = square(args[1])
            piece = shown.board.get(coordinate)
            return piece_text(shown, piece) if piece else f"No piece at {coordinate}."
        if len(args) == 2 and topic == "id":
            piece_id = number(args[1])
            piece = shown.pieces.get(piece_id)
            return piece_text(shown, piece) if piece else f"Unknown piece ID: {piece_id}."
        if len(args) == 1 and topic == "flags":
            return "\n".join(f"Flag #{flag.flag_id} · spawn {flag.spawn_square} · {reason_text(flag.status)}"
                             + (f" · {position}" if (position := shown.flag_position(flag.flag_id)) else "")
                             + (f" · carrier #{flag.carrier_id}" if flag.carrier_id else "")
                             for flag in shown.flags.values()) or "No flags in this position."
        if len(args) != 1:
            raise UsageError
        label = number(topic, zero=True)
        turn = next((row for row in match.turns if row.number == label), None)
        return turn_log(turn) if turn is not None else "No turn record available."

    def takeback(self, args: list[str]) -> None:
        if args:
            raise UsageError
        if not self.app.match.turns:
            raise MatchError("No turn to undo.")
        self.app.request(f"Undo Turn {self.app.match.turns[-1].number} and discard all pending orders?",
                         self.app.takeback)

    def order(self, args: list[str]) -> str:
        if not args:
            raise UsageError
        app = self.app
        app.require_editor()
        match args[0].lower(), args[1:]:
            case "clear", []:
                return app.clear()
            case "list", []:
                return app.list_orders()
            case "remove", [origin]:
                actor = number(origin) if origin.isascii() and origin.isdecimal() else app.piece_id_at(square(origin))
                return app.remove(actor)
            case "deploy", [actor, target]:
                return app.edit(Command(number(actor), Action.DEPLOY, square(target)))
            case "clear" | "list" | "remove" | "deploy", _:
                raise UsageError
            case _, []:
                return app.edit(Command(app.piece_id_at(square(args[0])), Action.PICK_FLAG))
            case _, [target] | [target, _]:
                promotion = None
                if len(args) == 3:
                    symbol = args[2].upper()
                    if symbol not in PROMOTION_TYPES:
                        raise UsageError
                    promotion = PieceType(symbol)
                actor = app.piece_id_at(square(args[0]))
                return app.edit(app.command_for(actor, square(target), promotion))
            case _:
                raise UsageError

    def commit(self, args: list[str]) -> str:
        if args:
            raise UsageError
        return self.app.commit()

    def bots(self, args: list[str]) -> str:
        if args:
            raise UsageError
        lines = []
        for bot in self.app.match.registry.available():
            supported = [f"{name} {parameter.minimum}–{parameter.maximum}" for name in ("depth", "time")
                         if (parameter := getattr(bot, name)) is not None]
            lines.append(f"{bot.bot_id} · {bot.name} · {', '.join(supported) if supported else 'No search parameters'}")
        return "\n".join(lines) or "No bots available."

    def _live_action(self, *, allow_terminal: bool = False) -> None:
        if self.app.match.cursor is not None:
            raise MatchError("This action requires live mode.")
        if self.app.transition is not None:
            raise MatchError("Wait for the animation to finish.")
        if self.app.match.live.terminal and not allow_terminal:
            raise MatchError("The game is over.")

    def repeat(self, args: list[str]) -> str:
        if len(args) > 1:
            raise UsageError
        side = side_arg(args[0]) if args else None
        self._live_action()
        return "Bot search restarted." if self.app.repeat(side) else "No active bots."

    def player(self, args: list[str]) -> str | None:
        if len(args) > 2:
            raise UsageError
        match = self.app.match
        sides = (side_arg(args[0]),) if args else tuple(Side)
        if len(args) < 2:
            lines = []
            for side in sides:
                bot = match.bot(side)
                label = "Human" if bot is None else f"{bot.name} ({bot.bot_id})"
                params = ", ".join(f"{name} {value}" for name in ("depth", "time")
                                   if (value := match.parameter(side, name)) is not None)
                lines.append(f"{side.title()} · {label}" + (f" · {params}" if params else ""))
            return "\n".join(lines)
        side = sides[0]
        name = args[1].lower()
        bot = None if name == "human" else match.registry.get(name)
        if bot is match.bot(side):
            return f"{side.title()} player unchanged."
        self._live_action(allow_terminal=True)
        self.app.request(f"Change {side.title()} to {bot.name if bot is not None else 'Human'} and discard that side's orders?",
                         partial(self.app.change_player, side, bot))
        return None

    def depth(self, args: list[str]) -> str:
        return self._parameter(args, "depth")

    def time(self, args: list[str]) -> str:
        return self._parameter(args, "time")

    def _parameter(self, args: list[str], name: str) -> str:
        if len(args) > 2:
            raise UsageError
        match = self.app.match
        sides = (side_arg(args[0]),) if args else tuple(Side)
        if len(args) < 2:
            return "\n".join(f"{side.title()} {name}: {value if (value := match.parameter(side, name)) is not None else 'Unavailable'}"
                             for side in sides)
        side = sides[0]
        try:
            value = number(args[1]) if name == "depth" else float(args[1])
        except ValueError as error:
            raise UsageError from error
        match.set_parameter(side, name, value)
        return f"{side.title()} search {name} set to {value}. Changes apply to the next search."

    def _self_play(self, args: list[str]) -> None:
        if args:
            raise UsageError
        if not self.app.match.self_play:
            raise MatchError("This action requires two Bot players.")

    def run(self, args: list[str]) -> str:
        self._self_play(args)
        self._live_action()
        self.app.match.running, self.app.match.stepping = True, False
        return "Auto-play started."

    def pause(self, args: list[str]) -> str:
        self._self_play(args)
        self.app.match.pause()
        return "Auto-play paused."

    def step(self, args: list[str]) -> str:
        self._self_play(args)
        self._live_action()
        if self.app.match.running:
            raise MatchError("Pause auto-play before using step.")
        if self.app.match.stepping:
            raise MatchError("A single turn is already requested.")
        self.app.match.stepping = True
        return "One turn requested."

    def _browse(self, operation: str, mode: str) -> Path | None:
        self.app.browsing = True
        self.app.on_change()
        try:
            return self.choose(operation, mode)
        finally:
            self.app.browsing = False

    def save(self, args: list[str]) -> str:
        kind, mode = "game", "default"
        args = [arg.lower() for arg in args]
        if args and args[0] in ("position", "game"):
            kind = args.pop(0)
        mode = self._options(args, "default", "browse")
        path = self._browse(kind, "browse") if mode == "browse" else None
        return "Cancelled." if mode == "browse" and path is None else self.app.save(kind, path)

    def load(self, args: list[str]) -> str:
        mode = self._options(args, "default", "browse")
        path = self._browse("load", mode)
        return "Cancelled." if path is None else self.app.start_load(path)

    def configure(self, args: list[str]) -> str | None:
        config = self.app.config
        if not args:
            return "\n".join(f"{key} = {display(config.get(key))}" for key in config.schema)
        match args[0].lower(), args[1:]:
            case "get", [key]:
                key = key.lower()
                return f"{key} = {display(config.get(key))}"
            case "set", [key, value]:
                key = key.lower()
                config.set(key, value)
                return f"{key} = {display(config.get(key))}"
            case "set", [key]:
                section, _, action = key.lower().partition(".")
                if section != "hotkey" or action not in HOTKEYS:
                    raise UsageError
                if self.bind_hotkey is None:
                    raise MatchError("No application window is attached.")
                return self.bind_hotkey(action)
            case "reset", [key]:
                key = key.lower()
                if key == "all":
                    self.app.request("Reset all configuration settings?", self.reset_config)
                    return None
                config.reset(key)
                return f"{key} = {display(config.get(key))}"
            case "reload", []:
                config.reload()
                return "Configuration reloaded."
            case _:
                raise UsageError

    def reset_config(self) -> str:
        self.app.config.reset("all")
        return "Default configuration restored."
