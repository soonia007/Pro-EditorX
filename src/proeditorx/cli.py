"""Command-line entry point: `proeditorx <command>`."""
from __future__ import annotations

import argparse
import sys

from . import doctor


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="proeditorx")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="Check the environment")
    args = parser.parse_args(argv)
    if args.command == "doctor":
        return doctor.run()
    return 1


if __name__ == "__main__":
    sys.exit(main())
