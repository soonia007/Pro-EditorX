import json
import subprocess

import numpy as np

from proeditorx import candidates as cand
from proeditorx import media
from proeditorx.analyze import analyze
from proeditorx.config import DEFAULTS

from .conftest import make_clip


def run_once(cfg, project):
    timer = analyze("ep01", cfg, transcript=False)
    work = project / "work/ep01"
    return timer, work


def test_probe(cfg, project):
    _, work = run_once(cfg, project)
    probe = json.loads((work / "probe.json").read_text())
    assert [f["name"] for f in probe["files"]] == ["part1.mkv", "part2.mkv"]
    for f in probe["files"]:
        assert abs(f["dur"] - 60) < 1
        assert f["fps"] == "10/1"
        assert len(f["audio"]) == 3
    assert abs(probe["files"][1]["off"] - probe["files"][0]["dur"]) < 0.01


def test_signals(cfg, project):
    _, work = run_once(cfg, project)
    sig = json.loads((work / "signals.json").read_text())["files"]
    assert set(sig[0]["db"]) == {"game", "mic", "partner"}
    bursts = [round(f["off"]) + b for f in sig for b in f["bu"]]
    for t in (70, 80, 100):
        assert any(abs(b - t) <= 1 for b in bursts), (t, bursts)
    assert not any(35 <= b <= 55 for b in bursts)
    sil = sig[0]["sil"]
    assert any(s <= 32 and e >= 58 for s, e in sil), sil


def test_candidates(cfg, project):
    _, work = run_once(cfg, project)
    raw = (work / "candidates.json").read_text(encoding="utf-8")
    assert "\n" not in raw and ": " not in raw  # compact
    data = json.loads(raw)
    c = data["c"]
    assert c, data
    for x in c:
        assert set(x) == {"id", "s", "e", "f", "score", "why", "txt"}
        assert 0 <= x["score"] <= 1
        assert not (x["s"] >= 32 and x["e"] <= 58), x  # nothing inside the silence
    kept = sum(x["e"] - x["s"] for x in c) / data["dur"]
    assert 0.2 <= kept <= 0.45, kept
    top = max(c, key=lambda x: x["score"])
    assert any(top["s"] <= t <= top["e"] for t in (70, 80, 100)), top
    assert any(w.startswith("burst") for w in top["why"])


def test_resumable(cfg, project):
    run_once(cfg, project)
    timer, _ = run_once(cfg, project)
    notes = {n: note for n, _, note in timer.rows}
    assert notes["probe"] == "cached"
    assert notes["audio"].startswith("extracted 0")
    assert notes["signals"] == "cached" and notes["candidates"] == "cached"
    assert "total" in timer.table()


def test_fallback_single_track(tmp_path):
    src = tmp_path / "one.mp4"
    make_clip(src, 0, 5, ["0.1*sin(2*PI*440*t)"])
    info = media.probe_file(src)
    plan = media.track_plan(info, 2, 3)
    assert plan["mode"] == "mixed" and plan["tracks"] == {"main": 0}
    meta = media.extract_audio(src, tmp_path / "a", plan, 8000)
    raw = np.fromfile(tmp_path / "a" / meta["files"]["main"], dtype="<i2")
    assert abs(len(raw) / 8000 - 5) < 0.2
    w = np.fromfile(tmp_path / "a/whisper.raw", dtype="<i2")
    assert abs(len(w) / 16000 - 5) < 0.2


def test_no_video_reencode_command(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(media, "run", lambda cmd: seen.setdefault("cmd", cmd) and "")
    (tmp_path / "x").mkdir()
    plan = {"mode": "obs", "tracks": {"game": 0, "mic": 1, "partner": 2},
            "voice": ["mic", "partner"], "game": "game"}
    media.extract_audio(tmp_path / "in.mkv", tmp_path / "x", plan, 8000)
    cmd = seen["cmd"]
    assert "0:v" not in cmd and "-c:v" not in cmd
    assert cmd.count("-vn") == 4  # whisper mix + 3 tracks


def test_keyword_bonus():
    n = 60
    sig = {"n": n, "pk": [], "bu": [], "gp": [], "sil": [], "sp": [1.0] * n}
    segs = [{"f": 0, "ls": 2, "le": 8, "t": "เล่นต่อ"}, {"f": 0, "ls": 32, "le": 38, "t": "เฮ้ย ตายแล้ว"}]
    a = dict(DEFAULTS["analyze"], seg_min_sec=30, seg_max_sec=30, keep_target=1.0, keep_ratio=[0, 1])
    res = cand.build("t", [{"off": 0, "dur": 60}], [sig], segs, ["เฮ้ย", "ตายแล้ว"], a)
    a_, b_ = res["c"]
    assert b_["score"] > a_["score"] + 0.3
    assert "kw:เฮ้ย" in b_["why"]


def test_natural_sort(tmp_path):
    for n in ("ep_10.mkv", "ep_2.mkv", "ep_1.MP4", "notes.txt"):
        (tmp_path / n).write_bytes(b"")
    assert [p.name for p in media.list_inputs(tmp_path)] == ["ep_1.MP4", "ep_2.mkv", "ep_10.mkv"]


def test_cli_analyze(project):
    r = subprocess.run(["proeditorx", "--config", str(project / "config.yaml"),
                        "analyze", "ep01", "--no-transcript"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "candidates" in r.stdout and "total" in r.stdout
