"""Phase 5: excitement layer, planned from the cut (edit.json) + analysis (signals, transcript).

Each feature is a toggle: config.yaml `excitement.<feature>.enabled`, overridden per episode by
edit.json `excitement: {<feature>: true/false}` (set in the Monitor review screen).
  zoom      punch-in 110-120 % at voice peaks/bursts: FCPXML scale keyframes and/or "ZOOM" markers
  sfx       reactions -> sound names (presets/sfx_map.yaml): "SFX: <name>" markers, and the sound
            on an extra audio lane when presets/sfx/<name>.<ext> exists
  emphasis  up to 2 key words per subtitle line in [brackets], in a second .srt (Text+ styling)
  music     mood per chapter (calm/tense/epic/funny) as markers; optionally presets/music/<mood>/ tracks
  pacing    stretches > 20 s with no speech and no peak -> "JUMP CUT?" markers
All times here are seconds; export turns them into frames.
"""
from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path

import yaml

FEATURES = ["zoom", "sfx", "emphasis", "music", "pacing"]
AUDIO_EXT = (".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac")
EVENT_BEATS = {"hook", "tension", "peak", "funny"}
MOOD_OF_BEAT = {"peak": "epic", "tension": "tense", "hook": "tense", "funny": "funny",
                "goal": "calm", "ending": "calm", "filler": "calm"}
MOODS = ["calm", "tense", "epic", "funny"]


def enabled(cfg: dict, edit: dict) -> dict[str, bool]:
    ex = cfg.get("excitement", {})
    over = edit.get("excitement", {}) if edit else {}
    return {f: bool(over.get(f, ex.get(f, {}).get("enabled", True))) for f in FEATURES}


DEFAULT_SFX_MAP = {"scare": "boom", "fail": "bruh", "funny": "laugh",
                   "fail_words": ["ตาย", "ไม่รอด", "พลาด", "พัง", "หมดแล้ว", "เละ", "จบเห่"]}


def load_sfx_map(presets: Path) -> dict:
    """presets/sfx_map.yaml over the defaults (a missing key keeps its default)."""
    p = presets / "sfx_map.yaml"
    user = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}
    return {**DEFAULT_SFX_MAP, **user}


def find_audio(folder: Path, stem: str | None = None, index: int = 0) -> Path | None:
    """presets/sfx/<stem>.<ext>, or the index-th track in presets/music/<mood>/."""
    if not folder.is_dir():
        return None
    files = sorted(p for p in folder.iterdir() if p.suffix.lower() in AUDIO_EXT)
    if stem is not None:
        files = [p for p in files if p.stem.lower() == stem.lower()]
    return files[index % len(files)] if files else None


def _clip_window(c: dict, fps: Fraction) -> tuple[float, float, float]:
    lo = float(Fraction(c["src_in"]) / fps)
    hi = float(Fraction(c["src_in"] + c["dur_f"]) / fps)
    return lo, hi, float(Fraction(c["tl_in"]) / fps)


def plan(edit: dict, cfg: dict, signals: list[dict], tsegs: list[dict], fps: Fraction,
         presets: Path) -> dict:
    """Everything the export needs, per clip position, in source seconds ("t") and timeline seconds ("tl")."""
    from .export import _words_by_file, timeline
    on = enabled(cfg, edit)
    ex = cfg.get("excitement", {})
    clips = timeline(edit, fps)
    sig = {s["f"]: s for s in signals}
    words = _words_by_file(tsegs)
    out = {"enabled": on, "zooms": [], "sfx": [], "music": [], "pacing": [], "emphasis": {}}

    # ---- zoom: bursts first (scream/laugh), then voice peaks; spaced out on the timeline
    if on["zoom"]:
        z = ex.get("zoom", {})
        t_in, hold, t_out = float(z.get("ease_in", 0.2)), float(z.get("hold", 1.2)), float(z.get("ease_out", 0.4))
        gap = float(z.get("min_gap_sec", 8))
        cands = []
        for c in clips:
            lo, hi, tl0 = _clip_window(c, fps)
            s = sig.get(c["f"], {})
            for kind, secs, scale in (("burst", s.get("bu", []), float(z.get("scale_burst", 1.2))),
                                      ("peak", s.get("pk", []), float(z.get("scale_peak", 1.12)))):
                for t in secs:
                    t = float(t)
                    if lo + 0.3 <= t and t + t_in + 0.3 + t_out <= hi:
                        cands.append({"pos": c["pos"], "t": t, "tl": tl0 + t - lo, "scale": scale, "kind": kind,
                                      "hold": min(hold, hi - t - t_in - t_out)})
        last = -1e9
        for z_ in sorted(cands, key=lambda x: (x["tl"], x["kind"] != "burst")):
            if z_["tl"] - last >= gap:
                out["zooms"].append(z_)
                last = z_["tl"]

    # ---- sfx: one reaction per scene at most, spaced out
    if on["sfx"]:
        m = load_sfx_map(presets)
        fail_words = [w for w in m.get("fail_words", []) if w]
        gap = float(ex.get("sfx", {}).get("min_gap_sec", 15))
        last = -1e9
        for c in clips:
            lo, hi, tl0 = _clip_window(c, fps)
            s = sig.get(c["f"], {})
            bursts = [float(t) for t in s.get("bu", []) if lo <= t < hi - 0.5]
            peaks = [float(t) for t in s.get("pk", []) if lo <= t < hi - 0.5]
            beat = "hook" if c.get("role") == "hook_cold_open" else c.get("beat", "")
            hit = None
            for w in words.get(c["f"], []):
                if lo <= w[0] < hi - 0.5 and any(fw in w[2] for fw in fail_words) and m.get("fail"):
                    hit = ("fail", w[0])
                    break
            if not hit and bursts and beat in ("tension", "peak", "hook") and m.get("scare"):
                hit = ("scare", bursts[0])
            if not hit and beat == "funny" and m.get("funny"):
                hit = ("funny", (bursts or peaks or [min(lo + 1.0, hi - 0.6)])[0])
            if hit:
                tl = tl0 + hit[1] - lo
                if tl - last < gap:
                    continue
                name = str(m[hit[0]])
                f = find_audio(presets / "sfx", name)
                out["sfx"].append({"pos": c["pos"], "t": hit[1], "tl": tl, "reaction": hit[0], "name": name,
                                   "file": str(f) if f else None})
                last = tl

    # ---- music mood per chapter (code decides from the beats inside the chapter)
    if on["music"] and clips:
        segs_all = edit["segments"]
        clip_of = {c["i"]: c for c in clips}
        heads: dict[int, str] = {}                       # clip pos -> chapter title (anchored to scenes)
        for ch in edit.get("chapters", []):
            k = next((j for j, x in enumerate(segs_all) if x["i"] == ch["i"]), None)
            nxt = next((x["i"] for x in segs_all[k:] if not x.get("skip")), None) if k is not None else None
            if nxt in clip_of:
                heads.setdefault(clip_of[nxt]["pos"], ch["title_th"])
        heads.setdefault(1, edit.get("title_th", "") if 1 not in heads else heads[1])
        order = sorted(heads)
        place = bool(ex.get("music", {}).get("place_tracks", False))
        for k, pos in enumerate(order):
            members = [c for c in clips if pos <= c["pos"] < (order[k + 1] if k + 1 < len(order) else 1 << 30)]
            weight = {mood: 0.0 for mood in MOODS}
            for c in members:
                beat = "hook" if c.get("role") == "hook_cold_open" else c.get("beat", "filler")
                weight[MOOD_OF_BEAT.get(beat, "calm")] += c["dur_f"] / float(fps)
            mood = max(MOODS, key=lambda m_: weight[m_]) if any(weight.values()) else "calm"
            lo, hi, tl0 = _clip_window(members[0], fps)
            dur = sum(c["dur_f"] for c in members) / float(fps)
            f = find_audio(presets / "music" / mood, None, k) if place else None
            out["music"].append({"pos": pos, "t": lo, "tl": round(tl0, 2), "dur": round(dur, 2),
                                 "mood": mood, "title": heads[pos], "file": str(f) if f else None})

    # ---- pacing: no speech and no peak for longer than max_quiet_sec on the cut timeline
    if on["pacing"]:
        limit = float(ex.get("pacing", {}).get("max_quiet_sec", 20))
        events: list[float] = []
        total = 0.0
        for c in clips:
            lo, hi, tl0 = _clip_window(c, fps)
            s = sig.get(c["f"], {})
            for w in words.get(c["f"], []):
                if w[1] > lo and w[0] < hi:
                    events += [tl0 + max(w[0], lo) - lo, tl0 + min(w[1], hi) - lo]
            for t in list(s.get("pk", [])) + list(s.get("bu", [])):
                if lo <= t < hi:
                    events += [tl0 + t - lo, tl0 + t + 1 - lo]
            total = tl0 + hi - lo
        events = sorted(events) + [total]
        prev = 0.0
        for t in events:
            if t - prev > limit:
                c = next(x for x in clips if _clip_window(x, fps)[2] <= prev + 0.01 <
                         _clip_window(x, fps)[2] + x["dur_f"] / float(fps)) if clips else None
                if c is not None:
                    lo, hi, tl0 = _clip_window(c, fps)
                    out["pacing"].append({"pos": c["pos"], "t": lo + prev - tl0, "tl": round(prev, 2),
                                          "dur": round(t - prev, 1)})
            prev = max(prev, t)

    # ---- emphasis words per clip: Claude's choice (Select step), else the keyword list
    if on["emphasis"]:
        kw_file = presets / cfg.get("analyze", {}).get("keywords_file", "keywords_th.txt")
        kws = [x.strip() for x in kw_file.read_text(encoding="utf-8").splitlines()
               if x.strip() and not x.startswith("#")] if kw_file.exists() else []
        for c in clips:
            out["emphasis"][c["pos"]] = [w for w in (c.get("emphasis") or []) if w] or kws
    return out


def emphasize(line: str, words: list[str], max_n: int = 2) -> str:
    """Wrap at most max_n key words of one subtitle line in [brackets] (longest matches first)."""
    spans: list[tuple[int, int]] = []
    for w in sorted({w.strip() for w in words if w.strip()}, key=len, reverse=True):
        k = line.find(w)
        if k >= 0 and not any(a < k + len(w) and k < b for a, b in spans):
            spans.append((k, k + len(w)))
        if len(spans) >= max_n:
            break
    for a, b in sorted(spans, reverse=True):
        line = f"{line[:a]}[{line[a:b]}]{line[b:]}"
    return line


def summary(p: dict) -> dict:
    return {"enabled": p["enabled"], "zooms": len(p["zooms"]), "sfx": len(p["sfx"]),
            "sfx_placed": sum(1 for x in p["sfx"] if x["file"]), "music": len(p["music"]),
            "music_placed": sum(1 for x in p["music"] if x["file"]), "pacing": p["pacing"],
            "moods": [{"tl": x["tl"], "mood": x["mood"], "title": x["title"]} for x in p["music"]]}


def load_inputs(work: Path) -> tuple[list[dict], list[dict]]:
    sp, tp = work / "signals.json", work / "transcript.json"
    signals = json.loads(sp.read_text(encoding="utf-8"))["files"] if sp.exists() else []
    tsegs = json.loads(tp.read_text(encoding="utf-8"))["segs"] if tp.exists() else []
    return signals, tsegs
