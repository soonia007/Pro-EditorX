"""Game presets: presets/games/<game>.yaml (keywords, beat meanings, target length, marker colours).

The game of an episode is kept in work/<ep>/episode.json ({"game": "subnautica2"}); `--game` and the
Monitor dropdown set it; config `game:` is the default. Effects: extra keywords for the analysis score,
the beat meanings appended by code to both Claude prompts, the target length, marker colours.
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

COLORS = ["red", "blue", "yellow", "purple", "green", "cyan", "cream", "pink", "fuchsia", "rose", "lavender",
          "sky", "mint", "lemon", "sand", "cocoa"]


def games_dir(cfg: dict) -> Path:
    return cfg["paths"]["presets"] / "games"


def list_games(cfg: dict) -> list[dict]:
    out = []
    for p in sorted(games_dir(cfg).glob("*.yaml")) if games_dir(cfg).exists() else []:
        try:
            g = load(cfg, p.stem)
            out.append({"id": p.stem, "title": g.get("title", p.stem)})
        except ValueError:
            continue
    return out


def load(cfg: dict, name: str | None) -> dict:
    """The preset, checked. {} for no game."""
    if not name:
        return {}
    p = games_dir(cfg) / f"{name}.yaml"
    if not p.exists():
        raise ValueError(f"ไม่พบ game preset: {p.name} (มี: {', '.join(x.stem for x in games_dir(cfg).glob('*.yaml'))})")
    g = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    from .select import BEATS
    bad = [b for b in (g.get("beats") or {}) if b not in BEATS] + \
          [b for b in (g.get("marker_colors") or {}) if b not in BEATS]
    if bad:
        raise ValueError(f"{p.name}: unknown beat(s) {bad} (beats: {', '.join(BEATS)})")
    badc = [c for c in (g.get("marker_colors") or {}).values() if c not in COLORS]
    if badc:
        raise ValueError(f"{p.name}: unknown colour(s) {badc} (colours: {', '.join(COLORS)})")
    tm = g.get("target_minutes")
    if tm is not None and not (isinstance(tm, list) and len(tm) == 2 and 0 < tm[0] < tm[1]):
        raise ValueError(f"{p.name}: target_minutes must be [min, max]")
    g["id"] = name
    return g


def meta_path(cfg: dict, ep: str) -> Path:
    return cfg["paths"]["work"] / ep / "episode.json"


def episode_game(cfg: dict, ep: str) -> str | None:
    p = meta_path(cfg, ep)
    if p.exists():
        try:
            g = json.loads(p.read_text(encoding="utf-8")).get("game")
            if g is not None:
                return g or None
        except ValueError:
            pass
    return cfg.get("game") or None


def set_episode_game(cfg: dict, ep: str, name: str | None) -> None:
    if name:
        load(cfg, name)                                  # must exist and be valid
    p = meta_path(cfg, ep)
    p.parent.mkdir(parents=True, exist_ok=True)
    meta = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    meta["game"] = name or ""
    p.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")


def prompt_block(g: dict) -> str:
    if not g:
        return ""
    lines = [f"\n\n## Game: {g.get('title', g['id'])}"]
    if g.get("description"):
        lines.append(g["description"].strip())
    if g.get("beats"):
        lines.append("What each beat means in this game:")
        lines += [f"- {b}: {d}" for b, d in g["beats"].items()]
    return "\n".join(lines)
