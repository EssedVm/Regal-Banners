"""Developer CLI built entirely on the engine's public interface."""

import argparse
import json
from pathlib import Path
from typing import Sequence

from . import Command, GameState, InvalidCommandsError, Side, get_legal_commands, get_observation, new_game
from .serialization import (
    DataFormatError, ReplayMismatchError, command_from_dict, command_to_dict, event_to_dict,
    load_replay, load_state, new_replay, record_turn, save_replay, save_state,
)


def _show(state: GameState) -> None:
    board = state.board
    flags = {position for flag_id in state.flags if (position := state.flag_position(flag_id)) is not None}
    for rank in range(8, 0, -1):
        row = []
        for file in "abcdefgh":
            square = f"{file}{rank}"
            piece = board.get(square)
            symbol = "."
            if piece is not None:
                symbol = piece.current_type.value if piece.owner is Side.WHITE else piece.current_type.value.lower()
            row.append(f"{symbol}{'*' if square in flags else ' '}")
        print(f"{rank} {' '.join(row)}")
    print("  a  b  c  d  e  f  g  h")
    print(f"Turn {state.turn} ({state.turn_type})  WHITE {state.score.white} - {state.score.black} BLACK  Deaths {state.death_count}")
    if state.result is not None:
        print(f"Result {state.result}")


def _commands(data: str) -> tuple[Command, ...]:
    try:
        if data.startswith("@"):
            data = Path(data[1:]).read_text(encoding="utf-8")
        raw = json.loads(data)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise DataFormatError(f"Invalid command JSON: {error}") from error
    if not isinstance(raw, list):
        raise DataFormatError("Commands must be a JSON array.")
    return tuple(command_from_dict(item) for item in raw)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Regal Banners rules engine developer tools")
    commands = parser.add_subparsers(dest="task", required=True)
    create = commands.add_parser("new", help="show a new game")
    create.add_argument("--save", type=Path, help="save the starting snapshot")
    show = commands.add_parser("show", help="show a saved board")
    show.add_argument("state", type=Path)
    legal = commands.add_parser("legal", help="list one side's individually legal orders")
    legal.add_argument("side", type=str.upper, choices=[side.value for side in Side])
    legal.add_argument("--state", type=Path, help="load a snapshot; omit to use the opening")
    legal.add_argument("--piece", type=int, help="filter the list by actor ID")
    turn = commands.add_parser("turn", help="resolve one turn from a saved snapshot")
    turn.add_argument("state", type=Path)
    for side in ("white", "black"):
        turn.add_argument(f"--{side}", required=True, help="JSON array or @path to a command array")
    turn.add_argument("--save", type=Path, help="write the next state")
    turn.add_argument("--record", type=Path, help="create or extend a replay file")
    verify = commands.add_parser("replay", help="reconstruct the recording and verify its optional history hash")
    verify.add_argument("recording", type=Path)
    verify.add_argument("--save", type=Path, help="write the verified final state")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the developer command line and return its exit status."""
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.task == "new":
            state = new_game()
        elif args.task == "show":
            _show(load_state(args.state))
            return 0
        elif args.task == "legal":
            state = load_state(args.state) if args.state is not None else new_game()
            side = Side(args.side)
            observation = get_observation(state, side)
            required = observation.required_deployment
            orders = get_legal_commands(state, side)
            print(json.dumps({
                "command_limit": observation.command_limit,
                "required_deployment": command_to_dict(required) if required is not None else None,
                "commands": [command_to_dict(command) for command in orders
                             if args.piece is None or args.piece == command.piece_id],
            }, indent=2))
            return 0
        elif args.task == "turn":
            if args.save is not None and args.record is not None and args.save.resolve() == args.record.resolve():
                parser.error("--save and --record require different paths")
            source = load_replay(args.state)
            state = source.final_state
            replay = new_replay(state)
            if args.record is not None and args.record.exists():
                replay = source if args.state.resolve() == args.record.resolve() else load_replay(args.record)
                if replay.final_state != state:
                    raise ReplayMismatchError("The recording does not end at the supplied snapshot.")
            replay, result = record_turn(replay, _commands(args.white), _commands(args.black))
            state = result.state
            if args.record is not None:
                save_replay(replay, args.record)
            print(json.dumps([event_to_dict(event) for event in result.events], indent=2))
        else:
            replay = load_replay(args.recording)
            state = replay.final_state
            print(f"Verified {len(replay.turns)} turns.")

        if args.save is not None:
            save_state(state, args.save)
        _show(state)
        return 0
    except (DataFormatError, ReplayMismatchError, InvalidCommandsError, OSError) as error:
        parser.exit(2, f"error: {error}\n")
