"""`proeditorx validate <ep>`: re-parse output/<ep>.fcpxml (independently of the code that wrote it)
and check it before it goes to DaVinci Resolve."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from urllib.parse import unquote, urlparse


def ftime(v: str | None) -> Fraction:
    """FCPXML time "1001/30000s" / "5s" -> seconds."""
    if not v or not v.endswith("s"):
        raise ValueError(f"bad time {v!r}")
    return Fraction(v[:-1])


def uri_path(uri: str) -> Path:
    u = urlparse(uri)
    p = unquote(u.path)
    if re.match(r"^/[A-Za-z]:/", p):          # file:///C:/Users/... on Windows
        p = p[1:]
    return Path(p)


def _srt_secs(t: str) -> float:
    h, m, rest = t.strip().split(":")
    s, ms = rest.split(",")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000


def validate_fcpxml(fx: Path, edit: dict | None = None, probe: dict | None = None,
                    srt: Path | None = None, check_media: bool = True) -> dict:
    errors: list[str] = []
    notes: list[str] = []
    root = ET.parse(fx).getroot()
    if root.tag != "fcpxml":
        return {"ok": False, "errors": ["not an fcpxml file"], "notes": []}
    fmt = root.find("resources/format")
    fd = ftime(fmt.get("frameDuration"))
    fps = 1 / fd
    notes.append(f"FCPXML {root.get('version')} · {fmt.get('width')}x{fmt.get('height')} @ {float(fps):.3f} fps")

    def on_frame(t: Fraction, what: str) -> None:
        if (t / fd).denominator != 1:
            errors.append(f"{what} {t}s is not on a frame boundary")

    assets = {}
    for a in root.findall("resources/asset"):
        rep = a.find("media-rep")
        path = uri_path(rep.get("src")) if rep is not None else None
        assets[a.get("id")] = {"name": a.get("name"), "dur": ftime(a.get("duration")),
                               "start": ftime(a.get("start", "0s")), "path": path,
                               "audio": int(a.get("audioSources") or 0)}
        if check_media and path is not None and not path.exists():
            errors.append(f"source file not found: {path}")
    if not 1 <= len(assets) <= 3:
        notes.append(f"{len(assets)} source files (expected 1-3)")
    if probe:
        for i, f in enumerate(probe["files"]):
            a = assets.get(f"a{i}")
            if a and f.get("audio") is not None and a["audio"] != len(f["audio"]):
                errors.append(f"{f['name']}: {a['audio']} audio tracks in FCPXML, file has {len(f['audio'])}")

    seq = root.find(".//sequence")
    clips = seq.findall("spine/asset-clip")
    if not clips:
        errors.append("timeline has no clips")
    at = Fraction(0)
    for k, c in enumerate(clips, 1):
        off, start, dur = ftime(c.get("offset")), ftime(c.get("start")), ftime(c.get("duration"))
        for t, what in ((off, "offset"), (start, "start"), (dur, "duration")):
            on_frame(t, f"clip {k} {what}")
        if off != at:
            errors.append(f"clip {k}: {'gap' if off > at else 'overlap'} of {float(abs(off - at)):.3f}s before it")
        a = assets.get(c.get("ref"))
        if a is None:
            errors.append(f"clip {k}: unknown asset {c.get('ref')}")
        else:
            if start < a["start"]:
                errors.append(f"clip {k}: starts before its source ({float(start):.2f}s)")
            if start + dur > a["start"] + a["dur"]:
                errors.append(f"clip {k}: runs {float(start + dur - a['start'] - a['dur']):.2f}s past the end "
                              f"of {a['name']}")
        if dur <= 0:
            errors.append(f"clip {k}: zero length")
        for lc in c.findall("asset-clip"):                  # SFX / music on extra audio lanes
            la = assets.get(lc.get("ref"))
            if la is None:
                errors.append(f"clip {k}: audio lane clip refers to unknown asset {lc.get('ref')}")
            elif ftime(lc.get("duration")) > la["dur"] + fd:
                errors.append(f"clip {k}: {la['name']} placed longer than the file")
            if not lc.get("lane") or lc.get("lane") == "0":
                errors.append(f"clip {k}: connected clip without a lane")
        for m in c.findall("marker"):
            mt = ftime(m.get("start"))
            if not start <= mt < start + dur:
                errors.append(f"clip {k}: marker outside the clip")
        at = off + dur
    total = at
    if ftime(seq.get("duration")) != total:
        errors.append(f"sequence duration {float(ftime(seq.get('duration'))):.2f}s != clips {float(total):.2f}s")
    notes.append(f"{len(clips)} clips, {float(total) / 60:.2f} min, no gaps" if not any("gap" in e for e in errors)
                 else f"{len(clips)} clips, {float(total) / 60:.2f} min")
    if edit:
        on = [x for x in edit["segments"] if not x.get("skip")]
        if len(on) != len(clips):
            errors.append(f"{len(clips)} clips but edit.json has {len(on)} scenes")
        exp = sum(x["le"] - x["ls"] for x in on)
        if abs(float(total) - exp) > len(on) * 2 / float(fps) + 0.05:   # frame rounding only
            errors.append(f"total {float(total):.2f}s != edit.json {exp:.2f}s")
        lo, hi = edit.get("target", [0, 1e9])
        if not lo * 60 <= float(total) <= hi * 60:
            notes.append(f"total {float(total) / 60:.1f} min is outside the target {lo:g}-{hi:g} min")

    if srt is not None and srt.exists():
        blocks = [b.split("\n") for b in srt.read_text(encoding="utf-8-sig").strip().split("\n\n") if b.strip()]
        last = 0.0
        for b in blocks:
            if len(b) < 3:
                errors.append(f"subtitle {b[0]}: malformed")
                continue
            s, e = (_srt_secs(x) for x in b[1].split("-->"))
            if s < last - 0.001 or e <= s or e > float(total) + 0.01:
                errors.append(f"subtitle {b[0]}: bad time {b[1]}")
            last = e
            long = [x for x in b[2:] if len(x) > 42]
            if long:
                errors.append(f"subtitle {b[0]}: line longer than 42 characters")
        notes.append(f"{len(blocks)} subtitles inside the timeline")
    return {"ok": not errors, "errors": errors, "notes": notes, "total_sec": float(total), "clips": len(clips)}


def validate(ep: str, cfg: dict) -> dict:
    out = cfg["paths"]["output"]
    work = cfg["paths"]["work"] / ep
    fx = out / f"{ep}.fcpxml"
    if not fx.exists():
        raise FileNotFoundError(f"{fx} not found: run `proeditorx export {ep}` first")
    load = lambda p: json.loads(p.read_text(encoding="utf-8")) if p.exists() else None  # noqa: E731
    return validate_fcpxml(fx, edit=load(work / "edit.json"), probe=load(work / "probe.json"), srt=out / f"{ep}.srt")
