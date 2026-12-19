"""Optional second pass: better Thai text from a Thai fine-tuned Whisper (Thonburian Whisper,
biodatlab/whisper-th-large-v3-combined, converted to CTranslate2 with `proeditorx thai-model`).

large-v3 keeps the timing (word timestamps); the Thai model re-reads each speech window (consecutive
sentences, <= 25 s, the model's 30 s limit) and its text replaces the window's text. Subtitles then map
the new text onto large-v3's word times by character position (subtitles.py).
"""
from __future__ import annotations

import logging

import numpy as np

from . import runctl
from .textclean import clean_segment

log = logging.getLogger("proeditorx")
SR = 16000


def windows(raw: list[dict], filt: dict, max_len: float = 25.0, max_gap: float = 1.5) -> list[dict]:
    """Group the kept sentences of one file into windows [{"ls","le","n"}] (n = sentences inside)."""
    kept = [x for x in raw if clean_segment(x, filt) is not None]
    out: list[dict] = []
    for x in sorted(kept, key=lambda x: x["s"]):
        if out and x["s"] - out[-1]["le"] <= max_gap and x["e"] - out[-1]["ls"] <= max_len:
            out[-1]["le"] = x["e"]
            out[-1]["n"] += 1
        else:
            out.append({"ls": x["s"], "le": x["e"], "n": 1})
    return out


def refine_file(transcriber, audio: np.ndarray, raw: list[dict], filt: dict, pad: float = 0.15) -> list[dict]:
    """[{"ls","le","t"}] for every window of one file (file-local seconds)."""
    wins = windows(raw, filt)
    for k, w in enumerate(wins):
        runctl.check()
        a = audio[max(0, int((w["ls"] - pad) * SR)): int((w["le"] + pad) * SR)]
        w["t"] = transcriber.text_only(a) if len(a) > SR * 0.2 else ""
        runctl.set_progress((k + 1) / max(1, len(wins)))
    return wins


def apply(segs: list[dict], wins: list[dict]) -> tuple[list[dict], int]:
    """Replace the sentences of each window (one file, local times) by one sentence with the
    Thai model's text and the original word pieces (for timing). Returns (segments, windows used)."""
    from .textclean import clean_text
    out, used, k = [], 0, 0
    segs = sorted(segs, key=lambda x: x["ls"])
    for w in wins:
        inside = [x for x in segs if w["ls"] - 0.01 <= x["ls"] and x["le"] <= w["le"] + 0.01]
        text = clean_text(w.get("t", ""))
        if not inside or not text:
            continue
        first, last = inside[0], inside[-1]
        merged = {**first, "e": last["e"], "le": last["le"], "t": text, "rt": True,
                  "w": [p for x in inside for p in (x.get("w") or [])]}
        ids = {id(x) for x in inside}
        segs = [x for x in segs if id(x) not in ids] + [merged]
        used += 1
    return sorted(segs, key=lambda x: x["ls"]), used
