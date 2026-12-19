"""Monitor helpers (Phase 4): progress + ETA from past timings, inbox scan, crash-resume markers,
cost totals, review edits (order / add back), preview proxies. No web code here."""
from __future__ import annotations

import datetime
import json
import time
from pathlib import Path

from .. import media

# ---------------------------------------------------------------- stages, steps, timings
STAGES = [("analyze", "วิเคราะห์"), ("select", "เลือกฉาก"), ("export", "Export")]
STAGE_STEPS = {
    "analyze": ["probe", "audio", "transcript", "signals", "candidates"],
    "select": ["pass_a", "pass_b", "postcheck"],
    "select_manual": ["pass_a (manual)", "pass_b (manual)", "postcheck"],
    "export": ["media", "fcpxml", "srt", "markers", "validate"],
}
# seconds: "h" = per hour of footage, "s" = fixed. Measured on an RTX 3070 Laptop (large-v3: 8:42 for 2.5 h).
DEFAULT_TIMES = {
    "probe": {"s": 1}, "audio": {"h": 4}, "transcript:large-v3": {"h": 210}, "transcript:turbo": {"h": 36},
    "transcript:large-v3-turbo": {"h": 36}, "transcript:medium": {"h": 120}, "signals": {"h": 2},
    "candidates": {"s": 1}, "pass_a": {"s": 30}, "pass_b": {"s": 90}, "postcheck": {"s": 1},
    "pass_a (manual)": {"s": 0.3}, "pass_b (manual)": {"s": 0.3},
    "media": {"s": 1}, "fcpxml": {"s": 0.5}, "srt": {"s": 1}, "markers": {"s": 0.5}, "validate": {"s": 0.5},
}


class Timings:
    """Past step durations (work/_timings.json) -> expected seconds for the next run."""

    def __init__(self, path: Path):
        self.path = path
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}

    @staticmethod
    def key(step: str, model: str) -> str:
        return f"transcript:{model}" if step == "transcript" else step

    def expect(self, step: str, hours: float, model: str) -> float:
        k = self.key(step, model)
        t = self.data.get(k) or DEFAULT_TIMES.get(k) or DEFAULT_TIMES.get(step) or {"s": 1}
        return float(t["h"]) * max(hours, 0.01) if "h" in t else float(t["s"])

    def learn(self, step: str, secs: float, hours: float, model: str) -> None:
        k = self.key(step, model)
        base = self.data.get(k) or DEFAULT_TIMES.get(k) or {"s": secs}
        if "h" in base:
            if hours <= 0:
                return
            new = {"h": secs / hours}
        else:
            new = {"s": secs}
        old = self.data.get(k)
        if old and list(old) == list(new):
            new = {u: round(0.5 * old[u] + 0.5 * v, 3) for u, v in new.items()}   # moving average
        self.data[k] = {u: round(v, 3) for u, v in new.items()}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=1), encoding="utf-8")


def plan_for(kind: str, manual: bool) -> list[str]:
    return {"run": ["analyze", "select", "export"]}.get(kind, [kind])


def stage_steps(stage: str, manual: bool) -> list[str]:
    return STAGE_STEPS["select_manual" if stage == "select" and manual else stage]


def progress_view(plan: list[str], manual: bool, done: dict[str, float], stage_state: dict[str, str],
                  stage_time: dict[str, float], cur_stage: str | None, cur_step: str | None, step_started: float,
                  frac: float | None, expect, now: float) -> dict:
    """Per-stage status / % / elapsed / ETA and the whole job's % / ETA.
    done: finished step -> seconds; expect(step) -> expected seconds."""
    labels = dict(STAGES)
    stages, total_exp, total_done, eta = [], 0.0, 0.0, 0.0
    for st in plan:
        names = stage_steps(st, manual)
        exp = {n: max(expect(n), 0.05) for n in names}
        s_total = sum(exp.values())
        status = stage_state.get(st, "pending")
        if status == "done":
            got, rem = s_total, 0.0
        else:
            got = sum(exp[n] for n in names if n in done)
            rem = sum(exp[n] for n in names if n not in done)
            if st == cur_stage and cur_step in exp and cur_step not in done:
                el = now - step_started
                e = exp[cur_step]
                if frac is not None and frac > 0.02:          # the step reports real progress
                    cur_rem = el * (1 - frac) / frac
                    got += e * frac
                else:
                    f = min(0.95, el / e)
                    cur_rem = max(e - el, e * 0.05)
                    got += e * f
                rem = rem - e + cur_rem
        pct = 100.0 if status == "done" else min(99.0, 100.0 * got / s_total) if s_total else 0.0
        waiting = status == "needs_input"
        stages.append({"stage": st, "label": labels.get(st, st), "status": status, "pct": round(pct, 1),
                       "elapsed": round(stage_time.get(st, 0.0), 1),
                       "eta": None if waiting or status in ("done", "error", "cancelled") else round(rem, 1)})
        total_exp += s_total
        total_done += s_total * pct / 100
        if not waiting and status not in ("done", "error", "cancelled"):
            eta += rem
    return {"stages": stages, "pct": round(100 * total_done / total_exp, 1) if total_exp else 0.0,
            "eta": round(eta, 1)}


# ---------------------------------------------------------------- inbox scan, crash markers
_dur_cache: dict[tuple, float | None] = {}


def file_duration(p: Path, ffprobe: str) -> float | None:
    st = p.stat()
    key = (str(p), st.st_size, st.st_mtime)
    if key not in _dur_cache:
        try:
            _dur_cache[key] = media.probe_file(p, ffprobe)["dur"]
        except Exception:          # still being copied, or not a video
            _dur_cache[key] = None
    return _dur_cache[key]


def hms(sec: float | None) -> str:
    if sec is None:
        return "?"
    sec = int(round(sec))
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def state_file(cfg: dict) -> Path:
    return cfg["paths"]["work"] / "_monitor.json"


def load_state(cfg: dict) -> dict:
    try:
        return json.loads(state_file(cfg).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(cfg: dict, st: dict) -> None:
    p = state_file(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def run_marker(cfg: dict, ep: str) -> Path:
    return cfg["paths"]["work"] / ep / "_run.json"


def scan_inbox(cfg: dict, running_ep: str | None, ep_re, copy_quiet_sec: float = 10.0) -> dict:
    """New episodes (videos, never started, not put off with "Later") and runs a crash interrupted."""
    inbox, work = cfg["paths"]["inbox"], cfg["paths"]["work"]
    later = set(load_state(cfg).get("later", []))
    new, interrupted = [], []
    now = time.time()
    for d in sorted(inbox.iterdir(), key=lambda p: media.natural_key(p)) if inbox.exists() else []:
        if not d.is_dir() or not ep_re.match(d.name):
            continue
        ep = d.name
        marker = run_marker(cfg, ep)
        if marker.exists() and ep != running_ep:
            try:
                info = json.loads(marker.read_text(encoding="utf-8"))
            except ValueError:
                info = {}
            interrupted.append({"ep": ep, "kind": info.get("kind", "run"), "started": info.get("started", "")})
            continue
        files = media.list_inputs(d)
        if not files or (work / ep / "probe.json").exists() or ep in later or ep == running_ep:
            continue
        copying = any(p.suffix == ".part" for p in d.iterdir()) or \
            any(now - f.stat().st_mtime < copy_quiet_sec for f in files)
        durs = [None if copying else file_duration(f, cfg["tools"]["ffprobe"]) for f in files]
        total = None if any(x is None for x in durs) else sum(durs)
        new.append({"ep": ep, "files": len(files), "dur": total, "dur_txt": hms(total), "copying": copying,
                    "gb": round(sum(f.stat().st_size for f in files) / 1e9, 2)})
    return {"new": new, "interrupted": interrupted}


# ---------------------------------------------------------------- cost
def cost_summary(cfg: dict, ep: str | None = None, month: str | None = None) -> dict:
    month = month or datetime.date.today().strftime("%Y-%m")
    work = cfg["paths"]["work"]
    eps, m_tot = [], {"thb": 0.0, "usd": 0.0, "input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "calls": 0}
    detail = None
    for cp in sorted(work.glob("*/cost.json")) if work.exists() else []:
        try:
            doc = json.loads(cp.read_text(encoding="utf-8"))
        except ValueError:
            continue
        rows = doc.get("history") or doc.get("calls") or []
        fallback = datetime.datetime.fromtimestamp(cp.stat().st_mtime).isoformat(timespec="seconds")
        e = {"ep": cp.parent.name, "thb": 0.0, "usd": 0.0, "tokens": 0, "calls": len(rows), "month_thb": 0.0}
        for r in rows:
            at = r.get("at") or fallback
            tok = sum(int(r.get(k, 0)) for k in ("input", "output", "cache_read", "cache_write"))
            e["thb"] += r.get("thb", 0.0)
            e["usd"] += r.get("usd", 0.0)
            e["tokens"] += tok
            if at.startswith(month):
                e["month_thb"] += r.get("thb", 0.0)
                m_tot["thb"] += r.get("thb", 0.0)
                m_tot["usd"] += r.get("usd", 0.0)
                m_tot["calls"] += 1
                for k in ("input", "output", "cache_read", "cache_write"):
                    m_tot[k] += int(r.get(k, 0))
        for k in ("thb", "usd", "month_thb"):
            e[k] = round(e[k], 4 if k == "usd" else 2)
        eps.append(e)
        if ep and cp.parent.name == ep:
            detail = {"rows": rows, **e}
    m_tot["thb"], m_tot["usd"] = round(m_tot["thb"], 2), round(m_tot["usd"], 4)
    return {"month": month, "month_total": m_tot, "episodes": eps, "ep": detail}


# ---------------------------------------------------------------- review edits
def load_edit(work: Path) -> dict:
    p = work / "edit.json"
    if not p.exists():
        raise FileNotFoundError("ยังไม่มีผลเลือกฉาก")
    return json.loads(p.read_text(encoding="utf-8"))


def save_edit(work: Path, edit: dict) -> None:
    from ..select import chapter_times
    edit["chapters_t"] = chapter_times(edit) if edit.get("chapters") else []
    on = [x for x in edit["segments"] if not x.get("skip")]
    edit["total_sec"] = round(sum(x["e"] - x["s"] for x in on), 1)
    tmp = work / "edit.json.tmp"
    tmp.write_text(json.dumps(edit, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(work / "edit.json")


def reorder(edit: dict, order: list[int]) -> dict:
    ids = [x["i"] for x in edit["segments"]]
    if sorted(order) != sorted(ids):
        raise ValueError("ลำดับใหม่ต้องมีทุกฉากครบ ฉากละครั้ง")
    by = {x["i"]: x for x in edit["segments"]}
    edit["segments"] = [by[i] for i in order]
    return edit


def used_cands(edit: dict) -> set[int]:
    out: set[int] = set()
    for sg in edit["segments"]:
        if not sg.get("skip"):
            out.update(sg["cand"] if isinstance(sg["cand"], list) else [sg["cand"]])
    return out


def ratings(work: Path) -> dict[int, dict]:
    a = work / "select_a.json"
    if a.exists():
        return {r["id"]: r for r in json.loads(a.read_text(encoding="utf-8"))["items"]}
    return {}


def dropped(work: Path) -> list[dict]:
    """Analyzed clips not in the cut (turned-off scenes count as dropped), best first."""
    edit = load_edit(work)
    cands = json.loads((work / "candidates.json").read_text(encoding="utf-8"))["c"]
    files = json.loads((work / "probe.json").read_text(encoding="utf-8"))["files"]
    rate, used = ratings(work), used_cands(edit)
    out = []
    for c in cands:
        if c["id"] in used:
            continue
        r = rate.get(c["id"], {})
        f = files[c["f"]]
        out.append({"id": c["id"], "file": f["name"], "ls": round(c["s"] - f["off"], 1),
                    "le": round(c["e"] - f["off"], 1), "dur": round(c["e"] - c["s"], 1), "score": c["score"],
                    "keep": r.get("keep"), "beat": r.get("beat"), "title_th": r.get("title_th") or c["txt"][:40]})
    return sorted(out, key=lambda x: (-(x["keep"] if x["keep"] is not None else -1), -x["score"]))


def add_back(work: Path, cand_id: int, handle: float = 0.4) -> dict:
    """Put an analyzed clip back into the cut, in time order, without overlapping its neighbours."""
    from ..select import MARKER_COLOR
    edit = load_edit(work)
    cands = {c["id"]: c for c in json.loads((work / "candidates.json").read_text(encoding="utf-8"))["c"]}
    files = json.loads((work / "probe.json").read_text(encoding="utf-8"))["files"]
    c = cands.get(cand_id)
    if c is None:
        raise ValueError("ไม่พบช่วงนี้")
    turned_off = [x for x in edit["segments"] if x.get("skip") and
                  cand_id in (x["cand"] if isinstance(x["cand"], list) else [x["cand"]])]
    if turned_off:                                    # it is in the list, only switched off
        turned_off[0]["skip"] = False
        save_edit(work, edit)
        return turned_off[0]
    f = files[c["f"]]
    s, e = max(f["off"], c["s"] - handle), min(f["off"] + f["dur"], c["e"] + handle)
    segs = edit["segments"]
    for x in segs:                                    # no overlap with a scene of the same file
        if x["f"] == c["f"] and x["role"] != "hook_cold_open" and not x.get("skip"):
            if x["s"] <= s < x["e"]:
                s = x["e"]
            if x["s"] < e <= x["e"]:
                e = x["s"]
    if e - s < 2:
        raise ValueError("ช่วงนี้ซ้อนกับฉากที่มีอยู่แล้วเกือบทั้งหมด")
    r = ratings(work).get(cand_id, {})
    beat = r.get("beat") or "filler"
    new = {"cand": cand_id, "f": c["f"], "s": round(s, 2), "e": round(e, 2), "role": beat, "beat": beat,
           "marker_color": MARKER_COLOR.get(beat, "cream"), "title_th": r.get("title_th") or c["txt"][:40],
           "keep": r.get("keep", 0), "score": c["score"], "reason": "เพิ่มเองตอนตรวจฉาก",
           "i": max([x["i"] for x in segs] + [0]) + 1,
           "ls": round(s - f["off"], 2), "le": round(e - f["off"], 2)}
    k = len(segs)
    for j, x in enumerate(segs):                      # before the first later scene (hook stays first)
        if x["role"] != "hook_cold_open" and x["s"] > s:
            k = j
            break
    segs.insert(k, new)
    save_edit(work, edit)
    return new


# ---------------------------------------------------------------- preview
BROWSER_EXT = {".mp4", ".m4v", ".mov", ".webm"}     # usually playable in Chrome/Edge/Safari


def make_proxy(src: Path, ls: float, le: float, out_dir: Path, ffmpeg: str = "ffmpeg") -> Path:
    """Small 480p H.264/AAC copy of one scene for the browser player (preview only, never exported)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{src.stem}_{ls:.2f}_{le:.2f}.mp4".replace(" ", "_")
    if out.exists() and out.stat().st_size > 0:
        return out
    tmp = out.with_suffix(".part.mp4")
    media.run([ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{ls:.3f}", "-i", str(src),
               "-t", f"{max(0.5, le - ls):.3f}", "-map", "0:v:0", "-map", "0:a:0?", "-vf", "scale=-2:480",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "30", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-movflags", "+faststart", str(tmp)])
    tmp.replace(out)
    return out
