"""Initialize user data before creating a GUI or when running the setup command."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from .paths import AppPaths

if TYPE_CHECKING:
    from .config import Config


@dataclass(frozen=True, slots=True)
class Initialization:
    config: Config
    issues: tuple[OSError | ValueError, ...]


def initialize_application(paths: AppPaths) -> Initialization:
    """Create required directories and load configuration, collecting startup errors."""
    from .config import Config

    config = Config(paths.config_file)
    issues = []
    for directory in (paths.saves_dir, paths.bot_dir, paths.logs_dir):
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            issues.append(error)
    try:
        config.initialize()
    except (OSError, ValueError) as error:
        issues.append(error)
    return Initialization(config, tuple(issues))


def data_directory_parser(description: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--data-dir", type=Path, metavar="PATH",
                        help="absolute data directory for Python installations")
    return parser


def _report(message: str, stream: TextIO) -> None:
    try:
        print(message, file=stream)
    except UnicodeEncodeError as error:
        print(message.encode(error.encoding, "backslashreplace").decode(error.encoding), file=stream)


def main(argv: Sequence[str] | None = None) -> int:
    parser = data_directory_parser("Initialize Regal Banners user data.")
    args = parser.parse_args(argv)
    try:
        paths = AppPaths.select(args.data_dir)
    except (OSError, ValueError, RuntimeError) as error:
        parser.error(str(error))
    try:
        startup = initialize_application(paths)
    except ModuleNotFoundError as error:
        if error.name != "tomlkit":
            raise
        print('Initialization requires the app extra. Install "regal-banners[app]".', file=sys.stderr)
        return 1
    if startup.issues:
        for issue in startup.issues:
            _report(f"Error: {issue}", sys.stderr)
        return 1
    _report(f'Application data ready in "{paths.root}".', sys.stdout)
    _report(f'Configuration: "{paths.config_file}".', sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
