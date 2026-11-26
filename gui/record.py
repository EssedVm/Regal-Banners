"""English descriptions and the condensed record, derived from public events."""

from collections import defaultdict
from dataclasses import dataclass

from engine import (
    Action, Command, Event, EventType as E, FlagStatus, GameResult, GameState, Piece, PieceType, Side,
    SideTotals, get_piece_stats,
)
from game_session import Turn

PIECE_NAMES = {kind: kind.name.title() for kind in PieceType}
PIECE_NAMES[PieceType.ROOK] = "Rook"


def result_text(result: GameResult | None, score: SideTotals) -> str:
    if result is None:
        return ""
    winner = "Draw" if result is GameResult.DRAW else f"{result.title()} wins"
    return f"{winner} · {score.white}–{score.black}"


def title_for_turn(number: int) -> str:
    return f"Turn {number} · {'Move' if number % 2 else 'Action'}"


def piece_text(state: GameState, piece: Piece) -> str:
    label = f"{piece.owner.title()} {PIECE_NAMES[piece.current_type]} · ID {piece.piece_id}"
    if not piece.on_board:
        remaining = max(0, piece.available_turn - state.next_turn)
        return f"{label}\nEarliest deployment: Turn {piece.available_turn}\n" + (
            f"{remaining} turns remaining" if remaining else "Eligible for deployment")
    stats = get_piece_stats(piece.current_type)
    carrying = any(flag.carrier_id == piece.piece_id for flag in state.flags.values())
    lines = [label, f"{piece.position} · HP {piece.hp}/{piece.max_hp} · Damage {stats.damage}",
             f"Normal priority: {stats.priority}", "Carrying a flag" if carrying else "No carried flag"]
    if piece.promoted:
        lines.append(f"Base type: {PIECE_NAMES[piece.base_type]}")
    if piece.base_type in (PieceType.KING, PieceType.ROOK):
        lines.append(f"Castling right: {'yes' if piece.castling_right else 'no'}")
    if piece.pawn_double_bonus_turn is not None:
        lines.append(f"Flag delivery double step: Turn {piece.pawn_double_bonus_turn}")
    return "\n".join(lines)


def order_text(state: GameState, command: Command) -> str:
    piece = state.pieces[command.piece_id]
    actor = f"{piece.current_type} #{piece.piece_id}"
    verb = command.action.value.replace("_", " ").lower()
    origin = f" {piece.position}" if piece.position is not None else ""
    target = f" → {command.target}" if command.target else ""
    promotion = f" ={command.promotion}" if command.promotion else ""
    return f"{actor}{origin} · {verb}{target}{promotion}"


def reason_text(reason: str) -> str:
    return reason.replace("_", " ").lower()


def event_text(event: Event) -> str:
    details = [event.kind.replace("_", " ").title()]
    if event.priority is not None:
        details.append(f"priority {event.priority}")
    if event.side:
        details.append(event.side.title())
    if event.piece_id is not None:
        details.append(f"piece #{event.piece_id}")
    if event.target_piece_id is not None:
        details.append(f"hit #{event.target_piece_id}")
    if event.flag_id is not None:
        details.append(f"flag #{event.flag_id}")
    if event.origin:
        details.append(f"from {event.origin}")
    if event.target:
        details.append(f"at {event.target}")
    if event.impact_square and event.impact_square != event.target:
        details.append(f"impact at {event.impact_square}")
    if event.reason:
        reason = reason_text(event.reason)
        if event.kind is E.ATTACK and event.reason == "NO_ENEMY_TARGET":
            reason = "friendly target" if event.target_occupant_id is not None else "empty target"
        details.append(reason)
    if event.hp_after is not None:
        details.append(f"HP {event.hp_before} → {event.hp_after}" if event.hp_before is not None else f"HP {event.hp_after}")
    if event.flag_status:
        details.append(reason_text(event.flag_status))
    if event.piece_type:
        details.append(PIECE_NAMES[event.piece_type])
    if event.score_after is not None:
        if event.amount is not None:
            unit = "point" if abs(event.amount) == 1 else "points"
            details.append(f"{event.amount:+d} {unit}")
        details.append(f"score {event.score_after}")
    if event.result:
        details.append(event.result.title())
    return " · ".join(details)


def turn_log(turn: Turn) -> str:
    lines = [f"Turn Log · {title_for_turn(turn.number)}"]
    for side in Side:
        lines.append(f"{side.title()} orders")
        orders = [entry for entry in turn.result.command_results if entry.side is side]
        lines.extend(f"  {order_text(turn.before, entry.command)} · "
                     + ("succeeded" if entry.success else reason_text(entry.reason)) for entry in orders)
        if not orders:
            lines.append("  No orders")
    lines.append("Events")
    lines.extend(f"  {event_text(event)}" for event in turn.result.events
                 if event.kind not in (E.COMMAND_ACCEPTED, E.COMMAND_SUCCEEDED, E.COMMAND_FAILED))
    after = turn.after
    lines.append(f"Score {after.score.white}–{after.score.black} · Departures this turn: "
                 f"{after.death_count - turn.before.death_count}")
    if after.terminal:
        lines.append(result_text(after.result, after.score))
    return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class RecordLine:
    text: str
    tone: str = "normal"


def _score_suffix(event: Event | None, *, include_side: bool = False) -> str:
    if event is None or event.amount is None:
        return ""
    side = f" {event.side.title()}" if include_side else ""
    return f" ({event.amount:+d}{side})"


def notation(turn: Turn) -> tuple[RecordLine, ...]:
    before = turn.before
    events = turn.result.events
    carriers = {flag.carrier_id for flag in before.flags.values()}
    hits = defaultdict(list)
    for event in events:
        if event.kind is E.ATTACK and event.target_piece_id is not None:
            hits[event.priority, event.target_piece_id].append(event)
    departures = {(event.priority, event.piece_id) for event in events if event.kind is E.PIECE_REMOVED}
    score_events = {(event.piece_id, event.flag_id): event for event in events if event.kind is E.SCORE_CHANGED}
    spawned = sum(event.kind is E.FLAG_SPAWNED for event in events)
    lines = []

    def actor(piece_id: int, square: str | None, kind: PieceType | None = None) -> str:
        piece = before.pieces[piece_id]
        return f"{piece.owner[0]} {kind or piece.current_type}" + (f" {square}" if square else "")

    for event in events:
        piece_id = event.piece_id
        label = actor(piece_id, event.origin or event.target) if piece_id is not None else ""
        match event.kind:
            case E.PIECE_REMOVED:
                attackers = " + ".join(actor(hit.piece_id, hit.origin) for hit in hits[event.priority, piece_id])
                victim = actor(piece_id, event.origin, event.piece_type)
                text = f"{attackers} × {victim}" if attackers else f"{victim} departed"
                text += _score_suffix(score_events.get((piece_id, None)), include_side=True)
                lines.append(RecordLine(text, "departure"))
            case E.PIECE_MOVED if piece_id in carriers and event.command.piece_id == piece_id:
                verb = " swapped with " if event.command.action is Action.PAWN_SWAP else "-"
                lines.append(RecordLine(f"{label}{verb}{event.target} · Flag", "flag"))
            case E.ATTACK if piece_id in carriers and event.reason is None:
                if (event.priority, event.target_piece_id) not in departures:
                    lines.append(RecordLine(f"{label} attacked {event.target} · Flag", "flag"))
            case E.PIECE_DEPLOYED:
                lines.append(RecordLine(f"{actor(piece_id, None, event.piece_type)} deployed {event.target}"))
            case E.PAWN_PROMOTED:
                lines.append(RecordLine(f"{label}={event.piece_type}"))
            case E.FLAG_PICKED:
                lines.append(RecordLine(f"{label} picked up flag", "flag"))
            case E.FLAG_DROPPED:
                text = ("waiting to return" if event.flag_status is FlagStatus.PENDING_RETURN
                        else f"dropped at {event.target}")
                lines.append(RecordLine(f"Flag #{event.flag_id} {text}", "flag"))
            case E.FLAG_RETURNED:
                lines.append(RecordLine(f"Flag #{event.flag_id} returned to {event.target}", "flag"))
            case E.FLAG_SCORED:
                suffix = _score_suffix(score_events.get((piece_id, event.flag_id)))
                lines.append(RecordLine(f"{label} delivered flag{suffix}", "score"))
            case E.FLAG_SPAWNED if spawned:
                lines.append(RecordLine(f"{spawned} flag{'s' if spawned != 1 else ''} spawned", "flag"))
                spawned = 0
            case E.GAME_ENDED:
                lines.append(RecordLine(result_text(turn.after.result, turn.after.score), "score"))
    return tuple(lines)
