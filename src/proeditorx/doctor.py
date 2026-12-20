"""Environment checks. Each check returns (ok, detail, fix)."""
from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import subprocess
import sys

Check = tuple[bool, str, str]


def is_apple_silicon() -> bool:
    return sys.platform == "darwin" and platform.machine() == "arm64"


def check_python() -> Check:
    v = sys.version_info
    return (v >= (3, 11), f"{v.major}.{v.minor}.{v.micro}",
            "Install Python 3.11+ (python.org) and reinstall: pip install -e .")


def check_tool(name: str) -> Check:
    path = shutil.which(name)
    if not path:
        return (False, "not on PATH",
                "Install ffmpeg (Windows: winget install Gyan.FFmpeg | Mac: brew install ffmpeg)")
    try:
        out = subprocess.run([path, "-version"], capture_output=True, text=True, timeout=10)
        first = out.stdout.splitlines()[0] if out.stdout else path
    except (OSError, subprocess.SubprocessError):
        first = path
    return (True, first[:60], "")


def check_gpu() -> Check:
    if is_apple_silicon():
        return (True, f"Apple Silicon ({platform.machine()})", "")
    try:
        import ctranslate2  # bundled with faster-whisper
        n = ctranslate2.get_cuda_device_count()
    except Exception:
        n = 0
    if n > 0:
        from .cudalibs import missing_cuda_libs
        missing = missing_cuda_libs()
        if missing:
            return (False, f"CUDA devices: {n}, but missing {', '.join(missing)}",
                    'pip install -e ".[cuda]"  (installs cuBLAS 12 + cuDNN 9 into the venv)')
        return (True, f"CUDA devices: {n}, cuBLAS + cuDNN OK", "")
    return (False, "no CUDA GPU / not Apple Silicon (CPU fallback, slow)",
            "Install NVIDIA driver + CUDA 12 / cuDNN 9 (see faster-whisper README), or run on a Mac M-series")


def check_whisper() -> Check:
    names = ["faster_whisper"] + (["mlx_whisper"] if is_apple_silicon() else [])
    found = [n for n in names if importlib.util.find_spec(n)]
    if "faster_whisper" in found:
        return (True, ", ".join(found), "")
    return (False, "faster_whisper not importable", "pip install -e .  (Mac: pip install -e .[mac])")


def check_api_key() -> Check:
    if os.environ.get("ANTHROPIC_API_KEY"):
        return (True, "ANTHROPIC_API_KEY set", "")
    try:
        from .config import load_config, select_mode
        if select_mode(load_config()) == "manual":
            return (True, "not needed (scenes are picked with Claude Pro, copy-paste)", "")
    except Exception:
        pass
    return (False, "ANTHROPIC_API_KEY not set",
            "Set env var ANTHROPIC_API_KEY (Windows: setx ANTHROPIC_API_KEY ... | Mac: export in ~/.zshrc)")


CHECKS = [
    ("Python >= 3.11", check_python),
    ("ffmpeg", lambda: check_tool("ffmpeg")),
    ("ffprobe", lambda: check_tool("ffprobe")),
    ("GPU", check_gpu),
    ("Whisper", check_whisper),
    ("API key", check_api_key),
]


def run() -> int:
    failed = 0
    for label, fn in CHECKS:
        ok, detail, fix = fn()
        print(f"[{'OK  ' if ok else 'FAIL'}] {label:<15} {detail}")
        if not ok:
            failed += 1
            print(f"       fix: {fix}")
    print(f"\n{len(CHECKS) - failed}/{len(CHECKS)} checks passed")
    return 1 if failed else 0
