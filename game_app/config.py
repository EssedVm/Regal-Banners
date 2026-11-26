"""Validate and edit the user TOML document without discarding manual formatting."""

import math
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import MappingProxyType

import tomlkit
from tomlkit.exceptions import TOMLKitError
from tomlkit.toml_document import TOMLDocument

from .paths import APP_NAME, BOT_DIRECTORY, SAVES_DIRECTORY

CONFIG_VERSION = 1
ConfigValue = str | bool | int | float


class ConfigError(ValueError):
    """Configuration could not be read, validated or safely changed."""


@dataclass(frozen=True, slots=True)
class Setting:
    kind: str
    default: ConfigValue
    description: str

    def parse(self, key: str, value: object, *, text: bool = False) -> ConfigValue:
        try:
            if self.kind == "path" and isinstance(value, str) and value.strip() and "\0" not in value:
                path = Path(value).expanduser()
                if path.is_absolute() or not path.anchor:
                    return value
            if self.kind == "orientation" and isinstance(value, str) and value.lower() in ("white", "black"):
                return value.lower()
            if self.kind == "boolean":
                if type(value) is bool:
                    return value
                if text and isinstance(value, str) and value.lower() in ("true", "false"):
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
        except (ValueError, OverflowError, RuntimeError):
            pass
        detail = {"path": "an absolute path or a path relative to the configuration directory",
                  "orientation": "white or black", "boolean": "true or false"}.get(self.kind, f"a {self.kind}")
        raise ConfigError(f"{key} must be {detail}.")


SETTINGS = MappingProxyType({
    "save.directory": Setting("path", SAVES_DIRECTORY, "Default folder for new saves."),
    "load.directory": Setting("path", SAVES_DIRECTORY, "Initial folder for the load dialog."),
    "bot.directory": Setting("path", BOT_DIRECTORY, "Folder reserved for external Bot files."),
    "animation.enabled": Setting("boolean", True, "Play move and history animations."),
    "animation.stepped": Setting("boolean", True, "Show each resolution phase in sequence."),
    "animation.speed": Setting("finite positive number", 1.0, "Playback speed multiplier. Must be greater than zero."),
    "board.orientation": Setting("orientation", "white", 'Side at the bottom of the board. Use "white" or "black".'),
    "board.coordinates": Setting("boolean", True, "Show rank and file labels."),
    "board.history_orders": Setting("boolean", True, "Show order markers when browsing history."),
    "board.tooltips": Setting("boolean", True, "Show piece information when hovering."),
    "console.history_limit": Setting("positive integer", 1000, "Maximum retained input commands per console audience."),
})


def display(value: ConfigValue) -> str:
    return str(value).lower() if type(value) is bool else str(value)


def default_config_toml() -> str:
    """Render the complete, documented template for initialization and distribution."""
    document = tomlkit.document()
    document.add(tomlkit.comment(f"{APP_NAME} configuration"))
    document.add(tomlkit.comment("Relative paths start in this file's directory."))
    document.add("config_version", CONFIG_VERSION)
    for key, setting in SETTINGS.items():
        section, name = key.split(".")
        if section not in document:
            document.add(section, tomlkit.table())
        document[section].add(tomlkit.comment(setting.description))
        document[section].add(name, setting.default)
    return document.as_string()


class Config:
    schema = SETTINGS

    def __init__(self, file: Path) -> None:
        self.file = file.expanduser().absolute()
        self._values = self.defaults()
        self._loaded: bytes | None = None

    def defaults(self) -> dict[str, ConfigValue]:
        return {key: spec.default for key, spec in self.schema.items()}

    def get(self, key: str) -> ConfigValue:
        self._setting(key)
        return self._values[key]

    def directory(self, operation: str) -> Path:
        directory = Path(self.get(f"{operation}.directory")).expanduser()
        return directory if directory.is_absolute() else self.file.parent / directory

    def _setting(self, key: str) -> Setting:
        try:
            return self.schema[key]
        except KeyError:
            raise ConfigError(f"Unknown configuration key: {key}.") from None

    def _read(self) -> bytes | None:
        try:
            return self.file.read_bytes()
        except FileNotFoundError:
            return None

    def _document(self, raw: bytes) -> TOMLDocument:
        try:
            return tomlkit.parse(raw.decode("utf-8"))
        except (UnicodeDecodeError, TOMLKitError) as error:
            raise ConfigError(f"{self.file}: {error}") from error

    def _validate(self, document: TOMLDocument) -> tuple[dict[str, ConfigValue], bool]:
        sections = document.unwrap()
        legacy = "config_version" not in sections
        version = sections.pop("config_version", CONFIG_VERSION)
        if type(version) is not int or version != CONFIG_VERSION:
            raise ConfigError(f"{self.file}: Unsupported config_version {version!r}. Expected {CONFIG_VERSION}.")
        values = self.defaults()
        try:
            for section, entries in sections.items():
                if type(entries) is not dict or not any(key.startswith(f"{section}.") for key in self.schema):
                    raise ConfigError(f"Unknown configuration section: {section}.")
                for name, value in entries.items():
                    key = f"{section}.{name}"
                    values[key] = self._setting(key).parse(key, value)
        except ConfigError as error:
            raise ConfigError(f"{self.file}: {error}") from error
        return values, legacy

    def initialize(self) -> None:
        self.reload()

    def reload(self) -> None:
        raw = self._read()
        if raw is None:
            data = self._loaded if self._loaded is not None else default_config_toml().encode("utf-8")
            self._replace(data, expected=None)
            self._loaded = data
            return
        document = self._document(raw)
        values, legacy = self._validate(document)
        if legacy:
            document.add("config_version", CONFIG_VERSION)
            migrated = self._render(document, original=raw)
            values, _ = self._validate(self._document(migrated))
            self._check_disk(raw)
            self._backup(raw)
            self._replace(migrated, expected=raw)
            raw = migrated
        self._values, self._loaded = values, raw

    def set(self, key: str, value: str) -> None:
        new_value = self._setting(key).parse(key, value, text=True)
        self._update({key: new_value})

    def reset(self, key: str) -> None:
        self._update(self.defaults() if key == "all" else {key: self._setting(key).default})

    def _update(self, changes: dict[str, ConfigValue]) -> None:
        current = self._read()
        if current is not None and current != self._loaded:
            self._conflict()
        original = self._loaded if self._loaded is not None else default_config_toml().encode("utf-8")
        document = self._document(original)
        for key, value in changes.items():
            section, name = key.split(".")
            if section not in document:
                document.add(section, tomlkit.table())
            document[section][name] = value
        data = self._render(document, original=original)
        values, _ = self._validate(self._document(data))
        self._replace(data, expected=current)
        self._values, self._loaded = values, data

    @staticmethod
    def _render(document: TOMLDocument, *, original: bytes) -> bytes:
        data = document.as_string().encode("utf-8")
        if b"\r\n" in original and b"\n" not in original.replace(b"\r\n", b""):
            return data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        return data

    def _conflict(self) -> None:
        raise ConfigError(f"{self.file}: Configuration changed on disk. Run config reload first.")

    def _check_disk(self, expected: bytes | None) -> None:
        if self._read() != expected:
            self._conflict()

    def _replace(self, data: bytes, *, expected: bytes | None) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(mode="wb", dir=self.file.parent, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(data)
            self._check_disk(expected)
            temporary.replace(self.file)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _backup(self, original: bytes) -> None:
        index = 0
        while True:
            suffix = ".bak" if index == 0 else f".bak.{index}"
            backup = self.file.with_name(self.file.name + suffix)
            try:
                stream = backup.open("xb")
            except FileExistsError:
                index += 1
                continue
            try:
                with stream:
                    stream.write(original)
            except OSError:
                backup.unlink(missing_ok=True)
                raise
            return
