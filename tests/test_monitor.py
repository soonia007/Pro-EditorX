"""Phase 4 Monitor: progress/ETA, cancel + resume, inbox watch, SSE, cost, review edits, preview."""
import json
import os
import shutil
import threading
import time

import pytest
from fastapi.testclient import TestClient

import proeditorx.analyze as analyze_mod
from proeditorx import media, runctl
from proeditorx.config import load_config
from proeditorx.ui import monitor as mon
from proeditorx.ui.server import create_app

from .conftest import GAME, MIC, PARTNER, make_clip
from .test_ui import REPO, wait

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


@pytest.fixture()
def app(tmp_path, monkeypatch):
    for d in ("inbox", "work", "output", "presets", "prompts"):
        (tmp_path / d).mkdir()
    for n in ("select_chunk.md", "select_story.md"):
        shutil.copy(REPO / "prompts" / n, tmp_path / "prompts" / n)
    (tmp_path / "presets/keywords_th.txt").write_text("เฮ้ย\n", encoding="utf-8")
    (tmp_path / "config.yaml").write_text(
        "analyze: {seg_min_sec: 5, seg_max_sec: 10}\ntarget_minutes: [0.2, 1]\n", encoding="utf-8")
    real = analyze_mod.analyze
    monkeypatch.setattr(analyze_mod, "analyze", lambda ep, c, force=False, transcript=True:
                        real(ep, c, force=force, transcript=False))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return TestClient(create_app(tmp_path / "config.yaml", opener=lambda p: None)), tmp_path


def old(path, secs=60):
    t = time.time() - secs
    os.utime(path, (t, t))


def episode(root, ep="ep01", mkv=True, mp4=True):
    d = root / "inbox" / ep
    d.mkdir(parents=True, exist_ok=True)
    if mkv:
        make_clip(d / "a.mkv", 0, 30, [GAME, MIC, PARTNER])
        old(d / "a.mkv")
    if mp4:
        make_clip(d / "b.mp4", 30, 30, [GAME, MIC, PARTNER])
        old(d / "b.mp4")
    return d


def select_manually(c, root, ep="ep01"):
    """Answer both Claude Pro steps (as pasted from claude.ai)."""
    cands = json.loads((root / f"work/{ep}/candidates.json").read_text())["c"]
    items = [{"id": x["id"], "keep": 8, "beat": "tension", "title_th": f"ฉาก {x['id']}"} for x in cands[:-1]]
    items.append({"id": cands[-1]["id"], "keep": 3, "beat": "filler", "title_th": "ช่วงเงียบ"})
    c.post(f"/api/episodes/{ep}/manual", json={"answer_file": "1_pass_a_answer.txt", "text": json.dumps({"items": items})})
    segs = [{"id": x["id"], "beat": b, "marker_color": "", "note_th": "โน้ต", "hook_cold_open": False}
            for x, b in zip(cands[:-1], ["goal", "tension", "funny", "peak", "ending"] * 9)]
    story = {"episode_title_th": "ทดสอบ", "thumbnail_idea_th": "ปก",
             "chapters": [{"t": "00:00", "title_th": "เริ่ม"}, {"t": "00:15", "title_th": "กลาง"}], "segments": segs}
    r = c.post(f"/api/episodes/{ep}/manual", json={"answer_file": "2_pass_b_answer.txt", "text": json.dumps(story)}).json()
    assert r == {"done": True}
    return cands


# ---------------------------------------------------------------- pure helpers
def test_progress_view_and_eta():
    exp = {"probe": 1, "audio": 9, "transcript": 80, "signals": 5, "candidates": 5}.get
    v = mon.progress_view(["analyze", "select", "export"], True, {"probe": 1, "audio": 9}, {"analyze": "running"}, {},
                          "analyze", "transcript", step_started=100.0, frac=0.5, expect=lambda s: exp(s, 1), now=140.0)
    a = v["stages"][0]
    assert a["status"] == "running" and 50 <= a["pct"] <= 60                 # 10 + 40 of 100 expected
    assert a["eta"] == pytest.approx(40 + 10, abs=1)                          # 40 s left of whisper + 10 s after it
    assert v["stages"][1]["status"] == "pending" and v["eta"] >= a["eta"]
    done = mon.progress_view(["export"], False, {}, {"export": "done"}, {"export": 2}, None, None, 0, None,
                             lambda s: 1, 0)
    assert done["stages"][0]["pct"] == 100 and done["eta"] == 0 and done["pct"] == 100
    wait_in = mon.progress_view(["select"], True, {}, {"select": "needs_input"}, {}, "select", "pass_a (manual)",
                                0, None, lambda s: 1, 5)
    assert wait_in["stages"][0]["eta"] is None                               # waiting for the user: no ETA


def test_timings_learn(tmp_path):
    t = mon.Timings(tmp_path / "t.json")
    assert t.expect("transcript", 2.0, "large-v3") == pytest.approx(420)       # default 210 s per hour
    t.learn("transcript", 300, 2.0, "large-v3")                                  # this machine: 150 s per hour
    t.learn("pass_b", 60, 2.0, "large-v3")
    t.save()
    t2 = mon.Timings(tmp_path / "t.json")
    assert t2.expect("transcript", 1.0, "large-v3") == pytest.approx(150)
    assert t2.expect("pass_b", 9.0, "x") == pytest.approx(60)
    assert t2.expect("transcript", 1.0, "turbo") == pytest.approx(36)          # other model keeps its own


def test_cost_summary(tmp_path):
    cfg = {"paths": {"work": tmp_path}}
    (tmp_path / "e1").mkdir()
    (tmp_path / "e2").mkdir()
    row = {"step": "pass_b", "input": 1000, "output": 500, "cache_read": 100, "cache_write": 0, "usd": 0.1, "thb": 3.6}
    (tmp_path / "e1/cost.json").write_text(json.dumps({"history": [dict(row, at="2026-12-03T10:00:00"),
                                                                    dict(row, at="2026-11-30T10:00:00")]}))
    (tmp_path / "e2/cost.json").write_text(json.dumps({"calls": [dict(row, at="2026-12-18T10:00:00")]}))
    d = mon.cost_summary(cfg, "e1", month="2026-12")
    assert d["month_total"]["thb"] == pytest.approx(7.2) and d["month_total"]["calls"] == 2
    assert d["month_total"]["input"] == 2000
    e1 = next(e for e in d["episodes"] if e["ep"] == "e1")
    assert e1["thb"] == pytest.approx(7.2) and e1["month_thb"] == pytest.approx(3.6)
    assert d["ep"]["calls"] == 2


def test_ffmpeg_cancel():
    runctl.reset()
    t0 = time.time()
    threading.Timer(0.5, runctl.request_cancel).start()
    with pytest.raises(runctl.Cancelled):     # a 60 s real-time encode, stopped by Cancel
        media.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-re", "-f", "lavfi", "-i", "sine=d=60",
                   "-f", "null", "-"])
    assert time.time() - t0 < 5
    runctl.reset()


# ---------------------------------------------------------------- inbox watch
def test_inbox_new_later_and_copying(app):
    c, root = app
    assert c.get("/api/inbox").json() == {"new": [], "interrupted": []}
    episode(root, "ep01")
    new = c.get("/api/inbox").json()["new"]
    assert new[0]["ep"] == "ep01" and new[0]["files"] == 2 and new[0]["dur_txt"] == "0:01:00" and not new[0]["copying"]
    # a file that is still being written: shown, but not startable yet
    d2 = root / "inbox/ep02"
    d2.mkdir()
    make_clip(d2 / "x.mkv", 0, 5, [GAME])
    e2 = next(x for x in c.get("/api/inbox").json()["new"] if x["ep"] == "ep02")
    assert e2["copying"] and e2["dur"] is None
    # "Later" hides the card; starting clears it
    c.post("/api/inbox/ep01/later")
    assert [x["ep"] for x in c.get("/api/inbox").json()["new"]] == ["ep02"]
    assert "ep01" in json.loads((root / "work/_monitor.json").read_text())["later"]


def test_crash_resume_card(app):
    c, root = app
    episode(root, "ep01")
    (root / "work/ep01").mkdir(parents=True)
    (root / "work/ep01/_run.json").write_text(json.dumps({"kind": "run", "started": "2026-12-19T10:00:00"}))
    d = c.get("/api/inbox").json()
    assert d["interrupted"] == [{"ep": "ep01", "kind": "run", "started": "2026-12-19T10:00:00"}] and d["new"] == []
    v = wait(c, c.post("/api/jobs", json={"ep": "ep01", "kind": "run"}).json()["id"])   # resume
    assert v["state"] == "needs_input"
    assert not (root / "work/ep01/_run.json").exists() and c.get("/api/inbox").json()["interrupted"] == []


# ---------------------------------------------------------------- run: progress, SSE, cancel
def test_run_progress_sse_and_timings(app):
    c, root = app
    episode(root, "ep01")
    v = wait(c, c.post("/api/jobs", json={"ep": "ep01", "kind": "run"}).json()["id"])
    assert v["state"] == "needs_input"                       # Claude Pro: waits for the copy-paste
    st = {s["stage"]: s for s in v["stages"]}
    assert st["analyze"]["status"] == "done" and st["analyze"]["pct"] == 100
    assert st["select"]["status"] == "needs_input" and st["select"]["eta"] is None
    assert len(v["tail"]) <= 20 and any("candidates" in x for x in v["tail"])
    with c.stream("GET", "/api/events?once=1") as r:
        line = next(x for x in r.iter_lines() if x.startswith("data:"))
    ev = json.loads(line[5:])["job"]
    assert ev["id"] == v["id"] and "stages" in ev and "log" not in ev
    tp = root / "work/_timings.json"                          # saved when the job ends (learning: unit test)
    for _ in range(50):
        if tp.exists():
            break
        time.sleep(0.05)
    assert isinstance(json.loads(tp.read_text()), dict)


def test_cancel_then_resume(app, monkeypatch):
    c, root = app
    episode(root, "ep01")
    started = threading.Event()

    def slow(ep, cfg, force=False, transcript=True):
        from proeditorx.timing import StepTimer
        timer = StepTimer()
        with timer.step("transcript"):
            started.set()
            for k in range(200):                              # like whisper: progress + cancel checks
                runctl.set_progress(k / 200)
                runctl.check()
                time.sleep(0.02)
        return timer
    monkeypatch.setattr(analyze_mod, "analyze", slow)
    jid = c.post("/api/jobs", json={"ep": "ep01", "kind": "run"}).json()["id"]
    assert started.wait(5)
    time.sleep(0.3)
    mid = c.get(f"/api/jobs/{jid}").json()
    a = mid["stages"][0]
    assert mid["state"] == "running" and mid["step"] == "transcript" and 0 < a["pct"] < 100 and a["eta"] > 0
    assert c.post("/api/jobs", json={"ep": "ep01", "kind": "run"}).status_code == 409   # one job at a time
    assert c.post("/api/jobs/cancel").status_code == 200
    v = wait(c, jid)
    assert v["state"] == "cancelled" and v["stages"][0]["status"] == "cancelled"
    assert not (root / "work/ep01/_run.json").exists() and not runctl.cancelled()
    assert c.post("/api/jobs/cancel").status_code == 409


# ---------------------------------------------------------------- review edits + export of the edited list
def test_review_reorder_add_back_export(app):
    c, root = app
    episode(root, "ep01")
    wait(c, c.post("/api/jobs", json={"ep": "ep01", "kind": "run"}).json()["id"])
    cands = select_manually(c, root)
    edit = c.get("/api/episodes/ep01").json()["edit"]
    ids = [s["i"] for s in edit["segments"]]
    assert len(ids) >= 2
    # reorder: last scene first
    new_order = [ids[-1]] + ids[:-1]
    r = c.post("/api/episodes/ep01/order", json={"order": new_order}).json()
    assert r["order"] == new_order and r["chapters_t"][0]["t"] == "00:00"
    assert c.post("/api/episodes/ep01/order", json={"order": ids[:-1]}).status_code == 400
    # the filler clip was dropped by Claude: it can be added back, in time order
    dropped = c.get("/api/episodes/ep01/dropped").json()
    assert cands[-1]["id"] in [x["id"] for x in dropped]
    add = c.post("/api/episodes/ep01/add", json={"cand": cands[-1]["id"]}).json()
    assert add["reason"] == "เพิ่มเองตอนตรวจฉาก" and add["marker_color"] == "cream"
    edit = c.get("/api/episodes/ep01").json()["edit"]
    assert edit["segments"][-1]["cand"] == cands[-1]["id"]     # latest clip -> goes last
    assert cands[-1]["id"] not in [x["id"] for x in c.get("/api/episodes/ep01/dropped").json()]
    # turn one off, export: the timeline follows the edited list
    c.post(f"/api/episodes/ep01/segments/{ids[0]}", json={"skip": True})
    v = wait(c, c.post("/api/jobs", json={"ep": "ep01", "kind": "export", "force": True}).json()["id"])
    assert v["state"] == "done" and not v["message"], v
    fx = (root / "output/ep01.fcpxml").read_text(encoding="utf-8")
    names = [x.split('"')[0] for x in fx.split('<asset-clip ref="a')[1:]]
    edit = c.get("/api/episodes/ep01").json()["edit"]
    on = [s for s in edit["segments"] if not s.get("skip")]
    assert names == [str(s["f"]) for s in on] and len(names) == len(on)
    assert '01 ' in fx.split("<asset-clip")[1]                  # clips named by timeline position


# ---------------------------------------------------------------- preview
def test_preview_direct_and_proxy(app):
    c, root = app
    episode(root, "ep01")
    wait(c, c.post("/api/jobs", json={"ep": "ep01", "kind": "run"}).json()["id"])
    cands = select_manually(c, root)
    segs = c.get("/api/episodes/ep01").json()["edit"]["segments"]
    edit_p = root / "work/ep01/edit.json"
    edit = json.loads(edit_p.read_text())
    for f, off in ((0, 0.0), (1, 30.0)):       # one scene from the .mkv and one from the .mp4
        if not any(x["f"] == f for x in edit["segments"]):
            edit["segments"].append(dict(edit["segments"][0], i=90 + f, f=f, s=off + 2, e=off + 8, ls=2.0, le=8.0))
    edit_p.write_text(json.dumps(edit, ensure_ascii=False))
    segs = edit["segments"]
    mkv = next(s for s in segs if s["f"] == 0)
    mp4 = next(s for s in segs if s["f"] == 1)
    d = c.get(f"/api/episodes/ep01/preview/{mp4['i']}").json()
    assert d["kind"] == "direct" and d["url"] == "/media/ep01/b.mp4" and d["t0"] == mp4["ls"]
    r = c.get(d["url"], headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100      # the player can seek
    p = c.get(f"/api/episodes/ep01/preview/{mkv['i']}").json()
    assert p["kind"] == "proxy" and p["url"].startswith("/proxy/ep01/")
    px = root / "work/ep01/proxy" / p["url"].rsplit("/", 1)[1]
    info = media.probe_file(px)
    assert info["h"] == 480 and abs(info["dur"] - (mkv["le"] - mkv["ls"])) < 1.0
    assert c.get(p["url"]).headers["content-type"] == "video/mp4"
    t = px.stat().st_mtime
    c.get(f"/api/episodes/ep01/preview/{mkv['i']}")             # made once, then reused
    assert px.stat().st_mtime == t
    assert c.get("/media/ep01/..%2Fconfig.yaml").status_code == 404


def test_excitement_toggles_api(app):
    c, root = app
    episode(root, "ep01")
    wait(c, c.post("/api/jobs", json={"ep": "ep01", "kind": "run"}).json()["id"])
    select_manually(c, root)
    d = c.get("/api/episodes/ep01/excitement").json()
    assert d["toggles"] == {f: True for f in ("zoom", "sfx", "emphasis", "music", "pacing")}
    assert d["defaults"] == d["toggles"] and {"zooms", "sfx", "pacing", "moods"} <= set(d["summary"])
    d = c.post("/api/episodes/ep01/excitement", json={"zoom": False, "music": False}).json()
    assert d["toggles"]["zoom"] is False and d["toggles"]["music"] is False and d["toggles"]["sfx"] is True
    assert d["summary"]["zooms"] == 0 and d["summary"]["moods"] == []
    edit = json.loads((root / "work/ep01/edit.json").read_text())
    assert edit["excitement"] == {"zoom": False, "music": False}
    assert c.post("/api/episodes/ep01/excitement", json={"bogus": True}).status_code == 400
    v = wait(c, c.post("/api/jobs", json={"ep": "ep01", "kind": "export", "force": True}).json()["id"])
    assert v["state"] == "done" and any(s[0] == "excitement" for s in v["steps"])
    fx = (root / "output/ep01.fcpxml").read_text(encoding="utf-8")
    assert "MUSIC:" not in fx and "adjust-transform" not in fx
