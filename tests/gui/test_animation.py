from dataclasses import replace

from engine import Action, Command, EventType, Flag, FlagStatus, new_game, resolve_turn
from game_session import Match, Turn
from gui.animation import build_timeline, history_marks, timeline_for_turn
from gui.config import Config
from gui.console import Console
from gui.controller import Controller
from gui.record import notation, turn_log


def order(state, square, action, target=None):
    return Command(state.board[square].piece_id, action, target)


def test_batch_damage_departure_and_flag_return_are_reversible():
    state = new_game()
    pieces = dict(state.pieces)
    for old, new in (("c2", "c4"), ("e2", "e4"), ("d7", "d5")):
        piece = state.board[old]
        pieces[piece.piece_id] = replace(piece, position=new, has_moved_since_deploy=True)
    victim = state.board["d7"]
    flags = {1: Flag(1, "c4", FlagStatus.CARRIED, carrier_id=victim.piece_id),
             2: Flag(2, "c5", FlagStatus.GROUND, "d5")}
    state = replace(state, turn=20, pieces=pieces, flags=flags, next_flag_id=3)
    white = tuple(order(state, square, Action.ATTACK, "d5") for square in ("c4", "e4"))
    turn = Turn(state, resolve_turn(state, white, ()))
    assert sum(event.kind is EventType.DAMAGE for event in turn.result.events) == 1
    for stepped in (True, False):
        axis = timeline_for_turn(turn, stepped=stepped)
        assert axis.sample(0).shown == state and axis.sample(axis.duration).shown == turn.after
        assert axis.sample(0, reverse=True).shown == turn.after
        assert axis.sample(axis.duration, reverse=True).shown == state
        rays = next(segment for segment in axis.segments if segment.extending)
        assert {ray.origin for ray in rays.rays} == {"c4", "e4"}
        assert rays.before.pieces[victim.piece_id].hp == 4
        removal = next(segment for segment in axis.segments if segment.immediate_damage)
        assert removal.after.pieces[victim.piece_id].position is None
        assert removal.after.flags[1].status is FlagStatus.PENDING_RETURN
        assert turn.after.flags[1].position == "c4"
    record = [line.text for line in notation(turn)]
    assert sum("×" in entry for entry in record) == 1
    assert "W P c4 + W P e4 × B P d5" in record
    assert "waiting to return" in " ".join(record) and "returned to c4" in " ".join(record)


def test_ray_uses_engine_blocker_and_en_passant_intent():
    initial = replace(new_game(), turn=2)
    blocked = Turn(initial, resolve_turn(initial, (order(initial, "c1", Action.ATTACK, "c5"),), ()))
    assert any(ray.target == "c2" for segment in timeline_for_turn(blocked).segments for ray in segment.rays)
    assert history_marks(blocked)[0].target == "c5" and history_marks(blocked)[0].failed
    assert "impact at c2" in turn_log(blocked)
    initial = new_game()
    pawn = initial.board["e2"]
    initial = replace(initial, pieces=dict(initial.pieces) | {pawn.piece_id: replace(pawn, position="e5")})
    middle = resolve_turn(initial, (), (order(initial, "d7", Action.MOVE, "d5"),)).state
    attacked = Turn(middle, resolve_turn(middle, (order(middle, "e5", Action.ATTACK, "d6"),), ()))
    assert any(ray.target == "d6" for segment in timeline_for_turn(attacked).segments for ray in segment.rays)
    assert attacked.after.board["d5"].hp == 2
    assert "impact at d5" in turn_log(attacked)


def test_whole_turn_composes_independent_moves_and_preserves_path_dependencies():
    def movement_segments(timeline):
        return [segment for segment in timeline.segments
                if segment.before.board.keys() != segment.after.board.keys()]

    initial = new_game()
    independent = Turn(initial, resolve_turn(initial, (
        order(initial, "g1", Action.MOVE, "f3"), order(initial, "a2", Action.MOVE, "a4"),
    ), ()))
    assert len(movement_segments(timeline_for_turn(independent, stepped=True))) == 2
    assert len(movement_segments(timeline_for_turn(independent, stepped=False))) == 1
    pieces = dict(initial.pieces)
    for origin, target in (("e1", "e3"), ("a1", "e1"), ("e2", "g3")):
        piece = initial.board[origin]
        pieces[piece.piece_id] = replace(piece, position=target, has_moved_since_deploy=True, castling_right=False)
    initial = replace(initial, pieces=pieces)
    dependent = Turn(initial, resolve_turn(initial, (
        order(initial, "e3", Action.MOVE, "d3"), order(initial, "e1", Action.MOVE, "e4"),
    ), ()))
    assert len(movement_segments(timeline_for_turn(dependent, stepped=False))) == 2
    assert "e4" in dependent.after.board


def test_animation_modes_and_cancellation_never_change_results(tmp_path):
    final = []
    for index, options in enumerate(((True, True), (True, False), (False, True))):
        config = Config(tmp_path / f"config-{index}.toml", tmp_path)
        for name, enabled in zip(("enabled", "stepped"), options, strict=True):
            config.set(f"animation.{name}", str(enabled).lower())
        match = Match()
        app = Controller(match, config)
        console = Console(app, lambda *_: None)
        try:
            console.submit("order e2 e4")
            console.submit("commit")
            console.submit("order e7 e5")
            console.submit("commit")
            transition = app.transition
            if options[0]:
                assert build_timeline(transition).sample(0).shown == match.turns[0].before
                console.submit("commit")
                assert len(match.turns) == 1
                console.submit("view first")
                assert app.transition is not transition and app.transition.reverse
                next_transition = app.transition
                app.finish_animation(transition)
                assert app.transition is next_transition
                console.submit("forward")
                assert app.transition is not next_transition and not app.transition.reverse
                app.finish_animation(app.transition)
            else:
                assert transition is None
            final.append(match.replay)
        finally:
            app.close()
    assert final[0] == final[1] == final[2]
