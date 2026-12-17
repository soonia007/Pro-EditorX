import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from proeditorx.config import load_config

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")

# 2-minute sample split into two 60 s files. T = global time.
# game: low noise, silent 30-60. mic: quiet tone, silent 30-60, loud bursts at 70 and 80.
# partner: quiet tone, silent 30-60, loud burst at 100.
GAME = "0.03*(2*random(0)-1)*not(between(T,30,60))"
MIC = ("0.05*sin(2*PI*220*t)*not(between(T,30,60))"
       "+0.9*sin(2*PI*880*t)*(between(T,70,70.5)+between(T,80,80.5))")
PARTNER = ("0.04*sin(2*PI*330*t)*not(between(T,30,60))"
           "+0.9*sin(2*PI*660*t)*between(T,100,100.5)")


def make_clip(path: Path, offset: float, dur: float, tracks: list[str]) -> None:
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
           "-f", "lavfi", "-i", f"testsrc=size=160x90:rate=10:duration={dur}"]
    for expr in tracks:
        e = expr.replace("T", f"(t+{offset})")
        cmd += ["-f", "lavfi", "-i", f"aevalsrc='{e}':s=48000:d={dur}"]
    cmd += ["-map", "0:v"] + sum((["-map", f"{i + 1}:a"] for i in range(len(tracks))), [])
    cmd += ["-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(path)]
    subprocess.run(cmd, check=True)


@pytest.fixture(scope="session")
def project(tmp_path_factory):
    root = tmp_path_factory.mktemp("proj")
    for d in ("inbox/ep01", "work", "output", "presets", "prompts"):
        (root / d).mkdir(parents=True)
    make_clip(root / "inbox/ep01/part1.mkv", 0, 60, [GAME, MIC, PARTNER])
    make_clip(root / "inbox/ep01/part2.mkv", 60, 60, [GAME, MIC, PARTNER])
    (root / "presets/keywords_th.txt").write_text("เฮ้ย\n# comment\n", encoding="utf-8")
    cfg = {"analyze": {"seg_min_sec": 10, "seg_max_sec": 30}}
    (root / "config.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return root


@pytest.fixture(scope="session")
def cfg(project):
    return load_config(project / "config.yaml")
