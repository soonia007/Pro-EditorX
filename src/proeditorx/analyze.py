"""Phase 1: inbox/<ep>/ -> work/<ep>/{probe,transcript,signals,candidates}.json"""
from __future__ import annotations

import json
import logging
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import candidates as cand
from . import media
from .signals import file_signals, speech_fraction
from .timing import StepTimer

log = logging.getLogger("proeditorx")


def _dump(path: Path, obj, compact: bool = True) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    kw = {"separators": (",", ":")} if compact else {"indent": 1}
    tmp.write_text(json.dumps(obj, ensure_ascii=False, **kw), encoding="utf-8")
    tmp.replace(path)


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _fresh(out: Path, *inputs: Path) -> bool:
    """Output exists and is newer than every existing input."""
    if not out.exists():
        return False
    t = out.stat().st_mtime
    return all(t >= p.stat().st_mtime for p in inputs if p.exists())


def analyze(ep: str, cfg: dict, force: bool = False, transcript: bool = True,
            transcriber=None) -> StepTimer:
    paths, a = cfg["paths"], cfg["analyze"]
    ffmpeg, ffprobe = cfg["tools"]["ffmpeg"], cfg["tools"]["ffprobe"]
    in_dir = paths["inbox"] / ep
    if not in_dir.is_dir():
        raise FileNotFoundError(f"episode folder not found: {in_dir}")
    inputs = media.list_inputs(in_dir)
    if not inputs:
        raise FileNotFoundError(f"no .mkv/.mp4 files in {in_dir}")
    work = paths["work"] / ep
    work.mkdir(parents=True, exist_ok=True)
    timer = StepTimer()

    # 1. probe
    probe_p = work / "probe.json"
    with timer.step("probe") as st:
        names = [p.name for p in inputs]
        if not force and probe_p.exists() and [f["name"] for f in _load(probe_p)["files"]] == names:
            st["note"] = "cached"
            probe = _load(probe_p)
        else:
            infos, off = [], 0.0
            for p in inputs:
                info = media.probe_file(p, ffprobe)
                info["off"] = round(off, 3)
                off += info["dur"]
                infos.append(info)
            probe = {"ep": ep, "dur": round(off, 3), "files": infos}
            _dump(probe_p, probe, compact=False)
            st["note"] = f"{len(infos)} file(s), {probe['dur'] / 3600:.2f} h"
    files = probe["files"]

    # 2. audio (parallel per file)
    audio_dirs = [work / "audio" / str(i) for i in range(len(files))]
    with timer.step("audio") as st:
        todo = [i for i, d in enumerate(audio_dirs) if force or not (d / "audio.json").exists()]

        def job(i: int) -> dict:
            plan = media.track_plan(files[i], cfg["mic_track"], cfg["partner_track"])
            return media.extract_audio(inputs[i], audio_dirs[i], plan, int(a["signal_rate"]), ffmpeg)

        if todo:
            with ThreadPoolExecutor(max_workers=max(1, int(a["parallel_files"]))) as ex:
                list(ex.map(job, todo))
        metas = [_load(d / "audio.json") for d in audio_dirs]
        st["note"] = (f"extracted {len(todo)}, cached {len(files) - len(todo)}; "
                      f"mode {'/'.join(sorted({m['mode'] for m in metas}))}")

    # 3. transcript (per-file cache, then merged with global time)
    tr_p = work / "transcript.json"
    with timer.step("transcript") as st:
        if not transcript:
            st["note"] = "skipped (--no-transcript)" + (", using existing" if tr_p.exists() else "")
        elif not force and tr_p.exists() and all((work / f"transcript.{i}.v2.json").exists() for i in range(len(files))):
            st["note"] = "cached"
        else:
            done = 0
            for i, f in enumerate(files):
                part = work / f"transcript.{i}.v2.json"
                if not force and part.exists():
                    continue
                if transcriber is None:
                    from .transcribe import Transcriber
                    transcriber = Transcriber(cfg["whisper_model"], cfg["language"], cfg["device"],
                                              cfg["compute_type"], int(cfg["whisper_batch_size"]),
                                              cfg.get("mlx_repo"))
                from .transcribe import load_raw16k
                segs = transcriber.transcribe(load_raw16k(audio_dirs[i] / metas[i]["whisper"]))
                _dump(part, [[round(s, 2), round(e, 2), t] for s, e, t in segs])
                done += 1
            merged = []
            for i, f in enumerate(files):
                for s, e, t in _load(work / f"transcript.{i}.v2.json"):
                    if t:
                        merged.append({"s": round(f["off"] + s, 2), "e": round(f["off"] + e, 2),
                                       "f": i, "ls": s, "le": e, "t": t})
            dev = getattr(transcriber, "device", "?")
            _dump(tr_p, {"model": cfg["whisper_model"], "lang": cfg["language"], "device": dev,
                         "segs": merged})
            st["note"] = f"{len(merged)} segments, {done} file(s) transcribed on {dev}"
    segs = _load(tr_p)["segs"] if tr_p.exists() else []

    # 4. signals
    sig_p = work / "signals.json"
    with timer.step("signals") as st:
        deps = [d / "audio.json" for d in audio_dirs] + [tr_p]
        if not force and _fresh(sig_p, *deps):
            st["note"] = "cached"
        else:
            out = []
            for i, f in enumerate(files):
                n = int(math.ceil(f["dur"]))
                speech = None
                if tr_p.exists():
                    speech = speech_fraction([(x["ls"], x["le"]) for x in segs if x["f"] == i], n)
                sg = file_signals(audio_dirs[i], metas[i], n, a, speech)
                out.append({"f": i, "off": f["off"], "dur": f["dur"], **sg})
            _dump(sig_p, {"bin": 1, "files": out})
            st["note"] = (f"peaks {sum(len(x['pk']) for x in out)}, bursts {sum(len(x['bu']) for x in out)}, "
                          f"silences {sum(len(x['sil']) for x in out)}")
    sig = _load(sig_p)["files"]

    # 5. candidates
    cand_p = work / "candidates.json"
    kw_p = paths["presets"] / a["keywords_file"]
    with timer.step("candidates") as st:
        if not force and _fresh(cand_p, sig_p, tr_p, kw_p):
            st["note"] = "cached"
        else:
            res = cand.build(ep, [{"off": f["off"], "dur": f["dur"]} for f in files], sig, segs,
                             cand.load_keywords(kw_p), a)
            _dump(cand_p, res)
            st["note"] = (f"{len(res['c'])} kept = {res['keep'] * 100:.0f}% of runtime, "
                          f"{cand_p.stat().st_size / 1024:.0f} KB")
    return timer
