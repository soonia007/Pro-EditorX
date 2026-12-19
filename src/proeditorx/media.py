"""ffprobe + audio extraction. Video is never decoded or re-encoded."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

VIDEO_EXTS = {".mkv", ".mp4"}


def natural_key(p: Path) -> list:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]


def list_inputs(ep_dir: Path) -> list[Path]:
    files = [p for p in ep_dir.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS]
    return sorted(files, key=natural_key)


def run(cmd: list[str]) -> str:
    """Run a tool; stops it if the user cancels (monitor app)."""
    from . import runctl
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                          encoding="utf-8", errors="replace") as proc:
        while True:
            try:
                out, err = proc.communicate(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                if runctl.cancelled():
                    proc.kill()
                    proc.communicate()
                    runctl.check()
    if proc.returncode:
        raise RuntimeError(f"{Path(cmd[0]).name} failed ({proc.returncode}): {err.strip()[-800:]}")
    return out


def probe_file(path: Path, ffprobe: str = "ffprobe") -> dict:
    data = json.loads(run([ffprobe, "-v", "error", "-print_format", "json",
                           "-show_format", "-show_streams", str(path)]))
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = []
    for s in streams:
        if s.get("codec_type") == "audio":
            audio.append({"i": len(audio), "codec": s.get("codec_name"),
                          "ch": s.get("channels"), "rate": int(s.get("sample_rate") or 0),
                          "title": (s.get("tags") or {}).get("title", "")})
    dur = float(data.get("format", {}).get("duration") or 0)
    if not dur:
        dur = max((float(s.get("duration") or 0) for s in streams), default=0.0)
    fps = None
    if video:
        fps = video.get("r_frame_rate")
        if not fps or fps == "0/0":
            fps = video.get("avg_frame_rate")
    info = {"name": path.name, "dur": round(dur, 3), "fps": fps, "audio": audio}
    if video:
        info["w"], info["h"] = int(video.get("width") or 0), int(video.get("height") or 0)
    return info


def track_plan(info: dict, mic_track: int | None, partner_track: int | None) -> dict:
    """Decide which audio streams to read. Tracks are 1-based (OBS numbering)."""
    n = len(info["audio"])
    if n == 0:
        raise RuntimeError(f"{info['name']}: no audio streams")
    mic = (mic_track or 0) - 1
    partner = (partner_track or 0) - 1
    voice: dict[str, int] = {}
    if 0 <= mic < n:
        voice["mic"] = mic
    if 0 <= partner < n and partner != mic:
        voice["partner"] = partner
    if voice and n > 1:
        tracks: dict[str, int] = {}
        if 0 not in voice.values():
            tracks["game"] = 0
        tracks.update(voice)
        return {"mode": "obs", "tracks": tracks, "voice": list(voice),
                "game": "game" if "game" in tracks else None}
    return {"mode": "mixed", "tracks": {"main": 0}, "voice": ["main"], "game": "main"}


def extract_audio(src: Path, out_dir: Path, plan: dict, signal_rate: int,
                  ffmpeg: str = "ffmpeg") -> dict:
    """One ffmpeg pass per file: demux audio only (video stream not mapped, never decoded).

    Writes raw s16le mono: whisper.raw (16 kHz, voice tracks mixed) and
    <track>.raw (signal_rate) per track. audio.json is written last as a done-marker.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    marker = out_dir / "audio.json"
    marker.unlink(missing_ok=True)
    pcm = ["-vn", "-sn", "-dn", "-ac", "1", "-c:a", "pcm_s16le", "-f", "s16le"]
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src)]
    vidx = [plan["tracks"][v] for v in plan["voice"]]
    if len(vidx) > 1:
        ins = "".join(f"[0:a:{i}]" for i in vidx)
        cmd += ["-filter_complex", f"{ins}amix=inputs={len(vidx)}:duration=longest[w]", "-map", "[w]"]
    else:
        cmd += ["-map", f"0:a:{vidx[0]}"]
    cmd += pcm + ["-ar", "16000", str(out_dir / "whisper.raw")]
    files = {}
    for name, idx in plan["tracks"].items():
        cmd += ["-map", f"0:a:{idx}"] + pcm + ["-ar", str(signal_rate), str(out_dir / f"{name}.raw")]
        files[name] = f"{name}.raw"
    run(cmd)
    meta = {"src": src.name, "mode": plan["mode"], "rate": signal_rate, "files": files,
            "voice": plan["voice"], "game": plan["game"], "whisper": "whisper.raw"}
    marker.write_text(json.dumps(meta), encoding="utf-8")
    return meta
