"""Public contract for independent Bot implementations."""

import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from threading import Event

from engine import Command, Observation


@dataclass(frozen=True, slots=True)
class SearchParameter:
    default: int | float
    minimum: int | float
    maximum: int | float

    def validate(self, name: str, value: int | float) -> None:
        integer = name == "depth"
        if (type(value) not in (int, float) or (integer and type(value) is not int)
                or not 0 < value or not self.minimum <= value <= self.maximum):
            raise ValueError(f"{name.title()} must be {'an integer' if integer else 'a number'}"
                             f" from {self.minimum} to {self.maximum}.")


@dataclass(frozen=True, slots=True)
class SearchRequest:
    observation: Observation
    depth: int | None
    seconds: float | None
    cancelled: Event


@dataclass(frozen=True, slots=True)
class Bot:
    bot_id: str
    name: str
    search: Callable[[SearchRequest], Sequence[Command]]
    depth: SearchParameter | None = None
    time: SearchParameter | None = None


class BotRegistry:
    def __init__(self) -> None:
        self._bots: dict[str, Bot] = {}

    def register(self, bot: Bot) -> None:
        if not isinstance(bot, Bot):
            raise ValueError("Expected a Bot instance.")
        key = bot.bot_id
        if not isinstance(key, str) or not re.fullmatch(r"[a-z][a-z0-9_-]*", key) or key == "human" or key in self._bots:
            raise ValueError(f"Invalid or duplicate Bot ID: {key}.")
        if not isinstance(bot.name, str) or not bot.name.strip() or not bot.name.isprintable() or not callable(bot.search):
            raise ValueError("A Bot requires a name and callable search.")
        for name in ("depth", "time"):
            parameter = getattr(bot, name)
            if parameter is not None:
                if not isinstance(parameter, SearchParameter):
                    raise ValueError(f"{name.title()} requires a SearchParameter.")
                parameter.validate(name, parameter.default)
                parameter.validate(name, parameter.minimum)
                parameter.validate(name, parameter.maximum)
                if parameter.maximum == math.inf:
                    raise ValueError(f"{name.title()} must have a finite range.")
        self._bots[key] = bot

    def get(self, bot_id: str) -> Bot:
        try:
            return self._bots[bot_id]
        except KeyError:
            raise ValueError(f"Unknown Bot: {bot_id}.") from None

    def available(self) -> tuple[Bot, ...]:
        return tuple(self._bots[key] for key in sorted(self._bots))
