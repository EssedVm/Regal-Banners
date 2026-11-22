import pytest

from engine import (
    Action as A, EventType as E, FailureReason as F, Flag, FlagStatus as FS, PieceType as P,
    Side as S, SideTotals, ValidationCode as V, get_legal_commands, new_game, resolve_turn,
    validate_commands,
)


def test_initial_and_periodic_flags_have_fixed_ids_and_do_not_duplicate():
    state = new_game()
    for completed in range(1, 27):
        result = resolve_turn(state, [], [])
        state = result.state
        events = [event for event in result.events if event.kind is E.FLAG_SPAWNED]
        if completed < 10:
            assert not state.flags
        if completed == 10:
            assert [(event.flag_id, event.target) for event in events] == list(enumerate(("c4", "c5", "f4", "f5"), 1))
        elif completed == 18:
            assert [(event.flag_id, event.target) for event in events] == list(enumerate(("d4", "d5", "e4", "e5"), 5))
        else:
            assert not events
    assert len(state.flags) == 8 and state.next_flag_id == 9


def test_new_flags_spawn_after_pickup_and_can_share_a_square_with_a_piece(position, order):
    state = position(10, {"c2": "c4"})
    result = resolve_turn(state, [order("c2", A.PICK_FLAG)], [])
    assert result.command_results[0].reason is F.NO_GROUND_FLAG
    assert result.state.flags[1].position == "c4" and result.state.board["c4"].initial_square == "c2"
    state = resolve_turn(result.state, [], []).state
    assert resolve_turn(state, [order("c2", A.PICK_FLAG)], []).state.flags[1].status is FS.CARRIED


def test_pickup_is_explicit_and_delivery_frees_the_spawn_only_after_scoring(position, order, piece_id):
    state = position(17, {"e1": "d4"}, flags=(Flag(1, "c4", FS.GROUND, "c4"),))
    result = resolve_turn(state, [order("e1", A.MOVE, "c4")], [])
    assert result.state.flags[1].status is FS.GROUND
    result = resolve_turn(result.state, [order("e1", A.PICK_FLAG)], [])
    assert result.state.flags[1].carrier_id == piece_id("e1") and result.state.flags[1].position is None
    assert result.state.flag_position(1) == "c4"
    state = resolve_turn(result.state, [order("e1", A.MOVE, "d3")], []).state
    assert state.flag_position(1) == "d3"
    while state.turn < 27:
        state = resolve_turn(state, [], []).state
    assert [flag.flag_id for flag in state.flags.values() if flag.spawn_square == "c4"] == [1]
    result = resolve_turn(state, [order("e1", A.MOVE, "c2")], [])
    assert result.state.flags[1].status is FS.SCORED and result.state.flag_position(1) is None
    assert result.state.score == SideTotals(1, 0)
    state = result.state
    while state.turn < 35:
        state = resolve_turn(state, [], []).state
    c4 = [flag for flag in state.flags.values() if flag.spawn_square == "c4"]
    assert [flag.status for flag in c4] == [FS.SCORED, FS.GROUND]
    assert c4[1].flag_id > c4[0].flag_id and c4[1].position == "c4"


def test_same_batch_pickup_then_death_drops_on_actual_square(position, order):
    state = position(20, {"e2": "e4", "f7": "f5"}, hp={"e2": 2}, flags=(Flag(1, "c4", FS.GROUND, "e4"),))
    result = resolve_turn(state, [order("e2", A.PICK_FLAG)], [order("f7", A.ATTACK, "e4")])
    assert all(item.success for item in result.command_results)
    events = [(event.kind, event.flag_status) for event in result.events if event.flag_id == 1]
    assert events == [(E.FLAG_PICKED, FS.CARRIED), (E.FLAG_DROPPED, FS.GROUND)]
    assert result.state.flags[1].position == "e4" and result.state.flags[1].carrier_id is None
    assert result.state.board["e4"].initial_square == "f7"


def test_higher_priority_death_cancels_pickup(position, order):
    state = position(20, {"e2": "e4", "e8": "f5"}, flags=(Flag(1, "c4", FS.GROUND, "e4"),))
    result = resolve_turn(state, [order("e2", A.PICK_FLAG)], [order("e8", A.ATTACK, "e4")])
    assert result.command_results[-1].reason is F.PIECE_REMOVED
    assert result.state.flags[1].status is FS.GROUND and result.state.flags[1].position == "e4"
    assert not any(event.kind is E.FLAG_PICKED for event in result.events)


def test_conflicting_drop_waits_until_birthplace_clears(position, order, piece_id):
    flags = (Flag(1, "c4", FS.CARRIED, carrier_id=piece_id("b1")), Flag(2, "c5", FS.GROUND, "e5"),
             Flag(3, "f4", FS.CARRIED, carrier_id=piece_id("e1")))
    state = position(20, {"b1": "e5", "e8": "f5", "e1": "c4"}, flags=flags)
    result = resolve_turn(state, [], [order("e8", A.ATTACK, "e5")])
    assert result.state.flags[1].status is FS.PENDING_RETURN and result.state.flag_position(1) is None
    assert result.state.flags[2].position == "e5"
    result = resolve_turn(result.state, [order("e1", A.MOVE, "d4")], [])
    assert result.state.flags[1] == Flag(1, "c4", FS.GROUND, "c4")
    assert [event.flag_id for event in result.events if event.kind is E.FLAG_RETURNED] == [1]


def test_delivery_then_returns_then_refresh_uses_the_updated_flag_state(position, order, piece_id):
    flags = (Flag(1, "c4", FS.CARRIED, carrier_id=piece_id("e1")), Flag(2, "c5", FS.GROUND, "d5"),
             Flag(3, "f4", FS.PENDING_RETURN), Flag(4, "f5", FS.CARRIED, carrier_id=piece_id("e7")))
    state = position(18, {"e1": "c3", "b8": "d2", "a1": "d4", "e7": "e5"}, flags=flags)
    result = resolve_turn(state, [order("e1", A.ATTACK, "d2")], [])
    sequence = [event.kind for event in result.events if event.kind in (E.OCCUPIED, E.FLAG_SCORED, E.FLAG_RETURNED, E.FLAG_SPAWNED)]
    assert sequence == [E.OCCUPIED, E.FLAG_SCORED, E.FLAG_RETURNED] + [E.FLAG_SPAWNED] * 3
    assert [event.target for event in result.events if event.kind is E.FLAG_SPAWNED] == ["c4", "d4", "e4"]
    assert result.state.flags[1].status is FS.SCORED and result.state.flags[3].position == "f4"
    assert result.state.score == SideTotals(1, 0)


def test_pending_flags_return_by_id_and_are_counted_at_refresh(position):
    flags = (Flag(2, "f4", FS.PENDING_RETURN), Flag(1, "c4", FS.PENDING_RETURN), Flag(3, "c5", FS.GROUND, "c4"))
    state = position(18, {}, flags=flags)
    result = resolve_turn(state, [], [])
    assert result.state.flags[1].status is FS.PENDING_RETURN
    assert [event.flag_id for event in result.events if event.kind is E.FLAG_RETURNED] == [2]
    assert len(result.state.flags) == 8
    later = position(19, {"a2": "f4"}, flags=(Flag(2, "f4", FS.PENDING_RETURN), Flag(1, "c4", FS.PENDING_RETURN)))
    events = resolve_turn(later, [], []).events
    assert [event.flag_id for event in events if event.kind is E.FLAG_RETURNED] == [1, 2]


def test_king_can_pick_and_attack_while_carrying_then_drop_and_award_score(position, order):
    state = position(20, {"e1": "e4", "b8": "e5", "c8": "f5"}, flags=(Flag(1, "c4", FS.GROUND, "e4"),))
    state = resolve_turn(state, [order("e1", A.PICK_FLAG)], []).state
    state = resolve_turn(state, [], []).state
    assert validate_commands(state, S.WHITE, [order("e1", A.PICK_FLAG)]).issues[0].code is V.ALREADY_CARRYING
    state = resolve_turn(state, [order("e1", A.ATTACK, "e5")], []).state
    assert state.flag_position(1) == "e5" and state.board["e5"].base_type is P.KING
    state = resolve_turn(state, [], []).state
    result = resolve_turn(state, [], [order("c8", A.ATTACK, "e5")])
    assert result.state.score == SideTotals(0, 1)
    assert result.state.flags[1] == Flag(1, "c4", FS.GROUND, "e5")
    assert result.state.board["e5"].initial_square == "c8"


@pytest.mark.parametrize(("initial", "promoted", "target"), [
    ("d1", None, "g7"), ("a1", None, "g7"), ("c1", None, "d5"), ("b1", None, "e6"),
    ("d2", P.ROOK, "g7"), ("d2", P.KNIGHT, "e6"),
])
def test_non_king_and_non_pawn_carriers_cannot_attack(position, order, piece_id, initial, promoted, target):
    flag = Flag(1, "c4", FS.CARRIED, carrier_id=piece_id(initial))
    state = position(20, {initial: "d4"}, flags=(flag,), promoted={initial: promoted} if promoted else None)
    command = order(initial, A.ATTACK, target)
    assert validate_commands(state, S.WHITE, [command]).issues[0].code is V.CARRIER_CANNOT_ATTACK
    assert command not in get_legal_commands(state, S.WHITE)


@pytest.mark.parametrize(("initial", "two", "three", "blocker"), [
    ("a1", "f4", "g4", "e4"), ("d1", "f6", "g7", "e5"), ("c1", "b6", "a7", "c5"),
])
def test_flagged_sliders_can_move_two_clear_squares(position, order, piece_id, initial, two, three, blocker):
    flag = Flag(1, "c4", FS.CARRIED, carrier_id=piece_id(initial))
    move = order(initial, A.MOVE, two)
    clear = position(21, {initial: "d4"}, flags=(flag,))
    assert resolve_turn(clear, [move], []).state.flag_position(1) == two
    assert validate_commands(clear, S.WHITE, [order(initial, A.MOVE, three)]).issues[0].code is V.INVALID_TARGET
    blocked = position(21, {initial: "d4", "b8": blocker}, flags=(flag,))
    assert validate_commands(blocked, S.WHITE, [move]).valid
    assert resolve_turn(blocked, [move], []).command_results[0].reason is F.PATH_BLOCKED
