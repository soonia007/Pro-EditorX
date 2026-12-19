"""`proeditorx thai-model`: one-time setup of a Thai fine-tuned Whisper for the text pass.

Downloads Thonburian Whisper (biodatlab/whisper-th-large-v3-combined, Mahidol University, WER 6.59 on
Common Voice 13 Thai per its README) and converts it to CTranslate2 (the format faster-whisper loads)
into models/whisper-th-large-v3-ct2, then sets `thai_text_model` in config.yaml. Needs transformers +
torch for the conversion only (pip install transformers torch); about 3 GB to download.
"""
from __future__ import annotations

import shutil
from pathlib import Path

REPO = "biodatlab/whisper-th-large-v3-combined"
DIR = "models/whisper-th-large-v3-ct2"


def status(cfg: dict) -> dict:
    p = cfg.get("thai_text_model")
    full = (cfg["_root"] / p) if p and not Path(p).is_absolute() else (Path(p) if p else None)
    ready = bool(full and (full / "model.bin").exists())
    return {"configured": p, "ready": ready, "default_dir": str(cfg["_root"] / DIR),
            "installed": (cfg["_root"] / DIR / "model.bin").exists()}


def setup(cfg: dict, repo: str = REPO, out: Path | None = None, set_config: bool = True) -> Path:
    out = out or cfg["_root"] / DIR
    if not (out / "model.bin").exists():
        try:
            import torch  # noqa: F401
            import transformers  # noqa: F401
        except ImportError:
            raise RuntimeError("ต้องติดตั้งตัวแปลงโมเดลก่อน (ครั้งเดียว): pip install transformers torch")
        from ctranslate2.converters import TransformersConverter
        print(f"downloading + converting {repo} -> {out} (one time, ~3 GB) ...", flush=True)
        last = None
        for copy in (["tokenizer.json", "preprocessor_config.json"], ["preprocessor_config.json"]):
            try:
                TransformersConverter(repo, copy_files=copy, load_as_float16=True).convert(
                    str(out), quantization="float16", force=True)
                last = None
                break
            except Exception as e:  # a file missing from the repo: try with fewer files
                last = e
                shutil.rmtree(out, ignore_errors=True)
        if last is not None:
            raise RuntimeError(f"แปลงโมเดลไม่สำเร็จ: {last}")
    if set_config:
        from .ui.server import set_config_values
        rel = out.relative_to(cfg["_root"]) if out.is_relative_to(cfg["_root"]) else out
        set_config_values(cfg["_root"] / "config.yaml", cfg["_root"] / "config.example.yaml",
                          {"thai_text_model": rel.as_posix()})
    return out
