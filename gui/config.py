"""Typed TOML configuration, with validation before publishing changes."""

import json
import math
import tomllib
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile


@dataclass(frozen=True, slots=True)
class Setting:
    kind: str
    default: str | bool | int | float

    def parse(self, key: str, value: object, *, text: bool = False) -> str | bool | int | float:
        try:
            if self.kind == "path" and isinstance(value, str) and value.strip() and "\0" not in value:
                return value
            if self.kind == "orientation" and isinstance(value, str) and value.lower() in ("white", "black"):
                return value.lower()
            if self.kind == "boolean":
                if type(value) is bool:
                    return value
                if text and value.lower() in ("true", "false"):
                    return value.lower() == "true"
            if self.kind == "positive integer":
                if text:
                    value = int(value)
                if type(value) is int and value > 0:
                    return value
            if self.kind == "finite positive number":
                if text:
                    value = float(value)
                if type(value) in (float, int) and math.isfinite(value) and value > 0:
                    return float(value)
        except (ValueError, OverflowError):
            pass
        detail = {"path": "a non-empty path", "orientation": "white or black",
                  "boolean": "true or false"}.get(self.kind, f"a {self.kind}")
        raise ValueError(f"{key} must be {detail}.")


def display(value: str | bool | int | float) -> str:
    return str(value).lower() if type(value) is bool else str(value)


class Config:
    def __init__(self, file: Path, saves: Path) -> None:
        self.file = file
        self.schema = {
            "save.directory": Setting("path", str(saves)),
            "load.directory": Setting("path", str(saves)),
            "animation.enabled": Setting("boolean", True),
            "animation.stepped": Setting("boolean", True),
            "animation.speed": Setting("finite positive number", 1.0),
            "board.orientation": Setting("orientation", "white"),
            "board.coordinates": Setting("boolean", True),
            "board.history_orders": Setting("boolean", True),
            "board.tooltips": Setting("boolean", True),
            "console.history_limit": Setting("positive integer", 1000),
        }
        self._values = self.defaults()

    def defaults(self) -> dict[str, str | bool | int | float]:
        return {key: spec.default for key, spec in self.schema.items()}

    def get(self, key: str) -> str | bool | int | float:
        self._setting(key)
        return self._values[key]

    def directory(self, operation: str) -> Path:
        directory = Path(self.get(f"{operation}.directory")).expanduser()
        return self.file.parent / directory if not directory.is_absolute() else directory

    def _setting(self, key: str) -> Setting:
        try:
            return self.schema[key]
        except KeyError:
            raise ValueError(f"Unknown configuration key: {key}.") from None

    def reload(self) -> None:
        with self.file.open("rb") as stream:
            sections = tomllib.load(stream)
        values = self.defaults()
        for section, entries in sections.items():
            if type(entries) is not dict or not any(key.startswith(f"{section}.") for key in self.schema):
                raise ValueError(f"Unknown configuration section: {section}.")
            for name, value in entries.items():
                key = f"{section}.{name}"
                values[key] = self._setting(key).parse(key, value)
        self._values = values

    def initialize(self) -> None:
        if self.file.exists():
            self.reload()
        else:
            self._write(self.defaults())

    def set(self, key: str, value: str) -> None:
        validated = self._setting(key).parse(key, value, text=True)
        self._write(self._values | {key: validated})

    def reset(self, key: str) -> None:
        self._write(self.defaults() if key == "all" else self._values | {key: self._setting(key).default})

    def _write(self, values: dict[str, str | bool | int | float]) -> None:
        sections: dict[str, list[str]] = {}
        for key, value in values.items():
            section, name = key.split(".")
            literal = json.dumps(value, ensure_ascii=False).replace("\x7f", r"\u007f")
            sections.setdefault(section, []).append(f"{name} = {literal}")
        data = "\n\n".join(f"[{section}]\n" + "\n".join(lines) for section, lines in sections.items())
        self.file.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.file.parent, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(data + "\n")
            temporary.replace(self.file)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        self._values = values
