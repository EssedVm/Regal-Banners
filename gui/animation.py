"""Pure presentation timeline. Only structured results can change a frame."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from itertools import groupby
from types import MappingProxyType

from engine import (
    Action, Command, Event, EventType as E, FlagStatus, GameResult, GameState, PieceType, RuleSettings, Side,
    SideTotals, Square, get_command_placements,
)
from game_session import Turn

REVEAL_MS = 220
MOVE_MS = 300
RAY_MS = 200
FADE_MS = 180
FINAL_MS = 100


@dataclass(frozen=True, slots=True)
class Mark:
    piece_id: int
    action: Action
    origin: str | None
    target: str
    failed: bool = False
    second: bool = False


def order_marks(state: GameState, command: Command, failed: bool = False) -> tuple[Mark, ...]:
    placements = get_command_placements(state, command)
    piece = state.pieces[command.piece_id]
    if not placements:
        placements = ((piece.piece_id, command.target or piece.position),)
    return tuple(Mark(piece_id, command.action, state.pieces[piece_id].position, target, failed, index > 0)
                 for index, (piece_id, target) in enumerate(placements))


def history_marks(turn: Turn) -> tuple[Mark, ...]:
    return tuple(mark for result in turn.result.command_results
                 for mark in order_marks(turn.before, result.command, not result.success))


@dataclass(frozen=True, slots=True)
class Ray:
    origin: str
    target: str


@dataclass(frozen=True, slots=True)
class PieceView:
    piece_id: int
    owner: Side
    base_type: PieceType
    current_type: PieceType
    position: Square | None
    hp: int
    max_hp: int
    available_turn: int | None

    @property
    def on_board(self) -> bool:
        return self.position is not None


@dataclass(frozen=True, slots=True)
class BoardView:
    """Drawing data for a moment in the timeline, including partially applied turns."""

    turn: int
    next_turn: int
    score: SideTotals
    death_count: int
    rules: RuleSettings
    result: GameResult | None
    pieces: Mapping[int, PieceView]
    ground_flags: frozenset[Square]
    carriers: frozenset[int]

    def __post_init__(self) -> None:
        object.__setattr__(self, "pieces", MappingProxyType(dict(self.pieces)))

    @classmethod
    def from_state(cls, state: GameState) -> "BoardView":
        pieces = {
            piece.piece_id: PieceView(piece.piece_id, piece.owner, piece.base_type, piece.current_type,
                                      piece.position, piece.hp, piece.max_hp, piece.available_turn)
            for piece in state.pieces.values()
        }
        ground = frozenset(flag.position for flag in state.flags.values() if flag.status is FlagStatus.GROUND
                           and flag.position is not None)
        carriers = frozenset(flag.carrier_id for flag in state.flags.values() if flag.carrier_id is not None)
        return cls(state.turn, state.next_turn, state.score, state.death_count, state.rules,
                   state.result, pieces, ground, carriers)

    @property
    def board(self) -> dict[Square, PieceView]:
        return {piece.position: piece for piece in self.pieces.values() if piece.position is not None}


@dataclass(frozen=True, slots=True)
class Segment:
    before: BoardView
    after: BoardView
    duration: int
    marks: tuple[Mark, ...] = ()
    fading: tuple[Mark, ...] = ()
    rays: tuple[Ray, ...] = ()
    extending: bool = False
    dissolve: bool = False
    immediate_damage: bool = False
    simultaneous_rays: bool = False


@dataclass(frozen=True, slots=True)
class Frame:
    segment: Segment
    progress: float

    @property
    def shown(self) -> BoardView:
        return self.segment.before if self.progress < 0.5 else self.segment.after


@dataclass(frozen=True, slots=True)
class Transition:
    before: GameState
    after: GameState
    turn: Turn | None = None
    reverse: bool = False
    stepped: bool = True
    speed: float = 1.0


@dataclass(frozen=True, slots=True)
class Timeline:
    segments: tuple[Segment, ...]

    @property
    def duration(self) -> int:
        return sum(segment.duration for segment in self.segments)

    def sample(self, elapsed: float, *, reverse: bool = False) -> Frame:
        duration = self.duration
        time = min(duration, max(0, duration - elapsed if reverse else elapsed))
        for segment in self.segments:
            if time <= segment.duration:
                return Frame(segment, time / segment.duration)
            time -= segment.duration
        return Frame(self.segments[-1], 1)


def _project(view: BoardView, events: tuple[Event, ...]) -> BoardView:
    pieces = dict(view.pieces)
    ground = set(view.ground_flags)
    carriers = set(view.carriers)
    scores = {side: view.score[side] for side in Side}
    deaths = view.death_count
    result = view.result
    next_turn = view.next_turn
    for event in events:
        piece = pieces.get(event.piece_id)
        match event.kind:
            case E.PIECE_MOVED | E.OCCUPIED:
                pieces[piece.piece_id] = replace(piece, position=event.target)
            case E.DAMAGE:
                pieces[piece.piece_id] = replace(piece, hp=event.hp_after)
            case E.PIECE_REMOVED:
                pieces[piece.piece_id] = replace(piece, position=None, hp=0, available_turn=event.available_turn,
                                                current_type=piece.base_type)
                deaths += 1
            case E.PIECE_DEPLOYED:
                pieces[piece.piece_id] = replace(piece, position=event.target, hp=event.hp_after,
                                                max_hp=event.hp_after, available_turn=None,
                                                current_type=event.piece_type)
            case E.PAWN_PROMOTED:
                pieces[piece.piece_id] = replace(piece, current_type=event.piece_type, hp=event.hp_after)
            case E.FLAG_PICKED:
                assert event.piece_id is not None and event.target is not None
                ground.discard(event.target)
                carriers.add(event.piece_id)
            case E.FLAG_DROPPED:
                carriers.discard(event.piece_id)
                if event.target is not None:
                    ground.add(event.target)
            case E.FLAG_SCORED:
                carriers.discard(event.piece_id)
            case E.FLAG_SPAWNED | E.FLAG_RETURNED:
                assert event.target is not None
                ground.add(event.target)
            case E.SCORE_CHANGED:
                scores[event.side] = event.score_after
            case E.GAME_ENDED:
                result = event.result
                next_turn = event.turn + 1
    return replace(view, next_turn=next_turn, pieces=pieces, ground_flags=frozenset(ground),
                   carriers=frozenset(carriers), score=SideTotals(scores[Side.WHITE], scores[Side.BLACK]),
                   death_count=deaths, result=result)


def _stage(event: Event) -> int | E:
    if event.priority is not None:
        return event.priority
    if event.kind in (E.OCCUPATION_FAILED, E.FLAG_PICKED):
        return E.OCCUPIED
    if event.kind is E.SCORE_CHANGED:
        return E.FLAG_SCORED
    return event.kind


def timeline_for_turn(turn: Turn, *, stepped: bool = True) -> Timeline:
    initial = turn.before
    pending = {item.command.piece_id: order_marks(initial, item.command) for item in turn.result.command_results}
    revealed = tuple(mark for marks in pending.values() for mark in marks)
    current = BoardView.from_state(initial)
    segments = [Segment(current, current, REVEAL_MS, revealed)] if revealed else []
    events = tuple(event for event in turn.result.events if event.kind is not E.COMMAND_ACCEPTED)
    batches = (tuple(group) for _, group in groupby(events, key=_stage)) if stepped else (events,)
    for batch in batches:
        active = {event.piece_id: event for event in batch if event.kind in (E.COMMAND_SUCCEEDED, E.COMMAND_FAILED)}
        fading = []
        for piece_id in active:
            marks = pending.pop(piece_id)
            failed = active[piece_id].kind is E.COMMAND_FAILED
            fading.extend(replace(mark, failed=failed) for mark in marks)
        fixed = tuple(mark for marks in pending.values() for mark in marks)
        attacks = tuple(event for event in batch if event.kind is E.ATTACK)
        rays = tuple(Ray(event.origin, event.impact_square if event.reason == "PATH_BLOCKED" else event.target)
                     for event in attacks)
        fading = tuple(fading)
        if rays:
            fixed = tuple(mark for mark in fixed if mark.action is not Action.ATTACK)
            fading = tuple(mark for mark in fading if mark.action is not Action.ATTACK)
            if stepped:
                segments.append(Segment(current, current, RAY_MS, fixed + fading, rays=rays, extending=True))
        updated = _project(current, batch)
        if updated != current or fading or rays:
            moving = any(event.kind in (E.PIECE_MOVED, E.OCCUPIED) for event in batch)
            segments.append(Segment(current, updated, MOVE_MS if moving else FADE_MS, fixed, fading,
                                    rays, immediate_damage=any(event.kind is E.DAMAGE for event in batch),
                                    simultaneous_rays=bool(rays) and not stepped))
        current = updated
    segments.append(Segment(current, BoardView.from_state(turn.after), FINAL_MS))
    return Timeline(tuple(segments))


def build_timeline(transition: Transition) -> Timeline:
    if transition.turn is not None:
        return timeline_for_turn(transition.turn, stepped=transition.stepped)
    before, after = BoardView.from_state(transition.before), BoardView.from_state(transition.after)
    return Timeline((Segment(before, after, 2 * FADE_MS, dissolve=True),))
