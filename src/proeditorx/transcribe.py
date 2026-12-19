"""Thai speech-to-text: faster-whisper (CUDA/CPU) or mlx-whisper (Apple Silicon)."""
from __future__ import annotations

import importlib.util
import logging
import os
import platform
import sys
from pathlib import Path

import numpy as np

from . import runctl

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
    """Settings come from config (see config.example.yaml, 'whisper' section)."""

    def __init__(self, model: str, language: str, device: str = "auto",
                 compute_type: str = "auto", batch_size: int = 8, mlx_repo: str | None = None,
                 beam_size: int = 5, word_timestamps: bool = True, initial_prompt: str | None = None,
                 hotwords: str | None = None, vad: dict | None = None,
                 repetition_penalty: float = 1.0):
        self.model_name = model
        self.language = language
        self.device = resolve_device(device)
        self.compute_type = compute_type
        if compute_type == "auto":
            self.compute_type = "float16" if self.device == "cuda" else "int8"
        self.batch_size = batch_size
        self.mlx_repo = mlx_repo or f"mlx-community/whisper-{model}"
        self.beam_size = beam_size
        self.word_timestamps = word_timestamps
        from .textclean import OLD_DEFAULT_PROMPT
        if initial_prompt and initial_prompt.strip() == OLD_DEFAULT_PROMPT:
            log.warning("ignoring old whisper_prompt from config.yaml (it leaked into the transcript)")
            initial_prompt = None
        self.initial_prompt = initial_prompt or None
        self.repetition_penalty = repetition_penalty
        self.hotwords = hotwords or None
        self.vad = vad or {}
        self._model = None
        self._pipe = None

    @classmethod
    def from_config(cls, cfg: dict) -> "Transcriber":
        return cls(cfg["whisper_model"], cfg["language"], cfg["device"], cfg["compute_type"],
                   int(cfg["whisper_batch_size"]), cfg.get("mlx_repo"),
                   int(cfg["whisper_beam_size"]), bool(cfg["whisper_word_timestamps"]),
                   cfg.get("whisper_prompt"), cfg.get("whisper_hotwords"), cfg.get("vad"),
                   float(cfg.get("whisper_repetition_penalty") or 1.0))

    def _load(self) -> None:
        if self.device == "mlx" or self._model is not None:
            return
        if self.device == "cuda":
            from .cudalibs import add_nvidia_lib_dirs
            add_nvidia_lib_dirs()
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        from faster_whisper import WhisperModel
        log.info("loading whisper %s on %s (%s, batch %d, beam %d)", self.model_name, self.device,
                 self.compute_type, self.batch_size, self.beam_size)
        self._model = WhisperModel(self.model_name, device=self.device, compute_type=self.compute_type)
        if self.batch_size > 1:
            from faster_whisper import BatchedInferencePipeline
            self._pipe = BatchedInferencePipeline(model=self._model)

    def _run(self, audio: np.ndarray, batch_size: int) -> list[dict]:
        common = dict(language=self.language, vad_filter=True, vad_parameters=self.vad or None,
                      beam_size=self.beam_size, word_timestamps=self.word_timestamps,
                      initial_prompt=self.initial_prompt, hotwords=self.hotwords,
                      repetition_penalty=self.repetition_penalty)
        if batch_size > 1 and self._pipe is not None:
            # without_timestamps defaults to True in batched mode -> one segment per ~30 s chunk
            segs, _ = self._pipe.transcribe(audio, batch_size=batch_size, without_timestamps=False, **common)
        else:
            segs, _ = self._model.transcribe(audio, condition_on_previous_text=False, **common)
        total = len(audio) / 16000
        out, mark = [], 600.0
        for s in segs:
            seg = {"s": round(float(s.start), 2), "e": round(float(s.end), 2), "t": s.text.strip(),
                   "lp": round(float(s.avg_logprob), 3), "ns": round(float(s.no_speech_prob), 3),
                   "cr": round(float(s.compression_ratio), 2)}
            if s.words:  # keep the raw token text (leading space matters when re-joining)
                seg["w"] = [[round(float(w.start), 2), round(float(w.end), 2), w.word,
                             round(float(w.probability), 2)] for w in s.words if w.word.strip()]
            out.append(seg)
            runctl.set_progress(s.end / total if total else 0)
            runctl.check()                  # Cancel between segments
            if s.end >= mark:
                log.info("   transcribed %.0f / %.0f min", s.end / 60, total / 60)
                mark += 600.0
        return out

    def text_only(self, audio: np.ndarray) -> str:
        """Text of a short window (<= 30 s), no timestamps: for a Thai fine-tuned model, which is
        trained without timestamps (Thonburian Whisper README)."""
        self._load()
        segs, _ = self._model.transcribe(audio, language=self.language, beam_size=self.beam_size,
                                         without_timestamps=True, word_timestamps=False, vad_filter=False,
                                         condition_on_previous_text=False,
                                         repetition_penalty=self.repetition_penalty)
        return " ".join(x.text.strip() for x in segs).strip()

    def close(self) -> None:
        """Free the model (and its GPU memory) before another one is loaded."""
        import gc
        self._pipe = None
        self._model = None
        gc.collect()

    def transcribe(self, audio: np.ndarray) -> list[dict]:
        """Return segments [{"s","e","t","w":[[s,e,word],...]}] in seconds of this audio."""
        if self.device == "mlx":
            import mlx_whisper
            res = mlx_whisper.transcribe(audio, path_or_hf_repo=self.mlx_repo, language=self.language,
                                         condition_on_previous_text=False,
                                         word_timestamps=self.word_timestamps,
                                         initial_prompt=self.initial_prompt)
            out = []
            for s in res["segments"]:
                seg = {"s": round(float(s["start"]), 2), "e": round(float(s["end"]), 2), "t": s["text"].strip(),
                       "lp": s.get("avg_logprob"), "ns": s.get("no_speech_prob"), "cr": s.get("compression_ratio")}
                if s.get("words"):
                    seg["w"] = [[round(float(w["start"]), 2), round(float(w["end"]), 2), w["word"],
                                 round(float(w.get("probability", 1.0)), 2)]
                                for w in s["words"] if w["word"].strip()]
                out.append(seg)
            return out
        self._load()
        bs = self.batch_size
        while True:
            try:
                return self._run(audio, bs)
            except RuntimeError as e:  # CUDA OOM: halve the batch and retry
                if "out of memory" not in str(e).lower() or bs <= 1:
                    raise
                bs //= 2
                log.warning("GPU out of memory -> retrying with batch_size %d", bs)
