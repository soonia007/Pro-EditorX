"""Thai speech-to-text: faster-whisper (CUDA/CPU) or mlx-whisper (Apple Silicon)."""
from __future__ import annotations

import importlib.util
import logging
import os
import platform
import sys
from pathlib import Path

import numpy as np

log = logging.getLogger("proeditorx")


def is_apple_silicon() -> bool:
    return sys.platform == "darwin" and platform.machine() == "arm64"


def cuda_available() -> bool:
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def resolve_device(pref: str | None) -> str:
    pref = (pref or "auto").lower()
    if pref == "mps":
        pref = "mlx"
    if pref != "auto":
        return pref
    if cuda_available():
        return "cuda"
    if is_apple_silicon() and importlib.util.find_spec("mlx_whisper"):
        return "mlx"
    return "cpu"


def load_raw16k(path: Path) -> np.ndarray:
    return np.fromfile(path, dtype="<i2").astype(np.float32) / 32768.0


class Transcriber:
    def __init__(self, model: str, language: str, device: str = "auto",
                 compute_type: str = "auto", batch_size: int = 16, mlx_repo: str | None = None):
        self.model_name = model
        self.language = language
        self.device = resolve_device(device)
        self.compute_type = compute_type
        if compute_type == "auto":
            self.compute_type = "float16" if self.device == "cuda" else "int8"
        self.batch_size = batch_size
        self.mlx_repo = mlx_repo or f"mlx-community/whisper-{model}"
        self._model = None
        self._pipe = None

    def _load(self) -> None:
        if self.device == "mlx" or self._model is not None:
            return
        if self.device == "cuda":
            from .cudalibs import add_nvidia_lib_dirs
            add_nvidia_lib_dirs()
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        from faster_whisper import WhisperModel
        log.info("loading whisper %s on %s (%s)", self.model_name, self.device, self.compute_type)
        self._model = WhisperModel(self.model_name, device=self.device, compute_type=self.compute_type)
        if self.batch_size > 1:
            from faster_whisper import BatchedInferencePipeline
            self._pipe = BatchedInferencePipeline(model=self._model)

    def transcribe(self, audio: np.ndarray) -> list[tuple[float, float, str]]:
        total = len(audio) / 16000
        if self.device == "mlx":
            import mlx_whisper
            res = mlx_whisper.transcribe(audio, path_or_hf_repo=self.mlx_repo,
                                         language=self.language, condition_on_previous_text=False)
            return [(float(s["start"]), float(s["end"]), s["text"].strip()) for s in res["segments"]]
        self._load()
        if self._pipe is not None:
            # without_timestamps defaults to True in batched mode -> one segment per ~30 s chunk
            segs, _ = self._pipe.transcribe(audio, language=self.language, vad_filter=True,
                                            batch_size=self.batch_size, without_timestamps=False)
        else:
            segs, _ = self._model.transcribe(audio, language=self.language, vad_filter=True,
                                             condition_on_previous_text=False, beam_size=5)
        out, mark = [], 600.0
        for s in segs:
            out.append((float(s.start), float(s.end), s.text.strip()))
            if s.end >= mark:
                log.info("   transcribed %.0f / %.0f min", s.end / 60, total / 60)
                mark += 600.0
        return out
