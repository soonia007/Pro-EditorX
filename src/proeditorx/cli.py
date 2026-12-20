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
    an.add_argument("--game", help="game preset (presets/games/<game>.yaml); remembered for the episode")
    for name, hlp in (("select", "work/<ep>/candidates.json -> work/<ep>/edit.json (Claude)"),
                      ("run", "analyze + select + export")):
        sp = sub.add_parser(name, help=hlp)
        sp.add_argument("ep", help="episode folder name")
        sp.add_argument("--target", type=float, help="target length in minutes (range = target +/- 2.5)")
        sp.add_argument("--dry-run", action="store_true", help="estimate tokens and cost, no API call")
        sp.add_argument("--force", action="store_true", help="redo the steps")
        sp.add_argument("--manual", action="store_true",
                        help="use a Claude Pro chat (claude.ai) by copy-paste (default: config select_mode)")
        sp.add_argument("--api", action="store_true", help="use the Claude API even if select_mode is manual")
        sp.add_argument("--game", help="game preset (presets/games/<game>.yaml); remembered for the episode")
        if name == "run":
            sp.add_argument("--no-transcript", action="store_true", help=argparse.SUPPRESS)
    th = sub.add_parser("thai-model", help="one-time setup: Thai fine-tuned Whisper for better subtitle text")
    th.add_argument("--off", action="store_true", help="stop using it (thai_text_model: null)")
    va = sub.add_parser("validate", help="re-check output/<ep>.fcpxml (+ .srt) before DaVinci")
    va.add_argument("ep", help="episode folder name")
    for name in ("monitor", "ui"):
        ui = sub.add_parser(name, help="open the Monitor app in the browser (http://127.0.0.1:8787)"
                            if name == "monitor" else "same as monitor")
        ui.add_argument("--port", type=int, help="default from config ui.port (8787)")
        ui.add_argument("--no-browser", action="store_true", help="do not open the browser")
    ex = sub.add_parser("export", help="work/<ep>/edit.json -> output/<ep>.fcpxml + .srt (DaVinci Resolve)")
    ex.add_argument("ep", help="episode folder name")
    ex.add_argument("--force", action="store_true", help="rewrite the files")
    ex.add_argument("--game", help="game preset (presets/games/<game>.yaml); remembered for the episode")
    args = parser.parse_args(argv)
    if getattr(args, "game", None) is not None and getattr(args, "ep", None):
        from .config import load_config
        from .games import set_episode_game
        try:
            set_episode_game(load_config(args.config), args.ep, args.game if args.game.lower() != "none" else None)
        except ValueError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1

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
    if args.command in ("select", "run"):
        rc = _select_cmd(args)
        if rc != 0 or args.command == "select" or args.dry_run:
            return rc
        return _export_cmd(args)
    if args.command == "export":
        return _export_cmd(args)
    if args.command == "thai-model":
        from .config import load_config
        from .thaimodel import setup, status
        cfg = load_config(args.config)
        if args.off:
            from .ui.server import set_config_values
            set_config_values(cfg["_root"] / "config.yaml", cfg["_root"] / "config.example.yaml", {"thai_text_model": None})
            print("thai_text_model: off (subtitles use large-v3 text)")
            return 0
        try:
            out = setup(cfg)
        except RuntimeError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
        print(f"ready: {out}\nconfig.yaml: thai_text_model set. Re-analyze an episode (no need for 'redo everything': "
              f"large-v3 results are reused, only the Thai text pass runs), then select + export again.")
        return 0
    if args.command == "validate":
        from .config import load_config
        from .validate import validate
        try:
            rep = validate(args.ep, load_config(args.config))
        except (FileNotFoundError, ValueError) as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
        return _print_validation(rep)
    if args.command in ("monitor", "ui"):
        from .ui.server import serve
        serve(args.config, port=args.port, open_browser_=not args.no_browser)
        return 0
    return 1


def _select_cmd(args) -> int:
    from .config import load_config
    from .manual import ManualStep
    from .select import select
    cfg = load_config(args.config)
    try:
        if args.command == "run":
            from .analyze import analyze
            t = analyze(args.ep, cfg, force=args.force, transcript=not args.no_transcript)
            print("\n" + t.table())
        from .config import select_mode
        manual = args.manual or (select_mode(cfg) == "manual" and not args.dry_run and not args.api)
        timer, out = select(args.ep, cfg, target=args.target, force=args.force, dry_run=args.dry_run,
                            manual=manual)
    except ManualStep as m:
        print(f"\n{m}\n")
        for f in m.files:
            print(f"  {f}")
        print(f"\nTip (Windows): notepad \"{m.files[0]}\"  -> Ctrl+A, Ctrl+C, paste in claude.ai\n"
              f"              notepad \"{m.files[-1]}\"  -> paste the reply, save")
        return 2
    except (FileNotFoundError, RuntimeError) as e:  # SelectError is a RuntimeError
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except Exception as e:  # anthropic API errors (auth, rate limit, network)
        if type(e).__module__.startswith("anthropic"):
            print(f"ERROR: Claude API: {e}", file=sys.stderr)
            return 1
        raise
    print("\n" + timer.table())
    if args.dry_run:
        print(f"\nEstimate ({out['chunks']} Pass A calls + 1 Pass B call), no API call made:")
        for r in out["calls"]:
            print(f"  {r['step']:<14} {r['model']:<18} in ~{r['input'] + r['cache_read']:>7,} "
                  f"out ~{r['output']:>6,}  ~${r['usd']:.3f} = ~{r['thb']:.2f} THB")
        print(f"  {'total':<14} {'':<18} {'':>20} {'':>12}  ~${out['total_usd']:.3f} = ~{out['total_thb']:.2f} THB")
        return 0
    cost = out.get("_cost")
    print(f"\n{out['title_th']}\n{len(out['segments'])} segments, {out['total_sec'] / 60:.1f} min")
    for w in out.get("warnings", []):
        print(f"  ! {w}")
    if cost:
        print(f"cost: ${cost['total_usd']:.4f} = {cost['total_thb']:.2f} THB  (work/{args.ep}/cost.json)")
    print(f"-> {cfg['paths']['work'] / args.ep / 'edit.json'}")
    return 0



def _export_cmd(args) -> int:
    from .config import load_config
    from .exporters import get_exporter
    cfg = load_config(args.config)
    try:
        exporter = get_exporter(cfg)
        ok, why = exporter.available(cfg)
        if not ok:
            raise RuntimeError(f"exporter {exporter.name}: {why}")
        timer, info = exporter.export(args.ep, cfg, force=args.force)
    except (FileNotFoundError, RuntimeError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print("\n" + timer.table())
    print("\n" + "\n".join(f"-> {info[k]}" for k in ("fcpxml", "fcpxml_alt", "srt", "markers", "youtube")
                           if k in info))
    if "validate" in info:
        print()
        if _print_validation(info["validate"]):
            return 1
    print("DaVinci Resolve (free): File > Import > Timeline > the .fcpxml; markers with colours: right-click the "
          "timeline in the Media Pool > Timelines > Import > Timeline Markers from EDL. Step by step: "
          "docs/davinci_import.md")
    return 0



def _print_validation(rep: dict) -> int:
    for n in rep["notes"]:
        print(f"  {n}")
    for e in rep["errors"]:
        print(f"  ! {e}")
    print("validate: OK" if rep["ok"] else f"validate: {len(rep['errors'])} problem(s)")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
