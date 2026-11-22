import pytest

from engine import (
    Action as A, EventType as E, FailureReason as F, Flag, FlagStatus as FS, GameResult as G,
    InvalidCommandsError, PieceType as P, Side as S, SideTotals, ValidationCode as V,
    evaluate_game_end, get_command_limit, get_game_result, get_legal_commands, get_required_deployment,
    resolve_turn, validate_commands,
)


def test_king_deployment_eligibility_begins_at_t_plus_ten(position, order, piece_id):
    start = position(20, {"d2": "d4", "e8": "e5", "e1": "e1"})
    assert get_command_limit(start, S.BLACK) == 8
    result = resolve_turn(start, [order("d2", A.ATTACK, "e5")], [])
    state = result.state
    assert state.score == SideTotals(1, 0)
    assert state.pieces[piece_id("e8")].available_turn == 30
    deploy = order("e8", A.DEPLOY, "e8")
    for turn in range(21, 30):
        assert state.turn == turn and get_command_limit(state, S.BLACK) == 4
        assert validate_commands(state, S.BLACK, [deploy]).issues[0].code is V.DEPLOYMENT_UNAVAILABLE
        assert get_required_deployment(state, S.BLACK) is None
        state = resolve_turn(state, [], []).state
    assert state.turn == 30 and get_required_deployment(state, S.BLACK) == deploy
    assert validate_commands(state, S.BLACK, []).issues[0].code is V.REQUIRED_KING_DEPLOYMENT
    with pytest.raises(InvalidCommandsError):
        resolve_turn(state, [], [])
    next_state = resolve_turn(state, [], [deploy]).state
    king = next_state.pieces[deploy.piece_id]
    assert king.hp == 1 and king.position == "e8" and not king.castling_right
    assert get_command_limit(next_state, S.BLACK) == 8


def test_king_may_deploy_after_its_square_is_vacated(position, order):
    state = position(31, {"b1": "e1"}, available={"e1": 30})
    assert get_required_deployment(state, S.WHITE) is None
    deploy, move = order("e1", A.DEPLOY, "e1"), order("b1", A.MOVE, "f3")
    assert deploy in get_legal_commands(state, S.WHITE)
    result = resolve_turn(state, [deploy, move], [])
    assert result.state.board["e1"].base_type is P.KING and result.state.board["f3"].base_type is P.KNIGHT
    assert [item.priority for item in result.command_results] == [2, -2]


def test_mandatory_king_deployment_uses_limit_and_may_fail(position, order):
    state = position(31, {"e8": "e2", "a2": "a2", "b2": "b2", "c2": "c2", "d2": "d2"}, available={"e1": 31})
    deploy = order("e1", A.DEPLOY, "e1")
    assert get_required_deployment(state, S.WHITE) == deploy and get_command_limit(state, S.WHITE) == 4
    other = [order(f"{file}2", A.MOVE, f"{file}3") for file in "abcd"]
    assert validate_commands(state, S.WHITE, [deploy, *other]).issues[0].code is V.COMMAND_LIMIT
    result = resolve_turn(state, [deploy], [order("e8", A.MOVE, "e1")])
    assert result.command_results[-1].reason is F.TARGET_OCCUPIED
    assert get_command_limit(result.state, S.WHITE) == 4 and get_required_deployment(result.state, S.WHITE) is None


def test_deploys_use_original_locations_and_resolve_conflicts(position, order):
    state = position(30, {"c2": "c2"}, available={"a2": 30, "b2": 30, "a1": 30})
    assert validate_commands(state, S.WHITE, [order("a1", A.DEPLOY, "h1")]).issues[0].code is V.INVALID_TARGET
    assert validate_commands(state, S.WHITE, [order("a2", A.DEPLOY, "d3")]).issues[0].code is V.INVALID_TARGET
    filled = resolve_turn(state, [order("a2", A.DEPLOY, "c2")], [])
    assert filled.command_results[0].reason is F.TARGET_OCCUPIED
    conflict = resolve_turn(state, [order("a2", A.DEPLOY, "d2"), order("b2", A.DEPLOY, "d2")], [])
    assert all(item.reason is F.DESTINATION_CONFLICT for item in conflict.command_results)
    placed = resolve_turn(state, [order("a2", A.DEPLOY, "d2")], []).state
    pawn = placed.board["d2"]
    assert pawn.initial_square == "a2" and pawn.hp == 4 and not pawn.has_moved_since_deploy
    assert order("a2", A.MOVE, "d4") in get_legal_commands(placed, S.WHITE)


def test_promotion_ends_on_death_and_deployment_resets_pawn(position, order, piece_id):
    state = position(20, {"e2": "e7", "e8": "f7"}, hp={"e2": 2}, promoted={"e2": P.ROOK})
    state = resolve_turn(state, [], [order("e8", A.ATTACK, "e7")]).state
    pawn = state.pieces[piece_id("e2")]
    assert pawn.position is None and pawn.hp == 0 and pawn.available_turn == 30
    assert pawn.current_type is pawn.base_type is P.PAWN and not pawn.promoted
    while state.turn < 30:
        state = resolve_turn(state, [], []).state
    state = resolve_turn(state, [order("e2", A.DEPLOY, "g2")], []).state
    assert state.board["g2"].hp == state.board["g2"].max_hp == 4
    assert state.board["g2"].current_type is P.PAWN


@pytest.mark.parametrize(("turn", "deaths", "score", "expected"), [
    (99, 63, SideTotals(3, 1), None),
    (100, 0, SideTotals(), G.DRAW),
    (100, 0, SideTotals(0, 1), G.BLACK),
    (42, 64, SideTotals(1, 0), G.WHITE),
    (42, 65, SideTotals(3, 3), G.DRAW),
])
def test_evaluate_game_end(turn, deaths, score, expected):
    assert evaluate_game_end(turn, deaths, score) is expected


def test_death_threshold_still_allows_lower_attacks_deploy_occupation_and_delivery(position, order, piece_id):
    carried = Flag(1, "c4", FS.CARRIED, carrier_id=piece_id("e1"))
    state = position(40, {"e1": "c3", "b8": "d2", "d8": "f6", "b1": "f4"}, available={"a1": 40},
                     hp={"b1": 1}, flags=(carried,), deaths=SideTotals(32, 31))
    result = resolve_turn(state, [order("e1", A.ATTACK, "d2"), order("a1", A.DEPLOY, "a1")],
                          [order("d8", A.ATTACK, "f4")])
    assert result.terminal and get_game_result(result.state) is G.WHITE and result.state.turn == 40
    assert result.state.death_count == 65 and result.state.deaths_by_side == SideTotals(33, 32)
    assert result.state.score == SideTotals(1, 0) and result.state.flags[1].status is FS.SCORED
    assert result.state.board["a1"].initial_square == "a1" and result.state.board["f4"].initial_square == "d8"
    assert result.events[-1].kind is E.GAME_ENDED


def test_turn_100_finishes_and_rejects_even_an_empty_submission(position):
    state = position(100, {"e1": "e1", "e8": "e8"})
    result = resolve_turn(state, [], [])
    assert result.terminal and result.result is G.DRAW and result.state.turn == 100
    assert not get_legal_commands(result.state, S.WHITE) and get_command_limit(result.state, S.WHITE) == 0
    assert validate_commands(result.state, S.WHITE, []).issues[0].code is V.GAME_OVER
    with pytest.raises(InvalidCommandsError):
        resolve_turn(result.state, [], [])
