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
        from . import runctl
        runctl.check()                      # Cancel takes effect between steps
        info = {"note": ""}
        log.info("-> %s", name)
        runctl.emit("start", name)
        t = time.perf_counter()
        try:
            yield info
        finally:
            dt = time.perf_counter() - t
            self.rows.append((name, dt, info["note"]))
            log.info("<- %s %s %s", name, fmt_secs(dt), info["note"])
            runctl.emit("end", name, dt, info["note"])

    def table(self) -> str:
        total = time.perf_counter() - self._t0
        w = max([12] + [len(n) for n, _, _ in self.rows])
        lines = [f"{'step':<{w}} {'time':>9}  note", "-" * (w + 36)]
        lines += [f"{n:<{w}} {fmt_secs(dt):>9}  {note}" for n, dt, note in self.rows]
        lines += ["-" * (w + 36), f"{'total':<{w}} {fmt_secs(total):>9}"]
        return "\n".join(lines)
