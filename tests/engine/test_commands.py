from dataclasses import FrozenInstanceError

import pytest

from engine import (
    Action as A, Command, InvalidCommandsError, PieceType as P, Side as S, TurnType, ValidationCode as V,
    get_command_limit, get_legal_commands, get_observation, get_piece_legal_commands, new_game,
    resolve_turn, validate_commands,
)
from engine.rules import PIECE_STATS


def codes(state, side, commands):
    return {issue.code for issue in validate_commands(state, side, commands).issues}


def test_opening_and_immutable_observation():
    state = new_game()
    assert state.turn == 1 and state.turn_type is TurnType.MOVE
    assert len(state.pieces) == len(state.board) == 32
    assert not state.flags and not state.en_passant_windows and state.next_flag_id == 1
    assert state.death_count == state.score.white == state.score.black == 0
    assert not state.terminal and state.result is None
    stats = {P.KING: (1, 4, 3), P.QUEEN: (3, 1, -1), P.ROOK: (3, 1, 0), P.BISHOP: (3, 1, 0),
             P.KNIGHT: (3, 1, 2), P.PAWN: (4, 2, 1)}
    for side, back, front in ((S.WHITE, "1", "2"), (S.BLACK, "8", "7")):
        lineup = [state.board[file + back] for file in "abcdefgh"]
        pawns = [state.board[file + front] for file in "abcdefgh"]
        assert "".join(piece.base_type for piece in lineup) == "RNBQKBNR"
        assert all(piece.base_type is P.PAWN for piece in pawns)
        for piece in lineup + pawns:
            hp, damage, priority = stats[piece.base_type]
            assert piece.owner is side and piece.current_type is piece.base_type
            assert piece.initial_square == piece.position and piece.available_turn is None
            assert piece.hp == piece.max_hp == hp
            assert (PIECE_STATS[piece.current_type].damage, PIECE_STATS[piece.current_type].priority) == (damage, priority)
            assert not piece.has_moved_since_deploy
            assert piece.castling_right == (piece.base_type in (P.KING, P.ROOK))
        observation = get_observation(state, side)
        assert observation.state is state and observation.side is side
        assert observation.command_limit == 8 and observation.required_deployment is None
        assert all(state.pieces[command.piece_id].owner is side for command in get_legal_commands(state, side))
    with pytest.raises(FrozenInstanceError):
        state.turn = 2
    with pytest.raises(TypeError):
        state.pieces[1] = state.pieces[1]


@pytest.mark.parametrize(("initial", "action", "allowed", "denied"), [
    ("e1", A.MOVE, {"d3", "c4", "e5"}, {"d6", "f4"}),
    ("e1", A.ATTACK, {"d3", "c4", "e5"}, {"d6", "f4"}),
    ("d1", A.MOVE, {"d8", "a4", "g7"}, {"g6", "d4"}),
    ("d1", A.ATTACK, {"d8", "a4", "g7"}, {"g6", "d4"}),
    ("a1", A.MOVE, {"d8", "a4"}, {"g7", "g6"}),
    ("a1", A.ATTACK, {"g7", "a1"}, {"d8", "a4"}),
    ("c1", A.MOVE, {"g7", "a1"}, {"d8", "a4"}),
    ("c1", A.ATTACK, {"d8", "a4"}, {"g7", "g6"}),
    ("b1", A.MOVE, {"c6", "f5"}, {"c5", "a4"}),
    ("b1", A.ATTACK, {"c6", "f5"}, {"c5", "a4"}),
    ("d2", A.MOVE, {"d5"}, {"d3", "d6", "c5"}),
    ("d2", A.ATTACK, {"c5", "e5"}, {"d5", "c3", "e6"}),
    ("d7", A.MOVE, {"d3"}, {"d5", "d2", "c3"}),
    ("d7", A.ATTACK, {"c3", "e3"}, {"d3", "c5", "e2"}),
])
def test_move_and_attack_geometry(position, piece_id, initial, action, allowed, denied):
    state = position(1 if action is A.MOVE else 2, {initial: "d4"})
    commands = get_piece_legal_commands(state, piece_id(initial))
    targets = {command.target for command in commands if command.action is action}
    assert allowed <= targets and not denied & targets


def test_validation_is_separate_from_execution(order):
    state = new_game()
    rook_order = order("a1", A.MOVE, "a5")
    assert rook_order in get_legal_commands(state, S.WHITE)
    assert validate_commands(state, S.WHITE, [rook_order]).valid
    assert not resolve_turn(state, [rook_order], []).command_results[0].success
    odd_attack = order("b1", A.ATTACK, "c3")
    assert V.WRONG_TURN_TYPE in codes(state, S.WHITE, [odd_attack])
    even = resolve_turn(state, [], []).state
    assert even.turn_type is TurnType.ACTION
    assert V.WRONG_TURN_TYPE in codes(even, S.WHITE, [rook_order])
    assert validate_commands(even, S.WHITE, [odd_attack]).valid
    assert not resolve_turn(even, [odd_attack], []).command_results[0].success
    assert V.WRONG_SIDE in codes(even, S.BLACK, [odd_attack])
    assert V.UNKNOWN_PIECE in codes(even, S.WHITE, [Command(500, A.ATTACK, "c3")])
    assert V.INVALID_TARGET in codes(even, S.WHITE, [order("b1", A.ATTACK, "z9")])
    assert V.INVALID_PROMOTION in codes(even, S.WHITE, [order("b1", A.ATTACK, "c3", P.KING)])
    assert V.INVALID_COMMAND in codes(even, S.WHITE, [None])
    assert V.INVALID_ACTION in codes(even, S.WHITE, [Command(odd_attack.piece_id, "ATTACK", "c3")])


def test_limit_and_duplicate_rejection(order):
    state = new_game()
    eight = [order(f"{file}2", A.MOVE, f"{file}3") for file in "abcdefgh"]
    assert validate_commands(state, S.WHITE, eight).valid
    assert V.COMMAND_LIMIT in codes(state, S.WHITE, [*eight, order("b1", A.MOVE, "c3")])
    assert V.PIECE_ALREADY_ORDERED in codes(state, S.WHITE, [eight[0], order("a2", A.MOVE, "a4")])
    with pytest.raises(InvalidCommandsError) as error:
        resolve_turn(state, [eight[0]] * 2, eight)
    assert error.value.white.issues[0].code is V.PIECE_ALREADY_ORDERED
    assert error.value.black.issues[0].code is V.WRONG_SIDE
    assert state == new_game()


def test_order_generation_and_branching(order):
    state = new_game()
    a3, a4 = order("a2", A.MOVE, "a3"), order("a2", A.MOVE, "a4")
    assert a3 in get_piece_legal_commands(state, a3.piece_id) and a4 in get_legal_commands(state, S.WHITE)
    assert get_command_limit(state, S.WHITE) == 8
    assert resolve_turn(state, [a3], []).state.board["a3"].piece_id == a3.piece_id
    assert resolve_turn(state, [a4], []).state.board["a4"].piece_id == a4.piece_id
    assert "a2" in state.board and "a3" not in state.board and "a4" not in state.board
    explicit = order("a2", A.MOVE, "a3", P.BISHOP)
    assert explicit in get_piece_legal_commands(state, a3.piece_id, include_ignored_promotions=True)
    assert resolve_turn(state, [explicit], []).state == resolve_turn(state, [a3], []).state
