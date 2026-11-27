"""Bounded JSON messages and the public portion of an external Bot request."""

import json
from dataclasses import asdict
from pathlib import Path

from engine import Observation, Side, get_observation
from engine.serialization import command_from_dict, command_to_dict, state_from_dict, state_to_dict
from game_session import SearchParameter

BOT_API_VERSION = 1
WORKER_ARGUMENT = "--bot-worker"
MAX_FRAME = 256 * 1024
MAX_SOURCE = 1024 * 1024
PROBE_TIMEOUT = 3.0
DEFAULT_SEARCH_TIMEOUT = 10.0
POLL_INTERVAL = 0.05
CANCEL_GRACE = 0.25

# These modules are tested and explicitly collected for plugins in the Windows bundle.
BUNDLED_STDLIB = (
    "bisect", "collections", "collections.abc", "dataclasses", "enum", "functools",
    "heapq", "itertools", "math", "operator", "random", "statistics", "time", "typing",
)

ERRORS = {
    "source": "Plugin file could not be read.",
    "changed": "Plugin changed. Restart to discover the new version.",
    "dependency": "Plugin imports an unavailable module.",
    "import": "Plugin raised an error during import.",
    "factory": "Invalid create_bot() or Bot metadata.",
    "search_interface": "Bot search must be synchronous and accept one SearchRequest argument.",
    "search": "Plugin raised an error during search.",
    "commands": "Plugin returned invalid command data.",
    "protocol": "Invalid Bot protocol message.",
}


class BotProcessError(RuntimeError):
    """A bounded failure safe to present without revealing Bot inputs or output."""


def write_message(path: Path, data: dict) -> None:
    payload = json.dumps(data, allow_nan=False).encode("ascii")
    if len(payload) >= MAX_FRAME:
        raise BotProcessError("Bot message is too large.")
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(payload)
    temporary.replace(path)


def _json_object(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(pairs) != len(result):
        raise ValueError("Duplicate JSON field.")
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON number: {value}.")


def read_message(path: Path) -> dict:
    with path.open("rb") as stream:
        payload = stream.read(MAX_FRAME)
    if len(payload) == MAX_FRAME:
        raise BotProcessError("Bot message is too large.")
    try:
        content = json.loads(payload, object_pairs_hook=_json_object, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as error:
        raise BotProcessError("Invalid Bot JSON message.") from error
    if type(content) is not dict:
        raise BotProcessError("Expected a Bot message object.")
    return content


def fields(data, *keys: str) -> dict:
    if type(data) is not dict or data.keys() != set(keys):
        raise BotProcessError("Invalid Bot message fields.")
    return data


def observation_data(observation: Observation) -> dict:
    return {
        "state": state_to_dict(observation.state),
        "side": observation.side.value,
        "command_limit": observation.command_limit,
        "required_deployment": (
            command_to_dict(observation.required_deployment) if observation.required_deployment is not None else None
        ),
    }


def read_observation(data: object) -> Observation:
    raw = fields(data, "state", "side", "command_limit", "required_deployment")
    observation = get_observation(state_from_dict(raw["state"]), Side(raw["side"]))
    deployment = None if raw["required_deployment"] is None else command_from_dict(raw["required_deployment"])
    if type(raw["command_limit"]) is not int or raw["command_limit"] != observation.command_limit:
        raise BotProcessError("Invalid Bot command limit.")
    if deployment != observation.required_deployment:
        raise BotProcessError("Invalid Bot deployment constraint.")
    return observation


def parameter_data(parameter: SearchParameter | None) -> dict | None:
    return asdict(parameter) if parameter is not None else None


def read_parameter(data: object) -> SearchParameter | None:
    if data is None:
        return None
    return SearchParameter(**fields(data, "default", "minimum", "maximum"))
