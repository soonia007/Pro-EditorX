"""Command-line entry point: `proeditorx <command>`."""
from __future__ import annotations

import argparse
import logging
import sys

from . import doctor


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="proeditorx")
    parser.add_argument("--config", help="path to config.yaml (default: ./config.yaml)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="Check the environment")
    an = sub.add_parser("analyze", help="inbox/<ep>/ -> work/<ep>/candidates.json")
    an.add_argument("ep", help="episode folder name inside inbox/")
    an.add_argument("--force", action="store_true", help="redo every step")
    an.add_argument("--no-transcript", action="store_true", help="skip whisper (signals only)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    for noisy in ("httpx", "httpcore", "httpx2", "httpcore2", "huggingface_hub", "faster_whisper"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if args.command == "doctor":
        return doctor.run()
    if args.command == "analyze":
        from .analyze import analyze
        from .config import load_config
        cfg = load_config(args.config)
        try:
            timer = analyze(args.ep, cfg, force=args.force, transcript=not args.no_transcript)
        except (FileNotFoundError, RuntimeError) as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
        print("\n" + timer.table())
        print(f"\n-> {cfg['paths']['work'] / args.ep / 'candidates.json'}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
