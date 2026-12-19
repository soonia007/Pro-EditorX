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


class FakeTranscriber:
    device = "fake"

    def __init__(self):
        self.calls = 0

    def transcribe(self, audio):
        self.calls += 1
        # every file: calm talk at 2-8 s, an excited keyword line at 12-16 s
        return [
            {"s": 2.0, "e": 8.0, "t": "เดินไปทางนี้", "w": [[2.0, 3.0, "เดิน"], [3.0, 8.0, "ไปทางนี้"]]},
            {"s": 12.0, "e": 16.0, "t": "เฮ้ย ระวัง", "w": [[12.0, 13.0, "เฮ้ย"], [13.5, 16.0, "ระวัง"]]},
        ]


def test_transcript_words_and_keywords(project, tmp_path):
    import shutil

    from proeditorx.config import load_config
    root = tmp_path / "p"
    shutil.copytree(project, root, ignore=shutil.ignore_patterns("work"))
    (root / "work").mkdir()
    cfg = load_config(root / "config.yaml")
    fake = FakeTranscriber()
    timer = analyze("ep01", cfg, transcript=True, transcriber=fake)
    assert fake.calls == 2
    tr = json.loads((root / "work/ep01/transcript.json").read_text(encoding="utf-8"))
    off1 = json.loads((root / "work/ep01/probe.json").read_text())["files"][1]["off"]
    assert len(tr["segs"]) == 4 and tr["segs"][2]["f"] == 1
    assert abs(tr["segs"][2]["s"] - (off1 + 2.0)) < 0.01
    assert tr["segs"][0]["w"][0] == [2.0, 3.0, "เดิน"]
    cands = json.loads((root / "work/ep01/candidates.json").read_text(encoding="utf-8"))["c"]
    assert any("kw:เฮ้ย" in c["why"] and "เฮ้ย" in c["txt"] for c in cands)
    # second run: everything cached, whisper not called again
    timer = analyze("ep01", cfg, transcript=True, transcriber=fake)
    assert fake.calls == 2
    assert dict((n, note) for n, _, note in timer.rows)["transcript"] == "cached"


def test_oom_halves_batch(monkeypatch):
    from proeditorx.transcribe import Transcriber
    t = Transcriber("large-v3", "th", device="cpu", batch_size=8)
    tried = []

    def fake_run(audio, bs):
        tried.append(bs)
        if bs > 2:
            raise RuntimeError("CUDA failed with error out of memory")
        return [{"s": 0, "e": 1, "t": "ok"}]

    monkeypatch.setattr(t, "_load", lambda: None)
    monkeypatch.setattr(t, "_run", fake_run)
    assert t.transcribe(np.zeros(16000, np.float32))[0]["t"] == "ok"
    assert tried == [8, 4, 2]


def test_thai_text_pass(project, tmp_path, monkeypatch):
    """thai_text_model set: windows re-read by the Thai model; its text replaces large-v3's, times stay."""
    import shutil

    import proeditorx.transcribe as tmod
    from proeditorx.config import load_config
    root = tmp_path / "p"
    shutil.copytree(project, root, ignore=shutil.ignore_patterns("work"))
    (root / "work").mkdir()
    (root / "models/whisper-th-test").mkdir(parents=True)
    cfg = load_config(root / "config.yaml")
    cfg["thai_text_model"] = "models/whisper-th-test"

    class FakeThai:
        device, compute_type, calls = "fake", "x", 0

        def text_only(self, audio):
            FakeThai.calls += 1
            return "เดินไปทางนี้นะเพื่อน" if len(audio) > 16000 * 5 else "เฮ้ยระวังข้างหลัง"

        def close(self):
            pass
    made = []
    monkeypatch.setattr(tmod.Transcriber, "from_config", classmethod(lambda cls, c: made.append(c["whisper_model"]) or FakeThai()))
    timer = analyze("ep01", cfg, transcript=True, transcriber=FakeTranscriber())
    assert made and made[0].endswith("whisper-th-test")             # the Thai model is a second model
    assert FakeThai.calls == 4                                          # 2 windows x 2 files
    tr = json.loads((root / "work/ep01/transcript.json").read_text(encoding="utf-8"))
    assert tr["text_model"] == "whisper-th-test"
    texts = [x["t"] for x in tr["segs"]]
    assert texts == ["เดินไปทางนี้นะเพื่อน", "เฮ้ยระวังข้างหลัง"] * 2
    first = tr["segs"][0]
    assert first["rt"] and first["ls"] == 2.0 and first["le"] == 8.0 and first["w"][0][0] == 2.0   # timing kept
    cands = json.loads((root / "work/ep01/candidates.json").read_text(encoding="utf-8"))["c"]
    assert any("ระวังข้างหลัง" in c["txt"] for c in cands)            # Claude reads the better text too
    notes = {n: note for n, _, note in timer.rows}
    assert "Thai text model on 4 windows" in notes["transcript"]
    FakeThai.calls = 0                                                  # second run: all cached
    timer = analyze("ep01", cfg, transcript=True, transcriber=FakeTranscriber())
    assert FakeThai.calls == 0 and dict((n, note) for n, _, note in timer.rows)["transcript"] == "cached"
