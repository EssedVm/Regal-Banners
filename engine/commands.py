"""Turn-start command generation and submission validation."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from .models import (
    Action, Command, FlagStatus, GameState, Piece, PieceType, Side, Square, TurnType,
    ValidationCode, ValidationIssue, ValidationResult,
)
from .rules import (
    BOARD_SQUARES, CASTLE_PRIORITY, DEPLOY_PRIORITY,
    PAWN_SWAP_PRIORITY, PIECE_STATS, PROMOTION_TYPES, SQUARES, attack_geometry, back_rank,
    between, deployment_available, deployment_squares, displacement, forward, in_home,
    move_geometry,
)

MOVE_ACTIONS = frozenset((Action.MOVE, Action.CASTLE, Action.PAWN_SWAP))
ACTION_ACTIONS = frozenset((Action.ATTACK, Action.PICK_FLAG))


@dataclass(frozen=True, slots=True)
class SubmissionBoard:
    state: GameState
    occupied: Mapping[Square, Piece]
    carriers: frozenset[int]

    @classmethod
    def from_state(cls, state: GameState) -> "SubmissionBoard":
        return cls(state, state.board, frozenset(
            flag.carrier_id for flag in state.flags.values()
            if flag.status is FlagStatus.CARRIED and flag.carrier_id is not None
        ))


def king_for(state: GameState, side: Side) -> Piece:
    if not isinstance(side, Side):
        raise ValueError(f"Unknown side: {side!r}")
    return next(piece for piece in state.pieces.values()
                if piece.owner is side and piece.base_type is PieceType.KING)


def get_command_limit(state: GameState, side: Side) -> int:
    """Return the side's turn-start limit, or zero for a completed game."""
    king = king_for(state, side)
    if state.terminal:
        return 0
    return state.rules.max_commands - (0 if king.on_board else state.rules.king_absent_penalty)


def get_required_deployment(state: GameState, side: Side) -> Command | None:
    """Return the mandatory king order if its turn-start conditions hold."""
    king = king_for(state, side)
    if (not state.terminal and deployment_available(king, state.turn)
            and king.initial_square not in state.board):
        return Command(king.piece_id, Action.DEPLOY, king.initial_square)
    return None


def action_priority(piece: Piece, action: Action) -> int:
    match action:
        case Action.DEPLOY:
            return DEPLOY_PRIORITY
        case Action.CASTLE:
            return CASTLE_PRIORITY
        case Action.PAWN_SWAP:
            return PAWN_SWAP_PRIORITY
        case _:
            return PIECE_STATS[piece.current_type].priority


def castle_targets(side: Side) -> tuple[Square, Square]:
    rank = back_rank(side)
    return "c" + rank, "g" + rank


def castle_rook_squares(target: Square) -> tuple[Square, Square]:
    rank = target[1]
    return ("a" + rank, "d" + rank) if target[0] == "c" else ("h" + rank, "f" + rank)


def placement_targets(command: Command, origin: Square | None) -> tuple[Square, ...]:
    """Return the destinations of a validated movement or deployment command."""
    if command.action not in MOVE_ACTIONS and command.action is not Action.DEPLOY:
        return ()
    target = command.target
    assert target is not None
    if command.action is Action.CASTLE:
        return target, castle_rook_squares(target)[1]
    if command.action is Action.PAWN_SWAP:
        assert origin is not None
        return target, origin
    return (target,)


def castle_partner(
    king: Piece, target: Square, occupied: Mapping[Square, Piece], carriers: frozenset[int],
) -> Piece | None:
    if (king.base_type is not PieceType.KING or king.position != king.initial_square
            or target not in castle_targets(king.owner) or not king.castling_right
            or king.piece_id in carriers):
        return None
    rook_origin, _ = castle_rook_squares(target)
    rook = occupied.get(rook_origin)
    if (rook is None or rook.owner is not king.owner or rook.base_type is not PieceType.ROOK
            or rook.initial_square != rook_origin or not rook.castling_right
            or rook.piece_id in carriers):
        return None
    return rook


def pawn_swap_partner(
    pawn: Piece, target: Square, occupied: Mapping[Square, Piece], carriers: frozenset[int],
) -> Piece | None:
    if (pawn.current_type is not PieceType.PAWN or pawn.piece_id not in carriers
            or pawn.position is None or displacement(pawn.position, target) != (0, -forward(pawn.owner))):
        return None
    partner = occupied.get(target)
    if (partner is None or partner.owner is not pawn.owner or partner.current_type is not PieceType.PAWN
            or partner.piece_id in carriers):
        return None
    return partner


def _check_command(
    board: SubmissionBoard, side: Side, command: object, index: int | None = None,
) -> tuple[ValidationIssue | None, tuple[int, ...]]:
    if not isinstance(command, Command) or type(command.piece_id) is not int:
        return ValidationIssue(ValidationCode.INVALID_COMMAND, "Expected a Command with an integer piece_id.", index), ()

    def invalid(code: ValidationCode, message: str) -> tuple[ValidationIssue, tuple[int, ...]]:
        return ValidationIssue(code, message, index, command.piece_id), ()

    piece = board.state.pieces.get(command.piece_id)
    if piece is None:
        return invalid(ValidationCode.UNKNOWN_PIECE, f"Unknown piece {command.piece_id}.")
    if piece.owner is not side:
        return invalid(ValidationCode.WRONG_SIDE, f"Piece {piece.piece_id} belongs to {piece.owner}.")
    action, target, promotion = command.action, command.target, command.promotion
    if not isinstance(action, Action):
        return invalid(ValidationCode.INVALID_ACTION, f"Unknown action {action!r}.")
    if promotion is not None and (not isinstance(promotion, PieceType) or promotion not in PROMOTION_TYPES):
        return invalid(ValidationCode.INVALID_PROMOTION, "Promotion must be Q, R, B, N or None.")
    if action is Action.PICK_FLAG:
        if target is not None:
            return invalid(ValidationCode.INVALID_TARGET, "PICK_FLAG uses the actor's square and takes no target.")
    elif not isinstance(target, str) or target not in BOARD_SQUARES:
        return invalid(ValidationCode.INVALID_TARGET, "The target must be a square from a1 to h8.")

    allowed = MOVE_ACTIONS if board.state.turn_type is TurnType.MOVE else ACTION_ACTIONS
    if action is not Action.DEPLOY and action not in allowed:
        return invalid(ValidationCode.WRONG_TURN_TYPE, f"{action} is unavailable on this turn type.")
    participants = (piece.piece_id,)
    if action is Action.DEPLOY:
        if not deployment_available(piece, board.state.turn):
            return invalid(ValidationCode.DEPLOYMENT_UNAVAILABLE, f"Piece {piece.piece_id} cannot deploy this turn.")
        if target not in deployment_squares(piece):
            return invalid(ValidationCode.INVALID_TARGET, f"{target} is outside the piece's deployment squares.")
        return None, participants

    origin = piece.position
    if origin is None:
        return invalid(ValidationCode.PIECE_OFF_BOARD, f"Piece {piece.piece_id} is off the board.")
    carrying = piece.piece_id in board.carriers
    if action is Action.PICK_FLAG:
        if carrying:
            return invalid(ValidationCode.ALREADY_CARRYING, "The piece already carries a flag.")
        return None, participants

    assert target is not None
    if action is Action.MOVE:
        if not move_geometry(piece, origin, target, carrying, board.state.turn):
            return invalid(ValidationCode.INVALID_TARGET, f"{origin} to {target} is not a valid move shape.")
        if (piece.current_type is PieceType.PAWN and abs(displacement(origin, target)[1]) == 2
                and any(square in board.occupied for square in (*between(origin, target), target))):
            return invalid(ValidationCode.DOUBLE_STEP_BLOCKED, "A pawn double step requires both squares empty at submission.")
    elif action is Action.ATTACK:
        if carrying and piece.current_type not in (PieceType.KING, PieceType.PAWN):
            return invalid(ValidationCode.CARRIER_CANNOT_ATTACK, "Only a king or ordinary pawn may attack with a flag.")
        occupant = board.occupied.get(target)
        if occupant is not None and occupant.owner is side:
            return invalid(ValidationCode.INVALID_TARGET, "A friendly piece occupies the attack target.")
        if not attack_geometry(piece, origin, target):
            return invalid(ValidationCode.INVALID_TARGET, f"{origin} to {target} is not a valid attack shape.")
    else:
        if action is Action.CASTLE:
            partner = castle_partner(piece, target, board.occupied, board.carriers)
            if partner is None:
                return invalid(ValidationCode.INVALID_CASTLE, "The original king and rook must be eligible and flag-free.")
        else:
            partner = pawn_swap_partner(piece, target, board.occupied, board.carriers)
            if partner is None:
                return invalid(ValidationCode.INVALID_PAWN_SWAP, "Swap requires an adjacent friendly flag-free pawn toward home.")
        participants = (piece.piece_id, partner.piece_id)
    return None, participants


def validate_commands(state: GameState, side: Side, commands: Sequence[Command]) -> ValidationResult:
    """Check one side's complete submission against the shared turn-start state."""
    return _validate_submission(state, side, commands, require_deployment=True)


def validate_draft(state: GameState, side: Side, commands: Sequence[Command]) -> ValidationResult:
    """Check a draft, allowing the mandatory king order to be entered later."""
    return _validate_submission(state, side, commands, require_deployment=False)


def _validate_submission(
    state: GameState, side: Side, commands: Sequence[Command], *, require_deployment: bool,
) -> ValidationResult:
    limit = get_command_limit(state, side)
    if state.terminal:
        return ValidationResult((ValidationIssue(ValidationCode.GAME_OVER, "The game is over."),))
    if not isinstance(commands, Sequence) or isinstance(commands, (str, bytes, bytearray)):
        return ValidationResult((ValidationIssue(ValidationCode.INVALID_COMMAND, "Expected a sequence of commands."),))
    board = SubmissionBoard.from_state(state)
    issues: list[ValidationIssue] = []
    if len(commands) > limit:
        issues.append(ValidationIssue(ValidationCode.COMMAND_LIMIT, f"At most {limit} commands may be submitted."))
    used: set[int] = set()
    claimed: set[Square] = set()
    required = get_required_deployment(state, side) if require_deployment else None
    required_present = False
    for index, command in enumerate(commands):
        issue, participants = _check_command(board, side, command, index)
        if issue is not None:
            issues.append(issue)
            continue
        for piece_id in participants:
            if piece_id in used:
                issues.append(ValidationIssue(ValidationCode.PIECE_ALREADY_ORDERED,
                                              f"Piece {piece_id} participates in multiple commands.", index, piece_id))
        used.update(participants)
        origin = board.state.pieces[command.piece_id].position
        for square in placement_targets(command, origin):
            if square in claimed:
                issues.append(ValidationIssue(ValidationCode.DUPLICATE_DESTINATION,
                                              f"Multiple commands from this side would enter {square}.",
                                              index, command.piece_id))
            claimed.add(square)
        if required is not None and replace(command, promotion=None) == required:
            required_present = True
    if required is not None and not required_present:
        issues.append(ValidationIssue(ValidationCode.REQUIRED_KING_DEPLOYMENT,
                                      f"King {required.piece_id} must deploy to {required.target}.",
                                      piece_id=required.piece_id))
    return ValidationResult(tuple(issues))


def get_command_placements(state: GameState, command: Command) -> tuple[tuple[int, Square], ...]:
    """Project the intended piece destinations of one structurally valid order."""
    piece = state.pieces[command.piece_id]
    issue, participants = _check_command(SubmissionBoard.from_state(state), piece.owner, command)
    if issue is not None:
        raise ValueError(issue.message)
    return tuple(zip(participants, placement_targets(command, piece.position)))


def _legal_for_piece(
    board: SubmissionBoard, piece: Piece, include_ignored_promotions: bool,
) -> tuple[Command, ...]:
    if piece.position is None:
        options = ((Action.DEPLOY, deployment_squares(piece)),)
    elif board.state.turn_type is TurnType.MOVE:
        options = ((Action.MOVE, SQUARES),)
        if piece.base_type is PieceType.KING:
            options += ((Action.CASTLE, castle_targets(piece.owner)),)
        elif piece.current_type is PieceType.PAWN and piece.piece_id in board.carriers:
            options += ((Action.PAWN_SWAP, tuple(s for s in SQUARES if s[0] == piece.position[0])),)
    else:
        options = ((Action.ATTACK, SQUARES), (Action.PICK_FLAG, (None,)))

    commands: list[Command] = []
    for action, targets in options:
        for target in targets:
            command = Command(piece.piece_id, action, target)
            if _check_command(board, piece.owner, command)[0] is not None:
                continue
            commands.append(command)
            can_promote = (piece.current_type is PieceType.PAWN and target is not None
                           and action in (Action.MOVE, Action.ATTACK) and in_home(target, piece.owner.opponent))
            if can_promote or include_ignored_promotions:
                commands.extend(replace(command, promotion=kind) for kind in PROMOTION_TYPES)
    return tuple(commands)


def get_piece_legal_commands(
    state: GameState, piece_id: int, *, include_ignored_promotions: bool = False,
) -> tuple[Command, ...]:
    """List a piece's individually legal orders, including possible promotion choices."""
    if type(piece_id) is not int or piece_id not in state.pieces:
        raise ValueError(f"Unknown piece: {piece_id!r}")
    if state.terminal:
        return ()
    return _legal_for_piece(SubmissionBoard.from_state(state), state.pieces[piece_id], include_ignored_promotions)


def get_legal_commands(
    state: GameState, side: Side, *, include_ignored_promotions: bool = False,
) -> tuple[Command, ...]:
    """List individually legal orders. Set the option to include inert promotion spellings."""
    if not isinstance(side, Side):
        raise ValueError(f"Unknown side: {side!r}")
    if state.terminal:
        return ()
    board = SubmissionBoard.from_state(state)
    return tuple(command for piece in state.pieces.values() if piece.owner is side
                 for command in _legal_for_piece(board, piece, include_ignored_promotions))
