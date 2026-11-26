from dataclasses import replace

import pytest

from engine import Action, Command, Side
from engine.serialization import RecordedTurn, Replay, ReplayMismatchError, VerifiedReplay, new_replay, record_turn
from game_session import Match


@pytest.fixture
def match():
    session = Match()
    yield session
    session.close()


def test_locked_draft_is_detached_from_caller_list(match):
    pawn = match.live.board["e2"]
    order = Command(pawn.piece_id, Action.MOVE, "e4")
    draft = [order]
    match.set_draft(draft)
    snapshot = match.draft()
    assert isinstance(snapshot, tuple)
    assert match.commit() is Side.WHITE
    draft[0] = replace(order, target="e3")
    snapshot += (draft[0],)

    assert match.commit() is Side.BLACK
    turn = match.settle()
    assert turn.after.board["e4"].piece_id == pawn.piece_id
    assert match.replay.turns[0].white_commands == (order,)


def test_replace_validates_replay_and_switches_history_together(match):
    match.commit()
    match.commit()
    match.settle()
    original = match.replay
    history = match.turns
    match.commit()
    draft = (Command(match.live.board["c7"].piece_id, Action.PICK_FLAG),)
    match.set_draft(draft)
    match.navigate(0)

    start = new_replay()
    move = Command(start.final_state.board["e2"].piece_id, Action.MOVE, "e4")
    replacement, _ = record_turn(start, (move,), ())
    with pytest.raises(TypeError):
        match.replace(replacement, ())
    with pytest.raises(ReplayMismatchError, match="final state"):
        match.replace(replace(replacement, final_state=start.final_state))
    assert match.replay is original and match.turns == history and match.cursor == 0
    match.navigate(None)
    assert match.ready(Side.WHITE) and match.draft() == draft

    match.replace(VerifiedReplay(replacement))
    assert match.live is match.shown is replacement.final_state
    assert match.turns[0].after == match.live and match.turns[0].number == 1
    assert match.cursor is None and match.editor is Side.WHITE
    assert not any(match.ready(side) for side in Side) and not match.draft()


def test_verified_replay_cannot_be_changed_through_retained_containers(match):
    start = new_replay()
    move = Command(start.final_state.board["e2"].piece_id, Action.MOVE, "e4")
    original, result = record_turn(start, (move,), ())
    orders, events = [move], list(result.events)
    turns = [RecordedTurn(1, orders, [], events)]
    replay = Replay(start.initial_state, turns, result.state)
    verified = VerifiedReplay(replay)
    orders.clear()
    events.clear()
    turns.clear()
    match.replace(replay=verified)
    assert match.replay == original
    assert match.turns[0].result == result
