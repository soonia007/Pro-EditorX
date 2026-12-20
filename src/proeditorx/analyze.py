"""Phase 1: inbox/<ep>/ -> work/<ep>/{probe,transcript,signals,candidates}.json"""
from __future__ import annotations

import json
import logging
import math
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import candidates as cand
from . import media
from .signals import file_signals, speech_fraction
from .textclean import TEXT_VERSION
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

    # 3. transcript (per-file cache keyed by model, then merged with global time)
    tr_p = work / "transcript.json"
    tag = re.sub(r"[^A-Za-z0-9.-]+", "_", cfg["whisper_model"])
    parts = [work / f"transcript.{i}.{tag}.v4.json" for i in range(len(files))]
    thai = cfg.get("thai_text_model") or None
    if thai and not Path(thai).exists():
        p_rel = cfg["_root"] / thai
        thai = str(p_rel) if p_rel.exists() else thai
    ttag = re.sub(r"[^A-Za-z0-9.-]+", "_", Path(thai).name) if thai else ""
    tparts = [work / f"transcript.{i}.{tag}.th_{ttag}.json" for i in range(len(files))] if thai else []
    with timer.step("transcript") as st:
        if not transcript:
            st["note"] = "skipped (--no-transcript)" + (", using existing" if tr_p.exists() else "")
        elif (not force and _fresh(tr_p, *parts, *tparts) and all(p.exists() for p in parts + tparts)
              and _load(tr_p).get("v") == TEXT_VERSION and _load(tr_p).get("text_model", "") == ttag):
            st["note"] = "cached"
        else:
            done = 0
            for i, part in enumerate(parts):
                if not force and part.exists():
                    continue
                if transcriber is None:
                    from .transcribe import Transcriber
                    transcriber = Transcriber.from_config(cfg)
                from .transcribe import load_raw16k
                _dump(part, transcriber.transcribe(load_raw16k(audio_dirs[i] / metas[i]["whisper"])))
                done += 1
            refined = 0
            if thai and any(force or not p.exists() for p in tparts):     # Thai text pass (second model)
                from .refine import refine_file
                from .transcribe import Transcriber, load_raw16k
                if hasattr(transcriber, "close"):
                    transcriber.close()                                      # free GPU memory first
                tcfg = dict(cfg, whisper_model=thai)
                thai_tr = Transcriber.from_config(tcfg)
                if thai_tr.device == "mlx":
                    thai_tr.device, thai_tr.compute_type = "cpu", "int8"     # CTranslate2 model: no mlx
                log.info("Thai text pass with %s", thai)
                for i, tp in enumerate(tparts):
                    if not force and tp.exists():
                        continue
                    _dump(tp, refine_file(thai_tr, load_raw16k(audio_dirs[i] / metas[i]["whisper"]), _load(parts[i]),
                                          cfg["transcript_filter"]))
                    refined += 1
                thai_tr.close()
            from .textclean import clean_segment
            merged, dropped = [], 0
            for i, (f, part) in enumerate(zip(files, parts)):
                for raw in _load(part):
                    x = clean_segment(raw, cfg["transcript_filter"])
                    if x is None:
                        dropped += 1
                    else:
                        seg = {"s": round(f["off"] + x["s"], 2), "e": round(f["off"] + x["e"], 2),
                               "f": i, "ls": x["s"], "le": x["e"], "t": x["t"]}
                        if x.get("w"):
                            seg["w"] = x["w"]
                        merged.append(seg)
            n_win = 0
            if thai:                                         # Thai model text replaces large-v3 text
                from .refine import apply
                out = []
                for i, f in enumerate(files):
                    mine = [x for x in merged if x["f"] == i]
                    mine, used = apply(mine, _load(tparts[i]))
                    n_win += used
                    for x in mine:
                        x["s"], x["e"] = round(f["off"] + x["ls"], 2), round(f["off"] + x["le"], 2)
                    out += mine
                merged = out
            dev = getattr(transcriber, "device", "cached")
            _dump(tr_p, {"v": TEXT_VERSION, "model": cfg["whisper_model"], "lang": cfg["language"], "device": dev,
                         "text_model": ttag, "segs": merged})
            nw = sum(len(x.get("w", [])) for x in merged)
            st["note"] = (f"{len(merged)} segments ({dropped} dropped as noise), {nw} words, "
                          f"{done} file(s) transcribed on {dev}"
                          + (f", Thai text model on {n_win} windows ({refined} file(s) new)" if thai else ""))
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
                    spans = []
                    for x in segs:
                        if x["f"] == i:  # word spans are far tighter than segment spans
                            spans += [(w[0], w[1]) for w in x["w"]] if x.get("w") else [(x["ls"], x["le"])]
                    speech = speech_fraction(spans, n)
                sg = file_signals(audio_dirs[i], metas[i], n, a, speech)
                out.append({"f": i, "off": f["off"], "dur": f["dur"], **sg})
            _dump(sig_p, {"bin": 1, "files": out})
            st["note"] = (f"peaks {sum(len(x['pk']) for x in out)}, bursts {sum(len(x['bu']) for x in out)}, "
                          f"silences {sum(len(x['sil']) for x in out)}")
    sig = _load(sig_p)["files"]

    # 5. candidates
    cand_p = work / "candidates.json"
    kw_p = paths["presets"] / a["keywords_file"]
    from . import games
    game_id = games.episode_game(cfg, ep)
    game = games.load(cfg, game_id)
    game_deps = [p for p in (games.games_dir(cfg) / f"{game_id}.yaml" if game_id else None,
                             games.meta_path(cfg, ep)) if p is not None and p.exists()]
    with timer.step("candidates") as st:
        if not force and _fresh(cand_p, sig_p, tr_p, kw_p, *game_deps) and _load(cand_p).get("v") == TEXT_VERSION \
                and _load(cand_p).get("game", "") == (game_id or ""):
            st["note"] = "cached"
        else:
            kws = cand.load_keywords(kw_p) + [k for k in game.get("keywords", []) if k]
            res = cand.build(ep, [{"off": f["off"], "dur": f["dur"]} for f in files], sig, segs,
                             list(dict.fromkeys(kws)), a)
            res["game"] = game_id or ""
            _dump(cand_p, res)
            st["note"] = (f"{len(res['c'])} kept = {res['keep'] * 100:.0f}% of runtime, "
                          f"{cand_p.stat().st_size / 1024:.0f} KB")
    return timer
