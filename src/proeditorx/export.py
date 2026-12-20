"""Phase 3: work/<ep>/edit.json -> output/<ep>.fcpxml + output/<ep>.srt

The .fcpxml points at the original recordings in inbox/<ep>/ (nothing is rendered or
re-encoded). DaVinci Resolve (free): File > Import > Timeline > pick the .fcpxml.
Every time is a whole number of frames of the timeline frame rate, so cuts and
subtitles stay frame-accurate.
"""
from __future__ import annotations

import json
import logging
from fractions import Fraction
from pathlib import Path
from xml.sax.saxutils import quoteattr

from . import media
from .textclean import phrases
from .timing import StepTimer

log = logging.getLogger("proeditorx")

FCPXML_VERSION = "1.10"        # default; the other version is written too (DaVinci import check, see docs)
FCPXML_VERSIONS = ("1.10", "1.9")   # both validated against Apple's DTDs: our elements are identical in both


def _load(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def parse_fps(fps: str | None, default: str = "60/1") -> Fraction:
    try:
        f = Fraction(fps or default)
    except (ValueError, ZeroDivisionError):
        f = Fraction(default)
    if not 1 <= f <= 240:          # VFR junk such as 1000/1
        f = Fraction(default)
    # snap 59.94 / 29.97 style rates that ffprobe sometimes reports oddly
    for std in (Fraction(24000, 1001), Fraction(30000, 1001), Fraction(60000, 1001)):
        if abs(f - std) < Fraction(1, 1000):
            return std
    return f


def rt(frames: int, fps: Fraction) -> str:
    """FCPXML rational time for a frame count: e.g. 1001/30000s, 5s."""
    t = Fraction(frames) / fps
    return f"{t.numerator}s" if t.denominator == 1 else f"{t.numerator}/{t.denominator}s"


def to_frames(sec: float, fps: Fraction) -> int:
    return int(round(Fraction(sec).limit_denominator(1000) * fps))


def srt_time(sec: float) -> str:
    ms = int(round(max(0.0, sec) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def timeline(edit: dict, fps: Fraction) -> list[dict]:
    """Segments in playback order with frame-exact source in/out and timeline offset."""
    out, at = [], 0
    for sg in edit["segments"]:
        if sg.get("skip"):            # turned off in the UI review
            continue
        src_in = to_frames(sg["ls"], fps)
        dur = to_frames(sg["le"], fps) - src_in
        if dur <= 0:
            continue
        out.append({**sg, "src_in": src_in, "dur_f": dur, "tl_in": at, "pos": len(out) + 1})
        at += dur
    return out


def build_fcpxml(ep: str, edit: dict, files: list[dict], media_paths: list[Path], fps: Fraction,
                 version: str = FCPXML_VERSION, plan: dict | None = None, audio: dict | None = None,
                 cfg: dict | None = None) -> str:
    """plan = excite.plan(...) (Phase 5), audio = {path: probe info} for SFX / music files."""
    plan = plan or {"zooms": [], "sfx": [], "music": [], "pacing": []}
    ex = (cfg or {}).get("excitement", {})
    zmode = ex.get("zoom", {}).get("mode", "both")
    audio = audio or {}
    clips = timeline(edit, fps)
    total = sum(c["dur_f"] for c in clips)
    fd = rt(1, fps)
    w, h = files[0].get("w") or 1920, files[0].get("h") or 1080
    a0 = (files[0].get("audio") or [{}])[0]
    rate = a0.get("rate") or 48000
    L = ['<?xml version="1.0" encoding="UTF-8"?>', "<!DOCTYPE fcpxml>", f'<fcpxml version="{version}">',
         "  <resources>",
         f'    <format id="r0" frameDuration="{fd}" '
         f'width="{w}" height="{h}" colorSpace="1-1-1 (Rec. 709)"/>']
    for i, (f, path) in enumerate(zip(files, media_paths)):
        aud = f.get("audio") or [{}]
        L.append(f'    <asset id="a{i}" name={quoteattr(f["name"])} uid={quoteattr(f"{ep}-{i}-{f["name"]}")} '
                 f'start="0s" duration="{rt(to_frames(f["dur"], fps), fps)}" hasVideo="1" format="r0" '
                 f'hasAudio="1" audioSources="{len(aud)}" audioChannels="{aud[0].get("ch") or 2}" '
                 f'audioRate="{aud[0].get("rate") or rate}">')
        L.append(f'      <media-rep kind="original-media" src={quoteattr(path.resolve().as_uri())}/>')
        L.append("    </asset>")
    aid = {}
    for k, (ap, info) in enumerate(audio.items()):          # SFX / music files (audio only)
        aid[ap] = f"x{k}"
        a0 = (info.get("audio") or [{}])[0]
        L.append(f'    <asset id="x{k}" name={quoteattr(Path(ap).name)} start="0s" '
                 f'duration="{rt(max(1, to_frames(info["dur"], fps)), fps)}" hasVideo="0" hasAudio="1" audioSources="1" '
                 f'audioChannels="{a0.get("ch") or 2}" audioRate="{a0.get("rate") or 48000}">')
        L.append(f'      <media-rep kind="original-media" src={quoteattr(Path(ap).resolve().as_uri())}/>')
        L.append("    </asset>")
    L += ["  </resources>", "  <library>", f"    <event name={quoteattr(ep)}>",
          f"      <project name={quoteattr(ep + '_cut')}>",
          f'        <sequence format="r0" duration="{rt(total, fps)}" tcStart="0s" tcFormat="NDF" '
          f'audioLayout="stereo" audioRate="{"48k" if rate == 48000 else "44.1k"}">',
          "          <spine>"]
    for c in clips:
        name = f'{c["pos"]:02d} {c.get("beat") or c.get("role", "")} {c.get("title_th", "")}'.strip()
        L.append(f'            <asset-clip ref="a{c["f"]}" name={quoteattr(name)} offset="{rt(c["tl_in"], fps)}" '
                 f'start="{rt(c["src_in"], fps)}" duration="{rt(c["dur_f"], fps)}" tcFormat="NDF">')
        lo_f, hi_f = c["src_in"], c["src_in"] + c["dur_f"]
        inside = lambda t: min(max(to_frames(t, fps), lo_f), hi_f - 1)   # noqa: E731  (frame inside this clip)
        zs = [z for z in plan["zooms"] if z["pos"] == c["pos"]]
        if zs and zmode in ("transform", "both"):              # punch-in: scale keyframes, clip-local time
            kf = []
            for z in zs:
                t0 = to_frames(z["t"], fps)
                t1 = t0 + max(1, to_frames(float(ex.get("zoom", {}).get("ease_in", 0.2)), fps))
                t2 = t1 + max(1, to_frames(z["hold"], fps))
                t3 = t2 + max(1, to_frames(float(ex.get("zoom", {}).get("ease_out", 0.4)), fps))
                v = f'{z["scale"]:.3g} {z["scale"]:.3g}'
                kf += [(t0, "1 1", "linear"), (t1, v, "linear"), (t2, v, "ease"), (min(t3, hi_f - 1), "1 1", "ease")]
            L.append('              <adjust-transform><param name="scale"><keyframeAnimation>')
            L += [f'                <keyframe time="{rt(t, fps)}" value="{v}" interp="{ip}"/>' for t, v, ip in kf]
            L.append("              </keyframeAnimation></param></adjust-transform>")
        lanes = [(-1, x, x["file"], None, ex.get("sfx", {}).get("volume_db", -6))
                 for x in plan["sfx"] if x["pos"] == c["pos"] and x["file"] in aid]
        lanes += [(-2, x, x["file"], x["dur"], ex.get("music", {}).get("volume_db", -20))
                  for x in plan["music"] if x["pos"] == c["pos"] and x["file"] in aid]
        for lane, x, ap, maxdur, vol in lanes:                 # extra audio tracks (connected clips)
            d = to_frames(min(audio[ap]["dur"], maxdur or audio[ap]["dur"]), fps)
            L.append(f'              <asset-clip ref="{aid[ap]}" lane="{lane}" offset="{rt(inside(x["t"]), fps)}" '
                     f'name={quoteattr(Path(ap).stem)} start="0s" duration="{rt(max(1, d), fps)}">')
            L.append(f'                <adjust-volume amount="{float(vol):g}dB"/>')
            L.append("              </asset-clip>")
        # marker at the scene start: name = beat + title, note = note_th. FCPXML markers have no colour
        # attribute, so DaVinci shows them in one colour: the coloured ones are in <ep>_markers.edl
        mname = f'{c.get("beat") or c.get("role", "")} {c.get("title_th", "")}'.strip()
        L.append(f'              <marker start="{rt(c["src_in"], fps)}" duration="{fd}" value={quoteattr(mname)} '
                 f'note={quoteattr(c.get("reason", ""))}/>')
        for kind, t, name, note in extra_markers(plan, c["pos"], zmode):
            L.append(f'              <marker start="{rt(inside(t), fps)}" duration="{fd}" value={quoteattr(name)} '
                     f'note={quoteattr(note)}/>')
        L.append("            </asset-clip>")
    L += ["          </spine>", "        </sequence>", "      </project>", "    </event>", "  </library>",
          "</fcpxml>", ""]
    return "\n".join(L)


def split_line(text: str, max_chars: int = 42) -> list[str]:
    """Cut a subtitle into pieces of <= max_chars: at a space if possible, else between Thai
    characters where no vowel/tone mark would start a piece and no leading vowel ends one."""
    from .textclean import THAI_LEADING, THAI_NO_START
    out, rest = [], text.strip()
    while len(rest) > max_chars:
        cut = rest.rfind(" ", 1, max_chars + 1)
        if cut <= max_chars // 3:
            cut = next((k for k in range(max_chars, 0, -1)
                        if rest[k] not in THAI_NO_START and rest[k - 1] not in THAI_LEADING
                        and not (rest[k - 1].isascii() and rest[k - 1].isalnum() and rest[k].isascii() and rest[k].isalnum())),
                       max_chars)
        out.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        out.append(rest)
    return [x for x in out if x]


def build_srt(edit: dict, segs: list[dict], fps: Fraction, max_chars: int = 42, max_sec: float = 5.0,
              gap: float = 0.6, emphasis: dict | None = None, max_emph: int = 2) -> tuple[str, int]:
    """Subtitles from the word timestamps, moved onto the timeline. A line breaks at a pause,
    at max_chars or max_sec; no line crosses a cut. Returns (srt text, number of lines)."""
    by_file = _words_by_file(segs)
    lines, n = [], 0
    for c in timeline(edit, fps):
        lo = float(Fraction(c["src_in"]) / fps)
        hi = float(Fraction(c["src_in"] + c["dur_f"]) / fps)
        tl0 = float(Fraction(c["tl_in"]) / fps)
        words = [w for w in by_file.get(c["f"], []) if w[1] > lo and w[0] < hi]
        cues, cur = [], None
        # Whisper's word timestamps leave small pauses inside Thai words: only a space or a pause
        # longer than 1.2 s may split pieces, so a line never ends in the middle of a word
        for ph in phrases(words, gap=1.2):
            txt = ph[2].strip()
            if not txt:
                continue
            if cur and (ph[0] - cur[1] > gap or len(cur[2]) + 1 + len(txt) > max_chars
                        or ph[1] - cur[0] > max_sec):
                cues.append(cur)
                cur = None
            cur = [ph[0], ph[1], txt] if cur is None else [cur[0], ph[1], f"{cur[2]} {txt}"]
        if cur:
            cues.append(cur)
        for k, (s, e, txt) in enumerate(cues):
            nxt = cues[k + 1][0] if k + 1 < len(cues) else hi
            s, e = max(s, lo), min(e + 0.3, nxt, hi)   # short hold so quick lines stay readable
            # a stretched word timestamp must not keep a line on screen for 20 s
            e = min(e, s + (2.5 if len(txt) <= 4 else 6.0))
            letters = txt.replace(" ", "").replace("ๆ", "")
            if e - s < 0.2 or (len(letters) <= 1 and not letters.isdigit()):   # lone letters like "โ"
                continue
            parts = split_line(txt, max_chars)          # every line <= 42 characters
            span, done = e - s, 0
            for part in parts:                           # time shared by length
                ps = s + span * done / len(txt.replace(" ", "") or "x")
                done += len(part.replace(" ", ""))
                pe = s + span * min(1.0, done / len(txt.replace(" ", "") or "x"))
                n += 1
                if emphasis is not None:                 # second .srt: key words in [brackets]
                    from .excite import emphasize
                    part = emphasize(part, emphasis.get(c["pos"], []), max_emph)
                lines += [str(n), f"{srt_time(tl0 + ps - lo)} --> {srt_time(tl0 + pe - lo)}", part, ""]
    return "\n".join(lines), n


RESOLVE_COLOR = {c: "ResolveColor" + c.capitalize() for c in
                 ("red", "blue", "yellow", "purple", "green", "cyan", "cream", "pink", "fuchsia", "rose",
                  "lavender", "sky", "mint", "lemon", "sand", "cocoa")}
OLD_ROLE_COLOR = {"hook_cold_open": "red", "intro": "blue", "build": "yellow", "peak": "purple",
                  "resolution": "cyan", "outro": "cyan"}   # edit.json files made before beats had colours


def tc(frames: int, fps: Fraction) -> str:
    base = round(float(fps))            # non-drop-frame timecode
    s, f = divmod(frames, base)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}:{f:02d}"


EXTRA_COLOR = {"zoom": "ResolveColorPink", "sfx": "ResolveColorLemon", "music": "ResolveColorSky",
               "pacing": "ResolveColorRose"}


def extra_markers(plan: dict, pos: int, zmode: str = "both") -> list[tuple[str, float, str, str]]:
    """(kind, source time, name, note) of the Phase 5 markers inside clip `pos`."""
    out = []
    if zmode in ("markers", "both"):
        out += [("zoom", z["t"], f'ZOOM {round(z["scale"] * 100)}%', f'punch-in ({z["kind"]})')
                for z in plan.get("zooms", []) if z["pos"] == pos]
    out += [("sfx", x["t"], f'SFX: {x["name"]}', f'{x["reaction"]}' + ("" if x["file"] else " (no sound file yet)"))
            for x in plan.get("sfx", []) if x["pos"] == pos]
    out += [("music", x["t"], f'MUSIC: {x["mood"]}', x["title"]) for x in plan.get("music", []) if x["pos"] == pos]
    out += [("pacing", x["t"], "JUMP CUT?", f'{x["dur"]:.0f} s with no speech and no peak')
            for x in plan.get("pacing", []) if x["pos"] == pos]
    return out


def build_markers_edl(ep: str, edit: dict, fps: Fraction, plan: dict | None = None,
                      zmode: str = "both") -> tuple[str, int]:
    """Coloured timeline markers (one per scene + Phase 5 ZOOM / SFX / MUSIC / JUMP CUT), in the EDL form
    DaVinci Resolve reads with Timelines > Import > Timeline Markers from EDL."""
    rows = []
    for c in timeline(edit, fps):
        color = c.get("marker_color") or OLD_ROLE_COLOR.get(c.get("role", ""), "cream")
        name = f'{c["pos"]:02d} {c.get("beat") or c.get("role", "")} · {c.get("title_th", "")}'
        rows.append((c["tl_in"], 0, RESOLVE_COLOR.get(color, "ResolveColorCream"), name))
        lo = float(Fraction(c["src_in"]) / fps)
        for k, (kind, t, mname, note) in enumerate(extra_markers(plan or {}, c["pos"], zmode)):
            fr = c["tl_in"] + min(max(to_frames(t - lo, fps), 0), c["dur_f"] - 1)
            if fr == c["tl_in"]:
                fr += 1 + k                                    # do not sit on top of the scene marker
            rows.append((fr, 1, EXTRA_COLOR[kind], f"{mname} · {note}"))
    L = [f"TITLE: {ep} markers", "FCM: NON-DROP FRAME", ""]
    for n, (fr, _, color, name) in enumerate(sorted(rows), 1):
        a, b = tc(fr, fps), tc(fr + 1, fps)
        L += [f"{n:03d}  001      V     C        {a} {b} {a} {b}  ",
              f" |C:{color} |M:{name.replace('|', '/')} |D:1", ""]
    return "\n".join(L), len(rows)


def build_youtube_txt(edit: dict) -> str:
    from .select import chapter_times
    L = [edit.get("title_th", "")]
    if edit.get("thumbnail_idea_th"):
        L += ["", "ไอเดียภาพปก: " + edit["thumbnail_idea_th"]]
    ch = chapter_times(edit) if edit.get("chapters") else []
    if ch:
        L += ["", "Chapters:"] + [f'{c["t"]} {c["title_th"]}' for c in ch]
    return "\n".join(L) + "\n"


def export(ep: str, cfg: dict, force: bool = False) -> tuple[StepTimer, dict]:
    paths = cfg["paths"]
    work, out_dir, in_dir = paths["work"] / ep, paths["output"], paths["inbox"] / ep
    edit_p = work / "edit.json"
    if not edit_p.exists():
        raise FileNotFoundError(f"{edit_p} not found: run `proeditorx select {ep}` first")
    out_dir.mkdir(parents=True, exist_ok=True)
    fx, srt = out_dir / f"{ep}.fcpxml", out_dir / f"{ep}.srt"
    edl, yt = out_dir / f"{ep}_markers.edl", out_dir / f"{ep}_youtube.txt"
    timer = StepTimer()
    info = {"fcpxml": fx, "srt": srt, "markers": edl, "youtube": yt}
    outs = (fx, srt, edl, yt)
    if not force and all(p.exists() for p in outs) and min(p.stat().st_mtime for p in outs) >= \
            edit_p.stat().st_mtime:
        with timer.step("export") as st:
            st["note"] = "cached"
        return timer, info

    edit = _load(edit_p)
    from . import games
    gcol = games.load(cfg, games.episode_game(cfg, ep)).get("marker_colors") or {}
    for sg in edit["segments"]:                         # the game's marker colours win
        beat = "hook" if sg.get("role") == "hook_cold_open" else sg.get("beat")
        if beat in gcol:
            sg["marker_color"] = gcol[beat]
    probe_p = work / "probe.json"
    probe = _load(probe_p)
    files = probe["files"]
    media_paths = [in_dir / f["name"] for f in files]
    with timer.step("media") as st:
        missing = [p for p in media_paths if not p.exists()]
        if missing:
            raise FileNotFoundError(f"recording not found: {missing[0]} (the timeline links to inbox/{ep}/)")
        if any("w" not in f for f in files):     # probe.json from before Phase 3: add width/height
            for f, p in zip(files, media_paths):
                f.update({k: v for k, v in media.probe_file(p, cfg["tools"]["ffprobe"]).items() if k in ("w", "h")})
            probe_p.write_text(json.dumps(probe, ensure_ascii=False, indent=1), encoding="utf-8")
        fps = parse_fps(files[0].get("fps"))
        rates = {str(parse_fps(f.get("fps"))) for f in files}
        st["note"] = f"{len(files)} file(s), {files[0].get('w')}x{files[0].get('h')} @ {float(fps):.3f} fps"
        if len(rates) > 1:
            log.warning("files have different frame rates %s: timeline uses %s", rates, fps)

    with timer.step("excitement") as st:
        from . import excite
        signals, tsegs = excite.load_inputs(work)
        plan = excite.plan(edit, cfg, signals, tsegs, fps, paths["presets"])
        audio = {}
        for x in plan["sfx"] + plan["music"]:
            if x["file"] and x["file"] not in audio:
                try:
                    audio[x["file"]] = media.probe_file(Path(x["file"]), cfg["tools"]["ffprobe"])
                except RuntimeError as e:
                    log.warning("cannot read %s: %s", x["file"], e)
                    x["file"] = None
        summ = excite.summary(plan)
        (work / "excitement.json").write_text(json.dumps({"summary": summ, "plan": plan}, ensure_ascii=False,
                                                         indent=1), encoding="utf-8")
        info["excitement"] = summ
        on = [f for f, v in plan["enabled"].items() if v]
        st["note"] = (f"{summ['zooms']} zoom, {summ['sfx']} SFX ({summ['sfx_placed']} placed), "
                      f"{summ['music']} music, {len(summ['pacing'])} jump-cut hints" if on else "all off")
    zmode = cfg.get("excitement", {}).get("zoom", {}).get("mode", "both")

    version = str(cfg.get("export", {}).get("fcpxml_version", FCPXML_VERSION))
    other = next(v for v in FCPXML_VERSIONS if v != version)
    with timer.step("fcpxml") as st:
        fx.write_text(build_fcpxml(ep, edit, files, media_paths, fps, version, plan, audio, cfg), encoding="utf-8")
        alt = out_dir / f"{ep}_fcpxml{other}.fcpxml"     # same timeline, other version (if DaVinci refuses)
        alt.write_text(build_fcpxml(ep, edit, files, media_paths, fps, other, plan, audio, cfg), encoding="utf-8")
        info["fcpxml_alt"] = alt
        clips = timeline(edit, fps)
        total = sum(c["dur_f"] for c in clips) / fps
        st["note"] = f"{len(clips)} clips, {float(total) / 60:.1f} min"
        info.update(clips=len(clips), minutes=float(total) / 60)

    with timer.step("srt") as st:
        tr_p = work / "transcript.json"
        segs = _load(tr_p)["segs"] if tr_p.exists() else []
        from . import subtitles
        text, n = subtitles.build(edit, segs, fps, paths["presets"])
        srt.write_text(text, encoding="utf-8-sig")   # BOM: Resolve/Windows read Thai correctly
        st["note"] = f"{n} subtitles" + ("" if segs else " (no transcript)")
        info["subs"] = n
        emph = out_dir / f"{ep}_emphasis.srt"
        if plan["enabled"]["emphasis"]:
            text2, _ = subtitles.build(edit, segs, fps, paths["presets"], emphasis=plan["emphasis"],
                                       max_emph=int(cfg.get("excitement", {}).get("emphasis", {}).get("max_per_line", 2)))
            emph.write_text(text2, encoding="utf-8-sig")
            info["emphasis_srt"] = emph
            st["note"] += f", {text2.count('[')} emphasised words"
        else:
            emph.unlink(missing_ok=True)

    with timer.step("markers") as st:
        text, n = build_markers_edl(ep, edit, fps, plan, zmode)
        edl.write_text(text, encoding="utf-8")
        yt.write_text(build_youtube_txt(edit), encoding="utf-8-sig")
        st["note"] = f"{n} coloured markers, YouTube title + chapters"

    with timer.step("validate") as st:
        from .validate import validate_fcpxml
        rep = validate_fcpxml(fx, edit=edit, probe=probe, srt=srt)
        info["validate"] = rep
        st["note"] = "OK" if rep["ok"] else f"{len(rep['errors'])} problem(s): {rep['errors'][0]}"
        for e in rep["errors"]:
            log.warning("validate: %s", e)
    return timer, info


def _words_by_file(segs: list[dict]) -> dict[int, list[list]]:
    by_file: dict[int, list[list]] = {}
    for x in segs:
        ws = x.get("w") or [[x["ls"], x["le"], x["t"], 1.0]]
        by_file.setdefault(x["f"], []).extend(ws)
    for ws in by_file.values():
        ws.sort(key=lambda w: w[0])
    return by_file
