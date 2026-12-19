"""Thai subtitle building: text from the sentence, word-boundary lines, timing from word pieces."""
from proeditorx import subtitles as sub
from proeditorx.textclean import THAI_LEADING, THAI_NO_START


def seg(t, pieces, ls=0.0, le=None, f=0):
    le = le if le is not None else pieces[-1][1]
    return {"f": f, "ls": ls, "le": le, "s": ls, "e": le, "t": t, "w": [[a, b, w, 0.9] for a, b, w in pieces]}


def test_no_space_inside_words():
    # Whisper pieces with a leading space in the middle of "อันนี้" (from the ep 01 subtitles: "อั นนี้")
    s = seg("ไปห้องถัดไปอันนี้คือห้องอะไรวะ", [(1.0, 2.0, " ไปห้องถัดไปอั"), (2.0, 3.2, " นนี้คือห้องอะไรวะ")])
    cues = sub.cues_for_window([s], 0, 10, [])
    assert [c[2] for c in cues] == ["ไปห้องถัดไปอันนี้คือห้องอะไรวะ"]
    assert cues[0][0] == 1.0 and 3.2 <= cues[0][1] <= 3.6


def test_long_sentence_split_at_words():
    t = "ด้านมุมซ้ายล่างป่ะเห็นแต่อันนั้นมันยังแดงอยู่มันเลยทำให้เราเดินช้าอยู่"
    s = seg(t, [(10.0, 16.0, " " + t)])
    cues = sub.cues_for_window([s], 0, 30, [])
    lines = [c[2] for c in cues]
    assert len(lines) >= 2 and all(len(x) <= 42 for x in lines) and "".join(lines) == t
    words = set(__import__("pythainlp").word_tokenize(t, engine="newmm"))
    for a, b in zip(lines, lines[1:]):                 # the cut is between two whole words
        assert b[0] not in THAI_NO_START and a[-1] not in THAI_LEADING
        assert any(a.endswith(w) for w in words) and any(b.startswith(w) for w in words)
    assert all(x[0] < x[1] for x in cues) and all(p[1] <= q[0] + 1e-9 for p, q in zip(cues, cues[1:]))


def test_fixes_file(tmp_path):
    (tmp_path / "subtitle_fixes.txt").write_text("# comment\nออสเซเจน => ออกซิเจน\nอวกากาศ=>อวกาศ\n", encoding="utf-8")
    fixes = sub.load_fixes(tmp_path)
    s = seg("อันนี้เป็นค่าออสเซเจนบนอวกากาศ", [(0.0, 2.0, " อันนี้เป็นค่าออสเซเจนบนอวกากาศ")])
    assert sub.cues_for_window([s], 0, 5, fixes)[0][2] == "อันนี้เป็นค่าออกซิเจนบนอวกาศ"
    assert sub.load_fixes(None) == [] and sub.load_fixes(tmp_path / "none") == []


def test_timing_follows_words_when_lengths_differ():
    # cleaning shortened the text ("ความความความ..." loop removed): times are scaled, still in order
    s = seg("เฮ้ยตายแล้ว", [(5.0, 5.5, " เฮ้ย"), (5.5, 6.0, "ยยยย"), (8.0, 9.0, " ตาย"), (9.0, 9.4, "แล้ว")])
    toks = [t for t in sub.sentence_tokens(s, []) if t[0] is not None]
    assert [t[2] for t in toks] == ["เฮ้ย", "ตาย", "แล้ว"]
    assert all(a[0] <= b[0] for a, b in zip(toks, toks[1:])) and toks[0][0] == 5.0 and toks[-1][1] <= 9.4


def test_pause_splits_cues_and_window_clips():
    s1 = seg("สวัสดีครับ", [(1.0, 1.6, " สวัสดี"), (1.6, 2.0, "ครับ")])
    s2 = seg("ไปกันเลย", [(5.0, 5.4, " ไปกัน"), (5.4, 5.8, "เลย")])
    cues = sub.cues_for_window([s1, s2], 0, 10, [])
    assert [c[2] for c in cues] == ["สวัสดีครับ", "ไปกันเลย"]
    only_second = sub.cues_for_window([s1, s2], 4.0, 10, [])        # the cut starts at 4 s
    assert [c[2] for c in only_second] == ["ไปกันเลย"] and only_second[0][0] >= 4.0


def test_no_word_timestamps_uses_sentence_time():
    s = {"f": 0, "ls": 2.0, "le": 4.0, "t": "ไปกันเลย", "w": []}
    cues = sub.cues_for_window([s], 0, 10, [])
    assert cues[0][2] == "ไปกันเลย" and cues[0][0] == 2.0


def test_thai_model_setup_status(tmp_path, monkeypatch):
    import builtins

    from proeditorx import thaimodel
    from proeditorx.config import load_config
    (tmp_path / "config.yaml").write_text("{}\n")
    cfg = load_config(tmp_path / "config.yaml")
    st = thaimodel.status(cfg)
    assert st == {"configured": None, "ready": False, "default_dir": str(tmp_path / thaimodel.DIR), "installed": False}
    real_import = builtins.__import__
    monkeypatch.setattr(builtins, "__import__", lambda n, *a, **k: (_ for _ in ()).throw(ImportError(n))
                        if n in ("torch", "transformers") else real_import(n, *a, **k))
    import pytest
    with pytest.raises(RuntimeError, match="pip install transformers torch"):
        thaimodel.setup(cfg)
    # an already converted model is used as is and written to config.yaml
    out = tmp_path / thaimodel.DIR
    out.mkdir(parents=True)
    (out / "model.bin").write_bytes(b"x")
    thaimodel.setup(cfg)
    assert "thai_text_model: \"models/whisper-th-large-v3-ct2\"" in (tmp_path / "config.yaml").read_text()
    assert thaimodel.status(load_config(tmp_path / "config.yaml"))["ready"]
