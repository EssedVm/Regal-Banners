from concurrent.futures import Future
from dataclasses import replace

import pytest

from engine import Action, Command, Side
from engine.serialization import (
    DataFormatError, RecordedTurn, Replay, ReplayMismatchError, VerifiedReplay, new_replay, record_turn,
    replay_from_dict, replay_to_dict,
)
from game_session import Bot, BotRegistry, Match, MatchError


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
    bad_state = replace(start.initial_state, pieces={})
    invalid = new_replay(bad_state)
    with pytest.raises(DataFormatError, match="original 32 piece IDs"):
        match.replace(invalid)
    with pytest.raises(DataFormatError, match="original 32 piece IDs"):
        VerifiedReplay(invalid)
    with pytest.raises(DataFormatError, match="original 32 piece IDs"):
        Match(state=bad_state)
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


@pytest.mark.parametrize(("field", "error"), [("hp", r"\.hp"), ("turn", r"turns\[0\]\.turn"),
                                             ("event", r"\.priority")])
def test_replace_rejects_fields_that_cannot_round_trip(match, field, error):
    start = new_replay()
    pawn = start.initial_state.board["e2"]
    move = Command(pawn.piece_id, Action.MOVE, "e4")
    replay, _ = record_turn(start, (move,), ())
    if field == "hp":
        state = replace(start.initial_state, pieces=dict(start.initial_state.pieces) | {
            pawn.piece_id: replace(pawn, hp=float(pawn.hp)),
        })
        invalid = new_replay(state)
    elif field == "turn":
        invalid = replace(replay, turns=(replace(replay.turns[0], turn=True),))
    else:
        (turn,) = replay.turns
        events = tuple(replace(event, priority=float(event.priority)) if event.priority is not None else event
                       for event in turn.events)
        invalid = replace(replay, turns=(replace(turn, events=events),))
    with pytest.raises(DataFormatError, match=error):
        replay_from_dict(replay_to_dict(invalid))

    match.commit()
    match.commit()
    match.settle()
    match.commit()
    draft = (Command(match.live.board["c7"].piece_id, Action.PICK_FLAG),)
    match.set_draft(draft)
    match.navigate(0)
    previous = match.replay, match.turns, match.cursor
    with pytest.raises(DataFormatError, match=error):
        match.replace(invalid)
    assert (match.replay, match.turns, match.cursor) == previous
    match.navigate(None)
    assert match.ready(Side.WHITE) and match.draft() == draft


def test_direct_bot_registration_accepts_existing_display_names():
    registry = BotRegistry()
    bot = Bot("fixture", "Bot 👩‍💻", lambda request: ())
    registry.register(bot)
    assert registry.get("fixture") is bot


def test_closed_match_rejects_replacement_before_changing_state(match):
    match.change_player(Side.WHITE, Bot("fixture", "Fixture", lambda request: ()))
    assert match.commit() is Side.BLACK
    match.navigate(0)
    original = match.replay
    match.close()

    with pytest.raises(MatchError, match="The match is closed"):
        match.replace(new_replay())

    assert match.replay is original and match.cursor == 0 and match.ready(Side.BLACK)


def test_replace_clears_both_sides_and_allows_retry_when_bot_submission_fails(match, monkeypatch):
    submissions = []
    fail = False
    opening = match.live
    order = Command(opening.board["e2"].piece_id, Action.MOVE, "e4")
    replacement, _ = record_turn(new_replay(), (order,), ())

    def submit(search, bot, request):
        future = Future()
        future.set_running_or_notify_cancel()
        submissions.append((search, bot, request, future))
        if fail:
            raise RuntimeError("could not start worker")
        return future

    monkeypatch.setattr(match._workers, "submit", submit)
    match.change_player(Side.WHITE, Bot("fixture", "Fixture", lambda request: (order,)))
    _, _, old_request, old_future = submissions[0]
    black_order = Command(opening.board["e7"].piece_id, Action.MOVE, "e5")
    match.set_draft((black_order,))
    assert match.commit() is Side.BLACK
    match.navigate(0)

    fail = True
    match.replace(replacement)
    search, bot, failed_request, _ = submissions[1]
    assert old_request.cancelled.is_set() and failed_request.cancelled.is_set()
    assert search(bot, failed_request) == ()
    assert match.live is match.shown is replacement.final_state
    assert match.turns[0].after == match.live and match.cursor is None
    assert match.editor is Side.BLACK and not match.draft()
    assert not any(match.ready(side) or match.thinking(side) for side in Side)
    old_future.set_result((order,))
    assert match.poll() == ("White Bot search failed. Use repeat white to retry.",)
    assert not match.poll() and not match.ready(Side.WHITE)

    fail = False
    assert match.repeat(Side.WHITE)
    _, _, retry_request, retry_future = submissions[2]
    assert retry_request.observation.state is match.live and not retry_request.cancelled.is_set()
    retry_future.set_result(())
    assert not match.poll() and match.ready(Side.WHITE) and not match.ready(Side.BLACK)
