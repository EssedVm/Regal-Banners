"""SHA-256 of canonical semantic records. See docs/SAVE_FORMAT.md."""

import hashlib
import json
from collections.abc import Sequence

from .models import GameState, TurnResult
from .state_codec import RULES_VERSION, command_to_dict, event_to_dict, state_to_dict


def _state(state: GameState) -> dict:
    data = state_to_dict(state)
    for key in ("format", "version", "rules_version"):
        del data[key]
    return data


def history_hash(start: GameState, results: Sequence[TurnResult]) -> str:
    digest = hashlib.sha256()

    def append(record: dict) -> None:
        data = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        digest.update(data.encode("utf-8"))
        digest.update(b"\n")

    append({"rules_version": RULES_VERSION, "initial_state": _state(start)})
    before = start
    for result in results:
        orders = {"WHITE": [], "BLACK": []}
        for item in sorted(result.command_results, key=lambda row: row.command.piece_id):
            orders[item.side.value].append(command_to_dict(item.command))
        append({"turn": before.turn, "orders": orders, "state": _state(result.state),
                "events": [event_to_dict(event) for event in result.events],
                "command_results": [{"side": r.side.value, "command": command_to_dict(r.command),
                                     "priority": r.priority, "reason": r.reason} for r in result.command_results]})
        before = result.state
    return digest.hexdigest()
