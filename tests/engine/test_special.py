from dataclasses import replace

import pytest

from engine import (
    Action as A, EnPassantWindow, EventType as E, FailureReason as F, Flag, FlagStatus as FS,
    PieceType as P, Side as S, SideTotals, ValidationCode as V, get_piece_legal_commands,
    resolve_turn, validate_commands,
)


@pytest.mark.parametrize(("side", "rank", "file", "king_to", "rook_to"), [
    (S.WHITE, "1", "a", "c1", "d1"), (S.WHITE, "1", "h", "g1", "f1"),
    (S.BLACK, "8", "a", "c8", "d8"), (S.BLACK, "8", "h", "g8", "f8"),
])
def test_castle_both_wings_for_both_sides(position, order, side, rank, file, king_to, rook_to):
    king, rook = "e" + rank, file + rank
    state = position(21, {king: king, rook: rook})
    command = order(king, A.CASTLE, king_to)
    assert command in get_piece_legal_commands(state, command.piece_id)
    assert validate_commands(state, side, [command]).valid
    outcome = resolve_turn(state, [command] if side is S.WHITE else [], [command] if side is S.BLACK else [])
    assert outcome.command_results[0].priority == 2
    assert set(outcome.state.board) == {king_to, rook_to}
    assert outcome.state.board[king_to].base_type is P.KING and outcome.state.board[rook_to].base_type is P.ROOK
    assert all(piece.has_moved_since_deploy and not piece.castling_right for piece in outcome.state.board.values())


@pytest.mark.parametrize(("case", "code"), [
    ("even", V.WRONG_TURN_TYPE), ("king moved", V.INVALID_CASTLE), ("rook moved", V.INVALID_CASTLE),
    ("wrong rook", V.INVALID_CASTLE), ("absent rook", V.INVALID_CASTLE), ("king carries", V.INVALID_CASTLE),
    ("rook carries", V.INVALID_CASTLE), ("bad king target", V.INVALID_CASTLE),
    ("rook also ordered", V.PIECE_ALREADY_ORDERED), ("king also ordered", V.PIECE_ALREADY_ORDERED),
])
def test_castle_submission_conditions(position, order, piece_id, case, code):
    locations = {"e1": "e1", "h1": "h1"}
    flags = ()
    if case in ("absent rook", "wrong rook"):
        locations.pop("h1")
        if case == "wrong rook":
            locations["a1"] = "h1"
    if case in ("king carries", "rook carries"):
        flags = (Flag(1, "c4", FS.CARRIED, carrier_id=piece_id("e1" if case == "king carries" else "h1")),)
    state = position(20 if case == "even" else 21, locations, flags=flags)
    if case in ("king moved", "rook moved"):
        moved_id = piece_id("e1" if case == "king moved" else "h1")
        state = replace(state, pieces={**state.pieces, moved_id: replace(state.pieces[moved_id], castling_right=False)})
    orders = [order("e1", A.CASTLE, "f1" if case == "bad king target" else "g1")]
    if case == "rook also ordered":
        orders.append(order("h1", A.MOVE, "h2"))
    if case == "king also ordered":
        orders.append(order("e1", A.MOVE, "e2"))
    assert validate_commands(state, S.WHITE, orders).issues[0].code is code


@pytest.mark.parametrize(("target", "blocker"), [("c1", "b1"), ("c1", "c1"), ("c1", "d1"), ("g1", "f1"), ("g1", "g1")])
def test_castle_path_checked_at_priority_two(position, order, target, blocker):
    state = position(21, {"e1": "e1", "a1": "a1", "h1": "h1", "a8": blocker})
    command = order("e1", A.CASTLE, target)
    assert validate_commands(state, S.WHITE, [command]).valid
    result = resolve_turn(state, [command], [])
    assert result.state.board == state.board and result.command_results[0].reason is F.PATH_BLOCKED


def test_castle_can_follow_a_higher_priority_vacancy_and_ignore_threat(position, order):
    command = order("e1", A.CASTLE, "g1")
    cleared = position(21, {"e1": "e1", "h1": "h1", "e8": "g1", "c8": "f5"})
    result = resolve_turn(cleared, [command], [order("e8", A.MOVE, "g2")])
    assert all(item.success for item in result.command_results)
    assert result.state.board["g1"].initial_square == "e1"
    denied = position(21, {"e1": "e1", "h1": "h1", "e8": "g2"})
    result = resolve_turn(denied, [command], [order("e8", A.MOVE, "g1")])
    assert result.command_results[-1].reason is F.PATH_BLOCKED
    assert result.state.board["e1"].initial_square == "e1" and result.state.board["h1"].initial_square == "h1"


@pytest.mark.parametrize("target", ["f1", "g1"])
def test_castle_conflicts_with_same_priority_knight(position, order, target):
    knight = "e3" if target == "f1" else "f3"
    state = position(21, {"e1": "e1", "h1": "h1", "b8": knight})
    result = resolve_turn(state, [order("e1", A.CASTLE, "g1")], [order("b8", A.MOVE, target)])
    assert all(item.reason is F.DESTINATION_CONFLICT for item in result.command_results)
    assert result.state.board == state.board


def test_blocked_castle_still_reserves_both_intents(position, order):
    state = position(21, {"e1": "e1", "a1": "a1", "a8": "b1", "b8": "e3", "g8": "e2"})
    result = resolve_turn(state, [order("e1", A.CASTLE, "c1")],
                          [order("b8", A.MOVE, "d1"), order("g8", A.MOVE, "c1")])
    assert [item.reason for item in result.command_results] == [F.PATH_BLOCKED, F.DESTINATION_CONFLICT, F.DESTINATION_CONFLICT]
    assert result.state.board == state.board


def test_castle_cannot_use_a_same_batch_path_vacancy(position, order):
    state = position(21, {"e1": "e1", "h1": "h1", "g1": "g1"})
    result = resolve_turn(state, [order("e1", A.CASTLE, "g1"), order("g1", A.MOVE, "h3")], [])
    assert [item.reason for item in result.command_results] == [F.PATH_BLOCKED, None]
    assert "h3" in result.state.board and "g1" not in result.state.board


@pytest.mark.parametrize(("side", "actor", "other", "origin", "target"), [
    (S.WHITE, "a2", "b2", "a3", "a2"), (S.BLACK, "a7", "b7", "a6", "a7"),
])
def test_pawn_swap_and_delivery(position, order, piece_id, side, actor, other, origin, target):
    flags = (Flag(1, "c4", FS.CARRIED, carrier_id=piece_id(actor)), Flag(2, "c5", FS.GROUND, origin))
    state = position(21, {actor: origin, other: target}, flags=flags)
    command = order(actor, A.PAWN_SWAP, target)
    result = resolve_turn(state, [command] if side is S.WHITE else [], [command] if side is S.BLACK else [])
    assert result.state.board[origin].piece_id == piece_id(other)
    assert result.state.board[target].piece_id == piece_id(actor)
    assert all(piece.has_moved_since_deploy for piece in result.state.board.values())
    assert result.state.flags[1].status is FS.SCORED and result.state.flags[2].position == origin
    assert result.state.score[side] == 1 and result.state.board[target].pawn_double_bonus_turn == 23


@pytest.mark.parametrize(("case", "code"), [
    ("opponent", V.INVALID_PAWN_SWAP), ("wrong direction", V.INVALID_PAWN_SWAP), ("gap", V.INVALID_PAWN_SWAP),
    ("diagonal", V.INVALID_PAWN_SWAP), ("other carries", V.INVALID_PAWN_SWAP), ("actor flag-free", V.INVALID_PAWN_SWAP),
    ("other promoted", V.INVALID_PAWN_SWAP), ("even", V.WRONG_TURN_TYPE), ("other ordered", V.PIECE_ALREADY_ORDERED),
])
def test_pawn_swap_illegal_submissions(position, order, piece_id, case, code):
    other = "a7" if case == "opponent" else "b2"
    square = {"wrong direction": "a5", "gap": "a2", "diagonal": "b3"}.get(case, "a3")
    flags = () if case == "actor flag-free" else (Flag(1, "c4", FS.CARRIED, carrier_id=piece_id("a2")),)
    if case == "other carries":
        flags += (Flag(2, "c5", FS.CARRIED, carrier_id=piece_id(other)),)
    state = position(20 if case == "even" else 21, {"a2": "a4", other: square}, flags=flags,
                     promoted={other: P.KNIGHT} if case == "other promoted" else None)
    commands = [order("a2", A.PAWN_SWAP, square)]
    if case == "other ordered":
        commands.append(order(other, A.MOVE, "a4"))
    assert validate_commands(state, S.WHITE, commands).issues[0].code is code


def test_pawn_swap_is_cancelled_by_an_opposing_intent(position, order, piece_id):
    flags = (Flag(1, "c4", FS.CARRIED, carrier_id=piece_id("a2")),)
    locations = {"a2": "a5", "b2": "a4", "a7": "a6"}
    state = position(21, locations, flags=flags)
    result = resolve_turn(state, [order("a2", A.PAWN_SWAP, "a4")], [order("a7", A.MOVE, "a5")])
    assert result.state.board == state.board and result.state.flag_position(1) == "a5"
    assert all(item.reason is F.DESTINATION_CONFLICT for item in result.command_results)


def test_pawn_carrier_moves_toward_home_and_can_attack_forward(position, order, piece_id):
    flags = (Flag(1, "c4", FS.CARRIED, carrier_id=piece_id("a2")),)
    state = position(21, {"a2": "a4", "b7": "b4"}, flags=flags, hp={"b7": 2})
    assert not validate_commands(state, S.WHITE, [order("a2", A.MOVE, "a5")]).valid
    assert not validate_commands(state, S.WHITE, [order("a2", A.MOVE, "a2")]).valid
    state = resolve_turn(state, [order("a2", A.MOVE, "a3")], []).state
    result = resolve_turn(state, [order("a2", A.ATTACK, "b4")], [])
    assert result.state.flag_position(1) == "b4" and result.state.death_count == 1


@pytest.mark.parametrize("promotion", [None, P.QUEEN, P.ROOK, P.BISHOP, P.KNIGHT])
def test_promotion_options_and_healing(position, order, piece_id, promotion):
    state = position(21, {"e2": "e6"}, hp={"e2": 1})
    command = order("e2", A.MOVE, "e7", promotion)
    assert command in get_piece_legal_commands(state, piece_id("e2"))
    result = resolve_turn(state, [command], [])
    new_piece = result.state.board["e7"]
    assert new_piece.current_type is (promotion or P.QUEEN) and new_piece.promoted and new_piece.hp == new_piece.max_hp == 4
    assert [event.piece_type for event in result.events if event.kind is E.PAWN_PROMOTED] == [new_piece.current_type]


def test_promotion_by_black_attack_occupation(position, order):
    state = position(20, {"e7": "e3", "b1": "d2"}, hp={"e7": 2, "b1": 1})
    result = resolve_turn(state, [], [order("e7", A.ATTACK, "d2", P.KNIGHT)])
    assert result.state.board["d2"].current_type is P.KNIGHT and result.state.board["d2"].hp == 4
    kinds = [event.kind for event in result.events]
    assert kinds.index(E.PIECE_REMOVED) < kinds.index(E.OCCUPIED) < kinds.index(E.PAWN_PROMOTED)


@pytest.mark.parametrize("blocked", ["a3", "a4"])
def test_double_step_rejects_occupied_squares_even_if_higher_priority_could_clear(position, order, blocked):
    state = position(21, {"a2": "a2", "e1": blocked})
    commands = [order("e1", A.MOVE, "b" + blocked[1]), order("a2", A.MOVE, "a4")]
    assert validate_commands(state, S.WHITE, commands).issues[0].code is V.DOUBLE_STEP_BLOCKED


@pytest.mark.parametrize(("target", "reason"), [("a3", F.PATH_BLOCKED), ("a4", F.TARGET_OCCUPIED)])
def test_double_step_rechecks_both_squares_at_execution(position, order, target, reason):
    king = "e1" if target == "a3" else "e8"
    state = position(21, {"a2": "a2", king: "b" + target[1]})
    white, black = [order("a2", A.MOVE, "a4")], []
    (white if king == "e1" else black).append(order(king, A.MOVE, target))
    result = resolve_turn(state, white, black)
    assert result.command_results[-1].reason is reason and not result.state.en_passant_windows


def test_en_passant_damages_landing_pawn_and_occupies_skipped_square(position, order, piece_id):
    flag = Flag(1, "c4", FS.CARRIED, carrier_id=piece_id("d7"))
    state = position(21, {"d7": "d4", "e2": "e2"}, hp={"e2": 2}, flags=(flag,))
    state = resolve_turn(state, [order("e2", A.MOVE, "e4")], []).state
    assert state.en_passant_windows == (EnPassantWindow(piece_id("e2"), "e3", "e4", 22),)
    result = resolve_turn(state, [], [order("d7", A.ATTACK, "e3")])
    assert result.state.pieces[piece_id("e2")].position is None and result.state.death_count == 1
    assert result.state.flag_position(1) == "e3" and result.state.board["e3"].initial_square == "d7"
    assert not result.state.en_passant_windows
    assert [event.origin for event in result.events if event.kind is E.PIECE_REMOVED] == ["e4"]


def test_en_passant_window_expires_and_an_occupied_skipped_square_is_attacked_normally(position, order, piece_id):
    state = position(21, {"e2": "e2", "e7": "e5", "d2": "d2"}, bonuses={"e7": 21}, hp={"e7": 2})
    state = resolve_turn(state, [order("e2", A.MOVE, "e4")], [order("e7", A.MOVE, "e3")]).state
    assert len(state.en_passant_windows) == 2
    result = resolve_turn(state, [order("d2", A.ATTACK, "e3")], [])
    assert result.state.pieces[piece_id("e2")].position == "e4"
    assert result.state.board["e3"].initial_square == "d2" and not result.state.en_passant_windows
    wait = resolve_turn(state, [], []).state
    assert not wait.en_passant_windows


def test_en_passant_fails_when_higher_priority_already_removed_target(position, order, piece_id):
    state = position(21, {"e2": "e2", "d7": "d4", "e8": "f4"})
    state = resolve_turn(state, [order("e2", A.MOVE, "e4")], []).state
    result = resolve_turn(state, [], [order("e8", A.ATTACK, "e4"), order("d7", A.ATTACK, "e3")])
    assert result.command_results[-1].reason is F.NO_ENEMY_TARGET
    assert result.state.pieces[piece_id("d7")].position == "d4" and result.state.board["e4"].initial_square == "e8"


@pytest.mark.parametrize("king_survives", [True, False])
def test_friendly_occupation_candidates_are_counted_after_attacks(position, order, king_survives):
    state = position(21, {"e2": "e2", "a1": "a3", "b1": "d2", "d7": "d4", "e8": "f3"}, hp={"e2": 2})
    state = resolve_turn(state, [order("e2", A.MOVE, "e4"), order("a1", A.MOVE, "e3")], []).state
    white = [] if king_survives else [order("b1", A.ATTACK, "f3")]
    black = [order("e8", A.ATTACK, "e3"), order("d7", A.ATTACK, "e3")]
    result = resolve_turn(state, white, black)
    assert all(item.success for item in result.command_results)
    assert "e4" not in result.state.board
    failures = [event.reason for event in result.events if event.kind is E.OCCUPATION_FAILED]
    if king_survives:
        assert "e3" not in result.state.board
        assert failures == [F.MULTIPLE_FRIENDLY_CANDIDATES] * 2
    else:
        assert result.state.board["e3"].initial_square == "d7"
        assert failures == [F.PIECE_REMOVED]


@pytest.mark.parametrize("extra_black_attacker", [False, True])
def test_occupation_contests_between_opponents(position, order, extra_black_attacker):
    locations = {"e2": "e2", "a8": "a3", "e1": "f3", "d7": "d4", "f7": "f4"}
    state = position(21, locations, hp={"e2": 2})
    state = resolve_turn(state, [order("e2", A.MOVE, "e4")], [order("a8", A.MOVE, "e3")]).state
    black = [order("d7", A.ATTACK, "e3")]
    if extra_black_attacker:
        black.append(order("f7", A.ATTACK, "e3"))
    result = resolve_turn(state, [order("e1", A.ATTACK, "e3")], black)
    assert all(item.success for item in result.command_results)
    assert result.state.board["e3"].initial_square == "e1" and "e4" not in result.state.board
    failures = [event.reason for event in result.events if event.kind is E.OCCUPATION_FAILED]
    expected = [F.MULTIPLE_FRIENDLY_CANDIDATES] * 2 if extra_black_attacker else [F.OCCUPATION_OUTRANKED]
    assert failures == expected


def test_delivery_double_bonus_only_last_until_next_movement_and_opens_window(position, order, piece_id):
    flag = Flag(1, "c4", FS.CARRIED, carrier_id=piece_id("e2"))
    state = position(21, {"e2": "e3"}, flags=(flag,))
    after_delivery = resolve_turn(state, [order("e2", A.MOVE, "e2")], []).state
    assert after_delivery.score == SideTotals(1, 0) and after_delivery.board["e2"].pawn_double_bonus_turn == 23
    command = order("e2", A.MOVE, "e4")
    assert validate_commands(after_delivery, S.WHITE, [command]).issues[0].code is V.WRONG_TURN_TYPE
    next_move = resolve_turn(after_delivery, [], []).state
    assert next_move.board["e2"].has_moved_since_deploy
    used = resolve_turn(next_move, [command], []).state
    assert used.en_passant_windows == (EnPassantWindow(piece_id("e2"), "e3", "e4", 24),)
    for commands in ([], [order("e2", A.MOVE, "e3")]):
        later = resolve_turn(next_move, commands, []).state
        assert later.pieces[piece_id("e2")].pawn_double_bonus_turn is None and not later.en_passant_windows


def test_bonus_double_from_outside_original_rank_retains_window_on_promotion(position, order, piece_id):
    state = position(21, {"e2": "e5", "d7": "d7", "f7": "f7"}, bonuses={"e2": 21})
    after_double = resolve_turn(state, [order("e2", A.MOVE, "e7", P.QUEEN)], []).state
    assert after_double.board["e7"].current_type is P.QUEEN
    assert after_double.en_passant_windows == (EnPassantWindow(piece_id("e2"), "e6", "e7", 22),)
    result = resolve_turn(after_double, [], [order("d7", A.ATTACK, "e6"), order("f7", A.ATTACK, "e6")])
    assert result.state.pieces[piece_id("e2")].position is None
    assert "e6" not in result.state.board
    failures = [event.reason for event in result.events if event.kind is E.OCCUPATION_FAILED]
    assert failures == [F.MULTIPLE_FRIENDLY_CANDIDATES] * 2
