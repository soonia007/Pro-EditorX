"""Load config.yaml (falls back to config.example.yaml) merged over defaults."""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml

DEFAULTS: dict[str, Any] = {
    "paths": {"inbox": "inbox", "work": "work", "output": "output",
              "presets": "presets", "prompts": "prompts"},
    "tools": {"ffmpeg": "ffmpeg", "ffprobe": "ffprobe"},
    "whisper_model": "large-v3",
    "language": "th",
    "device": "auto",
    "compute_type": "auto",
    "whisper_batch_size": 8,
    "whisper_beam_size": 5,
    "whisper_word_timestamps": True,
    "whisper_prompt": None,
    "whisper_repetition_penalty": 1.1,
    "transcript_filter": {"no_speech_prob": 0.6, "logprob": -1.0, "compression_ratio": 2.4},
    "whisper_hotwords": None,
    "thai_text_model": None,   # CTranslate2 Thai Whisper for a 2nd text pass (`proeditorx thai-model`)
    "vad": {"threshold": 0.35, "min_silence_duration_ms": 500, "speech_pad_ms": 300},
    "mlx_repo": None,
    "mic_track": 2,
    "partner_track": 3,
    "target_minutes": [30, 40],
    "game": None,          # default game preset (presets/games/<game>.yaml); per episode: --game / Monitor
    "analyze": {
        "parallel_files": 3,
        "signal_rate": 8000,
        "median_window_sec": 60,
        "peak_k_db": 6.0,
        "burst_k_db": 12.0,
        "burst_min_db": -30.0,
        "mixed_burst_extra_db": 6.0,
        "voice_floor_db": -45.0,
        "silence_db": -50.0,
        "silence_min_sec": 8,
        "seg_min_sec": 20,
        "seg_max_sec": 90,
        "keep_ratio": [0.25, 0.40],
        "keep_target": 0.33,
        "keyword_bonus": 0.35,
        "keywords_file": "keywords_th.txt",
        "txt_max_chars": 300,
    },
    "select_mode": "manual",  # manual = Claude Pro chat (copy-paste) | api | auto (API if a key is set)
    "ui": {"port": 8787},   # the monitor app always binds to 127.0.0.1 (localhost only)
    "claude_model_fast": "claude-haiku-5-5",
    "claude_model_smart": "claude-opus-5-5",
    "thb_per_usd": 36.0,
    "pricing": {  # USD per million tokens; cache writes cost 1.25x input
        "claude-haiku-5-5": {"input": 0.10, "output": 0.50, "cache_read": 0.01},
        "claude-opus-5-5": {"input": 4.0, "output": 20.0, "cache_read": 0.20},
    },
    "export": {"exporter": "fcpxml", "fcpxml_version": "1.10"},
    "excitement": {   # Phase 5; each feature can also be switched per episode in the Monitor review screen
        "zoom": {"enabled": True, "mode": "both", "scale_peak": 1.12, "scale_burst": 1.2,
                 "ease_in": 0.2, "hold": 1.2, "ease_out": 0.4, "min_gap_sec": 8},
        "sfx": {"enabled": True, "min_gap_sec": 15, "volume_db": -6},
        "emphasis": {"enabled": True, "max_per_line": 2},
        "music": {"enabled": True, "place_tracks": False, "volume_db": -20},
        "pacing": {"enabled": True, "max_quiet_sec": 20},
    },   # 1.10 or 1.9; the other is written as <ep>_fcpxml<v>.fcpxml
    "select": {
        "pass_a_chunks": 10,
        "manual_batch": 50,
        "max_parallel": 5,
        "min_keep": 5,
        "effort_fast": "medium",
        "effort_smart": "high",
        "max_tokens_fast": 16000,
        "max_tokens_smart": 64000,
        "handle_sec": 0.4,
        "snap_window_sec": 1.5,
        "hook_max_sec": 28,      # cold open <= 30 s after the 0.4 s handles
        "est_thinking_fast": 1500,
        "est_thinking_smart": 12000,
    },
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def find_config(path: Path | None = None) -> Path | None:
    if path:
        return Path(path)
    for name in ("config.yaml", "config.example.yaml"):
        p = Path.cwd() / name
        if p.exists():
            return p
    return None


def load_config(path: Path | str | None = None) -> dict[str, Any]:
    cfg_path = find_config(Path(path) if path else None)
    data = {}
    if cfg_path is not None:
        data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    cfg = _merge(DEFAULTS, data)
    root = cfg_path.parent.resolve() if cfg_path else Path.cwd()
    cfg["_root"] = root
    cfg["_file"] = cfg_path
    cfg["paths"] = {k: (root / v).resolve() for k, v in cfg["paths"].items()}
    return cfg


def select_mode(cfg: dict) -> str:
    """'manual' (Claude Pro chat, copy-paste) or 'api'."""
    import os
    m = cfg.get("select_mode", "manual")
    if m in ("api", "manual"):
        return m
    return "api" if os.environ.get("ANTHROPIC_API_KEY") else "manual"
