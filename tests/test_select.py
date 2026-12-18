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
        segs = [{"id": 31, "s": 1890.0, "e": 1940.0, "role": "hook_cold_open", "reason": "teaser"}]
        for i in range(1, 40, 3):
            segs.append({"id": i, "s": 30.0 + i * 60, "e": 30.0 + i * 60 + 59, "role": "build", "reason": "ok"})
        return {"title_th": "ตอนที่ 1", "summary_th": "สรุป", "segments": segs}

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
    assert "{target_min}" not in b_calls[0]["system"][0]["text"] and "8-12" in b_calls[0]["system"][0]["text"]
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
    story = {"title_th": "x", "summary_th": "y",
             "segments": [{"id": 999, "s": 0, "e": 10, "role": "build", "reason": "?"}]}
    with pytest.raises(SelectError, match="unknown id"):
        sel.select("ep01", cfg, client=FakeClient(story=story))


def test_postcheck_trims_to_target(proj):
    cfg = load_config(proj / "config.yaml")
    segs = [{"id": i, "s": 30.0 + i * 60, "e": 85.0 + i * 60, "role": "build", "reason": ""} for i in range(40)]
    story = {"title_th": "x", "summary_th": "y", "segments": segs}
    _, edit = sel.select("ep01", cfg, client=FakeClient(story=story))
    assert edit["total_sec"] <= 12 * 60
    assert any("dropped" in w for w in edit["warnings"])
    assert any("hook" in w for w in edit["warnings"])


def test_postcheck_fills_short(proj):
    cfg = load_config(proj / "config.yaml")
    story = {"title_th": "x", "summary_th": "y",
             "segments": [{"id": 1, "s": 90.0, "e": 145.0, "role": "intro", "reason": ""}]}
    _, edit = sel.select("ep01", cfg, client=FakeClient(story=story))
    assert edit["total_sec"] >= 8 * 60
    assert any("added" in w for w in edit["warnings"])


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
    story = {"title_th": "x", "summary_th": "y",
             "segments": [{"id": i, "s": 30.0 + i * 60, "e": 30.0 + i * 60 + 55, "role": "build", "reason": ""}
                          for i in range(0, 40, 4)]}
    _, edit = sel.select("ep01", cfg, client=FakeClient(story=story))
    assert any("not near a pause" in w for w in edit["warnings"])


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
    assert "8-12 minutes" in pb and "hook_cold_open" in pb
    (md / "2_pass_b_answer.txt").write_text(json.dumps(FakeClient()._story("")), encoding="utf-8")
    _, edit = sel.select("ep01", cfg, manual=True)
    assert edit["segments"][0]["role"] == "hook_cold_open" and 8 * 60 <= edit["total_sec"] <= 12 * 60
    assert (proj / "work/ep01/edit.json").exists()
    # a new target writes a new step-2 prompt; the old answer no longer counts
    with pytest.raises(ManualStep, match="Step 2"):
        sel.select("ep01", cfg, manual=True, target=35)
    assert "32.5-37.5 minutes" in (md / "2_pass_b_prompt.txt").read_text(encoding="utf-8")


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
    (md / "2_pass_b_answer.txt").write_text('{"title_th": "x", "summary_th": "y", "segments": [', encoding="utf-8")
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
