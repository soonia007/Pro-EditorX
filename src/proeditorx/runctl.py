"""Run control shared by the pipeline and the monitor app: cancel requests, progress, step events.

The pipeline calls check() at safe points (between steps, between Whisper segments, while ffmpeg
runs, between Claude calls) and set_progress() where it knows how far it is. Cancelling leaves
only finished outputs behind, so a later run resumes from there."""
from __future__ import annotations

import threading
from typing import Callable


class Cancelled(Exception):
    """The user pressed Cancel."""


_cancel = threading.Event()
_progress: dict[str, float] = {}
listeners: list[Callable[..., None]] = []     # called as fn("start", name) / fn("end", name, secs, note)


def request_cancel() -> None:
    _cancel.set()


def reset() -> None:
    _cancel.clear()
    _progress.clear()


def cancelled() -> bool:
    return _cancel.is_set()


def check() -> None:
    if _cancel.is_set():
        raise Cancelled("ยกเลิกแล้ว")


def set_progress(frac: float) -> None:
    """Progress (0-1) of the step that is running now."""
    _progress["frac"] = max(0.0, min(1.0, float(frac)))


def progress() -> float | None:
    return _progress.get("frac")


def emit(*args) -> None:
    if args and args[0] == "start":
        _progress.pop("frac", None)
    for fn in list(listeners):
        try:
            fn(*args)
        except Exception:  # a listener must never break the pipeline
            pass
