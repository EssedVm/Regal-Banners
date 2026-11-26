"""Single-owner session state. Only Bot searches run on worker threads."""

from concurrent.futures import Future, ThreadPoolExecutor
from collections.abc import Sequence
from dataclasses import dataclass
from threading import Event

from engine import Command, GameState, Side, TurnResult, get_observation, validate_commands, validate_draft
from engine.serialization import Replay, VerifiedReplay, new_replay, record_turn

from .bots import Bot, BotRegistry, SearchRequest


class MatchError(ValueError):
    """An unavailable session action or an invalid submission."""


@dataclass(frozen=True, slots=True)
class Turn:
    before: GameState
    result: TurnResult

    @property
    def number(self) -> int:
        return self.before.turn

    @property
    def after(self) -> GameState:
        return self.result.state


@dataclass(slots=True)
class _Player:
    bot: Bot | None = None
    depth: int | None = None
    time: float | None = None
    orders: tuple[Command, ...] = ()
    ready: bool = False


@dataclass(frozen=True, slots=True)
class _Task:
    position: GameState
    future: Future[tuple[Command, ...]]
    cancelled: Event


def _search(bot: Bot, request: SearchRequest) -> tuple[Command, ...]:
    if request.cancelled.is_set():
        return ()
    result = bot.search(request)
    if not isinstance(result, Sequence) or isinstance(result, (str, bytes, bytearray)):
        raise MatchError("A Bot must return a sequence of commands.")
    return tuple(result)


class Match:
    def __init__(self, registry: BotRegistry | None = None, state: GameState | None = None) -> None:
        self._replay = VerifiedReplay(new_replay(state)).replay
        self.registry = registry if registry is not None else BotRegistry()
        self._players = {side: _Player() for side in Side}
        self._workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="regal-bot")
        self._tasks: dict[Side, _Task] = {}
        self._failed_starts: set[Side] = set()
        self._closed = False
        self._turns: list[Turn] = []
        self._cursor: int | None = None
        self.running = False
        self.stepping = False

    @property
    def replay(self) -> Replay:
        return self._replay

    @property
    def live(self) -> GameState:
        return self._replay.final_state

    @property
    def turns(self) -> tuple[Turn, ...]:
        return tuple(self._turns)

    @property
    def cursor(self) -> int | None:
        return self._cursor

    @property
    def index(self) -> int:
        return len(self._turns) if self._cursor is None else self._cursor

    @property
    def shown(self) -> GameState:
        return self.live if self._cursor is None else self.snapshot(self._cursor)

    @property
    def initial_label(self) -> int:
        return self._replay.initial_state.next_turn - 1

    def snapshot(self, index: int) -> GameState:
        return self._turns[index - 1].after if index else self._replay.initial_state

    def label(self, index: int) -> int:
        return self._turns[index - 1].number if index else self.initial_label

    def navigate(self, cursor: int | None) -> None:
        if cursor is not None:
            if not 0 <= cursor <= len(self._turns):
                raise MatchError("Position is outside the recorded history.")
            self.pause()
        self._cursor = cursor

    def bot(self, side: Side) -> Bot | None:
        return self._players[side].bot

    @property
    def self_play(self) -> bool:
        return all(self.bot(side) is not None for side in Side)

    def ready(self, side: Side) -> bool:
        return self._players[side].ready

    def thinking(self, side: Side) -> bool:
        return side in self._tasks

    @property
    def ordering_side(self) -> Side | None:
        if self.live.terminal:
            return None
        return next((side for side in Side if self.bot(side) is None and not self.ready(side)), None)

    @property
    def editor(self) -> Side | None:
        return self.ordering_side if self._cursor is None else None

    def draft(self) -> tuple[Command, ...]:
        side = self.editor
        return self._players[side].orders if side is not None else ()

    def set_draft(self, orders: Sequence[Command]) -> None:
        side = self.editor
        if side is None:
            raise MatchError("No human player can order now.")
        if not isinstance(orders, Sequence) or isinstance(orders, (str, bytes, bytearray)):
            raise MatchError("Expected a sequence of commands.")
        draft = tuple(orders)
        validation = validate_draft(self.live, side, draft)
        if not validation.valid:
            raise MatchError(" ".join(issue.message for issue in validation.issues))
        self._players[side].orders = draft

    def commit(self) -> Side:
        side = self.editor
        if side is None:
            raise MatchError("No human player can commit now.")
        player = self._players[side]
        validation = validate_commands(self.live, side, player.orders)
        if not validation.valid:
            raise MatchError(" ".join(issue.message for issue in validation.issues))
        player.ready = True
        return side

    def change_player(self, side: Side, bot: Bot | None) -> None:
        self._require_open()
        self._cancel(side)
        self._players[side] = _Player(
            bot, bot.depth.default if bot and bot.depth else None, bot.time.default if bot and bot.time else None,
        )
        self.pause()
        self._start(side)

    def parameter(self, side: Side, name: str) -> int | float | None:
        return getattr(self._players[side], name)

    def set_parameter(self, side: Side, name: str, value: int | float) -> None:
        player = self._players[side]
        capability = getattr(player.bot, name) if player.bot is not None else None
        if capability is None:
            raise MatchError(f"{side.title()} has no Bot that supports {name}.")
        capability.validate(name, value)
        setattr(player, name, value)

    def _start(self, side: Side) -> None:
        player = self._players[side]
        position = self.live
        if player.bot is None or position.terminal:
            return
        cancelled = Event()
        request = SearchRequest(get_observation(position, side), player.depth, player.time, cancelled)
        try:
            future = self._workers.submit(_search, player.bot, request)
        except (RuntimeError, OSError):
            # An executor can queue work before failing to start a worker.
            cancelled.set()
            self._failed_starts.add(side)
        else:
            self._tasks[side] = _Task(position, future, cancelled)

    def _cancel(self, side: Side) -> None:
        self._failed_starts.discard(side)
        if task := self._tasks.pop(side, None):
            task.cancelled.set()
            task.future.cancel()

    def repeat(self, side: Side | None = None) -> bool:
        self._require_open()
        targets = tuple(candidate for candidate in Side if (side is None or side is candidate)
                        and self.bot(candidate) is not None)
        for candidate in targets:
            self._cancel(candidate)
            player = self._players[candidate]
            player.orders, player.ready = (), False
            self._start(candidate)
        return bool(targets)

    def poll(self) -> tuple[str, ...]:
        failures = self._failed_starts
        self._failed_starts = set()
        for side, task in tuple(self._tasks.items()):
            if not task.future.done():
                continue
            self._tasks.pop(side)
            # A cancelled task is detached from the session before its result can arrive.
            if task.cancelled.is_set() or task.position is not self.live:
                continue
            try:
                orders = task.future.result()
                validation = validate_commands(self.live, side, orders)
                if not validation.valid:
                    raise MatchError("Invalid submission.")
            except Exception:
                # Bot exceptions and invalid submission details can include secret orders.
                failures.add(side)
                continue
            self._players[side].orders, self._players[side].ready = orders, True
        return tuple(f"{side.title()} Bot search failed. Use repeat {side.lower()} to retry."
                     for side in Side if side in failures)

    def pause(self) -> None:
        self.running = self.stepping = False

    def settle(self, *, blocked: bool = False) -> Turn | None:
        self._require_open()
        if (blocked or self._cursor is not None or self.live.terminal
                or not all(self.ready(side) for side in Side)
                or (self.self_play and not (self.running or self.stepping))):
            return None
        replay, result = record_turn(self._replay, self._players[Side.WHITE].orders, self._players[Side.BLACK].orders)
        turn = Turn(self.live, result)
        self._replay = replay
        self._turns.append(turn)
        self.stepping = False
        if self.live.terminal:
            self.pause()
        self._reset_orders()
        return turn

    def _reset_orders(self) -> None:
        for side, player in self._players.items():
            self._cancel(side)
            player.orders, player.ready = (), False
        for side in self._players:
            self._start(side)

    def replace(self, replay: Replay | VerifiedReplay) -> None:
        """Install a replay together with the display history verified from that replay."""
        self._require_open()
        verified = replay if isinstance(replay, VerifiedReplay) else VerifiedReplay(replay)
        recording = verified.replay
        previous = recording.initial_state
        turns = []
        for result in verified.results:
            turns.append(Turn(previous, result))
            previous = result.state
        self._replay, self._turns, self._cursor = recording, turns, None
        self.pause()
        self._reset_orders()

    def new(self, state: GameState | None = None) -> None:
        self.replace(new_replay(state))

    def takeback(self) -> Turn:
        self._require_open()
        if not self._turns:
            raise MatchError("No turn to undo.")
        turn = self._turns.pop()
        self._replay = Replay(self._replay.initial_state, self._replay.turns[:-1], turn.before)
        self._cursor = None
        self.pause()
        self._reset_orders()
        return turn

    def _require_open(self) -> None:
        if self._closed:
            raise MatchError("The match is closed.")

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for side in Side:
            self._cancel(side)
        self._workers.shutdown(wait=False, cancel_futures=True)
