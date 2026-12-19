"""Phase 5 excitement layer: zoom, SFX, emphasis subtitles, music mood, pacing, toggles."""
import json
import subprocess
import xml.etree.ElementTree as ET
from fractions import Fraction

import pytest

from proeditorx import excite
from proeditorx import export as ex
from proeditorx.validate import validate_fcpxml

from .test_export import proj  # noqa: F401  (fixture: ep02 = 2 files x 20 s, 3 scenes, 10 fps)


def setup_ep(root, *, bursts=(6,), peaks=(3,), words=None, chapters=None, beats=("hook", "goal", "funny"),
             emphasis=None, excitement=None):
    work = root / "work/ep02"
    sig = json.loads((work / "signals.json").read_text())
    for f in sig["files"]:
        f["bu"], f["pk"] = [], []
    sig["files"][1]["bu"] = list(bursts)          # file 1 (a 2.mkv): scenes 1 (5-8 s) and 3 (1-10 s)
    sig["files"][1]["pk"] = list(peaks)
    (work / "signals.json").write_text(json.dumps(sig))
    edit = json.loads((work / "edit.json").read_text())
    for sg, b in zip(edit["segments"], beats):
        sg["beat"] = b
        sg["marker_color"] = excite_color(b)
    if emphasis:
        edit["segments"][1]["emphasis"] = emphasis
    edit["chapters"] = chapters or []
    if excitement is not None:
        edit["excitement"] = excitement
    (work / "edit.json").write_text(json.dumps(edit, ensure_ascii=False))
    if words is not None:
        (work / "transcript.json").write_text(json.dumps({"v": 2, "segs": words}, ensure_ascii=False))
    return work


def excite_color(beat):
    from proeditorx.select import MARKER_COLOR
    return MARKER_COLOR.get(beat, "cream")


def make_wav(path, secs):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"sine=880:d={secs}",
                    str(path)], check=True)


def T(v):
    return Fraction(v[:-1])


def test_emphasize_max_two_per_line():
    assert excite.emphasize("เฮ้ย ตายแล้ว หนีเร็ว", ["ตาย", "เฮ้ย", "หนี"], 2) == "[เฮ้ย] [ตาย]แล้ว หนีเร็ว" or \
        excite.emphasize("เฮ้ย ตายแล้ว หนีเร็ว", ["ตาย", "เฮ้ย", "หนี"], 2).count("[") == 2
    assert excite.emphasize("ตายแล้ว", ["ตายแล้ว", "ตาย"], 2) == "[ตายแล้ว]"      # no nested brackets
    assert excite.emphasize("ไม่มีคำ", ["ฉลาม"], 2) == "ไม่มีคำ"


def test_zoom_keyframes_and_markers(proj):  # noqa: F811
    root, cfg = proj
    setup_ep(root, bursts=(6, 7), peaks=(3,))
    _, info = ex.export("ep02", cfg, force=True)
    tree = ET.parse(info["fcpxml"]).getroot()
    clips = tree.findall(".//spine/asset-clip")
    hook = clips[0]                                   # scene 1: a 2.mkv 5.0-8.0 s; burst at 6 s
    kfs = hook.findall("adjust-transform/param[@name='scale']/keyframeAnimation/keyframe")
    assert [k.get("value") for k in kfs] == ["1 1", "1.2 1.2", "1.2 1.2", "1 1"]
    times = [T(k.get("time")) for k in kfs]
    assert times[0] == 6 and times[1] == Fraction(62, 10) and all(a < b for a, b in zip(times, times[1:]))
    assert times[-1] < 8                              # ends inside the clip
    names = [m.get("value") for m in hook.findall("marker")]
    assert "ZOOM 120%" in names
    assert len([k for k in clips[2].findall(".//keyframe")]) in (0, 4)   # 8 s gap between zooms on the timeline
    assert validate_fcpxml(info["fcpxml"], check_media=True)["ok"]
    edl = info["markers"].read_text(encoding="utf-8")
    assert "ResolveColorPink |M:ZOOM 120%" in edl


def test_zoom_markers_only_mode(proj):  # noqa: F811
    root, cfg = proj
    setup_ep(root)
    cfg["excitement"]["zoom"]["mode"] = "markers"
    try:
        _, info = ex.export("ep02", cfg, force=True)
    finally:
        cfg["excitement"]["zoom"]["mode"] = "both"
    fx = info["fcpxml"].read_text(encoding="utf-8")
    assert "adjust-transform" not in fx and "ZOOM 120%" in fx


def test_sfx_markers_and_audio_lane(proj):  # noqa: F811
    root, cfg = proj
    words = [{"s": 2.0, "e": 4.0, "f": 0, "ls": 2.0, "le": 4.0, "t": "ตายแล้ว",
              "w": [[3.0, 3.5, " ตาย", 0.9], [3.5, 4.0, "แล้ว", 0.9]]}]
    setup_ep(root, bursts=(6, 7), words=words)        # scene 2 (file 0, goal) has a fail word at 3.0 s
    make_wav(root / "presets/sfx/laugh.wav", 1.5)     # funny scene 3 gets a real sound
    cfg["excitement"]["sfx"]["min_gap_sec"] = 0       # this 25 s sample is shorter than the normal 15 s spacing
    try:
        _, info = ex.export("ep02", cfg, force=True)
    finally:
        cfg["excitement"]["sfx"]["min_gap_sec"] = 15
        (root / "presets/sfx/laugh.wav").unlink()
    tree = ET.parse(info["fcpxml"]).getroot()
    clips = tree.findall(".//spine/asset-clip")
    m2 = {m.get("value"): m for m in clips[1].findall("marker")}
    assert "SFX: bruh" in m2 and "no sound file" in m2["SFX: bruh"].get("note")
    assert T(m2["SFX: bruh"].get("start")) == 3
    lane = clips[2].find("asset-clip")                # connected clip on an extra audio track
    assert lane is not None and lane.get("lane") == "-1" and lane.find("adjust-volume").get("amount") == "-6dB"
    sfx_asset = next(a for a in tree.findall("resources/asset") if a.get("id") == lane.get("ref"))
    assert sfx_asset.get("hasVideo") == "0" and sfx_asset.find("media-rep").get("src").endswith("laugh.wav")
    assert T(lane.get("duration")) == Fraction(15, 10)
    assert "SFX: laugh" in [m.get("value") for m in clips[2].findall("marker")]
    assert info["excitement"]["sfx"] >= 2 and info["excitement"]["sfx_placed"] == 1


def test_emphasis_srt(proj):  # noqa: F811
    root, cfg = proj
    setup_ep(root, emphasis=["ครับ"])
    _, info = ex.export("ep02", cfg, force=True)
    plain = info["srt"].read_text(encoding="utf-8-sig")
    emph = info["emphasis_srt"].read_text(encoding="utf-8-sig")
    assert "[" not in plain and "[ครับ]" in emph
    assert emph.replace("[", "").replace("]", "") == plain             # same lines, same times
    assert all(line.count("[") <= 2 for line in emph.splitlines())


def test_music_mood_markers_and_tracks(proj):  # noqa: F811
    root, cfg = proj
    setup_ep(root, beats=("hook", "goal", "peak"),
             chapters=[{"i": 1, "title_th": "Cold open"}, {"i": 3, "title_th": "ฉากใหญ่"}])
    make_wav(root / "presets/music/epic/theme.wav", 30)
    cfg["excitement"]["music"]["place_tracks"] = True
    try:
        _, info = ex.export("ep02", cfg, force=True)
        assert validate_fcpxml(info["fcpxml"])["ok"]             # music file exists, clip inside bounds
    finally:
        cfg["excitement"]["music"]["place_tracks"] = False
        (root / "presets/music/epic/theme.wav").unlink()
    moods = [m["mood"] for m in info["excitement"]["moods"]]
    assert moods == ["calm", "epic"]                  # chapter 1: hook 3 s (tense) < goal 7.5 s (calm)
    tree = ET.parse(info["fcpxml"]).getroot()
    clips = tree.findall(".//spine/asset-clip")
    music = clips[2].find("asset-clip[@lane='-2']")
    assert music is not None and music.find("adjust-volume").get("amount") == "-20dB"
    assert T(music.get("duration")) <= 9              # not longer than the chapter (9 s)
    assert "MUSIC: epic" in [m.get("value") for m in clips[2].findall("marker")]


def test_pacing_jump_cut(proj):  # noqa: F811
    root, cfg = proj
    work = setup_ep(root, bursts=(), peaks=(), words=[])
    edit = json.loads((work / "edit.json").read_text())
    edit["segments"] = [dict(edit["segments"][1], i=1, s=0.0, ls=0.0, e=19.5, le=19.5, beat="filler"),
                        dict(edit["segments"][2], i=2, s=20.0, ls=0.0, e=39.5, le=19.5, beat="filler")]
    (work / "edit.json").write_text(json.dumps(edit, ensure_ascii=False))
    _, info = ex.export("ep02", cfg, force=True)
    flags = info["excitement"]["pacing"]
    assert len(flags) == 1 and flags[0]["tl"] == 0 and flags[0]["dur"] == pytest.approx(39, abs=0.2)
    assert "JUMP CUT?" in info["fcpxml"].read_text(encoding="utf-8")
    assert "ResolveColorRose |M:JUMP CUT?" in info["markers"].read_text(encoding="utf-8")


def test_toggles_per_episode(proj):  # noqa: F811
    root, cfg = proj
    setup_ep(root, excitement={"zoom": False, "sfx": False, "emphasis": False, "music": False, "pacing": False})
    _, info = ex.export("ep02", cfg, force=True)
    fx = info["fcpxml"].read_text(encoding="utf-8")
    assert "adjust-transform" not in fx and "ZOOM" not in fx and "SFX:" not in fx and "MUSIC:" not in fx
    assert "emphasis_srt" not in info and not (root / "output/ep02_emphasis.srt").exists()
    assert info["excitement"]["enabled"] == {f: False for f in excite.FEATURES}


def test_sfx_spacing(proj):  # noqa: F811
    """Two reactions 3 s apart on the timeline: only the first gets a sound (15 s spacing)."""
    root, cfg = proj
    words = [{"s": 2.0, "e": 4.0, "f": 0, "ls": 2.0, "le": 4.0, "t": "ตาย", "w": [[3.0, 3.5, " ตาย", 0.9]]}]
    setup_ep(root, bursts=(6,), words=words)
    _, info = ex.export("ep02", cfg, force=True)
    fx = info["fcpxml"].read_text(encoding="utf-8")
    assert fx.count("SFX: ") == 1 and "SFX: boom" in fx
