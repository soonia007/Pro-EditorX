"""Phase 6: learnings file + injection, game presets, pluggable exporters."""
import json
import shutil
import subprocess

import pytest

from proeditorx import games, learnings
from proeditorx import select as sel
from proeditorx.config import load_config
from proeditorx.exporters import Exporter, get_exporter

from .test_select import FakeClient, proj  # noqa: F401  (fixture: 40 candidates, 2 files, no media)

REPO = __import__("pathlib").Path(__file__).resolve().parents[1]


def with_games(root):
    shutil.copytree(REPO / "presets/games", root / "presets/games", dirs_exist_ok=True)


# ---------------------------------------------------------------- learnings
def test_learnings_merge_newest_wins(tmp_path):
    learnings.add(tmp_path, [{"topic": "opening", "text": "Open with the scream, not the menu"},
                             {"topic": "", "text": "Viewers leave during long crafting scenes"}], "ep01")
    rules = learnings.add(tmp_path, [{"topic": "opening", "text": "Open with a death in the first 10 s"},
                                     {"topic": "", "text": "viewers leave during LONG crafting scenes!"}], "ep02")
    texts = [r["text"] for r in rules]
    assert texts[0] == "Open with a death in the first 10 s"                      # newest first
    assert "Open with the scream, not the menu" not in texts                       # same topic replaced
    assert sum("crafting" in t.lower() for t in texts) == 1                        # duplicate text merged
    assert rules[1]["src"].startswith("ep02")
    lines = learnings.path(tmp_path).read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("# ") and lines[1].startswith("- [opening] Open with a death") and "(ep02, " in lines[1]
    words = [chr(97 + a) + chr(97 + b) for a in range(26) for b in range(26)]
    many = [{"topic": f"t{k}", "text": f"rule {words[k]} {words[k + 100]}"} for k in range(60)]
    learnings.add(tmp_path, many, "ep03")
    assert len(learnings.load(tmp_path)) == 40 and len(learnings.path(tmp_path).read_text().splitlines()) <= 41
    learnings.add(tmp_path, [{"topic": "", "text": "Open within the first 15 s"}], "ep04")
    learnings.add(tmp_path, [{"topic": "", "text": "Open within the first 10 s"}], "ep05")   # only the number differs
    assert sum("Open within the first" in r["text"] for r in learnings.load(tmp_path)) == 1
    assert learnings.load(tmp_path)[0]["text"] == "Open within the first 10 s"


def test_learnings_injected_into_story_prompt(proj):  # noqa: F811
    cfg = load_config(proj / "config.yaml")
    learnings.add(cfg["paths"]["presets"], [{"topic": "pacing", "text": "Cut crafting scenes under 20 s"}], "ep00")
    fake = FakeClient()
    sel.select("ep01", cfg, client=fake)
    b_sys = [kw for k, kw in fake.calls if k == "b"][0]["system"][0]["text"]
    a_sys = [kw for k, kw in fake.calls if k == "a"][0]["system"][0]["text"]
    assert "audience retention" in b_sys and "Cut crafting scenes under 20 s" in b_sys
    assert "Cut crafting scenes under 20 s" not in a_sys                         # story prompt only
    user_prompt = (REPO / "prompts/select_story.md").read_text(encoding="utf-8")
    assert b_sys.startswith(user_prompt.split("{target_min}")[0])                  # user's text first, verbatim


# ---------------------------------------------------------------- game presets
def test_game_presets_valid():
    cfg = load_config(REPO / "config.example.yaml")
    ids = [g["id"] for g in games.list_games(cfg)]
    assert {"subnautica2", "minecraft_horror"} <= set(ids)
    for gid in ids:
        g = games.load(cfg, gid)
        assert g["keywords"] and set(g["beats"]) <= set(sel.BEATS) and len(g["target_minutes"]) == 2
    with pytest.raises(ValueError, match="ไม่พบ game preset"):
        games.load(cfg, "nope")


def test_game_in_select_prompts_and_target(proj):  # noqa: F811
    with_games(proj)
    cfg = load_config(proj / "config.yaml")
    games.set_episode_game(cfg, "ep01", "minecraft_horror")
    fake = FakeClient()
    _, edit = sel.select("ep01", cfg, client=fake)
    a_sys = [kw for k, kw in fake.calls if k == "a"][0]["system"][0]["text"]
    b_sys = [kw for k, kw in fake.calls if k == "b"][0]["system"][0]["text"]
    assert "## Game: Minecraft Horror" in a_sys and "## Game: Minecraft Horror" in b_sys
    assert "25–35 minutes" in b_sys and edit["target"] == [25.0, 35.0]          # the game's target length
    with pytest.raises(ValueError):
        games.set_episode_game(cfg, "ep01", "nope")


def test_game_bad_preset(tmp_path):
    (tmp_path / "presets/games").mkdir(parents=True)
    (tmp_path / "config.yaml").write_text("{}\n")
    (tmp_path / "presets/games/x.yaml").write_text("beats: {scare: boo}\nmarker_colors: {hook: gold}\n")
    cfg = load_config(tmp_path / "config.yaml")
    with pytest.raises(ValueError, match="unknown beat"):
        games.load(cfg, "x")


def test_game_keywords_colours_and_cli(tmp_path):
    from .conftest import GAME, MIC, PARTNER, make_clip
    root = tmp_path
    for d in ("inbox/ep01", "work", "output", "presets", "prompts"):
        (root / d).mkdir(parents=True, exist_ok=True)
    with_games(root)
    (root / "presets/keywords_th.txt").write_text("เฮ้ย\n", encoding="utf-8")
    (root / "config.yaml").write_text("analyze: {seg_min_sec: 5, seg_max_sec: 10}\n", encoding="utf-8")
    make_clip(root / "inbox/ep01/a.mkv", 0, 30, [GAME, MIC, PARTNER])
    r = subprocess.run(["proeditorx", "--config", str(root / "config.yaml"), "analyze", "ep01", "--no-transcript",
                        "--game", "subnautica2"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert json.loads((root / "work/ep01/episode.json").read_text())["game"] == "subnautica2"
    assert json.loads((root / "work/ep01/candidates.json").read_text())["game"] == "subnautica2"
    bad = subprocess.run(["proeditorx", "--config", str(root / "config.yaml"), "analyze", "ep01", "--game", "nope"],
                         capture_output=True, text=True)
    assert bad.returncode == 1 and "ไม่พบ game preset" in bad.stderr
    # keywords: a transcript line with a game word gets the keyword bonus
    cfg = load_config(root / "config.yaml")
    from proeditorx import candidates as cand
    g = games.load(cfg, "subnautica2")
    assert "ออกซิเจน" in g["keywords"] and "ออกซิเจน" not in cand.load_keywords(root / "presets/keywords_th.txt")


# ---------------------------------------------------------------- pluggable exporter
class DummyExporter(Exporter):
    name = "dummy"
    description = "test exporter"
    calls = []

    def export(self, ep, cfg, force=False):
        from proeditorx.timing import StepTimer
        DummyExporter.calls.append(ep)
        t = StepTimer()
        with t.step("dummy") as st:
            st["note"] = "sent to a pretend editor"
        return t, {"validate": {"ok": True, "errors": [], "notes": []}}


def test_exporter_registry(tmp_path):
    (tmp_path / "config.yaml").write_text("{}\n")
    cfg = load_config(tmp_path / "config.yaml")
    assert get_exporter(cfg).name == "fcpxml"
    cfg["export"]["exporter"] = "tests.test_phase6:DummyExporter"            # a plugin, by name
    exp = get_exporter(cfg)
    assert isinstance(exp, DummyExporter)
    cfg["export"]["exporter"] = "resolve_studio"
    with pytest.raises(ValueError, match="unknown exporter 'resolve_studio'"):
        get_exporter(cfg)


def test_monitor_uses_the_configured_exporter(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from proeditorx.ui.server import create_app

    from .test_ui import wait
    for d in ("inbox/ep01", "work/ep01", "output", "presets", "prompts"):
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    with_games(tmp_path)
    (tmp_path / "config.yaml").write_text("export: {exporter: 'tests.test_phase6:DummyExporter'}\n")
    (tmp_path / "work/ep01/edit.json").write_text(json.dumps({"segments": [], "target": [1, 2]}))
    c = TestClient(create_app(tmp_path / "config.yaml", opener=lambda p: None))
    DummyExporter.calls.clear()
    v = wait(c, c.post("/api/jobs", json={"ep": "ep01", "kind": "export"}).json()["id"])
    assert v["state"] == "done" and DummyExporter.calls == ["ep01"] and v["steps"][0][0] == "dummy"
    assert [g["id"] for g in c.get("/api/games").json()] == ["minecraft_horror", "subnautica2"]
    assert c.post("/api/episodes/ep01/game", json={"game": "subnautica2"}).json() == {"game": "subnautica2"}
    assert c.post("/api/episodes/ep01/game", json={"game": "nope"}).status_code == 400
