"""Translate player input into engine commands before the session validates a draft."""

from collections.abc import Iterable
from dataclasses import replace

from engine import (
    DEFAULT_PROMOTION, Action, Command, FlagStatus, GameState, PieceType, Side, Square, TurnType,
    get_piece_legal_commands, validate_draft,
)


def _preferred(candidates: Iterable[Command]) -> tuple[Command, ...]:
    choices = tuple(candidates)
    # A pawn swap can share its target with an ordinary move.
    for command in choices:
        if command.action in (Action.CASTLE, Action.PAWN_SWAP):
            return (command,)
    return tuple(choice for choice in choices if choice.promotion is not None) or choices[:1]


def text_order(state: GameState, piece_id: int, target: Square, promotion: PieceType | None) -> Command:
    """Interpret an origin/target order, leaving invalid guesses to the engine validator."""
    action = Action.MOVE if state.turn_type is TurnType.MOVE else Action.ATTACK
    choices = _preferred(command for command in get_piece_legal_commands(state, piece_id)
                         if command.target == target and command.action in (action, Action.CASTLE, Action.PAWN_SWAP))
    if choices:
        return replace(choices[0], promotion=promotion)
    return Command(piece_id, action, target, promotion)


def mouse_choices(
    state: GameState, side: Side, piece_id: int, draft: tuple[Command, ...],
) -> dict[Square, tuple[Command, ...]]:
    """Show selectable commands; clicking the origin only offers a visible flag pickup."""
    piece = state.pieces.get(piece_id)
    if piece is None or piece.owner is not side:
        return {}
    ground_flags = {flag.position for flag in state.flags.values() if flag.status is FlagStatus.GROUND}
    targets: dict[Square, list[Command]] = {}
    for command in get_piece_legal_commands(state, piece_id):
        target = command.target
        if command.action is Action.PICK_FLAG:
            target = piece.position if piece.position in ground_flags else None
        if target is not None:
            targets.setdefault(target, []).append(command)
    others = tuple(order for order in draft if order.piece_id != piece_id)
    result = {}
    for target, candidates in targets.items():
        choices = _preferred(candidates)
        if validate_draft(state, side, (*others, choices[0])).valid:
            result[target] = choices
    return result


def equivalent(state: GameState, left: Command, right: Command) -> bool:
    """Compare orders using the engine's effective promotion choice."""
    if (left.piece_id, left.action, left.target) != (right.piece_id, right.action, right.target):
        return False
    if left.promotion == right.promotion:
        return True
    options = get_piece_legal_commands(state, left.piece_id)
    promotion_matters = any(option.action is left.action and option.target == left.target
                            and option.promotion is not None for option in options)
    return (not promotion_matters
            or (left.promotion or DEFAULT_PROMOTION) == (right.promotion or DEFAULT_PROMOTION))
