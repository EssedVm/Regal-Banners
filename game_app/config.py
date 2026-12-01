"""Validate and edit the user TOML document without discarding manual formatting."""

import math
import os
from collections.abc import MutableMapping
from dataclasses import dataclass, fields
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import MappingProxyType

import tomlkit
from tomlkit.exceptions import TOMLKitError
from tomlkit.toml_document import TOMLDocument

from engine import RuleSettings

from ._config_files import configuration_lock, publish_new, replace_retaining, replace_windows
from .hotkeys import HOTKEYS, key_name
from .paths import APP_NAME, BOT_DIRECTORY, SAVES_DIRECTORY

CONFIG_VERSION = 1
ConfigValue = str | bool | int | float
_WINDOWS_REPLACEMENT = os.name == "nt"


class ConfigError(ValueError):
    """Configuration could not be read, validated or safely changed."""


@dataclass(frozen=True, slots=True)
class Setting:
    kind: str
    default: ConfigValue
    description: str

    def parse(self, key: str, value: object, *, text: bool = False) -> ConfigValue:
        if self.kind == "hotkey":
            try:
                return key_name(value)
            except ValueError as error:
                raise ConfigError(f"{key}: {error}") from error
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
            if self.kind in ("positive integer", "nonnegative integer"):
                if text:
                    value = int(value)
                if type(value) is int and value >= (1 if self.kind == "positive integer" else 0):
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


DEFAULT_RULES = RuleSettings()
SETTINGS = MappingProxyType({
    "rules.king_respawn_turns": Setting("positive integer", DEFAULT_RULES.king_respawn_turns,
                                       "Turns before a defeated king may deploy."),
    "rules.piece_respawn_turns": Setting("positive integer", DEFAULT_RULES.piece_respawn_turns,
                                        "Turns before another defeated piece may deploy."),
    "rules.max_commands": Setting("positive integer", DEFAULT_RULES.max_commands,
                                  "Orders per side when its king is on the board."),
    "rules.king_absent_penalty": Setting("nonnegative integer", DEFAULT_RULES.king_absent_penalty,
                                        "Orders lost while the king is absent. Must be below max_commands."),
    "rules.first_flag_turn": Setting("nonnegative integer", DEFAULT_RULES.first_flag_turn,
                                     "First flag refresh at the end of this turn. Use 0 to spawn at setup."),
    "rules.flag_refresh_interval": Setting("positive integer", DEFAULT_RULES.flag_refresh_interval,
                                          "Turns between scheduled flag refreshes."),
    "rules.max_turns": Setting("positive integer", DEFAULT_RULES.max_turns,
                               "Final turn number. Must be at least 2."),
    "rules.max_deaths": Setting("positive integer", DEFAULT_RULES.max_deaths,
                                "End the game after a turn reaches this many total departures."),
    "save.directory": Setting("path", SAVES_DIRECTORY, "Default folder for new saves."),
    "load.directory": Setting("path", SAVES_DIRECTORY, "Initial folder for the load dialog."),
    "bot.directory": Setting("path", BOT_DIRECTORY, "Folder for external Bot files. Changes take effect after restart."),
    "animation.enabled": Setting("boolean", True, "Play move and history animations."),
    "animation.stepped": Setting("boolean", True, "Show each resolution phase in sequence."),
    "animation.speed": Setting("finite positive number", 1.0, "Playback speed multiplier. Must be greater than zero."),
    "board.orientation": Setting("orientation", "white", 'Side at the bottom of the board. Use "white" or "black".'),
    "board.coordinates": Setting("boolean", True, "Show rank and file labels."),
    "board.history_orders": Setting("boolean", True, "Show order markers when browsing history."),
    "board.tooltips": Setting("boolean", True, "Show piece information when hovering."),
    "console.history_limit": Setting("positive integer", 1000, "Maximum retained input commands per console audience."),
    **{f"hotkey.{action}": Setting("hotkey", default, f"Single key for the '{command}' command.")
       for action, (default, command) in HOTKEYS.items()},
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

    @staticmethod
    def _rules(values: dict[str, ConfigValue]) -> RuleSettings:
        return RuleSettings(**{field.name: values[f"rules.{field.name}"] for field in fields(RuleSettings)})

    @property
    def rules(self) -> RuleSettings:
        return self._rules(self._values)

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
            self._rules(values)
            assigned = {}
            for action in HOTKEYS:
                key = values[f"hotkey.{action}"]
                if key in assigned:
                    raise ConfigError(f"{key} is bound to both '{assigned[key]}' and '{action}'.")
                assigned[key] = action
        except ValueError as error:
            raise ConfigError(f"{self.file}: {error}") from error
        return values, legacy

    def initialize(self) -> None:
        self.reload()

    def reload(self) -> None:
        with configuration_lock(self.file.parent):
            raw = self._read()
            if raw is None:
                data = self._loaded if self._loaded is not None else default_config_toml().encode("utf-8")
                self._replace(data, expected=None)
                self._loaded = data
                return
            document = self._document(raw)
            if "config_version" not in document and os.name == "nt":
                self._migrate_windows_paths(document)
            values, legacy = self._validate(document)
            if legacy:
                self._require_unlinked()
                document.add("config_version", CONFIG_VERSION)
                migrated = self._render(document, original=raw)
                values, _ = self._validate(self._document(migrated))
                self._check_disk(raw)
                self._backup(raw)
                self._replace(migrated, expected=raw)
                raw = migrated
            self._values, self._loaded = values, raw

    def _migrate_windows_paths(self, document: TOMLDocument) -> None:
        for key, setting in self.schema.items():
            if setting.kind != "path":
                continue
            section, name = key.split(".")
            entries = document.get(section)
            value = entries.get(name) if isinstance(entries, MutableMapping) else None
            if not isinstance(value, str):
                continue
            path = Path(value)
            if path.anchor and not path.is_absolute():
                absolute = self.file.parent / path
                if absolute.is_absolute():
                    entries[name] = str(absolute)

    def set(self, key: str, value: str) -> None:
        new_value = self._setting(key).parse(key, value, text=True)
        self._update({key: new_value})

    def reset(self, key: str) -> None:
        self._update(self.defaults() if key == "all" else {key: self._setting(key).default})

    def _update(self, changes: dict[str, ConfigValue]) -> None:
        with configuration_lock(self.file.parent):
            self._require_unlinked()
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

    def _conflict(self, retained: Path | None = None) -> None:
        recovery = f' A conflicting file was retained at "{retained}".' if retained is not None else ""
        raise ConfigError(f"{self.file}: Configuration changed on disk. Run config reload first.{recovery}")

    def _require_unlinked(self) -> None:
        if self.file.is_symlink():
            raise ConfigError(f"{self.file}: Cannot write or migrate a configuration symbolic link. "
                              "Edit its target directly or use a regular configuration file.")

    def _check_disk(self, expected: bytes | None) -> None:
        if self._read() != expected:
            self._conflict()

    def _replace(self, data: bytes, *, expected: bytes | None) -> None:
        self._require_unlinked()
        temporary = None
        try:
            with NamedTemporaryFile(mode="wb", dir=self.file.parent, prefix=f".{self.file.name}-", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(data)
            self._check_disk(expected)
            self._require_unlinked()
            if expected is None:
                try:
                    publish_new(temporary, self.file)
                except FileExistsError:
                    self._conflict()
                return
            if _WINDOWS_REPLACEMENT:
                try:
                    replaced = replace_windows(temporary, self.file, expected)
                except FileNotFoundError:
                    self._conflict()
                except OSError as error:
                    if getattr(error, "winerror", None) in (32, 33):
                        raise ConfigError(f"{self.file}: Configuration is in use. Finish editing and run config reload.") from error
                    raise
                if not replaced:
                    self._conflict()
                temporary = None
                return
            try:
                previous = replace_retaining(temporary, self.file)
            except FileNotFoundError:
                self._conflict()
            temporary = None
            try:
                unchanged = not previous.is_symlink() and previous.is_file() and previous.read_bytes() == expected
            except OSError:
                self._restore_conflict(previous, data)
            if unchanged:
                try:
                    previous.unlink()
                except OSError:
                    # Cleanup failure leaves a recovery copy after a successful update.
                    pass
                return
            self._restore_conflict(previous, data)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _restore_conflict(self, previous: Path, written: bytes) -> None:
        try:
            if self.file.is_symlink() or self._read() != written:
                self._conflict(previous)
            displaced = replace_retaining(previous, self.file)
        except OSError as error:
            raise ConfigError(f'{self.file}: Could not restore the concurrent edit. '
                              f'Configuration retained at "{previous}". {error}') from error
        try:
            if not displaced.is_symlink() and displaced.is_file() and displaced.read_bytes() == written:
                displaced.unlink()
                self._conflict()
        except OSError:
            # Retain the additional file when it could not be checked or removed.
            pass
        self._conflict(displaced)

    def _backup(self, original: bytes) -> None:
        index = 0
        while True:
            suffix = ".bak" if index == 0 else f".bak.{index}"
            backup = self.file.with_name(self.file.name + suffix)
            try:
                stream = backup.open("xb")
            except FileExistsError:
                if not backup.is_symlink() and backup.is_file():
                    try:
                        with backup.open("rb") as existing:
                            if existing.read(len(original) + 1) == original:
                                return
                    except OSError:
                        pass
                index += 1
                continue
            try:
                with stream:
                    stream.write(original)
            except OSError:
                backup.unlink(missing_ok=True)
                raise
            return
