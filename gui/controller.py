"""Shared application actions for the console, board, and future shortcuts."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from engine import (
    Command, GameState, PieceType, Side, TurnType, get_command_limit, get_required_deployment, new_game, restart_from_position,
    validate_draft,
)
from engine.serialization import Replay, VerifiedReplay, load_verified_recording, save_replay, save_state
from game_app.config import Config
from game_session import Bot, Match, MatchError, Turn

from .animation import Mark, Transition, history_marks, order_marks
from .errors import error_text
from .orders import equivalent, mouse_choices, text_order
from .record import order_text, title_for_turn


@dataclass(frozen=True, slots=True)
class Confirmation:
    prompt: str
    replay: Replay
    action: Callable[[], str]


class Controller:
    def __init__(self, match: Match, config: Config) -> None:
        self.match = match
        self.config = config
        self.transition: Transition | None = None
        self.confirmation: Confirmation | None = None
        self.browsing = False
        self.loading: Future[tuple[VerifiedReplay, Path]] | None = None
        self._files = ThreadPoolExecutor(max_workers=1, thread_name_prefix="regal-file")
        self._granted: tuple[GameState, Side] | None = None
        self._settle_error: Replay | None = None
        self.notify: Callable[[str, str, Side | None], None] = lambda message, tone, side: None
        self.on_round_reset: Callable[[], None] = lambda: None
        self.on_player_reset: Callable[[Side], None] = lambda side: None
        self.on_change: Callable[[], None] = lambda: None

    @property
    def modal(self) -> bool:
        return self.confirmation is not None or self.browsing or self.loading is not None

    @property
    def editor(self) -> Side | None:
        return self.match.editor if not self.modal and self.transition is None else None

    def require_editor(self) -> Side:
        if self.editor is None:
            raise MatchError("Orders are unavailable in the current state.")
        return self.editor

    def grant_editor(self) -> None:
        side = self.editor
        if side is None:
            return
        key = (self.match.live, side)
        if self._granted is not None and self._granted[0] is key[0] and self._granted[1] is side:
            return
        self._granted = key
        required = get_required_deployment(self.match.live, side)
        if required is not None:
            try:
                feedback = self.edit(required)
                self.notify(f"Required king deployment. {feedback}", "success", side)
            except MatchError as error:
                self.notify(str(error), "error", side)

    def _editor_count(self) -> str:
        side = self.require_editor()
        return f"({len(self.match.draft())}/{get_command_limit(self.match.live, side)})"

    def edit(self, command: Command, *, toggle: bool = False) -> str:
        side = self.require_editor()
        state = self.match.live
        draft = {item.piece_id: item for item in self.match.draft()}
        old = draft.get(command.piece_id)

        if old is not None and equivalent(state, old, command):
            if old != command:
                candidate = tuple(command if item == old else item for item in draft.values())
                validation = validate_draft(state, side, candidate)
                if not validation.valid:
                    raise MatchError(" ".join(issue.message for issue in validation.issues))
            if toggle:
                return self.remove(command.piece_id)
            return f"Order unchanged. {self._editor_count()}"
        draft[command.piece_id] = command
        self.match.set_draft(tuple(draft.values()))
        return f"Order {'added' if old is None else 'replaced'}: {order_text(state, command)}. {self._editor_count()}"

    def remove(self, piece_id: int) -> str:
        self.require_editor()
        current = self.match.draft()
        draft = tuple(order for order in current if order.piece_id != piece_id)
        if draft == current:
            raise MatchError(f"No order initiated by piece #{piece_id}.")
        self.match.set_draft(draft)
        return f"Order removed. {self._editor_count()}"

    def clear(self) -> str:
        self.require_editor()
        self.match.set_draft(())
        return f"All pending orders cleared. {self._editor_count()}"

    def list_orders(self) -> str:
        self.require_editor()
        lines = [f"Pending orders {self._editor_count()}"]
        lines.extend(order_text(self.match.live, command) for command in self.match.draft())
        return "\n".join(lines)

    def piece_id_at(self, square: str) -> int:
        piece = self.match.live.board.get(square)
        if piece is None:
            raise MatchError(f"No piece at {square}.")
        return piece.piece_id

    def command_for(self, piece_id: int, target: str, promotion: PieceType | None) -> Command:
        self.require_editor()
        return text_order(self.match.live, piece_id, target, promotion)

    def mouse_targets(self, piece_id: int) -> dict[str, tuple[Command, ...]]:
        side = self.editor
        if side is None:
            return {}
        return mouse_choices(self.match.live, side, piece_id, self.match.draft())

    def mouse_selectable(self, piece_id: int) -> bool:
        state = self.match.live
        piece = state.pieces[piece_id]
        if (state.turn_type is TurnType.ACTION and piece.on_board and piece.owner is self.editor
                and piece.current_type not in (PieceType.KING, PieceType.PAWN)
                and any(flag.carrier_id == piece_id for flag in state.flags.values())):
            return True
        return bool(self.mouse_targets(piece_id))

    def mouse_order(self, command: Command) -> None:
        side = self.editor
        if side is None:
            return
        try:
            self.notify(self.edit(command, toggle=True), "success", side)
        except MatchError:
            # Invalid drops and clicks never replace a previously valid order.
            pass
        self.on_change()

    def commit(self) -> str:
        self.require_editor()
        side = self.match.commit()
        following = self.match.editor
        return (f"{side.title()} orders locked. {following.title()} to order." if following
                else f"{side.title()} orders locked.")

    def marks(self) -> tuple[Mark, ...]:
        if self.transition is not None or self.modal:
            return ()
        if self.match.cursor is not None:
            if self.match.index and self.config.get("board.history_orders"):
                return history_marks(self.match.turns[self.match.index - 1])
            return ()
        return tuple(mark for command in self.match.draft() for mark in order_marks(self.match.live, command))

    def view(self, requested: str) -> str:
        match = self.match
        if requested == "live":
            return self.navigate(None)
        if requested == "first":
            return self.navigate(0)
        if requested == "last":
            return self.navigate(len(match.turns))
        for index in range(len(match.turns) + 1):
            if str(match.label(index)) == requested:
                return self.navigate(index)
        raise MatchError(f"No recorded position for Turn {requested}.")

    def navigate(self, index: int | None) -> str:
        if self.modal:
            raise MatchError("Navigation is unavailable while awaiting a response.")
        previous = self.match.index
        before = self.match.shown
        self.match.navigate(index)
        current = self.match.index
        self.transition = None
        if previous != current:
            turn = self.match.turns[max(previous, current) - 1] if abs(previous - current) == 1 else None
            self._play(before, self.match.shown, turn, reverse=current < previous)
        return "Returned to live mode." if index is None else f"Viewing Turn {self.match.label(current)}."

    def walk(self, amount: int) -> str:
        last = len(self.match.turns)
        cursor = self.match.cursor
        if amount > 0:
            if cursor is None:
                return "Already in live mode."
            target = cursor + amount
            return self.navigate(target if target <= last else None)
        start = last + 1 if cursor is None else cursor
        return self.navigate(max(0, start + amount))

    def request(self, prompt: str, action: Callable[[], str]) -> None:
        self.confirmation = Confirmation(prompt, self.match.replay, action)
        self.notify(f"{prompt} [y/N]", "confirm", None)

    def respond(self, answer: str) -> tuple[str, str]:
        pending = self.confirmation
        assert pending is not None
        if answer not in ("", "n", "no", "y", "yes"):
            return "Please enter y, yes, n or no. [y/N]", "confirm"
        self.confirmation = None
        if answer in ("", "n", "no"):
            return "Cancelled.", "normal"
        if pending.replay is not self.match.replay:
            raise MatchError("This confirmation has expired.")
        return pending.action(), "success"

    def _reset(self) -> None:
        self.transition = None
        self._granted = None
        self._settle_error = None
        self.on_round_reset()

    def new(self, current: GameState | None) -> str:
        before = self.match.shown
        self.match.new(restart_from_position(current) if current is not None else new_game(self.config.rules))
        self._reset()
        self._play(before, self.match.live)
        return f"New game started. {title_for_turn(self.match.live.turn)}."

    def takeback(self) -> str:
        turn = self.match.takeback()
        self._reset()
        self._play(turn.after, turn.before, turn, reverse=True)
        return f"Turn {turn.number} undone. Awaiting orders for Turn {turn.number}."

    def change_player(self, side: Side, bot: Bot | None) -> str:
        previous = self.match.editor
        self.match.change_player(side, bot)
        self._settle_error = None
        if previous != self.match.editor or self.match.editor is side:
            self._granted = None
        self.on_player_reset(side)
        return f"{side.title()} is now {bot.name if bot is not None else 'Human'}."

    def repeat(self, side: Side | None) -> bool:
        self._settle_error = None
        return self.match.repeat(side)

    def _play(self, before: GameState, after: GameState, turn: Turn | None = None, *, reverse: bool = False) -> None:
        if self.config.get("animation.enabled") and (before != after or turn is not None):
            self.transition = Transition(before, after, turn, reverse, bool(self.config.get("animation.stepped")),
                                         float(self.config.get("animation.speed")))

    def finish_animation(self, transition: Transition) -> None:
        if self.transition is transition:
            self.transition = None
            self.grant_editor()

    def save(self, kind: str, path: Path | None = None) -> str:
        default = path is None
        if default:
            directory = self.config.directory("save")
            directory.mkdir(parents=True, exist_ok=True)
            name = f"{kind}_{datetime.now():%Y-%m-%d_%H%M%S}"
            suffix = 0
            while True:
                path = directory / (f"{name}_{suffix}.json" if suffix else f"{name}.json")
                try:
                    path.touch(exist_ok=False)
                    break
                except FileExistsError:
                    suffix += 1
        try:
            if kind == "position":
                save_state(self.match.shown, path)
            else:
                save_replay(self.match.replay, path)
        except (OSError, ValueError):
            if default:
                path.unlink(missing_ok=True)
            raise
        return f'{kind.title()} saved to "{path.resolve()}".'

    def start_load(self, path: Path) -> str:
        def read() -> tuple[VerifiedReplay, Path]:
            return load_verified_recording(path), path

        self.loading = self._files.submit(read)
        return f'Validating "{path.name}"…'

    def _poll_load(self) -> None:
        if self.loading is None or not self.loading.done():
            return
        future, self.loading = self.loading, None
        try:
            verified, path = future.result()
        except (OSError, ValueError, RecursionError) as error:
            self.notify(f"Could not load file. {error_text(error)}", "error", None)
            return

        def load() -> str:
            before = self.match.shown
            self.match.replace(verified)
            self._reset()
            self._play(before, self.match.live)
            return f'Loaded "{path.name}".'

        self.request(f'Load "{path.name}" ({len(verified.results)} recorded turns, '
                     f'latest Turn {verified.replay.final_state.turn}) '
                     "and replace the current game?", load)

    def tick(self) -> None:
        self._poll_load()
        for message in self.match.poll():
            self.notify(message, "error", None)
        if self._settle_error is not self.match.replay:
            try:
                turn = self.match.settle(blocked=self.modal or self.transition is not None)
            except ValueError:
                self._settle_error = self.match.replay
                self.notify("Could not resolve the submitted orders. The current turn has been preserved.", "error", None)
            else:
                if turn is not None:
                    self._reset()
                    self.notify(f"Both sides ready. Resolving Turn {turn.number}.", "normal", None)
                    self._play(turn.before, turn.after, turn)
        self.grant_editor()

    def close(self) -> None:
        self._files.shutdown(wait=False, cancel_futures=True)
        self.match.close()
