import json
import random

import pytest

from engine import (
    Action, EventType, FlagStatus, InvalidCommandsError, Side, SideTotals, get_command_limit,
    get_legal_commands, get_required_deployment, new_game, resolve_turn, validate_commands,
)
from engine.rules import GROUP_FOR_SQUARE, between
from engine.notation import decode_position, encode_position
from engine.serialization import (
    command_to_dict, load_verified_recording, new_replay, record_turn, replay_game, save_replay,
    state_from_dict, state_to_dict,
)


def sample_submission(state, side, rng):
    """Exercise more accepted actions by weighting options that can currently take effect."""
    required = get_required_deployment(state, side)
    selected = [required] if required is not None else []
    maximum = rng.randint(len(selected), get_command_limit(state, side))
    board = state.board
    ground = {flag.position for flag in state.flags.values() if flag.status is FlagStatus.GROUND}

    def weight(command):
        piece = state.pieces[command.piece_id]
        actor, target = piece.position, command.target
        occupant = board.get(target)
        chance = rng.random()
        if command.action is Action.PICK_FLAG and actor in ground:
            return 2 + chance
        if command.action is Action.DEPLOY and occupant is None:
            return 2 + chance
        if command.action is Action.ATTACK and occupant is not None and occupant.owner is side.opponent:
            if not any(square in board for square in between(actor, target)):
                return 2 + chance
        if command.action is Action.MOVE and occupant is None and not any(square in board for square in between(actor, target)):
            return (2 if target in ground else 1) + chance
        return chance

    for command in sorted(get_legal_commands(state, side), key=weight, reverse=True):
        if len(selected) == maximum:
            break
        if validate_commands(state, side, [*selected, command]).valid:
            selected.append(command)
    assert validate_commands(state, side, selected).valid
    rng.shuffle(selected)
    return selected


def check_invariants(before, result):
    after = result.state
    events = result.events
    assert after.turn == before.turn + (not after.terminal)
    assert len(after.board) == sum(piece.on_board for piece in after.pieces.values())
    assert after.pieces.keys() == before.pieces.keys()
    for piece in after.pieces.values():
        if piece.on_board:
            assert 1 <= piece.hp <= piece.max_hp and piece.available_turn is None
        else:
            assert piece.hp == 0 and piece.available_turn is not None and not piece.promoted
    active = [flag for flag in after.flags.values() if flag.status is not FlagStatus.SCORED]
    assert len({GROUP_FOR_SQUARE[flag.spawn_square] for flag in active}) == len(active) <= 4
    ground = [flag.position for flag in active if flag.status is FlagStatus.GROUND]
    assert None not in ground and len(set(ground)) == len(ground)
    carried = [flag for flag in active if flag.status is FlagStatus.CARRIED]
    assert len({flag.carrier_id for flag in carried}) == len(carried)
    for flag in carried:
        assert flag.position is None and after.pieces[flag.carrier_id].on_board
        assert after.flag_position(flag.flag_id) == after.pieces[flag.carrier_id].position
    assert after.next_flag_id == len(after.flags) + 1
    assert set(before.flags) <= set(after.flags)
    death_events = [event for event in events if event.kind is EventType.PIECE_REMOVED]
    assert after.death_count == before.death_count + len(death_events)
    for side in Side:
        assert after.deaths_by_side[side] == before.deaths_by_side[side] + sum(event.side is side for event in death_events)
        scored = [event for event in events if event.kind is EventType.SCORE_CHANGED and event.side is side]
        assert after.score[side] == before.score[side] + sum(event.amount for event in scored)
        assert len([item for item in result.command_results if item.side is side]) <= get_command_limit(before, side)
    assert after.death_count == after.deaths_by_side.white + after.deaths_by_side.black
    assert sum(event.kind is EventType.COMMAND_ACCEPTED for event in events) == len(result.command_results)
    assert sum(event.kind in (EventType.COMMAND_SUCCEEDED, EventType.COMMAND_FAILED) for event in events) == len(result.command_results)


@pytest.mark.parametrize("seed", [0, 7, 29, 42, 124, 177, 309, 1001])
def test_seeded_full_games_preserve_invariants_and_replay(seed, tmp_path):
    rng = random.Random(seed)
    replay = new_replay(new_game())
    results = []
    assert replay.final_state.score == SideTotals()
    while not replay.final_state.terminal:
        state = replay.final_state
        white = sample_submission(state, Side.WHITE, rng)
        black = sample_submission(state, Side.BLACK, rng)
        try:
            before = state_to_dict(state)
            replay, result = record_turn(replay, white, black)
            results.append(result)
            assert resolve_turn(state, white[::-1], black[::-1]) == result
            assert state_to_dict(state) == before
            assert state_from_dict(state_to_dict(result.state)) == result.state
            assert decode_position(encode_position(result.state), state.rules) == result.state
            check_invariants(state, result)
        except (AssertionError, ValueError) as error:
            payload = {"seed": seed, "turn": state.turn, "starting_state": state_to_dict(state),
                       "white_commands": [command_to_dict(command) for command in white],
                       "black_commands": [command_to_dict(command) for command in black]}
            raise AssertionError(f"Failing turn inputs: {json.dumps(payload)}") from error
    assert replay_game(replay) == replay.final_state
    path = tmp_path / "game.toml"
    save_replay(replay, path)
    loaded = load_verified_recording(path)
    assert loaded.replay == replay and loaded.results == tuple(results)
    assert not get_legal_commands(replay.final_state, Side.WHITE)
    with pytest.raises(InvalidCommandsError):
        resolve_turn(replay.final_state, [], [])
