"""Pure presentation timeline. Only structured results can change a frame."""

from dataclasses import dataclass, replace
from itertools import groupby

from engine import Action, Command, Event, EventType as E, Flag, GameState, Side, SideTotals
from engine import get_command_placements
from engine.rules import between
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
class Segment:
    before: GameState
    after: GameState
    duration: int
    marks: tuple[Mark, ...] = ()
    fading: tuple[Mark, ...] = ()
    rays: tuple[Ray, ...] = ()
    extending: bool = False
    dissolve: bool = False
    immediate_damage: bool = False


@dataclass(frozen=True, slots=True)
class Frame:
    segment: Segment
    progress: float

    @property
    def shown(self) -> GameState:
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


def _project(state: GameState, events: tuple[Event, ...]) -> GameState:
    pieces = dict(state.pieces)
    flags = dict(state.flags)
    scores = {side: state.score[side] for side in Side}
    deaths = {side: state.deaths_by_side[side] for side in Side}
    result = state.result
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
                deaths[piece.owner] += 1
            case E.PIECE_DEPLOYED:
                pieces[piece.piece_id] = replace(piece, position=event.target, hp=event.hp_after,
                                                available_turn=None, current_type=event.piece_type)
            case E.PAWN_PROMOTED:
                pieces[piece.piece_id] = replace(piece, current_type=event.piece_type, hp=event.hp_after)
            case E.FLAG_SPAWNED:
                flags[event.flag_id] = Flag(event.flag_id, event.target, event.flag_status, event.target)
            case E.FLAG_PICKED | E.FLAG_DROPPED | E.FLAG_SCORED | E.FLAG_RETURNED:
                flags[event.flag_id] = replace(
                    flags[event.flag_id], status=event.flag_status,
                    position=event.target if event.kind in (E.FLAG_DROPPED, E.FLAG_RETURNED) else None,
                    carrier_id=event.piece_id if event.kind is E.FLAG_PICKED else None,
                )
            case E.SCORE_CHANGED:
                scores[event.side] = event.score_after
            case E.GAME_ENDED:
                result = event.result
    return replace(state, pieces=pieces, flags=flags, score=SideTotals(scores[Side.WHITE], scores[Side.BLACK]),
                   death_count=sum(deaths.values()), deaths_by_side=SideTotals(deaths[Side.WHITE], deaths[Side.BLACK]),
                   result=result)


def _touched(events: tuple[Event, ...], marks: tuple[Mark, ...]) -> set[int | str]:
    touched = {item for event in events for item in
               (event.piece_id, event.target_piece_id, event.target_occupant_id,
                event.origin, event.target, event.impact_square) if item is not None}
    for mark in marks:
        touched.add(mark.piece_id)
        touched.add(mark.target)
        if mark.origin is not None:
            touched.add(mark.origin)
            if mark.origin != mark.target:
                touched.update(between(mark.origin, mark.target))
    return touched


def _stage(event: Event) -> int | E:
    if event.priority is not None:
        return event.priority
    if event.kind is E.OCCUPATION_FAILED:
        return E.OCCUPIED
    if event.kind is E.SCORE_CHANGED:
        return E.FLAG_SCORED
    return event.kind


def timeline_for_turn(turn: Turn, *, stepped: bool = True) -> Timeline:
    initial = turn.before
    pending = {}
    for item in turn.result.command_results:
        pending[item.command.piece_id] = (item.priority, order_marks(initial, item.command))
    revealed = tuple(mark for _, marks in pending.values() for mark in marks)
    segments = [Segment(initial, initial, REVEAL_MS, revealed)] if revealed else []
    events = (event for event in turn.result.events if event.kind is not E.COMMAND_ACCEPTED)
    groups: list[tuple[tuple[Event, ...], set[int | E], set[int | str]]] = []
    for stage, grouped in groupby(events, key=_stage):
        batch = tuple(grouped)
        stage_marks = tuple(mark for priority, marks in pending.values() if priority == stage for mark in marks)
        touched = _touched(batch, stage_marks)
        if (not stepped and isinstance(stage, int) and stage != -2 and groups
                and all(isinstance(prior, int) and prior != -2 for prior in groups[-1][1])
                and touched.isdisjoint(groups[-1][2])):
            prior_events, prior_stages, prior_touched = groups.pop()
            groups.append((prior_events + batch, prior_stages | {stage}, prior_touched | touched))
        else:
            groups.append((batch, {stage}, touched))

    current = initial
    for batch, _, _ in groups:
        active = {event.piece_id: event for event in batch if event.kind in (E.COMMAND_SUCCEEDED, E.COMMAND_FAILED)}
        fading = []
        for piece_id in active:
            _, marks = pending.pop(piece_id)
            failed = active[piece_id].kind is E.COMMAND_FAILED
            fading.extend(replace(mark, failed=failed) for mark in marks)
        fixed = tuple(mark for _, marks in pending.values() for mark in marks)
        attacks = tuple(event for event in batch if event.kind is E.ATTACK)
        fired = {event.piece_id for event in attacks}
        rays = tuple(Ray(event.origin, event.impact_square if event.reason == "PATH_BLOCKED" else event.target)
                     for event in attacks)
        fading = tuple(mark for mark in fading if mark.piece_id not in fired)
        if rays:
            segments.append(Segment(current, current, RAY_MS, fixed + fading, rays=rays, extending=True))
        updated = _project(current, batch)
        if updated != current or fading or rays:
            moving = any(event.kind in (E.PIECE_MOVED, E.OCCUPIED) for event in batch)
            segments.append(Segment(current, updated, MOVE_MS if moving else FADE_MS, fixed, fading,
                                    rays, immediate_damage=any(event.kind is E.DAMAGE for event in batch)))
        current = updated
    segments.append(Segment(current, turn.after, FINAL_MS))
    return Timeline(tuple(segments))


def build_timeline(transition: Transition) -> Timeline:
    if transition.turn is not None:
        return timeline_for_turn(transition.turn, stepped=transition.stepped)
    return Timeline((Segment(transition.before, transition.after, 2 * FADE_MS, dissolve=True),))
