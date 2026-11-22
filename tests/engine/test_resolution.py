import pytest

from engine import Action as A, EventType as E, FailureReason as F, SideTotals, resolve_turn


def test_simultaneous_kings_each_score_once(position, order):
    state = position(20, {"e1": "e4", "e8": "e5"})
    result = resolve_turn(state, [order("e1", A.ATTACK, "e5")], [order("e8", A.ATTACK, "e4")])
    assert result.state.score == result.state.deaths_by_side == SideTotals(1, 1)
    assert result.state.death_count == 2 and not result.terminal
    assert len([event for event in result.events if event.kind is E.KING_REMOVED]) == 2
    assert [event.amount for event in result.events if event.kind is E.DAMAGE] == [4, 4]
    assert all(item.success for item in result.command_results)


def test_mutually_lethal_pawns_cannot_occupy(position, order):
    state = position(20, {"e2": "e4", "f7": "f5"}, hp={"e2": 2, "f7": 2})
    result = resolve_turn(state, [order("e2", A.ATTACK, "f5")], [order("f7", A.ATTACK, "e4")])
    assert not result.state.board and result.state.death_count == 2
    assert all(item.success for item in result.command_results)
    assert [event.reason for event in result.events if event.kind is E.OCCUPATION_FAILED] == [F.PIECE_REMOVED] * 2


def test_same_priority_damage_adds_and_occupation_ties(position, order):
    state = position(20, {"a1": "c3", "c1": "e2", "b8": "e5"}, hp={"b8": 2})
    white = [order("a1", A.ATTACK, "e5"), order("c1", A.ATTACK, "e5")]
    result = resolve_turn(state, white, [])
    assert resolve_turn(state, white[::-1], []) == result
    assert set(result.state.board) == {"c3", "e2"}
    assert [event.amount for event in result.events if event.kind is E.DAMAGE] == [2]
    assert [event.reason for event in result.events if event.kind is E.OCCUPATION_FAILED] == [F.OCCUPATION_TIE] * 2


def test_only_lethal_batch_occupies_and_later_order_is_cancelled(position, order):
    state = position(20, {"b1": "f3", "d2": "d4", "d8": "e5"})
    white = [order("d2", A.ATTACK, "e5"), order("b1", A.ATTACK, "e5")]
    result = resolve_turn(state, white, [order("d8", A.ATTACK, "d4")])
    assert [item.priority for item in result.command_results] == [2, 1, -1]
    assert result.command_results[-1].reason is F.PIECE_REMOVED
    assert result.state.board["e5"].initial_square == "d2"
    assert result.state.board["f3"].initial_square == "b1"
    assert [event.amount for event in result.events if event.kind is E.DAMAGE] == [1, 2]
    assert [event.hp_after for event in result.events if event.kind is E.DAMAGE] == [2, 0]


def test_later_attack_sees_removed_blocker_without_early_occupation(position, order):
    state = position(20, {"e1": "d3", "c1": "e1", "e7": "e4", "f7": "e6"}, hp={"f7": 1})
    result = resolve_turn(state, [order("e1", A.ATTACK, "e4"), order("c1", A.ATTACK, "e6")], [])
    assert all(item.success for item in result.command_results)
    assert result.state.board["e4"].initial_square == "e1"
    assert result.state.board["e6"].initial_square == "c1"
    assert result.events.index(next(event for event in result.events if event.kind is E.OCCUPIED)) > max(
        i for i, event in enumerate(result.events) if event.kind is E.PIECE_REMOVED
    )


def test_deployed_piece_prevents_end_of_turn_occupation(position, order):
    state = position(20, {"c1": "a4", "b8": "a1"}, available={"a1": 20}, hp={"b8": 1})
    result = resolve_turn(state, [order("c1", A.ATTACK, "a1"), order("a1", A.DEPLOY, "a1")], [])
    assert result.state.board["a1"].initial_square == "a1"
    assert result.state.board["a4"].initial_square == "c1"
    assert [event.reason for event in result.events if event.kind is E.OCCUPATION_FAILED] == [F.TARGET_OCCUPIED]


@pytest.mark.parametrize(("occupant", "reason"), [(None, F.NO_ENEMY_TARGET), ("e5", F.NO_ENEMY_TARGET), ("e4", F.PATH_BLOCKED)])
def test_attack_path_and_misses(position, order, occupant, reason):
    locations = {"d1": "e3"}
    if occupant is not None:
        locations["b1"] = occupant
    state = position(20, locations)
    result = resolve_turn(state, [order("d1", A.ATTACK, "e5")], [])
    assert result.command_results[0].reason is reason
    assert not any(event.kind is E.DAMAGE for event in result.events)


def test_higher_priority_wins_target_despite_list_order(position, order):
    state = position(21, {"e1": "c3", "d1": "d5", "b8": "b3"})
    white = [order("d1", A.MOVE, "d4"), order("e1", A.MOVE, "d4")]
    black = [order("b8", A.MOVE, "d4")]
    result = resolve_turn(state, white, black)
    assert resolve_turn(state, white[::-1], black) == result
    assert result.state.board["d4"].initial_square == "e1"
    assert [item.reason for item in result.command_results] == [None, F.TARGET_OCCUPIED, F.TARGET_OCCUPIED]


def test_same_priority_moves_conflict_across_sides(position, order):
    state = position(21, {"b1": "b3", "g8": "f3", "b8": "e2"})
    white = [order("b1", A.MOVE, "d4")]
    black = [order("g8", A.MOVE, "d4"), order("b8", A.MOVE, "d4")]
    result = resolve_turn(state, white, black)
    assert resolve_turn(state, white, black[::-1]) == result
    assert set(result.state.board) == {"b3", "f3", "e2"}
    assert all(item.reason is F.DESTINATION_CONFLICT for item in result.command_results)


def test_same_priority_cannot_clear_an_intermediate_square(position, order):
    state = position(21, {"a1": "a4", "h8": "c4"})
    result = resolve_turn(state, [order("a1", A.MOVE, "e4")], [order("h8", A.MOVE, "c6")])
    assert result.command_results[0].reason is F.PATH_BLOCKED
    assert set(result.state.board) == {"a4", "c6"}
    cleared = position(21, {"a1": "a4", "e8": "c4"})
    result = resolve_turn(cleared, [order("a1", A.MOVE, "e4")], [order("e8", A.MOVE, "c5")])
    assert set(result.state.board) == {"e4", "c5"}


def test_ordinary_swap_is_atomic_and_fails_with_third_intent(position, order):
    state = position(21, {"a1": "a4", "a8": "c4", "h8": "c5"})
    white = [order("a1", A.MOVE, "c4")]
    black = [order("a8", A.MOVE, "a4")]
    result = resolve_turn(state, white, black)
    assert result.state.board["a4"].initial_square == "a8"
    assert result.state.board["c4"].initial_square == "a1"
    result = resolve_turn(state, white, [*black, order("h8", A.MOVE, "c4")])
    assert result.state.board == state.board
    assert {item.reason for item in result.command_results} == {F.DESTINATION_CONFLICT, F.SWAP_PARTNER_FAILED}


def test_blocked_movement_intent_still_conflicts(position, order):
    state = position(21, {"a1": "a4", "a8": "e6", "e1": "b4"})
    result = resolve_turn(state, [order("a1", A.MOVE, "e4")], [order("a8", A.MOVE, "e4")])
    assert [item.reason for item in result.command_results] == [F.PATH_BLOCKED, F.DESTINATION_CONFLICT]


def test_crossing_paths_and_three_piece_cycles(position, order):
    crossing = position(21, {"a1": "a4", "a8": "c3"})
    result = resolve_turn(crossing, [order("a1", A.MOVE, "f4")], [order("a8", A.MOVE, "c6")])
    assert set(result.state.board) == {"f4", "c6"}
    cycle = position(21, {"a1": "d4", "a8": "d5", "c8": "e5"})
    result = resolve_turn(cycle, [order("a1", A.MOVE, "d5")],
                          [order("a8", A.MOVE, "e5"), order("c8", A.MOVE, "d4")])
    assert result.state.board == cycle.board
    assert all(item.reason is F.TARGET_OCCUPIED for item in result.command_results)
