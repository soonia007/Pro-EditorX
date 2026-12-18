"""Per-second loudness, voice peaks, scream/laugh-like bursts, long silences."""
from __future__ import annotations

from pathlib import Path

import numpy as np

SILENT_DB = -100.0
BLOCK_SEC = 0.1


def to_db(ms: np.ndarray) -> np.ndarray:
    return np.maximum(10 * np.log10(np.maximum(ms, 1e-12)), SILENT_DB)


def levels(path: Path, rate: int, n_sec: int, chunk_sec: int = 600) -> tuple[np.ndarray, np.ndarray]:
    """Return (per-second RMS dB, per-second max of 0.1 s block dB)."""
    sec_ms = np.zeros(n_sec)
    blk_ms = np.zeros(n_sec)
    size = path.stat().st_size if path.exists() else 0
    if size < 2:
        return to_db(sec_ms), to_db(blk_ms)
    data = np.memmap(path, dtype="<i2", mode="r")
    bs = int(rate * BLOCK_SEC)
    per = rate // bs
    have = min(n_sec, -(-len(data) // rate))
    for c0 in range(0, have, chunk_sec):
        c1 = min(have, c0 + chunk_sec)
        x = np.asarray(data[c0 * rate:c1 * rate], dtype=np.float32) / 32768.0
        need = (c1 - c0) * rate
        if len(x) < need:
            x = np.pad(x, (0, need - len(x)))
        b = (x.reshape(-1, bs) ** 2).mean(axis=1).reshape(c1 - c0, per)
        sec_ms[c0:c1] = b.mean(axis=1)
        blk_ms[c0:c1] = b.max(axis=1)
    del data
    return to_db(sec_ms), to_db(blk_ms)


def rolling_median(x: np.ndarray, window: int) -> np.ndarray:
    if len(x) == 0:
        return x
    half = max(1, window // 2)
    xp = np.pad(x, (half, half), mode="edge")
    return np.median(np.lib.stride_tricks.sliding_window_view(xp, 2 * half + 1), axis=1)


def runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """Contiguous True runs as [start, end) index pairs."""
    m = np.concatenate([[False], mask.astype(bool), [False]])
    d = np.flatnonzero(np.diff(m.astype(np.int8)))
    return [(int(a), int(b)) for a, b in zip(d[::2], d[1::2])]


def speech_fraction(segs: list[tuple[float, float]], n: int) -> np.ndarray:
    sp = np.zeros(n)
    for s, e in segs:
        for t in range(max(0, int(s)), min(n, int(np.ceil(e)))):
            sp[t] += max(0.0, min(e, t + 1) - max(s, t))
    return np.clip(sp, 0, 1)


def file_signals(audio_dir: Path, meta: dict, n: int, a: dict,
                 speech: np.ndarray | None = None) -> dict:
    rate = meta["rate"]
    lv = {name: levels(audio_dir / fn, rate, n) for name, fn in meta["files"].items()}
    voice, game = meta["voice"], meta["game"]
    win = int(a["median_window_sec"])
    floor = a["voice_floor_db"]

    vdb = np.max([lv[v][0] for v in voice], axis=0)
    burst_k, burst_min = a["burst_k_db"], a["burst_min_db"]
    if meta.get("mode") == "mixed":  # game sounds share the track: be stricter
        burst_k += a["mixed_burst_extra_db"]
        burst_min += a["mixed_burst_extra_db"]
    peaks = np.zeros(n, bool)
    bursts = np.zeros(n, bool)
    for v in voice:
        db, bmax = lv[v]
        med = rolling_median(db, win)
        peaks |= (db > med + a["peak_k_db"]) & (db > floor)
        bursts |= (bmax > med + burst_k) & (bmax > burst_min)
    gpk = np.zeros(n, bool)
    if game and game not in voice:
        gdb = lv[game][0]
        gpk = (gdb > rolling_median(gdb, win) + a["peak_k_db"]) & (gdb > a["silence_db"])

    src = "transcript"
    if speech is None:
        speech, src = (vdb > floor).astype(float), "energy"
    game_db = lv[game][0] if game else vdb
    quiet = (speech < 0.05) & (game_db < a["silence_db"]) & (vdb < floor)
    sil = [[s, e] for s, e in runs(quiet) if e - s >= a["silence_min_sec"]]

    r1 = lambda arr: [round(float(v), 1) for v in arr]  # noqa: E731
    return {"n": n, "src": src,
            "db": {name: r1(v[0]) for name, v in lv.items()},
            "pk": np.flatnonzero(peaks).tolist(),
            "bu": np.flatnonzero(bursts).tolist(),
            "gp": np.flatnonzero(gpk).tolist(),
            "sil": sil,
            "sp": r1(speech)}
