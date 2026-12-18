from proeditorx import candidates as cand
from proeditorx.config import DEFAULTS
from proeditorx.textclean import clean_segment, clean_text, clean_words

F = DEFAULTS["transcript_filter"]


def test_collapse_loops_from_real_episode():
    assert clean_text("สร้างจากอะไรวะ มี" + "ความ" * 40) == "สร้างจากอะไรวะ มีความ ความ"
    assert clean_text("โทษ " * 30 + "สแกนแล้วยังไงวะ") == "โทษ โทษ สแกนแล้วยังไงวะ"
    assert clean_text("เฮ้ย อะไรวะเนี่ย อ๋อ" + "อ" * 60) == "เฮ้ย อะไรวะเนี่ย อ๋อออ"
    assert clean_text("หัวเราะ" + "5" * 90 + " กำลังไหว้ไป") == "หัวเราะ555 กำลังไหว้ไป"


def test_keeps_normal_speech():
    for t in ("เฮ้ย ระวัง", "555 ตลกมาก", "เดี๋ยวๆ", "ไป ไป", "อ๋อ โอเค"):
        assert clean_text(t) == t


def test_hallucinated_segments_dropped():
    silence = {"s": 0, "e": 5, "t": "ขอบคุณที่รับชม", "lp": -1.3, "ns": 0.9, "cr": 1.2}
    loop = {"s": 0, "e": 30, "t": "ความ" * 50, "lp": -1.2, "ns": 0.1, "cr": 9.5}
    real = {"s": 0, "e": 3, "t": "เฮ้ย ระวัง", "lp": -0.4, "ns": 0.02, "cr": 1.1}
    confident_loop = {"s": 0, "e": 3, "t": "โทษ " * 10, "lp": -0.3, "ns": 0.0, "cr": 5.0}
    assert clean_segment(silence, F) is None
    assert clean_segment(loop, F) is None
    assert clean_segment(real, F)["t"] == "เฮ้ย ระวัง"
    assert clean_segment(confident_loop, F)["t"] == "โทษ โทษ"  # kept, but collapsed


def test_clean_words():
    ws = [[0, 1, " ความ"], [1, 2, "ความ"], [2, 3, "ความ"], [3, 4, "ความ"], [4, 5, " อ๋อออออออ"]]
    assert [w[2] for w in clean_words(ws)] == [" ความ", "ความ", " อ๋อออ"]


def test_chunk_text_no_duplicates_across_chunks():
    # one sentence spanning the cut at 10 s: each word lands in exactly one chunk
    seg = {"ls": 8.0, "le": 12.0, "t": "ทำไมกินไม่ได้ เฮ้ย เริ่มเช้าแล้ว",
           "w": [[8.0, 9.0, "ทำไม"], [9.0, 9.8, "กินไม่ได้"], [10.2, 10.8, " เฮ้ย"], [11.0, 12.0, " เริ่มเช้าแล้ว"]]}
    a = cand.chunk_text([seg], 0, 10)
    b = cand.chunk_text([seg], 10, 20)
    assert a == "ทำไมกินไม่ได้" and b == "เฮ้ย เริ่มเช้าแล้ว"


def test_chunk_text_without_words_uses_midpoint():
    seg = {"ls": 8.0, "le": 14.0, "t": "ประโยคเดียว"}
    assert cand.chunk_text([seg], 0, 10) == ""
    assert cand.chunk_text([seg], 10, 20) == "ประโยคเดียว"


def test_long_phrase_said_twice_collapses():
    rep = "ว่าพวกมันต้องเก็บข้อตัว แล้วเขาต้องทำยังไงปลอดภัณฑ์"
    out = clean_text(rep + rep + "ว่าพวกมันต้องเก็บข้อตัว แล้วเขาต้องทำยังไงเฮ้ย")
    assert out.count("ว่าพวกมันต้องเก็บข้อตัว") <= 2 and out.endswith("เฮ้ย")
    assert clean_text("ไปเอาปลากันเถอะ ไปลาปลากันเถอะ") == "ไปเอาปลากันเถอะ ไปลาปลากันเถอะ"


def test_phrases_never_start_on_tone_mark_or_vowel():
    from proeditorx.textclean import phrases
    # "น่าจะ" split by Whisper into "น" + "่า" + "จะ", with a pause before the tone mark
    ws = [[0.0, 0.4, "น"], [1.0, 1.2, "่า"], [1.2, 1.5, "จะ"], [2.5, 3.0, "ไป"]]
    assert [p[2] for p in phrases(ws)] == ["น่าจะ", "ไป"]


def test_chunk_text_cut_inside_syllable_keeps_it_whole():
    # cut at 10 s falls between "น" and "่าจะ": the whole phrase goes to one side
    seg = {"ls": 9.0, "le": 11.0, "t": "น่าจะ", "w": [[9.6, 9.9, "น"], [10.0, 10.3, "่า"], [10.3, 10.6, "จะ"]]}
    a, b = cand.chunk_text([seg], 0, 10), cand.chunk_text([seg], 10, 20)
    assert {a, b} == {"", "น่าจะ"}


def test_chunk_text_spaces_between_segments():
    s1 = {"ls": 0.0, "le": 2.0, "t": "ไปห้องถัดไป", "w": [[0.0, 2.0, "ไปห้องถัดไป"]]}
    s2 = {"ls": 2.1, "le": 4.0, "t": "อันนี้คือห้องอะไรวะ", "w": [[2.1, 4.0, "อันนี้คือห้องอะไรวะ"]]}
    assert cand.chunk_text([s1, s2], 0, 10) == "ไปห้องถัดไป อันนี้คือห้องอะไรวะ"


def test_phrases_first_piece_is_a_tone_mark():
    """A scene cut inside a word: the first piece starts with a vowel/tone mark (used to crash export)."""
    from proeditorx.textclean import phrases
    out = phrases([[6.5, 7.5, "้ยยย", 0.9], [7.6, 8.0, "ไป", 0.9]])
    assert out[0][2].startswith("้ยยย") and len(out) >= 1
    assert phrases([]) == []


def test_phrases_leading_vowel_joins_next_piece():
    from proeditorx.textclean import phrases
    out = phrases([[0.0, 0.2, " โ", 0.9], [2.0, 2.4, "อเค", 0.9]])     # "โ" + "อเค" = "โอเค" despite the pause
    assert [p[2].strip() for p in out] == ["โอเค"]
