"""Make pip-installed NVIDIA libs (nvidia-cublas-cu12, nvidia-cudnn-cu12) loadable.

faster-whisper/CTranslate2 needs cuBLAS 12 + cuDNN 9 at runtime. Installing them with
`pip install -e .[cuda]` puts them under site-packages/nvidia/<lib>/{bin,lib}, which
Windows/Linux do not search by default. Call add_nvidia_lib_dirs() before loading a model.
"""
from __future__ import annotations

import ctypes
import importlib.util
import os
import sys
from pathlib import Path

WIN_DLLS = {"cuBLAS 12": "cublas64_12.dll", "cuDNN 9": "cudnn64_9.dll"}
LINUX_LIBS = {"cuBLAS 12": "libcublas.so.12", "cuDNN 9": "libcudnn.so.9"}
_added: list[Path] | None = None


def nvidia_lib_dirs() -> list[Path]:
    spec = importlib.util.find_spec("nvidia")
    if spec is None or not spec.submodule_search_locations:
        return []
    sub = "bin" if sys.platform == "win32" else "lib"
    dirs = []
    for root in spec.submodule_search_locations:
        for pkg in sorted(Path(root).iterdir()):
            d = pkg / sub
            if d.is_dir():
                dirs.append(d)
    return dirs


def add_nvidia_lib_dirs() -> list[Path]:
    """Idempotent. Windows: add to DLL search path + PATH. Linux: preload the libs."""
    global _added
    if _added is not None:
        return _added
    dirs = nvidia_lib_dirs()
    if sys.platform == "win32":
        for d in dirs:
            os.add_dll_directory(str(d))
        os.environ["PATH"] = os.pathsep.join([str(d) for d in dirs] + [os.environ.get("PATH", "")])
    elif sys.platform.startswith("linux"):
        for name in LINUX_LIBS.values():
            for d in dirs:
                p = d / name
                if p.exists():
                    try:
                        ctypes.CDLL(str(p), mode=ctypes.RTLD_GLOBAL)
                    except OSError:
                        pass
                    break
    _added = dirs
    return dirs


def missing_cuda_libs() -> list[str]:
    """Names of required CUDA libs that cannot be loaded (empty = all good)."""
    add_nvidia_lib_dirs()
    libs = WIN_DLLS if sys.platform == "win32" else LINUX_LIBS
    missing = []
    for label, name in libs.items():
        try:
            ctypes.CDLL(name)
        except OSError:
            missing.append(label)
    return missing
