"""Allow running mirage via `python -m mirage`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
