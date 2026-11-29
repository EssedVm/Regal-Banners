from dataclasses import replace

from engine import Action, Command, EventType, Flag, FlagStatus, GameState, new_game, resolve_turn
from game_app.config import Config
from game_session import Match, Turn
from gui.animation import BoardView, build_timeline, history_marks, timeline_for_turn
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
    before, after = BoardView.from_state(state), BoardView.from_state(turn.after)
    for stepped in (True, False):
        axis = timeline_for_turn(turn, stepped=stepped)
        assert axis.sample(0).shown == before and axis.sample(axis.duration).shown == after
        assert axis.sample(0, reverse=True).shown == after
        assert axis.sample(axis.duration, reverse=True).shown == before
        assert all(not isinstance(view, GameState)
                   for segment in axis.segments for view in (segment.before, segment.after))
        rays = next(segment for segment in axis.segments if segment.rays)
        assert {ray.origin for ray in rays.rays} == {"c4", "e4"}
        assert rays.before.pieces[victim.piece_id].hp == 4
        removal = next(segment for segment in axis.segments if segment.immediate_damage)
        assert removal.after.pieces[victim.piece_id].position is None
        assert victim.piece_id not in removal.after.carriers
        assert removal.after.ground_flags == ({"d5"} if stepped else after.ground_flags)
        assert after.ground_flags == {"c4", "d5"}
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


def test_whole_turn_composes_independent_moves_including_overlapping_paths():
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
    assert len(movement_segments(timeline_for_turn(dependent, stepped=False))) == 1
    assert "e4" in dependent.after.board


def test_score_surfaces_use_the_recorded_amount_for_departure_and_delivery():
    opening = new_game()
    carrier = opening.board["a2"]
    attacker = opening.board["d2"]
    king = opening.board["e8"]
    initial = replace(opening, turn=16, pieces=dict(opening.pieces) | {
        carrier.piece_id: replace(carrier, position="a3"),
        attacker.piece_id: replace(attacker, position="d4"),
        king.piece_id: replace(king, position="e5", castling_right=False),
    }, flags={1: Flag(1, "c4", FlagStatus.CARRIED, carrier_id=carrier.piece_id)}, next_flag_id=2)
    attack = resolve_turn(initial, (order(initial, "d4", Action.ATTACK, "e5"),), ())
    delivery = resolve_turn(attack.state, (order(attack.state, "a3", Action.MOVE, "a2"),), ())
    for before, result, amount, expected in (
        (initial, attack, 3, "(+3 White)"),
        (attack.state, delivery, 2, "delivered flag (+2)"),
    ):
        # Render a different recorded award without changing the engine's scoring rules.
        score = replace(result.state.score, white=before.score.white + amount)
        events = tuple(replace(event, amount=amount, score_after=score.white)
                       if event.kind is EventType.SCORE_CHANGED else event for event in result.events)
        turn = Turn(before, replace(result, state=replace(result.state, score=score), events=events))
        assert any(expected in line.text for line in notation(turn))
        assert f"+{amount} points" in turn_log(turn)
        for stepped in (True, False):
            axis = timeline_for_turn(turn, stepped=stepped)
            index, = (index for index, segment in enumerate(axis.segments) if segment.before.score != segment.after.score)
            assert index < len(axis.segments) - 1
            segment = axis.segments[index]
            if result is attack:
                assert segment.before.pieces[king.piece_id].on_board and not segment.after.pieces[king.piece_id].on_board
            else:
                assert carrier.piece_id in segment.before.carriers and carrier.piece_id not in segment.after.carriers
            start = sum(previous.duration for previous in axis.segments[:index])
            before_event = start + segment.duration * .25
            after_event = start + segment.duration * .75
            assert axis.sample(before_event).shown.score == before.score
            assert axis.sample(after_event).shown.score == score
            assert axis.sample(axis.duration - after_event, reverse=True).shown.score == score
            assert axis.sample(axis.duration - before_event, reverse=True).shown.score == before.score
            assert axis.sample(axis.duration).shown.score == score
            assert axis.sample(axis.duration, reverse=True).shown.score == before.score


def test_animation_modes_and_cancellation_never_change_results(tmp_path):
    final = []
    for index, options in enumerate(((True, True), (True, False), (False, True))):
        config = Config(tmp_path / f"config-{index}.toml")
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
                assert build_timeline(transition).sample(0).shown == BoardView.from_state(match.turns[0].before)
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


def test_four_orders_in_one_animation_even_with_shared_paths():
    start = new_game()
    pieces = dict(start.pieces)
    for origin, target in (("g1", "f3"), ("d2", "d4")):
        piece = start.board[origin]
        pieces[piece.piece_id] = replace(piece, position=target)
    start = replace(start, pieces=pieces)
    moves = (("f3", "h4"), ("e2", "e4"), ("c1", "g5"), ("d1", "d3"))
    turn = Turn(start, resolve_turn(start, [order(start, a, Action.MOVE, b) for a, b in moves], []))
    axis = timeline_for_turn(turn, stepped=False)
    moving, = [segment for segment in axis.segments if segment.before.pieces != segment.after.pieces]
    assert {mark.origin for mark in moving.fading} == {a for a, _ in moves}
    assert all(moving.after.board[b].piece_id == start.board[a].piece_id for a, b in moves)
    stepped = timeline_for_turn(turn, stepped=True)
    assert sum(segment.before.pieces != segment.after.pieces for segment in stepped.segments) == 4


def test_all_attack_orders_hidden_whenever_a_ray_is_visible():
    start = replace(new_game(), turn=2)
    orders = [order(start, square, Action.ATTACK, target) for square, target in (("b1", "c3"), ("c1", "c5"))]
    turn = Turn(start, resolve_turn(start, orders, []))
    for stepped in (False, True):
        axis = timeline_for_turn(turn, stepped=stepped)
        assert len(axis.segments[0].marks) == 2
        attacks = [s for s in axis.segments if s.rays]
        assert attacks
        assert all(m.action is not Action.ATTACK for s in attacks for m in (*s.marks, *s.fading))
    assert len(history_marks(turn)) == 2
