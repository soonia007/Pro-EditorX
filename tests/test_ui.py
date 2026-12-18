"""Phase 4 UI: the HTTP API behind the browser page (no GPU, no network)."""
import json
import shutil
import time

import pytest
import yaml
from fastapi.testclient import TestClient

import proeditorx.analyze as analyze_mod
from proeditorx.ui.server import create_app, set_config_values

from .conftest import GAME, MIC, PARTNER, make_clip

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
REPO = __import__("pathlib").Path(__file__).resolve().parents[1]


@pytest.fixture()
def ui(tmp_path, monkeypatch):
    for d in ("inbox", "work", "output", "presets", "prompts"):
        (tmp_path / d).mkdir()
    for n in ("select_chunk.md", "select_story.md"):
        shutil.copy(REPO / "prompts" / n, tmp_path / "prompts" / n)
    shutil.copy(REPO / "config.example.yaml", tmp_path / "config.example.yaml")
    (tmp_path / "presets/keywords_th.txt").write_text("เฮ้ย\n", encoding="utf-8")
    (tmp_path / "config.yaml").write_text(
        "# my comment\nanalyze: {seg_min_sec: 5, seg_max_sec: 10}\ntarget_minutes: [30, 40]\n", encoding="utf-8")
    real = analyze_mod.analyze
    monkeypatch.setattr(analyze_mod, "analyze", lambda ep, c, force=False, transcript=True:
                        real(ep, c, force=force, transcript=False))   # no whisper in tests
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    opened = []
    app = create_app(tmp_path / "config.yaml", opener=opened.append)
    return TestClient(app), tmp_path, opened


def wait(c, jid, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        v = c.get(f"/api/jobs/{jid}").json()
        if v["state"] != "running":
            return v
        time.sleep(0.1)
    raise AssertionError("job did not finish")


def test_page_and_status(ui):
    c, root, _ = ui
    r = c.get("/")
    assert r.status_code == 200 and "Pro-EditorX" in r.text and "ทำทั้งหมด" in r.text
    s = c.get("/api/status").json()
    assert s["mode"] == "manual" and any(x["name"] == "ffmpeg" for x in s["checks"])


def test_settings_keep_comments(ui):
    c, root, _ = ui
    r = c.post("/api/settings", json={"target_minutes": [20, 25], "whisper_model": "turbo", "select_mode": "manual"})
    assert r.status_code == 200 and r.json()["target_minutes"] == [20, 25]
    text = (root / "config.yaml").read_text(encoding="utf-8")
    assert "# my comment" in text and "target_minutes: [20, 25]" in text and 'whisper_model: "turbo"' in text
    assert yaml.safe_load(text)["select_mode"] == "manual"
    assert c.post("/api/settings", json={"target_minutes": [40, 30]}).status_code == 400
    assert c.post("/api/settings", json={"whisper_model": "x"}).status_code == 400


def test_set_config_values_creates_from_example(tmp_path):
    (tmp_path / "config.example.yaml").write_text("# ex\nwhisper_model: large-v3\n", encoding="utf-8")
    set_config_values(tmp_path / "config.yaml", tmp_path / "config.example.yaml", {"whisper_model": "turbo"})
    assert (tmp_path / "config.yaml").read_text(encoding="utf-8") == '# ex\nwhisper_model: "turbo"\n'


def test_episode_upload_open(ui):
    c, root, opened = ui
    assert c.post("/api/episodes", json={"name": "../x"}).status_code == 400
    assert c.post("/api/episodes", json={"name": "ep 01"}).json() == {"name": "ep 01"}
    src = root / "clip.mkv"
    make_clip(src, 0, 4, [GAME])
    r = c.post("/api/episodes/ep 01/upload?name=part1.mkv", content=src.read_bytes())
    assert r.status_code == 200 and (root / "inbox/ep 01/part1.mkv").stat().st_size == src.stat().st_size
    assert c.post("/api/episodes/ep 01/upload?name=x.exe", content=b"1").status_code == 400
    eps = c.get("/api/episodes").json()
    assert eps[0]["name"] == "ep 01" and eps[0]["files"] == 1 and not eps[0]["analyzed"]
    d = c.get("/api/episodes/ep 01").json()
    assert d["file_list"][0]["dur"] == pytest.approx(4, abs=0.2) and d["analyze_min"] > 0
    c.post("/api/open", json={"where": "inbox", "ep": "ep 01"})
    assert opened == [root / "inbox/ep 01"]
    # another website cannot drive the app
    r = c.post("/api/episodes", json={"name": "evil"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_full_flow_manual(ui):
    c, root, _ = ui
    c.post("/api/settings", json={"target_minutes": [0.2, 1]})
    (root / "inbox/ep01").mkdir()
    make_clip(root / "inbox/ep01/a.mkv", 0, 30, [GAME, MIC, PARTNER])
    make_clip(root / "inbox/ep01/b.mkv", 30, 30, [GAME, MIC, PARTNER])
    # run = analyze -> select (stops: waits for the Claude Pro answer)
    v = wait(c, c.post("/api/jobs", json={"ep": "ep01", "kind": "run"}).json()["id"])
    assert v["state"] == "needs_input", v
    assert any(s[0] == "candidates" for s in v["steps"]) and any("candidates" in line for line in v["log"])
    m = c.get("/api/episodes/ep01/manual").json()
    assert m["step"] == 1 and m["answer_file"] == "1_pass_a_answer.txt" and "## Output" in m["prompt"]
    cands = json.loads((root / "work/ep01/candidates.json").read_text())["c"]
    # a broken answer -> fix message
    m = c.post("/api/episodes/ep01/manual", json={"answer_file": m["answer_file"], "text": "oops"}).json()
    assert m["is_fix"] and "invalid" in m["message"]
    items = [{"id": x["id"], "keep": 8, "beat": "funny", "title_th": f"ฉาก {x['id']}"} for x in cands]
    m = c.post("/api/episodes/ep01/manual", json={"answer_file": "1_pass_a_answer.txt",
                                                  "text": "```json\n" + json.dumps({"items": items}) + "\n```"}).json()
    assert m["step"] == 2 and not m["is_fix"]
    segs = [{"id": cands[-1]["id"], "beat": "hook", "marker_color": "red", "note_th": "x", "hook_cold_open": True}] + \
        [{"id": x["id"], "beat": "tension", "marker_color": "yellow", "note_th": "y", "hook_cold_open": False} for x in cands]
    story = {"episode_title_th": "ทดสอบ", "thumbnail_idea_th": "ปก", "chapters": [{"t": "00:00", "title_th": "เริ่ม"}],
             "segments": segs}
    m = c.post("/api/episodes/ep01/manual", json={"answer_file": m["answer_file"], "text": json.dumps(story)}).json()
    assert m == {"done": True}
    d = c.get("/api/episodes/ep01").json()
    assert d["selected"] and d["edit"]["title_th"] == "ทดสอบ"
    # turn one segment off, export, the clip is gone from the timeline
    edit = d["edit"]
    n = len(edit["segments"])
    r = c.post("/api/episodes/ep01/segments/2", json={"skip": True}).json()
    assert r["skip"] and r["total_sec"] < edit["total_sec"]
    v = wait(c, c.post("/api/jobs", json={"ep": "ep01", "kind": "export"}).json()["id"])
    assert v["state"] == "done", v
    fx = (root / "output/ep01.fcpxml").read_text(encoding="utf-8")
    assert fx.count("<asset-clip") == n - 1
    d = c.get("/api/episodes/ep01").json()
    assert d["exported"] and len(d["outputs"]) == 5
    # reset the Claude Pro flow: back to step 1, old edit removed
    m = c.post("/api/episodes/ep01/manual", json={"reset": True}).json()
    assert m["step"] == 1 and not (root / "work/ep01/edit.json").exists()


def test_api_mode_without_key_fails_clearly(ui):
    c, root, _ = ui
    c.post("/api/settings", json={"select_mode": "api"})
    (root / "inbox/ep01").mkdir()
    make_clip(root / "inbox/ep01/a.mkv", 0, 20, [GAME])
    v = wait(c, c.post("/api/jobs", json={"ep": "ep01", "kind": "run"}).json()["id"])
    assert v["state"] == "error" and "ANTHROPIC_API_KEY" in v["message"]


def test_one_job_at_a_time(ui):
    c, root, _ = ui
    (root / "inbox/ep01").mkdir()
    make_clip(root / "inbox/ep01/a.mkv", 0, 20, [GAME])
    assert c.post("/api/jobs", json={"ep": "ep02", "kind": "analyze"}).status_code == 400   # no videos
    j = c.post("/api/jobs", json={"ep": "ep01", "kind": "analyze"}).json()
    r = c.post("/api/jobs", json={"ep": "ep01", "kind": "export"})
    if r.status_code != 409:          # the first job was already finished
        assert wait(c, j["id"])["state"] == "done"
    wait(c, j["id"])


def test_two_modes_switch(ui, monkeypatch):
    c, root, _ = ui
    (root / "inbox/ep01").mkdir()
    assert c.get("/api/settings").json()["resolved_mode"] == "manual"        # Claude Pro by default
    d = c.get("/api/episodes/ep01").json()
    assert d["mode"] == "manual" and d["api_key"] is False
    c.post("/api/settings", json={"select_mode": "api"})
    assert c.get("/api/episodes/ep01").json()["mode"] == "api"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-a-real-key")
    assert c.get("/api/episodes/ep01").json()["api_key"] is True
    c.post("/api/settings", json={"select_mode": "manual"})
    assert c.get("/api/status").json()["mode"] == "manual"


def test_candidates_list_and_partial_progress(ui):
    c, root, _ = ui
    c.post("/api/settings", json={"target_minutes": [0.2, 1]})
    (root / "inbox/ep01").mkdir()
    make_clip(root / "inbox/ep01/a.mkv", 0, 30, [GAME, MIC, PARTNER])
    make_clip(root / "inbox/ep01/b.mkv", 30, 30, [GAME, MIC, PARTNER])
    assert wait(c, c.post("/api/jobs", json={"ep": "ep01", "kind": "analyze"}).json()["id"])["state"] == "done"
    d = c.get("/api/episodes/ep01/candidates").json()
    assert d["total"] >= 2 and d["rated"] == 0 and {"file", "ls", "le", "score", "why", "txt"} <= set(d["items"][0])
    m = c.get("/api/episodes/ep01/manual").json()
    assert m["progress"]["rated"] == 0 and m["progress"]["total"] == d["total"] and m["candidates"] == d["total"]
    first = d["items"][0]["id"]
    m = c.post("/api/episodes/ep01/manual", json={"answer_file": "1_pass_a_answer.txt", "text": json.dumps(
        {"items": [{"id": first, "keep": 9, "beat": "peak", "title_th": "ชนะ"}]})}).json()
    assert m["step"] == 1 and m["progress"]["rated"] == 1 and not m["error"]
    d = c.get("/api/episodes/ep01/candidates").json()
    assert d["rated"] == 1 and d["items"][0]["keep"] == 9 and d["items"][0]["title_th"] == "ชนะ"
    # start step 1 over: partial ratings are gone
    m = c.post("/api/episodes/ep01/manual", json={"reset": True}).json()
    assert m["progress"]["rated"] == 0 and c.get("/api/episodes/ep01/candidates").json()["rated"] == 0
