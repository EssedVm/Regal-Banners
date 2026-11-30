"""Deterministic, snapshot-based resolution of two locked submissions."""

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from .commands import (
    MOVE_ACTIONS, SubmissionBoard, action_priority, castle_partner, pawn_swap_partner,
    placement_targets, validate_commands,
)
from .flags import carried_flags, drop, ground_flags, pending_returns, pickup, score_flag, spawned_flags
from .lifecycle import deployed_piece, evaluate_game_end, moved_piece, promoted_piece, removed_piece
from .models import (
    Action, Command, CommandResult, EnPassantWindow, Event, EventType, FailureReason,
    GameState, InvalidCommandsError, Piece, PieceType, Side, SideTotals, Square, TurnResult,
)
from .rules import (
    DEPLOY_PRIORITY, PIECE_STATS, PRIORITIES, SCORE_PER_FLAG, SCORE_PER_KING, between,
    displacement, forward, in_home,
)


@dataclass(frozen=True, slots=True)
class Order:
    command: Command
    side: Side
    priority: int
    origin: Square | None
    placements: tuple[tuple[int, Square], ...] = ()

    @property
    def actor(self) -> int:
        return self.command.piece_id


@dataclass(frozen=True, slots=True)
class Hit:
    order: Order
    victim_id: int
    target: Square
    damage: int


def _lock(board: SubmissionBoard, command: Command) -> Order:
    piece = board.state.pieces[command.piece_id]
    placements: tuple[tuple[int, Square], ...] = ()
    if command.action in MOVE_ACTIONS:
        target = command.target
        assert target is not None and piece.position is not None
        participants = (piece.piece_id,)
        if command.action is Action.CASTLE:
            rook = castle_partner(piece, target, board.occupied, board.carriers)
            assert rook is not None
            participants += (rook.piece_id,)
        elif command.action is Action.PAWN_SWAP:
            partner = pawn_swap_partner(piece, target, board.occupied, board.carriers)
            assert partner is not None
            participants += (partner.piece_id,)
        placements = tuple(zip(participants, placement_targets(command, piece.position), strict=True))
    return Order(command, piece.owner, action_priority(piece, command.action), piece.position, placements)


class _Turn:
    def __init__(self, state: GameState) -> None:
        self.turn = state.turn
        self.rules = state.rules
        self.pieces = dict(state.pieces)
        self.flags = dict(state.flags)
        self.scores = {side: state.score[side] for side in Side}
        self.deaths = {side: state.deaths_by_side[side] for side in Side}
        self.death_count = state.death_count
        self.next_flag_id = state.next_flag_id
        self.flag_clock_offset = state.flag_clock_offset
        self.inherited_king_points = state.inherited_king_points
        self.windows = list(state.en_passant_windows)
        self.events: list[Event] = []
        self.command_results: list[CommandResult] = []
        self.drops: dict[Square, tuple[Side, int]] = {}
        self.occupations: list[Hit] = []
        self.promotions: dict[int, PieceType | None] = {}

    def board(self) -> dict[Square, Piece]:
        return {piece.position: piece for piece in self.pieces.values() if piece.position is not None}

    def command_finish(self, order: Order, reason: FailureReason | None) -> None:
        self.command_results.append(CommandResult(order.side, order.command, order.priority, reason))
        kind = EventType.COMMAND_SUCCEEDED if reason is None else EventType.COMMAND_FAILED
        self.events.append(Event(kind, self.turn, order.priority, order.side, order.actor,
                                 target=order.command.target, command=order.command, reason=reason))

    def add_score(self, side: Side, amount: int, *, priority: int | None = None,
                  piece_id: int | None = None, flag_id: int | None = None) -> None:
        self.scores[side] += amount
        self.events.append(Event(EventType.SCORE_CHANGED, self.turn, priority, side, piece_id,
                                 flag_id=flag_id, amount=amount, score_after=self.scores[side]))

    def moves(self, orders: Sequence[Order]) -> None:
        board = self.board()
        carriers = frozenset(carried_flags(self.flags))
        # Every submitted destination participates, including those of blocked orders.
        targets = Counter(target for order in orders for _, target in order.placements)
        prelim = {order.actor: self._movement_prerequisites(order, board, carriers, targets) for order in orders}
        ordinary = {order.actor: order for order in orders if order.command.action is Action.MOVE}
        decisions = dict(prelim)
        for order in ordinary.values():
            if prelim[order.actor] is not None or order.command.target not in board:
                continue
            occupant = board[order.command.target]
            reverse = ordinary.get(occupant.piece_id)
            if reverse is None or reverse.command.target != order.origin:
                decisions[order.actor] = FailureReason.TARGET_OCCUPIED
            elif prelim[reverse.actor] is not None:
                decisions[order.actor] = FailureReason.SWAP_PARTNER_FAILED

        for order in orders:
            reason = decisions[order.actor]
            if reason is None:
                for piece_id, target in order.placements:
                    self._move_piece(order, piece_id, target)
            self.command_finish(order, reason)

    def _movement_prerequisites(
        self, order: Order, board: Mapping[Square, Piece], carriers: frozenset[int], targets: Counter[Square],
    ) -> FailureReason | None:
        piece = self.pieces[order.actor]
        origin, target = order.origin, order.command.target
        assert origin is not None and target is not None
        if not piece.on_board:
            return FailureReason.PIECE_REMOVED
        if piece.position != origin:
            return FailureReason.SPECIAL_REQUIREMENTS_CHANGED

        action = order.command.action
        if action is Action.CASTLE:
            rook = castle_partner(piece, target, board, carriers)
            if rook is None or rook.piece_id != order.placements[1][0]:
                return FailureReason.SPECIAL_REQUIREMENTS_CHANGED
            assert rook.position is not None
            if any(square in board for square in between(origin, rook.position)):
                return FailureReason.PATH_BLOCKED
        elif action is Action.PAWN_SWAP:
            partner = pawn_swap_partner(piece, target, board, carriers)
            if partner is None or partner.piece_id != order.placements[1][0]:
                return FailureReason.SPECIAL_REQUIREMENTS_CHANGED
        else:
            if any(square in board for square in between(origin, target)):
                return FailureReason.PATH_BLOCKED
            if (piece.current_type is PieceType.PAWN and abs(displacement(origin, target)[1]) == 2
                    and target in board):
                return FailureReason.TARGET_OCCUPIED

        if any(targets[square] > 1 for _, square in order.placements):
            return FailureReason.DESTINATION_CONFLICT
        return None

    def _move_piece(
        self, order: Order, piece_id: int, target: Square, *, defeated_id: int | None = None,
    ) -> None:
        piece = self.pieces[piece_id]
        origin = piece.position
        assert origin is not None
        occupation = defeated_id is not None
        self.pieces[piece_id] = moved_piece(piece, target)
        self.events.append(Event(EventType.OCCUPIED if occupation else EventType.PIECE_MOVED,
                                 self.turn, None if occupation else order.priority, piece.owner,
                                 piece_id, target_piece_id=defeated_id, origin=origin, target=target,
                                 command=order.command))
        if piece.current_type is not PieceType.PAWN:
            return
        if in_home(target, piece.owner.opponent):
            self.promotions[piece_id] = order.command.promotion
        if order.command.action is Action.MOVE and displacement(origin, target) == (0, 2 * forward(piece.owner)):
            skipped, = between(origin, target)
            self.windows.append(EnPassantWindow(piece_id, skipped, target, self.turn + 1))

    def actions(self, orders: Sequence[Order]) -> None:
        board = self.board()
        ground = ground_flags(self.flags)
        windows = {window.skipped_square: window for window in self.windows if window.valid_on_turn == self.turn}
        hits: dict[int, list[Hit]] = defaultdict(list)
        pickups: list[tuple[Order, int]] = []
        decisions: dict[int, FailureReason | None] = {}
        for order in orders:
            piece = self.pieces[order.actor]
            origin = piece.position
            if origin is None:
                decisions[order.actor] = FailureReason.PIECE_REMOVED
            elif order.command.action is Action.PICK_FLAG:
                flag = ground.get(origin)
                if flag is None:
                    decisions[order.actor] = FailureReason.NO_GROUND_FLAG
                else:
                    pickups.append((order, flag.flag_id))
                    decisions[order.actor] = None
            else:
                target = order.command.target
                assert target is not None
                victim, reason, impact, occupant = self._attack_target(piece, origin, target, board, windows)
                damage = PIECE_STATS[piece.current_type].damage if victim is not None else 0
                victim_id = victim.piece_id if victim is not None else None
                self.events.append(Event(EventType.ATTACK, self.turn, order.priority, order.side,
                                         order.actor, victim_id, origin=origin, target=target,
                                         command=order.command, reason=reason, amount=damage,
                                         impact_square=impact, target_occupant_id=occupant))
                if victim_id is not None:
                    hits[victim_id].append(Hit(order, victim_id, target, damage))
                decisions[order.actor] = reason

        for order, flag_id in pickups:
            self.flags[flag_id] = pickup(self.flags[flag_id], order.actor)
            self.events.append(Event(EventType.FLAG_PICKED, self.turn, order.priority, order.side,
                                     order.actor, flag_id=flag_id, target=order.origin, flag_status=self.flags[flag_id].status))

        lethal: list[tuple[Piece, int]] = []
        for victim_id, strikes in sorted(hits.items()):
            piece = self.pieces[victim_id]
            damage = sum(hit.damage for hit in strikes)
            remaining = max(0, piece.hp - damage)
            priority = strikes[0].order.priority
            self.events.append(Event(EventType.DAMAGE, self.turn, priority, piece.owner, victim_id,
                                     target=piece.position, amount=damage, hp_before=piece.hp, hp_after=remaining))
            if remaining == 0:
                lethal.append((piece, priority))
                self.occupations.extend(strikes)
            else:
                self.pieces[victim_id] = replace(piece, hp=remaining)
        for piece, priority in lethal:
            self._remove(piece, priority)
        for order in orders:
            self.command_finish(order, decisions[order.actor])

    def _attack_target(
        self, piece: Piece, origin: Square, target: Square,
        board: Mapping[Square, Piece], windows: Mapping[Square, EnPassantWindow],
    ) -> tuple[Piece | None, FailureReason | None, Square, int | None]:
        blocker = next((square for square in between(origin, target) if square in board), None)
        if blocker is not None:
            return None, FailureReason.PATH_BLOCKED, blocker, board[blocker].piece_id
        victim = board.get(target)
        if victim is None and piece.current_type is PieceType.PAWN and target in windows:
            window = windows[target]
            pawn = self.pieces[window.pawn_id]
            if pawn.position == window.landing_square:
                victim = pawn
        if victim is None or victim.owner is piece.owner:
            return None, FailureReason.NO_ENEMY_TARGET, target, victim.piece_id if victim else None
        assert victim.position is not None
        return victim, None, victim.position, victim.piece_id

    def _remove(self, piece: Piece, priority: int) -> None:
        removed = removed_piece(piece, self.turn + self.rules.respawn_delay(piece))
        self.pieces[piece.piece_id] = removed
        self.death_count += 1
        self.deaths[piece.owner] += 1
        self.events.append(Event(EventType.PIECE_REMOVED, self.turn, priority, piece.owner,
                                 piece.piece_id, origin=piece.position, available_turn=removed.available_turn,
                                 piece_type=piece.current_type))
        if piece.base_type is PieceType.KING:
            self.events.append(Event(EventType.KING_REMOVED, self.turn, priority, piece.owner,
                                     piece.piece_id, origin=piece.position, available_turn=removed.available_turn))
            self.add_score(piece.owner.opponent, SCORE_PER_KING, priority=priority, piece_id=piece.piece_id)
        carried = carried_flags(self.flags).get(piece.piece_id)
        if carried is not None:
            assert piece.position is not None
            dropped = drop(carried, piece.position, ground_flags(self.flags))
            if dropped.position is not None:
                self.drops[dropped.position] = (piece.owner, carried.flag_id)
            self.flags[carried.flag_id] = dropped
            self.events.append(Event(EventType.FLAG_DROPPED, self.turn, priority, piece.owner,
                                     piece.piece_id, flag_id=carried.flag_id, origin=piece.position,
                                     target=dropped.position, flag_status=dropped.status))

    def deploy(self, orders: Sequence[Order]) -> None:
        board = self.board()
        targets = Counter(order.command.target for order in orders)
        for order in orders:
            target = order.command.target
            assert target is not None
            reason = None
            if target in board:
                reason = FailureReason.TARGET_OCCUPIED
            elif targets[target] > 1:
                reason = FailureReason.DESTINATION_CONFLICT
            else:
                piece = deployed_piece(self.pieces[order.actor], target)
                self.pieces[order.actor] = piece
                self.events.append(Event(EventType.PIECE_DEPLOYED, self.turn, order.priority, order.side,
                                         order.actor, target=target, command=order.command,
                                         piece_type=piece.current_type, hp_after=piece.hp))
            self.command_finish(order, reason)

    def occupy(self) -> None:
        board = self.board()
        targets: dict[Square, list[Hit]] = defaultdict(list)
        for hit in self.occupations:
            targets[hit.target].append(hit)
        for square, candidates in sorted(targets.items()):
            live = [hit for hit in candidates if self.pieces[hit.order.actor].on_board]
            counts = Counter(hit.order.side for hit in live)
            eligible = [hit for hit in live if counts[hit.order.side] == 1]
            best = max((hit.order.priority for hit in eligible), default=None)
            tied = sum(hit.order.priority == best for hit in eligible) > 1
            for hit in sorted(candidates, key=lambda item: (-item.order.priority, item.order.actor)):
                order = hit.order
                if not self.pieces[order.actor].on_board:
                    reason = FailureReason.PIECE_REMOVED
                elif counts[order.side] > 1:
                    reason = FailureReason.MULTIPLE_FRIENDLY_CANDIDATES
                elif order.priority != best:
                    reason = FailureReason.OCCUPATION_OUTRANKED
                elif tied:
                    reason = FailureReason.OCCUPATION_TIE
                elif square in board:
                    reason = FailureReason.TARGET_OCCUPIED
                else:
                    self._move_piece(order, order.actor, square, defeated_id=hit.victim_id)
                    dropped = self.drops.get(square)
                    if dropped and dropped[0] is order.side.opponent and order.actor not in carried_flags(self.flags):
                        flag = pickup(self.flags[dropped[1]], order.actor)
                        self.flags[flag.flag_id] = flag
                        self.events.append(Event(EventType.FLAG_PICKED, self.turn, side=order.side,
                                                 piece_id=order.actor, flag_id=flag.flag_id, target=square,
                                                 flag_status=flag.status))
                    continue
                self.events.append(Event(EventType.OCCUPATION_FAILED, self.turn, side=order.side,
                                         piece_id=order.actor, target_piece_id=hit.victim_id,
                                         target=square, command=order.command, reason=reason))

    def promote(self) -> None:
        for piece_id, requested in sorted(self.promotions.items()):
            piece = self.pieces[piece_id]
            promoted = promoted_piece(piece, requested)
            self.pieces[piece_id] = promoted
            self.events.append(Event(EventType.PAWN_PROMOTED, self.turn, side=piece.owner, piece_id=piece_id,
                                     target=piece.position, hp_before=piece.hp, hp_after=promoted.hp,
                                     piece_type=promoted.current_type))

    def settle_flags(self) -> None:
        carried = sorted(carried_flags(self.flags).items(), key=lambda item: item[1].flag_id)
        for piece_id, flag in carried:
            piece = self.pieces[piece_id]
            assert piece.position is not None
            if not in_home(piece.position, piece.owner):
                continue
            scored = score_flag(flag)
            self.flags[flag.flag_id] = scored
            self.events.append(Event(EventType.FLAG_SCORED, self.turn, side=piece.owner, piece_id=piece_id,
                                     flag_id=flag.flag_id, origin=piece.position, flag_status=scored.status))
            self.add_score(piece.owner, SCORE_PER_FLAG, piece_id=piece_id, flag_id=flag.flag_id)
            if piece.current_type is PieceType.PAWN:
                self.pieces[piece_id] = replace(piece, pawn_double_bonus_turn=self.turn + (2 if self.turn % 2 else 1))
        for flag in pending_returns(self.flags, self.pieces):
            self.flags[flag.flag_id] = flag
            self.events.append(Event(EventType.FLAG_RETURNED, self.turn, flag_id=flag.flag_id,
                                     target=flag.position, flag_status=flag.status))
        for flag in spawned_flags(self.turn + self.flag_clock_offset, self.next_flag_id, self.flags,
                                  self.pieces, self.rules):
            self.flags[flag.flag_id] = flag
            self.next_flag_id += 1
            self.events.append(Event(EventType.FLAG_SPAWNED, self.turn, flag_id=flag.flag_id,
                                     target=flag.position, flag_status=flag.status))

    def finish(self) -> TurnResult:
        for piece_id, piece in self.pieces.items():
            if piece.pawn_double_bonus_turn is not None and piece.pawn_double_bonus_turn <= self.turn:
                self.pieces[piece_id] = replace(piece, pawn_double_bonus_turn=None)
        score = SideTotals(self.scores[Side.WHITE], self.scores[Side.BLACK])
        result = evaluate_game_end(self.turn, self.death_count, score, self.rules)
        if result is not None:
            self.events.append(Event(EventType.GAME_ENDED, self.turn, result=result))
        state = GameState(
            turn=self.turn if result is not None else self.turn + 1,
            rules=self.rules, pieces=self.pieces, flags=self.flags, score=score, death_count=self.death_count,
            deaths_by_side=SideTotals(self.deaths[Side.WHITE], self.deaths[Side.BLACK]), next_flag_id=self.next_flag_id,
            en_passant_windows=tuple(window for window in self.windows if window.valid_on_turn > self.turn), result=result,
            flag_clock_offset=self.flag_clock_offset, inherited_king_points=self.inherited_king_points,
        )
        return TurnResult(state, tuple(self.events), tuple(self.command_results))


def resolve_turn(
    state: GameState, white_commands: Sequence[Command], black_commands: Sequence[Command],
) -> TurnResult:
    """Validate both submissions, then resolve them without mutating the input state."""
    white = _copy_submission(white_commands)
    black = _copy_submission(black_commands)
    white_validation = validate_commands(state, Side.WHITE, white)
    black_validation = validate_commands(state, Side.BLACK, black)
    if not white_validation.valid or not black_validation.valid:
        raise InvalidCommandsError(white_validation, black_validation)

    snapshot = SubmissionBoard.from_state(state)
    orders = [_lock(snapshot, command) for command in sorted((*white, *black), key=lambda item: item.piece_id)]
    turn = _Turn(state)
    batches: dict[int, list[Order]] = defaultdict(list)
    for order in orders:
        batches[order.priority].append(order)
        turn.events.append(Event(EventType.COMMAND_ACCEPTED, state.turn, order.priority, order.side,
                                 order.actor, target=order.command.target, command=order.command))
    for priority in PRIORITIES:
        batch = batches.get(priority)
        if batch is None:
            continue
        if priority == DEPLOY_PRIORITY:
            turn.deploy(batch)
        elif batch[0].command.action in MOVE_ACTIONS:
            turn.moves(batch)
        else:
            turn.actions(batch)

    turn.occupy()
    turn.promote()
    turn.settle_flags()
    return turn.finish()


def _copy_submission(commands: Sequence[Command]) -> Sequence[Command]:
    if isinstance(commands, Sequence) and not isinstance(commands, (str, bytes, bytearray)):
        return tuple(commands)
    return commands  # Validation reports malformed inputs for both sides together.
