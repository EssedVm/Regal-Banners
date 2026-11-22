from dataclasses import replace

import pytest

from engine import Action, Command, Flag, GameState, PieceType, SideTotals, new_game


INITIAL = new_game()
IDS = {piece.initial_square: piece.piece_id for piece in INITIAL.pieces.values()}


@pytest.fixture
def piece_id():
    return IDS.__getitem__


@pytest.fixture
def order():
    def make(initial: str, action: Action, target: str | None = None, promotion: PieceType | None = None) -> Command:
        return Command(IDS[initial], action, target, promotion)

    return make


@pytest.fixture
def position():
    def make(turn: int, locations: dict[str, str], *, hp: dict[str, int] | None = None,
             available: dict[str, int] | None = None, bonuses: dict[str, int] | None = None,
             promoted: dict[str, PieceType] | None = None, flags: tuple[Flag, ...] = (),
             score: SideTotals = SideTotals(), deaths: SideTotals = SideTotals()) -> GameState:
        pieces = {}
        for initial, piece_id in IDS.items():
            piece = INITIAL.pieces[piece_id]
            square = locations.get(initial)
            moved = square is not None and square != initial
            pieces[piece_id] = replace(
                piece, position=square, hp=0 if square is None else (hp or {}).get(initial, piece.hp),
                available_turn=(available or {}).get(initial, turn + 100) if square is None else None,
                castling_right=piece.castling_right and square == initial,
                has_moved_since_deploy=moved, pawn_double_bonus_turn=(bonuses or {}).get(initial),
                current_type=(promoted or {}).get(initial, piece.current_type),
            )
        return GameState(turn, pieces, {flag.flag_id: flag for flag in flags}, score, deaths.white + deaths.black,
                         deaths, max((flag.flag_id for flag in flags), default=0) + 1)

    return make
