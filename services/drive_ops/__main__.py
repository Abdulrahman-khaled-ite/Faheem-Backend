"""Module entrypoint for `python -m services.drive_ops`."""

import sys

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
