"""Allow `python -m engine` for development and verification."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
