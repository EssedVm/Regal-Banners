import pytest

from engine import (
    Action as A, Flag, FlagStatus as FS, InvalidCommandsError, Side as S, ValidationCode as V,
    resolve_turn, validate_commands,
)


@pytest.mark.parametrize(("turn", "side", "locations", "available", "carrier", "orders", "square"), [
    pytest.param(21, S.WHITE, {"b1": "b3", "g1": "f3"}, {}, None,
                 [("b1", A.MOVE, "d4"), ("g1", A.MOVE, "d4")], "d4", id="same-priority"),
    pytest.param(21, S.BLACK, {"e8": "c3", "d8": "d5"}, {}, None,
                 [("e8", A.MOVE, "d4"), ("d8", A.MOVE, "d4")], "d4", id="different-priorities"),
    pytest.param(21, S.WHITE, {"a1": "c2"}, {"a2": 21}, None,
                 [("a1", A.MOVE, "d2"), ("a2", A.DEPLOY, "d2")], "d2", id="move-and-deploy"),
    pytest.param(20, S.WHITE, {}, {"a2": 20, "b2": 20}, None,
                 [("a2", A.DEPLOY, "d2"), ("b2", A.DEPLOY, "d2")], "d2", id="two-deployments"),
    pytest.param(21, S.WHITE, {"e1": "e1", "h1": "h1", "b1": "f3"}, {}, None,
                 [("e1", A.CASTLE, "g1"), ("b1", A.MOVE, "g1")], "g1", id="castle-king"),
    pytest.param(21, S.WHITE, {"e1": "e1", "h1": "h1", "b1": "e3"}, {}, None,
                 [("e1", A.CASTLE, "g1"), ("b1", A.MOVE, "f1")], "f1", id="castle-rook"),
    pytest.param(21, S.WHITE, {"a2": "a5", "b2": "a4", "a1": "b4"}, {}, "a2",
                 [("a2", A.PAWN_SWAP, "a4"), ("a1", A.MOVE, "a4")], "a4", id="swap-carrier"),
    pytest.param(21, S.WHITE, {"a2": "a5", "b2": "a4", "a1": "b5"}, {}, "a2",
                 [("a2", A.PAWN_SWAP, "a4"), ("a1", A.MOVE, "a5")], "a5", id="swap-partner"),
])
def test_friendly_destination_overlap_rejects_submission(
    position, order, piece_id, turn, side, locations, available, carrier, orders, square,
):
    flags = (Flag(1, "c4", FS.CARRIED, carrier_id=piece_id(carrier)),) if carrier else ()
    state = position(turn, locations, available=available, flags=flags)
    commands = [order(*arguments) for arguments in orders]
    assert all(validate_commands(state, side, [command]).valid for command in commands)

    for submission in (commands, commands[::-1]):
        validation = validate_commands(state, side, submission)
        issue, = validation.issues
        assert issue.code is V.DUPLICATE_DESTINATION
        assert issue.command_index == 1 and issue.piece_id == submission[1].piece_id
        assert square in issue.message

        white, black = (submission, []) if side is S.WHITE else ([], submission)
        with pytest.raises(InvalidCommandsError) as error:
            resolve_turn(state, white, black)
        assert (error.value.white if side is S.WHITE else error.value.black) == validation
