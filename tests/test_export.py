"""Phase 3 export: edit.json -> .fcpxml + .srt (frame-exact, no re-encode)."""
import json
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from fractions import Fraction

import pytest
import yaml

from .conftest import GAME, MIC, PARTNER, make_clip
from proeditorx import export as ex
from proeditorx.analyze import analyze
from proeditorx.config import load_config

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def T(v: str) -> Fraction:
    assert v.endswith("s"), v
    return Fraction(v[:-1])


@pytest.fixture()
def proj(tmp_path):
    for d in ("inbox/ep02", "work", "output", "presets", "prompts"):
        (tmp_path / d).mkdir(parents=True)
    make_clip(tmp_path / "inbox/ep02/a 1.mkv", 0, 20, [GAME, MIC, PARTNER])   # space in name
    make_clip(tmp_path / "inbox/ep02/a 2.mkv", 20, 20, [GAME, MIC, PARTNER])
    (tmp_path / "presets/keywords_th.txt").write_text("เฮ้ย\n", encoding="utf-8")
    (tmp_path / "config.yaml").write_text(yaml.safe_dump({"analyze": {"seg_min_sec": 5, "seg_max_sec": 10}}))
    cfg = load_config(tmp_path / "config.yaml")
    analyze("ep02", cfg, transcript=False)
    work = tmp_path / "work/ep02"
    edit = {"ep": "ep02", "target": [0.1, 1], "total_sec": 0, "title_th": "ทดสอบ & <ตอน>", "summary_th": "",
            "files": [], "warnings": [], "segments": [
                {"i": 1, "f": 1, "s": 25.03, "e": 28.0, "ls": 5.03, "le": 8.0, "role": "hook_cold_open",
                 "beat": "hook", "title_th": "ฉากเด็ด", "reason": "best"},
                {"i": 2, "f": 0, "s": 2.0, "e": 9.46, "ls": 2.0, "le": 9.46, "role": "intro",
                 "beat": "setup", "title_th": "เริ่ม", "reason": "intro"},
                {"i": 3, "f": 1, "s": 21.0, "e": 30.0, "ls": 1.0, "le": 10.0, "role": "peak",
                 "beat": "win", "title_th": "ชนะ", "reason": "peak"}]}
    (work / "edit.json").write_text(json.dumps(edit, ensure_ascii=False))
    # words (local seconds per file); Thai sub-word pieces, one starts with a vowel mark
    segs = [{"s": 3.0, "e": 5.0, "f": 0, "ls": 3.0, "le": 5.0, "t": "สวัสดีครับ",
             "w": [[3.0, 3.4, " สวั", 0.9], [3.4, 3.8, "สดี", 0.9], [3.9, 4.6, " ครับ", 0.9]]},
            {"s": 26.0, "e": 27.5, "f": 1, "ls": 6.0, "le": 7.5, "t": "เฮ้ยยย",
             "w": [[6.0, 6.5, " เฮ", 0.9], [6.5, 7.5, "้ยยย", 0.9]]}]
    (work / "transcript.json").write_text(json.dumps({"v": 2, "segs": segs}, ensure_ascii=False))
    return tmp_path, cfg


def test_fcpxml(proj):
    root, cfg = proj
    timer, info = ex.export("ep02", cfg)
    fx = (root / "output/ep02.fcpxml").read_text(encoding="utf-8")
    tree = ET.fromstring(fx)
    assert tree.tag == "fcpxml" and tree.get("version") == ex.FCPXML_VERSION
    fmt = tree.find("resources/format")
    assert fmt.get("frameDuration") == "1/10s" and fmt.get("width") == "160" and fmt.get("height") == "90"
    assets = tree.findall("resources/asset")
    assert len(assets) == 2
    src = assets[0].find("media-rep").get("src")
    assert src.startswith("file:///") and src.endswith("a%201.mkv")
    assert assets[0].get("audioSources") == "3"
    clips = tree.findall(".//spine/asset-clip")
    assert [c.get("ref") for c in clips] == ["a1", "a0", "a1"]
    at = Fraction(0)
    for c in clips:   # contiguous, every time on a frame boundary
        assert T(c.get("offset")) == at
        for k in ("offset", "start", "duration"):
            assert (T(c.get(k)) * 10).denominator == 1
        at += T(c.get("duration"))
        m = c.find("marker")                     # name = beat + title, note = note_th (colours: EDL)
        assert m is not None and m.get("start") == c.get("start") and m.get("note")
    seq = tree.find(".//sequence")
    assert T(seq.get("duration")) == at
    assert T(clips[0].get("start")) == Fraction(5)        # 5.03 s snapped to frame 50
    assert T(clips[1].get("duration")) == Fraction(75, 10)  # 9.46 -> frame 95; 95-20 = 75 frames
    assert tree.find(".//project").get("name") == "ep02_cut"
    assert info["clips"] == 3


def test_srt(proj):
    root, cfg = proj
    ex.export("ep02", cfg)
    raw = (root / "output/ep02.srt").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")                 # UTF-8 BOM for Windows/Resolve
    text = raw.decode("utf-8-sig")
    blocks = [b.split("\n") for b in text.strip().split("\n\n")]
    assert [b[2] for b in blocks] == ["เฮ้ยยย", "สวัสดีครับ", "เฮ้ยยย"]   # hook, intro, peak; no space inside
    def secs(t):
        h, m, rest = t.split(":")
        s, ms = rest.split(",")
        return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000
    times = [tuple(map(secs, b[1].split(" --> "))) for b in blocks]
    # hook clip = source 5.0-8.0 on timeline 0-3: words at 6.0 -> 1.0 s
    assert times[0][0] == pytest.approx(1.0)
    # intro starts on the timeline at 3.0, source in 2.0: word at 3.0 -> 4.0 s
    assert times[1][0] == pytest.approx(4.0)
    # peak: timeline 3.0 + 7.5 = 10.5, source in 1.0: word at 6.0 -> 15.5 s
    assert times[2][0] == pytest.approx(15.5)
    assert all(s < e for s, e in times) and all(a[1] <= b[0] for a, b in zip(times, times[1:]))


def test_resumable_and_old_probe(proj):
    root, cfg = proj
    probe_p = root / "work/ep02/probe.json"
    probe = json.loads(probe_p.read_text())
    for f in probe["files"]:
        f.pop("w", None), f.pop("h", None)                  # probe.json written before Phase 3
    probe_p.write_text(json.dumps(probe))
    ex.export("ep02", cfg)
    assert json.loads(probe_p.read_text())["files"][0]["w"] == 160
    timer, _ = ex.export("ep02", cfg)
    assert timer.rows[0][2] == "cached"


def test_missing_media(proj):
    root, cfg = proj
    (root / "inbox/ep02/a 2.mkv").unlink()
    with pytest.raises(FileNotFoundError, match="a 2.mkv"):
        ex.export("ep02", cfg)


def test_cli_export(proj):
    root, cfg = proj
    r = subprocess.run(["proeditorx", "--config", str(root / "config.yaml"), "export", "ep02"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "ep02.fcpxml" in r.stdout and "Import > Timeline" in r.stdout


def test_parse_fps():
    assert ex.parse_fps("60/1") == 60
    assert ex.parse_fps("2997/100") == Fraction(30000, 1001) or ex.parse_fps("2997/100") == Fraction(2997, 100)
    assert ex.parse_fps("1000/1") == 60 and ex.parse_fps(None) == 60 and ex.parse_fps("0/0") == 60
    assert ex.rt(3, Fraction(30000, 1001)) == "1001/10000s" and ex.rt(120, Fraction(60)) == "2s"
    assert ex.srt_time(3661.2345) == "01:01:01,234" or ex.srt_time(3661.2345) == "01:01:01,235"


def test_srt_scene_starts_mid_word(proj):
    """Export must not crash when a scene begins on a Thai vowel/tone-mark piece."""
    root, cfg = proj
    edit_p = root / "work/ep02/edit.json"
    edit = json.loads(edit_p.read_text())
    edit["segments"] = [dict(edit["segments"][0], s=26.5, ls=6.5, e=28.0, le=8.0)]   # starts at "้ยยย"
    edit_p.write_text(json.dumps(edit, ensure_ascii=False))
    ex.export("ep02", cfg, force=True)
    assert "ยยย" in (root / "output/ep02.srt").read_text(encoding="utf-8-sig")


def test_srt_thai_lines(proj):
    """No line splits a word at a short pause, long timestamps are capped, lone letters dropped."""
    root, cfg = proj
    work = root / "work/ep02"
    edit = json.loads((work / "edit.json").read_text())
    edit["segments"] = [dict(edit["segments"][1], s=0.0, ls=0.0, e=19.0, le=19.0)]   # file 0, 0-19 s
    (work / "edit.json").write_text(json.dumps(edit, ensure_ascii=False))
    segs = [{"s": 0, "e": 19, "f": 0, "ls": 0, "le": 19, "t": "",
             "w": [[1.0, 1.3, " เดี๋", 0.9], [2.0, 2.3, "ยว", 0.9],          # 0.7 s pause inside "เดี๋ยว"
                   [4.0, 4.2, " โ", 0.9], [5.0, 5.3, "อเค", 0.9],             # leading vowel + rest
                   [7.0, 17.0, " ผ่างมาแล้ว", 0.9],                            # 10 s word timestamp
                   [18.0, 18.2, " ห", 0.9]]}]                                  # lone letter
    (work / "transcript.json").write_text(json.dumps({"v": 2, "segs": segs}, ensure_ascii=False))
    ex.export("ep02", cfg, force=True)
    blocks = (root / "output/ep02.srt").read_text(encoding="utf-8-sig").strip().split("\n\n")
    texts = [b.split("\n")[2] for b in blocks]
    assert texts == ["เดี๋ยว", "โอเค", "ผ่างมาแล้ว"]
    s, e = blocks[2].split("\n")[1].split(" --> ")
    to = lambda t: int(t[6:8]) + int(t[9:12]) / 1000 + 60 * int(t[3:5])
    assert to(e) - to(s) <= 6.0


def test_markers_edl_and_youtube(proj):
    root, cfg = proj
    edit_p = root / "work/ep02/edit.json"
    edit = json.loads(edit_p.read_text())
    edit["segments"][0].update(beat="hook", marker_color="red")
    edit["segments"][1].update(beat="goal", marker_color="blue")
    edit["segments"][2].update(beat="peak", marker_color="purple")
    edit["thumbnail_idea_th"] = "หน้าตกใจ"
    edit["chapters"] = [{"i": 1, "title_th": "Cold open"}, {"i": 3, "title_th": "ชนะ"}]
    edit_p.write_text(json.dumps(edit, ensure_ascii=False))
    _, info = ex.export("ep02", cfg, force=True)
    edl = info["markers"].read_text(encoding="utf-8").splitlines()
    assert edl[0].startswith("TITLE:") and edl[1] == "FCM: NON-DROP FRAME"
    events = [x for x in edl if x[:3].isdigit()]
    notes = [x for x in edl if x.startswith(" |C:") and not any(c in x for c in ("Sky", "Pink", "Lemon", "Rose"))]
    events = [e for e, n in zip(events, [x for x in edl if x.startswith(" |C:")])
              if not any(c in n for c in ("Sky", "Pink", "Lemon", "Rose"))]
    assert [n.split()[0] for n in notes] == ["|C:ResolveColorRed", "|C:ResolveColorBlue", "|C:ResolveColorPurple"]
    assert events[1].split()[4] == "00:00:03:00"           # scene 2 starts at 3 s on the timeline (10 fps)
    assert "|D:1" in notes[0] and "|M:01 hook" in notes[0]
    yt = info["youtube"].read_text(encoding="utf-8-sig")
    assert "หน้าตกใจ" in yt and "00:00 Cold open" in yt and "00:10 ชนะ" in yt   # scene 3 at 3 + 7.5 = 10.5 s


def test_both_versions_and_validate(proj):
    root, cfg = proj
    _, info = ex.export("ep02", cfg, force=True)
    main = ET.parse(info["fcpxml"]).getroot()
    alt = ET.parse(info["fcpxml_alt"]).getroot()
    assert main.get("version") == "1.10" and alt.get("version") == "1.9"
    assert info["fcpxml_alt"].name == "ep02_fcpxml1.9.fcpxml"
    assert info["validate"]["ok"], info["validate"]
    from proeditorx.validate import validate
    rep = validate("ep02", cfg)
    assert rep["ok"] and rep["clips"] == 3 and any("no gaps" in n for n in rep["notes"])
    r = subprocess.run(["proeditorx", "--config", str(root / "config.yaml"), "validate", "ep02"],
                       capture_output=True, text=True)
    assert r.returncode == 0 and "validate: OK" in r.stdout


def test_validate_catches_problems(proj):
    root, cfg = proj
    ex.export("ep02", cfg, force=True)
    from proeditorx.validate import validate
    fx = root / "output/ep02.fcpxml"
    good = fx.read_text(encoding="utf-8")
    # a gap: move clip 2 one second later
    fx.write_text(good.replace('offset="3s"', 'offset="4s"', 1), encoding="utf-8")
    assert any("gap" in e for e in validate("ep02", cfg)["errors"])
    # a clip running past the end of its 20 s source file
    fx.write_text(good.replace('start="1s" duration="9s"', 'start="15s" duration="9s"', 1), encoding="utf-8")
    assert any("past the end" in e for e in validate("ep02", cfg)["errors"])
    # sequence length that does not match the clips
    fx.write_text(re.sub(r'(<sequence[^>]*duration=")[^"]+"', r'\g<1>99s"', good, count=1), encoding="utf-8")
    assert any("sequence duration" in e for e in validate("ep02", cfg)["errors"])
    r = subprocess.run(["proeditorx", "--config", str(root / "config.yaml"), "validate", "ep02"],
                       capture_output=True, text=True)
    assert r.returncode == 1 and "problem" in r.stdout


def test_frame_rates():
    for fps_s, fd in (("60/1", "1/60s"), ("60000/1001", "1001/60000s"), ("30/1", "1/30s"),
                      ("30000/1001", "1001/30000s"), ("2997/100", "1001/30000s")):
        assert ex.rt(1, ex.parse_fps(fps_s)) == fd, fps_s


def test_split_line_42():
    long = "ด้านมุมซ้ายล่างป่ะเห็นแต่อันนั้นมันยังแดงอยู่มันเลยทำให้เราเดินช้าอยู่มากๆเลยนะเพื่อน"
    parts = ex.split_line(long, 42)
    assert len(parts) >= 2 and all(len(x) <= 42 for x in parts) and "".join(parts) == long
    from proeditorx.textclean import THAI_LEADING, THAI_NO_START
    for a, b in zip(parts, parts[1:]):
        assert b[0] not in THAI_NO_START and a[-1] not in THAI_LEADING
    latin = ex.split_line("hello world " * 6, 42)
    assert all(len(x) <= 42 and set(x.split()) <= {"hello", "world"} for x in latin)   # no word broken
