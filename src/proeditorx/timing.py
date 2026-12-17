"""Per-step timer that logs and prints a summary table."""
from __future__ import annotations

import logging
import time
from contextlib import contextmanager

log = logging.getLogger("proeditorx")


def fmt_secs(s: float) -> str:
    if s < 60:
        return f"{s:.1f}s"
    m, s = divmod(int(round(s)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class StepTimer:
    def __init__(self) -> None:
        self.rows: list[tuple[str, float, str]] = []
        self._t0 = time.perf_counter()

    @contextmanager
    def step(self, name: str):
        info = {"note": ""}
        log.info("-> %s", name)
        t = time.perf_counter()
        try:
            yield info
        finally:
            dt = time.perf_counter() - t
            self.rows.append((name, dt, info["note"]))
            log.info("<- %s %s %s", name, fmt_secs(dt), info["note"])

    def table(self) -> str:
        total = time.perf_counter() - self._t0
        lines = [f"{'step':<12} {'time':>9}  note", "-" * 48]
        lines += [f"{n:<12} {fmt_secs(dt):>9}  {note}" for n, dt, note in self.rows]
        lines += ["-" * 48, f"{'total':<12} {fmt_secs(total):>9}"]
        return "\n".join(lines)
