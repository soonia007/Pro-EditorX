"""Phase 2 Select with a fake Anthropic client (no network, no API key)."""
import json
import shutil
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
import yaml

from proeditorx import select as sel
from proeditorx.config import load_config
from proeditorx.llm import SelectError

REPO = Path(__file__).resolve().parents[1]
FILE_DUR = 1200.0  # two 20-minute files


def _word_segs():
    """Speech everywhere with a 0.6 s pause every 10 s (local times; f = file)."""
    segs = []
    for f in range(2):
        off = f * FILE_DUR
        for k in range(int(FILE_DUR // 10)):
            ls = k * 10 + 0.6
            words = [[round(ls + j * 1.0, 2), round(ls + j * 1.0 + 0.9, 2), "คำ", 0.9] for j in range(9)]
            segs.append({"s": off + ls, "e": off + ls + 9.0, "f": f, "ls": ls, "le": ls + 9.0, "t": "คำ " * 9,
                         "w": words})
    return segs


@pytest.fixture()
def proj(tmp_path):
    for d in ("inbox/ep01", "work/ep01", "output", "presets", "prompts"):
        (tmp_path / d).mkdir(parents=True)
    for name in ("select_chunk.md", "select_story.md"):
        shutil.copy(REPO / "prompts" / name, tmp_path / "prompts" / name)
    (tmp_path / "config.yaml").write_text(yaml.safe_dump({"target_minutes": [8, 12]}), encoding="utf-8")
    work = tmp_path / "work/ep01"
    files = [{"name": f"part{i + 1}.mkv", "dur": FILE_DUR, "fps": "60/1", "off": i * FILE_DUR, "audio": []}
             for i in range(2)]
    (work / "probe.json").write_text(json.dumps({"ep": "ep01", "dur": 2 * FILE_DUR, "files": files}))
    cands = []
    for i in range(40):  # 60 s candidates every 60 s, alternating files
        s = 30.0 + i * 60
        cands.append({"id": i, "s": s, "e": s + 59, "f": int(s // FILE_DUR), "score": round(1 + (i % 7) / 3, 2),
                      "why": "pk,bu", "txt": f"ข้อความช่วงที่ {i} เฮ้ยยย ตายแล้ว"})
    (work / "candidates.json").write_text(json.dumps({"ep": "ep01", "v": 2, "dur": 2 * FILE_DUR, "keep": 0.3,
                                                      "off": [0, FILE_DUR], "c": cands}, ensure_ascii=False))
    (work / "transcript.json").write_text(json.dumps({"v": 2, "segs": _word_segs()}, ensure_ascii=False))
    return tmp_path


def story(items, title="ตอนที่ 1", chapters=None):
    """A step-2 answer in the format of prompts/select_story.md. items: (id, beat, hook?)"""
    return {"episode_title_th": title, "thumbnail_idea_th": "หน้าตกใจ + ฉลามยักษ์",
            "chapters": chapters if chapters is not None else [{"t": "00:00", "title_th": "เริ่ม"}],
            "segments": [{"id": i, "beat": b, "marker_color": "x", "note_th": "เหตุผล", "hook_cold_open": h}
                         for i, b, h in items]}


def resp(data, model, stop="end_turn", inp=1000, out=200, cw=0, cr=0):
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    return NS(content=[NS(type="thinking", thinking=""), NS(type="text", text=text)], stop_reason=stop,
              model=model, usage=NS(input_tokens=inp, output_tokens=out, cache_creation_input_tokens=cw,
                                    cache_read_input_tokens=cr))


class FakeClient:
    """Pass A on client.messages.create; Pass B on client.beta.messages.stream (fallbacks)."""

    def __init__(self, story=None, bad_first_a=False, bad_b=0):
        self.calls, self.lock, self.active, self.peak = [], threading.Lock(), 0, 0
        self.story, self.bad_first_a, self.bad_b = story, bad_first_a, bad_b
        self.messages = NS(create=self._create)
        self.beta = NS(messages=NS(stream=self._stream, create=self._create_b))

    def _ids(self, text):
        return [json.loads(line)["id"] for line in text.splitlines() if line.startswith("{")]

    def _create(self, **kw):
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
            self.calls.append(("a", kw))
            first = len([c for c in self.calls if c[0] == "a"]) == 1
        try:
            import time
            time.sleep(0.02)
            ids = self._ids(kw["messages"][0]["content"])
            if self.bad_first_a and first:
                return resp('{"items": [', kw["model"])
            items = [{"id": i, "keep": 8 if i % 3 else 3, "beat": "funny", "title_th": f"ฉาก {i}"} for i in ids]
            return resp({"items": items}, kw["model"], cw=0 if not first else 900, cr=0 if first else 900)
        finally:
            with self.lock:
                self.active -= 1

    def _story(self, user):
        if self.story:
            return self.story
        body = list(range(1, 40, 3))                     # 13 scenes
        beats = ["goal"] + ["tension", "funny"] * 4 + ["peak", "tension", "funny", "ending"]
        return story([(31, "hook", True)] + [(i, b, False) for i, b in zip(body, beats)],
                     chapters=[{"t": "00:00", "title_th": "Cold open"}, {"t": "00:30", "title_th": "ยานตก"},
                               {"t": "06:00", "title_th": "ฉลามมา"}])

    def _create_b(self, **kw):
        raise AssertionError("Pass B must stream")

    def _stream(self, **kw):
        self.calls.append(("b", kw))
        n_b = len([c for c in self.calls if c[0] == "b"])
        data = "not json" if n_b <= self.bad_b else self._story(kw["messages"][0]["content"])
        r = resp(data, kw["model"], inp=20000, out=6000)

        class S:
            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False

            def get_final_message(s):
                return r
        return S()


def test_select_end_to_end(proj):
    cfg = load_config(proj / "config.yaml")
    fake = FakeClient()
    timer, edit = sel.select("ep01", cfg, client=fake)
    work = proj / "work/ep01"
    a_calls = [kw for k, kw in fake.calls if k == "a"]
    b_calls = [kw for k, kw in fake.calls if k == "b"]
    assert len(a_calls) == 10 and len(b_calls) == 1
    assert 1 < fake.peak <= 5
    # prompt caching on the system prompt; JSON schema forced; fallbacks on the smart model only
    for kw in a_calls + b_calls:
        assert kw["system"][0]["cache_control"] == {"type": "ephemeral"}
        assert kw["output_config"]["format"]["type"] == "json_schema"
    assert a_calls[0]["model"] == "claude-haiku-5-5" and "fallbacks" not in a_calls[0]
    assert b_calls[0]["model"] == "claude-opus-5-5" and b_calls[0]["fallbacks"] == "default"
    assert "{target_min}" not in b_calls[0]["system"][0]["text"] and "8–12 minutes" in b_calls[0]["system"][0]["text"]
    # Pass B input: txt only for keep >= 5 (id 3 has keep 3)
    user_b = b_calls[0]["messages"][0]["content"]
    clips = user_b.split("clips:")[1]
    assert "ช่วงที่ 4 " in clips and "ช่วงที่ 3 " not in clips
    # edit.json rules
    segs = edit["segments"]
    assert segs[0]["role"] == "hook_cold_open"
    assert segs[0]["e"] - segs[0]["s"] <= cfg["select"]["hook_max_sec"] + 2 * 0.4 + 2 * 1.5 + 0.01
    body = segs[1:]
    assert all(a["s"] <= b["s"] for a, b in zip(body, body[1:]))           # chronological
    assert all(a["e"] <= b["s"] for a, b in zip(body, body[1:]))           # no overlaps
    assert 8 * 60 <= edit["total_sec"] <= 12 * 60
    for x in segs:
        off = x["f"] * FILE_DUR
        assert off <= x["s"] < x["e"] <= off + FILE_DUR
        assert x["ls"] == round(x["s"] - off, 2)
        # cut sits 0.4 s outside a pause (pauses are local k*10-0.5 .. k*10+0.6)
        for t, sign in ((x["ls"] + 0.4, 1), (x["le"] - 0.4, -1)):
            r = round(t % 10, 2)
            assert r <= 0.61 or r >= 9.49 or t in (0, FILE_DUR), (x, t)
    cost = json.loads((work / "cost.json").read_text())
    assert len(cost["calls"]) == 11 and cost["total_usd"] > 0
    assert cost["total_thb"] == pytest.approx(cost["total_usd"] * 36, abs=0.02)
    assert any(c["cache_read"] > 0 for c in cost["calls"])
    assert (work / "edit.json").exists() and (work / "select_a.json").exists()
    # resumable
    fake2 = FakeClient()
    timer2, edit2 = sel.select("ep01", cfg, client=fake2)
    assert fake2.calls == [] and edit2["segments"] == segs
    # a new target re-runs Pass B but reuses Pass A
    fake3 = FakeClient()
    sel.select("ep01", cfg, client=fake3, target=10)
    assert [k for k, _ in fake3.calls] == ["b"]


def test_retry_once_on_invalid_json(proj):
    cfg = load_config(proj / "config.yaml")
    fake = FakeClient(bad_first_a=True, bad_b=1)
    sel.select("ep01", cfg, client=fake)
    b_calls = [kw for k, kw in fake.calls if k == "b"]
    assert len(b_calls) == 2
    retry = b_calls[1]["messages"]
    assert retry[1]["role"] == "assistant" and "invalid" in retry[2]["content"]
    assert len([1 for k, _ in fake.calls if k == "a"]) == 11


def test_invalid_twice_fails_and_logs_cost(proj):
    cfg = load_config(proj / "config.yaml")
    with pytest.raises(SelectError):
        sel.select("ep01", cfg, client=FakeClient(bad_b=2))
    cost = json.loads((proj / "work/ep01/cost.json").read_text())
    assert len(cost["calls"]) == 10   # Pass A was still logged


def test_bad_ids_rejected(proj):
    cfg = load_config(proj / "config.yaml")
    with pytest.raises(SelectError, match="unknown id"):
        sel.select("ep01", cfg, client=FakeClient(story=story([(999, "peak", False)])))
    two_hooks = story([(1, "hook", True), (2, "hook", True), (3, "peak", False)])
    with pytest.raises(SelectError, match="hook_cold_open"):
        sel.select("ep01", cfg, client=FakeClient(story=two_hooks), force=True)


def test_postcheck_trims_to_target(proj):
    cfg = load_config(proj / "config.yaml")
    _, edit = sel.select("ep01", cfg, client=FakeClient(story=story([(i, "tension", False) for i in range(40)])))
    assert edit["total_sec"] <= 12 * 60
    assert any("ตัดช่วง" in w for w in edit["warnings"])
    assert any("cold open" in w for w in edit["warnings"])


def test_postcheck_fills_short(proj):
    cfg = load_config(proj / "config.yaml")
    _, edit = sel.select("ep01", cfg, client=FakeClient(story=story([(1, "goal", False)])))
    assert edit["total_sec"] >= 8 * 60
    assert any("เติมช่วง" in w for w in edit["warnings"])


def test_snap():
    gaps = [(10.0, 10.6), (20.0, 20.6)]
    assert sel.snap(11.5, gaps, 1.5) == (10.6, True)
    assert sel.snap(15.0, gaps, 1.5) == (15.0, False)
    assert sel.snap(10.3, gaps, 1.5) == (10.3, True)


def test_dry_run_no_client(proj, monkeypatch):
    cfg = load_config(proj / "config.yaml")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    _, est = sel.select("ep01", cfg, dry_run=True, client=None)
    assert est["chunks"] == 10 and est["total_usd"] > 0 and est["total_thb"] > 0
    assert not (proj / "work/ep01/edit.json").exists()
    r = subprocess.run(["proeditorx", "--config", str(proj / "config.yaml"), "select", "ep01", "--dry-run",
                        "--target", "35"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "THB" in r.stdout and "no API call" in r.stdout


def test_select_without_candidates(tmp_path):
    (tmp_path / "config.yaml").write_text("{}")
    cfg = load_config(tmp_path / "config.yaml")
    with pytest.raises(FileNotFoundError):
        sel.select("nope", cfg, client=FakeClient())


def test_unsnappable_cut_warns(proj):
    cfg = load_config(proj / "config.yaml")
    cp = proj / "work/ep01/candidates.json"
    doc = json.loads(cp.read_text())
    for c in doc["c"]:
        c["e"] = c["s"] + 55            # ends 4.5 s from any pause
    cp.write_text(json.dumps(doc, ensure_ascii=False))
    _, edit = sel.select("ep01", cfg, client=FakeClient(story=story([(i, "tension", False) for i in range(0, 40, 4)])))
    assert any("ไม่ตรงช่วงหยุดพูด" in w for w in edit["warnings"])


# ---------------------------------------------------------------- manual (Claude Pro chat, copy-paste)
from proeditorx.manual import ManualStep, parse_answer  # noqa: E402


def _fake_chat_reply_a(prompt: str) -> str:
    ids = [json.loads(line)["id"] for line in prompt.split("## Input")[1].splitlines() if line.startswith("{")]
    items = [{"id": i, "keep": 8 if i % 3 else 3, "beat": "funny", "title_th": f"ฉาก {i}"} for i in ids]
    return "นี่คือผลลัพธ์:\n```json\n" + json.dumps({"items": items}, ensure_ascii=False) + "\n```\n"


def test_manual_flow(proj, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    cfg = load_config(proj / "config.yaml")
    md = proj / "work/ep01/manual"
    with pytest.raises(ManualStep) as m:
        sel.select("ep01", cfg, manual=True)
    pa = md / "1_pass_a_prompt.txt"
    assert pa.exists() and (md / "1_pass_a_answer.txt").exists()
    prompt = pa.read_text(encoding="utf-8")
    assert "## Output" in prompt and "ช่วงที่ 39" in prompt and "Rate every candidate in THIS message" in prompt
    # running again without an answer just repeats the instruction
    with pytest.raises(ManualStep):
        sel.select("ep01", cfg, manual=True)
    # a broken answer -> fix message for the same chat
    (md / "1_pass_a_answer.txt").write_text('{"items": [{"id": 0}]}', encoding="utf-8")
    with pytest.raises(ManualStep, match="invalid"):
        sel.select("ep01", cfg, manual=True)
    assert "Return the complete corrected JSON" in (md / "fix_1_pass_a_answer.txt").read_text(encoding="utf-8")
    # a good answer (with chat text and ``` fences around it) -> step 2
    (md / "1_pass_a_answer.txt").write_text(_fake_chat_reply_a(prompt), encoding="utf-8")
    with pytest.raises(ManualStep, match="Step 2"):
        sel.select("ep01", cfg, manual=True)
    pb = (md / "2_pass_b_prompt.txt").read_text(encoding="utf-8")
    assert "8–12 minutes" in pb and "hook_cold_open" in pb
    (md / "2_pass_b_answer.txt").write_text(json.dumps(FakeClient()._story("")), encoding="utf-8")
    _, edit = sel.select("ep01", cfg, manual=True)
    assert edit["segments"][0]["role"] == "hook_cold_open" and 8 * 60 <= edit["total_sec"] <= 12 * 60
    assert (proj / "work/ep01/edit.json").exists()
    # a new target writes a new step-2 prompt; the old answer no longer counts
    with pytest.raises(ManualStep, match="Step 2"):
        sel.select("ep01", cfg, manual=True, target=35)
    assert "32.5–37.5 minutes" in (md / "2_pass_b_prompt.txt").read_text(encoding="utf-8")


def test_manual_cli(proj):
    r = subprocess.run(["proeditorx", "--config", str(proj / "config.yaml"), "select", "ep01", "--manual"],
                       capture_output=True, text=True)
    assert r.returncode == 2, r.stderr
    assert "claude.ai" in r.stdout and "1_pass_a_prompt.txt" in r.stdout and "notepad" in r.stdout


def test_parse_answer():
    assert parse_answer('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_answer('\ufeffsure! {"a": {"b": 2}} hope this helps') == {"a": {"b": 2}}
    with pytest.raises(ValueError):
        parse_answer("no json here")


def test_manual_wrong_step_answer(proj):
    """A step-1 answer pasted at step 2: plain Thai reason, no fix message for Claude."""
    cfg = load_config(proj / "config.yaml")
    md = proj / "work/ep01/manual"
    with pytest.raises(ManualStep):
        sel.select("ep01", cfg, manual=True)
    reply_a = _fake_chat_reply_a((md / "1_pass_a_prompt.txt").read_text(encoding="utf-8"))
    (md / "1_pass_a_answer.txt").write_text(reply_a, encoding="utf-8")
    with pytest.raises(ManualStep, match="Step 2"):
        sel.select("ep01", cfg, manual=True)
    (md / "2_pass_b_answer.txt").write_text(reply_a, encoding="utf-8")       # same answer again, wrong step
    with pytest.raises(ManualStep) as m:
        sel.select("ep01", cfg, manual=True)
    assert "ขั้น 1" in m.value.error_th and m.value.files[0].name == "2_pass_b_prompt.txt"
    assert not (md / "fix_2_pass_b_answer.txt").exists()
    # a real mistake still gets a Thai reason and a fix message
    (md / "2_pass_b_answer.txt").write_text('{"episode_title_th": "x", "segments": [', encoding="utf-8")
    with pytest.raises(ManualStep) as m:
        sel.select("ep01", cfg, manual=True)
    assert "JSON" in m.value.error_th and m.value.files[0].name == "fix_2_pass_b_answer.txt"


def _ids_in(prompt: str) -> list[int]:
    return [json.loads(line)["id"] for line in prompt.split("## Input")[1].splitlines() if line.startswith("{")]


def _items(ids):
    return json.dumps({"items": [{"id": i, "keep": 7, "beat": "funny", "title_th": "x"} for i in ids]})


def test_manual_partial_answer_and_rounds(proj):
    """40 clips, rounds of 25: Claude answers only part -> next message asks only for the rest."""
    cfg = load_config(proj / "config.yaml")
    cfg["select"]["manual_batch"] = 25
    md = proj / "work/ep01/manual"
    with pytest.raises(ManualStep) as m:
        sel.select("ep01", cfg, manual=True)
    assert m.value.progress == {"rated": 0, "total": 40, "batch": 25, "round": 1, "rounds": 2}
    ids = _ids_in((md / "1_pass_a_prompt.txt").read_text(encoding="utf-8"))
    assert ids == list(range(25))
    (md / "1_pass_a_answer.txt").write_text(_items(ids[:20]), encoding="utf-8")     # Claude stopped at 20
    with pytest.raises(ManualStep) as m:
        sel.select("ep01", cfg, manual=True)
    assert m.value.progress["rated"] == 20 and not m.value.error_th
    ids2 = _ids_in((md / "1_pass_a_prompt.txt").read_text(encoding="utf-8"))
    assert ids2 == list(range(20, 40))[:25] and not (md / "fix_1_pass_a_answer.txt").exists()
    # an old answer with nothing new is refused with a reason
    (md / "1_pass_a_answer.txt").write_text(_items(range(5)), encoding="utf-8")
    with pytest.raises(ManualStep) as m:
        sel.select("ep01", cfg, manual=True)
    assert "ไม่มีช่วงที่ขอ" in m.value.error_th
    (md / "1_pass_a_answer.txt").write_text(_items(ids2), encoding="utf-8")
    with pytest.raises(ManualStep, match="Step 2"):
        sel.select("ep01", cfg, manual=True)
    rated = json.loads((proj / "work/ep01/select_a.json").read_text())["items"]
    assert [r["id"] for r in rated] == list(range(40))


def test_manual_new_analysis_resets_step1(proj):
    """More clips after a new analysis: the step-1 text is rebuilt for all of them."""
    cfg = load_config(proj / "config.yaml")
    md = proj / "work/ep01/manual"
    with pytest.raises(ManualStep):
        sel.select("ep01", cfg, manual=True)
    (md / "1_pass_a_answer.txt").write_text(_items(range(40)), encoding="utf-8")
    with pytest.raises(ManualStep, match="Step 2"):
        sel.select("ep01", cfg, manual=True)
    cp = proj / "work/ep01/candidates.json"
    doc = json.loads(cp.read_text())
    doc["c"] += [dict(doc["c"][-1], id=40 + k, s=2500.0 + k * 60, e=2555.0 + k * 60) for k in range(10)]
    time.sleep(0.02)
    cp.write_text(json.dumps(doc, ensure_ascii=False))
    with pytest.raises(ManualStep) as m:
        sel.select("ep01", cfg, manual=True)
    assert m.value.progress["total"] == 50 and m.value.progress["rated"] == 0
    assert _ids_in((md / "1_pass_a_prompt.txt").read_text(encoding="utf-8")) == list(range(50))


def test_beats_match_the_prompt():
    """The beat list in code is the one the user's Pass A prompt defines."""
    text = (REPO / "prompts/select_chunk.md").read_text(encoding="utf-8")
    line = next(x for x in text.splitlines() if x.startswith("beat ="))
    assert [b.strip() for b in line.split("=", 1)[1].split("|")] == sel.BEATS


def test_story_prompt_rules_in_code(proj):
    """Colours follow the beat; chapters land on real scene starts; structure warnings in Thai."""
    cfg = load_config(proj / "config.yaml")
    _, edit = sel.select("ep01", cfg, client=FakeClient())
    segs = edit["segments"]
    assert segs[0]["role"] == "hook_cold_open" and segs[0]["marker_color"] == "red"
    assert segs[0]["e"] - segs[0]["s"] <= 30.0 + 0.01
    for x in segs[1:]:
        assert x["marker_color"] == sel.MARKER_COLOR[x["beat"]]          # "x" from the model is ignored
    assert edit["thumbnail_idea_th"] and edit["title_th"] == "ตอนที่ 1"
    ch = edit["chapters_t"]
    assert ch[0]["t"] == "00:00" and [c["title_th"] for c in ch][:2] == ["Cold open", "ยานตก"]
    starts, t = [], 0.0
    for x in segs:
        starts.append(round(t, 1))
        t += x["e"] - x["s"]
    assert all(c["sec"] in starts for c in ch)
    # turning a chapter's scene off moves the chapter to the next scene
    second = edit["chapters"][1]["i"]
    for x in edit["segments"]:
        if x["i"] == second:
            x["skip"] = True
    assert sel.chapter_times(edit)[1]["title_th"] == "ยานตก"


def test_structure_warnings():
    def sg(beat, dur, role=None):
        return {"beat": beat, "role": role or beat, "s": 0, "e": dur, "keep": 7, "score": 0.5}
    w = sel.structure_warnings([sg("hook", 40, "hook_cold_open"), sg("filler", 200), sg("filler", 100), sg("peak", 20)])
    text = " ".join(w)
    assert "cold open ยาวเกิน" in text and "goal" in text and "เรียบๆ ติดกัน" in text
    assert "peak หลักอยู่ที่" in text and "นานกว่า 3 นาที" in text
    good = [sg("hook", 25, "hook_cold_open"), sg("goal", 60), sg("tension", 120), sg("funny", 120),
            sg("tension", 120), sg("peak", 100), sg("ending", 60)]
    assert sel.structure_warnings(good) == []


def test_manual_reanalysis_same_clips_reuses_ratings(proj):
    """A forced re-analysis that rewrites identical candidates: step 1 is not asked again (used to crash)."""
    cfg = load_config(proj / "config.yaml")
    md = proj / "work/ep01/manual"
    with pytest.raises(ManualStep):
        sel.select("ep01", cfg, manual=True)
    (md / "1_pass_a_answer.txt").write_text(_items(range(40)), encoding="utf-8")
    with pytest.raises(ManualStep, match="Step 2"):
        sel.select("ep01", cfg, manual=True)
    cp = proj / "work/ep01/candidates.json"
    time.sleep(0.02)
    cp.write_text(cp.read_text(encoding="utf-8"), encoding="utf-8")     # same clips, newer file
    with pytest.raises(ManualStep, match="Step 2"):
        sel.select("ep01", cfg, manual=True)


def test_new_analysis_makes_selection_stale(proj):
    """Different clips after a re-analysis: the old selection is not used (copy steps come back);
    the same clips: the selection (and review edits) stay."""
    cfg = load_config(proj / "config.yaml")
    sel.select("ep01", cfg, client=FakeClient())
    edit_p, cand_p = proj / "work/ep01/edit.json", proj / "work/ep01/candidates.json"
    edit = json.loads(edit_p.read_text())
    edit["segments"][1]["skip"] = True                       # a review edit
    edit_p.write_text(json.dumps(edit, ensure_ascii=False))
    time.sleep(0.02)
    cand_p.write_text(cand_p.read_text(encoding="utf-8"), encoding="utf-8")     # same clips, newer file
    fake = FakeClient()
    _, again = sel.select("ep01", cfg, client=fake)
    assert fake.calls == [] and again["segments"][1].get("skip") is True        # kept
    doc = json.loads(cand_p.read_text())
    doc["c"][0]["e"] += 3                                                         # the clips changed
    cand_p.write_text(json.dumps(doc, ensure_ascii=False))
    assert sel.edit_stale(json.loads(edit_p.read_text()), doc["c"], edit_p, cand_p)
    with pytest.raises(ManualStep):                                               # Claude Pro steps again
        sel.select("ep01", cfg, manual=True)
