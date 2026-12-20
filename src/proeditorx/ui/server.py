"""Phase 4: Monitor app. `proeditorx monitor` -> http://127.0.0.1:8787 (localhost only)

Everything from the browser: inbox watch (new episodes need a click to start), Analyze -> Select ->
Export in a background worker with %, ETA from past runs, log, Cancel and resume after a crash
(status streamed with SSE), Claude Pro copy-paste or Claude API, cost per episode and month,
review (keep/drop, drag to reorder, add a clip back, preview), export of the edited list.
"""
from __future__ import annotations

import asyncio
import datetime
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from .. import doctor, media, runctl
from ..config import load_config, select_mode
from . import monitor as mon

log = logging.getLogger("proeditorx")
STATIC = Path(__file__).parent / "static"
EP_RE = re.compile(r"^[\w][\w\-. ]{0,63}$")
WHISPER_MODELS = ["large-v3", "turbo", "large-v3-turbo", "medium"]
MIN_PER_HOUR = {"large-v3": 3.6, "turbo": 0.7, "large-v3-turbo": 0.7, "medium": 2.0}  # RTX 3070 measured


# ---------------------------------------------------------------- jobs
class Job:
    def __init__(self, ep: str, kind: str, plan: list[str], manual: bool, expect: Callable[[str], float]):
        self.id = uuid.uuid4().hex[:8]
        self.ep, self.kind = ep, kind
        self.state = "running"            # running | done | error | needs_input | cancelled
        self.log: list[str] = []
        self.steps: list[list] = []
        self.message = ""
        self.started, self.ended = time.time(), None
        self.plan, self.manual, self.expect = plan, manual, expect
        self.stage: str | None = None
        self.stage_state: dict[str, str] = {}
        self.stage_time: dict[str, float] = {}
        self._stage_t0 = 0.0
        self.step: str | None = None
        self.step_note = ""
        self.step_t0 = time.time()
        self.done: dict[str, float] = {}
        self.thread_id: int | None = None

    def begin_stage(self, st: str) -> None:
        self.stage, self._stage_t0 = st, time.time()
        self.stage_state[st] = "running"

    def end_stage(self, status: str) -> None:
        if self.stage:
            self.stage_state[self.stage] = status
            self.stage_time[self.stage] = self.stage_time.get(self.stage, 0) + time.time() - self._stage_t0

    def on_step(self, kind: str, name: str, secs: float = 0.0, note: str = "") -> None:
        if kind == "start":
            self.step, self.step_t0, self.step_note = name, time.time(), ""
        else:
            self.done[name] = secs
            self.step_note = note

    def view(self, since: int = 0) -> dict:
        now = self.ended or time.time()
        st_time = dict(self.stage_time)
        if self.stage and self.stage_state.get(self.stage) == "running":
            st_time[self.stage] = st_time.get(self.stage, 0) + now - self._stage_t0
        frac = runctl.progress() if self.state == "running" else None
        prog = mon.progress_view(self.plan, self.manual, self.done, self.stage_state, st_time, self.stage,
                                 self.step, self.step_t0, frac, self.expect, now)
        return {"id": self.id, "ep": self.ep, "kind": self.kind, "state": self.state, "message": self.message,
                "log": self.log[since:], "next": len(self.log), "tail": self.log[-20:], "steps": self.steps,
                "elapsed": round(now - self.started, 1), "step": self.step, "step_note": self.step_note,
                **prog}


class Runner:
    """One job at a time (the GPU and the files of an episode are shared)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.current: Job | None = None
        self.jobs: dict[str, Job] = {}

    def busy(self) -> Job | None:
        j = self.current
        return j if j and j.state == "running" else None

    def start(self, job: Job, fn: Callable[[Job], None], on_end: Callable[[Job], None] | None = None) -> Job:
        with self.lock:
            if self.busy():
                raise HTTPException(409, f"กำลังทำงานอื่นอยู่: {self.current.kind} {self.current.ep}")
            runctl.reset()
            self.current = job
            self.jobs[job.id] = job
            for old in list(self.jobs)[:-20]:
                self.jobs.pop(old, None)

        def body():
            from ..manual import ManualStep
            job.thread_id = threading.get_ident()
            try:
                fn(job)
                job.state = "done"
            except ManualStep as m:
                job.end_stage("needs_input")
                job.state, job.message = "needs_input", str(m)
            except runctl.Cancelled:
                job.end_stage("cancelled")
                job.state, job.message = "cancelled", "ยกเลิกแล้ว: ขั้นที่ทำเสร็จแล้วเก็บไว้ กดเริ่มอีกครั้งจะทำต่อจากเดิม"
            except Exception as e:  # shown in the UI, full trace in the console
                log.exception("job %s failed", job.kind)
                job.end_stage("error")
                job.state, job.message = "error", f"{type(e).__name__}: {e}"
            finally:
                job.ended = time.time()
                runctl.reset()
                if on_end:
                    try:
                        on_end(job)
                    except Exception:
                        log.exception("job end hook failed")
        threading.Thread(target=body, daemon=True, name=f"job-{job.id}").start()
        return job


class JobLog(logging.Handler):
    def __init__(self, runner: Runner):
        super().__init__(logging.INFO)
        self.runner = runner
        self.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))

    def emit(self, record):
        j = self.runner.busy()
        if j is not None:
            j.log.append(self.format(record))
            del j.log[:-1000]


# ---------------------------------------------------------------- config.yaml edits (keep comments)
def set_config_values(cfg_path: Path, example: Path, values: dict[str, Any]) -> None:
    if not cfg_path.exists():
        if example.exists():
            shutil.copyfile(example, cfg_path)
        else:
            cfg_path.write_text("", encoding="utf-8")
    text = cfg_path.read_text(encoding="utf-8")
    if text.strip() in ("{}", "null", "~"):           # an empty mapping written as flow style
        text = ""
    for k, v in values.items():
        line = f"{k}: {json.dumps(v, ensure_ascii=False)}"      # JSON is valid YAML
        pat = re.compile(rf"^{re.escape(k)}:.*$", re.M)
        text = pat.sub(lambda _: line, text, count=1) if pat.search(text) else text.rstrip("\n") + f"\n{line}\n"
    cfg_path.write_text(text, encoding="utf-8")


def resolve_mode(cfg: dict) -> str:
    return select_mode(cfg)


def open_in_os(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))  # noqa: S606 - local folder chosen by the app
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


# ---------------------------------------------------------------- app
def create_app(config_path: str | Path | None = None, opener: Callable[[Path], None] = open_in_os) -> FastAPI:
    app = FastAPI(title="Pro-EditorX")
    runner = Runner()
    app.state.runner = runner
    handler = JobLog(runner)
    lg = logging.getLogger("proeditorx")
    lg.setLevel(logging.INFO)
    for h in [h for h in lg.handlers if isinstance(h, JobLog)]:
        lg.removeHandler(h)                       # one app per process (tests create several)
    lg.addHandler(handler)

    def on_step(*args):
        j = runner.busy()
        if j is not None and j.thread_id == threading.get_ident():
            j.on_step(*args)
    runctl.listeners[:] = [on_step]

    def cfg() -> dict:
        return load_config(config_path)

    def ep_name(ep: str) -> str:
        if not EP_RE.match(ep) or ".." in ep:
            raise HTTPException(400, "ชื่อตอนใช้ได้แค่ตัวอักษร ตัวเลข - _ . และเว้นวรรค")
        return ep

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        # another website open in the browser must not be able to drive this app
        origin = request.headers.get("origin")
        if request.method != "GET" and origin and not re.match(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$", origin):
            return JSONResponse({"detail": "forbidden origin"}, status_code=403)
        return await call_next(request)

    import hashlib
    from fastapi.responses import HTMLResponse
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    build = hashlib.sha1(page.encode("utf-8")).hexdigest()[:10]
    page = page.replace("__BUILD__", build)

    @app.get("/")
    def index():
        return HTMLResponse(page, headers={"Cache-Control": "no-store"})

    # -- status / settings
    @app.get("/api/status")
    def status():
        c = cfg()
        checks = []
        for name, fn in doctor.CHECKS:
            ok, detail, fix = fn()
            checks.append({"name": name, "ok": ok, "detail": detail, "fix": fix})
        j = runner.busy()
        return {"checks": checks, "mode": resolve_mode(c), "build": build, "busy": j.view(len(j.log)) if j else None,
                "root": str(c["_root"]), "config_file": str(c["_file"] or "")}

    @app.get("/api/settings")
    def get_settings():
        c = cfg()
        return {"target_minutes": c["target_minutes"], "whisper_model": c["whisper_model"],
                "select_mode": c.get("select_mode", "manual"), "resolved_mode": resolve_mode(c),
                "whisper_models": WHISPER_MODELS, "api_key": bool(os.environ.get("ANTHROPIC_API_KEY")),
                "thai": __import__("proeditorx.thaimodel", fromlist=["status"]).status(c)}

    @app.post("/api/settings")
    def save_settings(body: dict = Body(...)):
        c = cfg()
        vals: dict[str, Any] = {}
        if "target_minutes" in body:
            lo, hi = (float(x) for x in body["target_minutes"])
            if not (3 <= lo < hi <= 240):
                raise HTTPException(400, "ความยาวเป้าหมายต้องอยู่ระหว่าง 3-240 นาที และต่ำสุด < สูงสุด")
            vals["target_minutes"] = [lo if lo % 1 else int(lo), hi if hi % 1 else int(hi)]
        if "whisper_model" in body:
            if body["whisper_model"] not in WHISPER_MODELS:
                raise HTTPException(400, "unknown whisper model")
            vals["whisper_model"] = body["whisper_model"]
        if "select_mode" in body:
            if body["select_mode"] not in ("auto", "api", "manual"):
                raise HTTPException(400, "select_mode must be auto, api or manual")
            vals["select_mode"] = body["select_mode"]
        root = c["_root"]
        set_config_values(root / "config.yaml", root / "config.example.yaml", vals)
        return get_settings()

    # -- episodes
    def ep_files(c: dict, ep: str) -> list[Path]:
        d = c["paths"]["inbox"] / ep
        return media.list_inputs(d) if d.is_dir() else []

    def ep_summary(c: dict, ep: str) -> dict:
        work, out = c["paths"]["work"] / ep, c["paths"]["output"]
        files = ep_files(c, ep)
        cand, edit, fx = work / "candidates.json", work / "edit.json", out / f"{ep}.fcpxml"
        stale = False
        if edit.exists() and cand.exists():
            from ..select import edit_stale
            try:
                stale = edit_stale(json.loads(edit.read_text(encoding="utf-8")),
                                   json.loads(cand.read_text(encoding="utf-8"))["c"], edit, cand)
            except (ValueError, KeyError):
                stale = False
        s = {"name": ep, "files": len(files), "gb": round(sum(f.stat().st_size for f in files) / 1e9, 2),
             "analyzed": cand.exists(), "selected": edit.exists() and not stale, "stale_edit": stale,
             "exported": fx.exists() and not stale and (not edit.exists() or fx.stat().st_mtime >= edit.stat().st_mtime)}
        probe_p = work / "probe.json"
        if probe_p.exists():
            try:
                s["hours"] = round(json.loads(probe_p.read_text(encoding="utf-8"))["dur"] / 3600, 2)
            except (ValueError, KeyError):
                pass
        if edit.exists():
            try:
                ed = json.loads(edit.read_text(encoding="utf-8"))
                s["title"] = ed.get("title_th", "")
                s["final_min"] = round(sum(x["e"] - x["s"] for x in ed["segments"] if not x.get("skip")) / 60, 1)
            except (ValueError, KeyError):
                pass
        j = runner.busy()
        s["running"] = bool(j and j.ep == ep)
        return s

    @app.get("/api/episodes")
    def episodes():
        c = cfg()
        inbox = c["paths"]["inbox"]
        names = sorted([p.name for p in inbox.iterdir() if p.is_dir() and EP_RE.match(p.name)]
                       if inbox.exists() else [], key=lambda n: media.natural_key(Path(n)))
        return [ep_summary(c, n) for n in names]

    @app.post("/api/episodes")
    def new_episode(body: dict = Body(...)):
        ep = ep_name(str(body.get("name", "")).strip())
        (cfg()["paths"]["inbox"] / ep).mkdir(parents=True, exist_ok=True)
        return {"name": ep}

    @app.get("/api/episodes/{ep}")
    def episode(ep: str):
        c = cfg()
        ep = ep_name(ep)
        work = c["paths"]["work"] / ep
        info = ep_summary(c, ep)
        files = ep_files(c, ep)
        probe_p = work / "probe.json"
        durs: dict[str, float] = {}
        if probe_p.exists():
            durs = {f["name"]: f["dur"] for f in json.loads(probe_p.read_text(encoding="utf-8"))["files"]}
        rows = []
        for f in files:
            if f.name not in durs:
                try:
                    durs[f.name] = media.probe_file(f, c["tools"]["ffprobe"])["dur"]
                except Exception:
                    durs[f.name] = 0.0
            rows.append({"name": f.name, "gb": round(f.stat().st_size / 1e9, 2), "dur": durs[f.name]})
        hours = sum(r["dur"] for r in rows) / 3600
        from .. import games
        gid = games.episode_game(c, ep)
        try:
            g = games.load(c, gid)
        except ValueError:
            g, gid = {}, None
        info.update(file_list=rows, hours=round(hours, 2),
                    analyze_min=round(hours * MIN_PER_HOUR.get(c["whisper_model"], 3.6) + 1, 1),
                    mode=resolve_mode(c), target=g.get("target_minutes") or c["target_minutes"],
                    game=gid, games=games.list_games(c),
                    api_key=bool(os.environ.get("ANTHROPIC_API_KEY")))
        cand = work / "candidates.json"
        if cand.exists():
            cd = json.loads(cand.read_text(encoding="utf-8"))
            info["candidates"] = len(cd["c"])
        edit_p = work / "edit.json"
        if edit_p.exists():
            info["edit"] = json.loads(edit_p.read_text(encoding="utf-8"))
        cost_p = work / "cost.json"
        if cost_p.exists():
            cost = json.loads(cost_p.read_text(encoding="utf-8"))
            info["cost_thb"] = cost.get("total_thb")
        out = c["paths"]["output"]
        from ..exporters import get_exporter
        try:
            exp = get_exporter(c)
            info["outputs"] = [str(p) for p in exp.outputs(ep, c)]
            info["exporter"] = {"name": exp.name, "description": exp.description}
        except (ValueError, ImportError) as e:
            info["outputs"], info["exporter"] = [], {"name": "?", "description": str(e)}
        if "edit" in info and info["edit"].get("chapters"):
            from ..select import chapter_times
            info["edit"]["chapters_t"] = chapter_times(info["edit"])
        return info

    @app.post("/api/episodes/{ep}/upload")
    async def upload(ep: str, request: Request, name: str):
        """Copy one video into inbox/<ep>/ (the browser streams the file; no size limit)."""
        ep = ep_name(ep)
        fname = Path(name).name
        if Path(fname).suffix.lower() not in media.VIDEO_EXTS:
            raise HTTPException(400, "รับเฉพาะไฟล์ .mkv / .mp4")
        d = cfg()["paths"]["inbox"] / ep
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / (fname + ".part")
        n = 0
        with tmp.open("wb") as fh:
            async for chunk in request.stream():
                fh.write(chunk)
                n += len(chunk)
        tmp.replace(d / fname)
        return {"name": fname, "bytes": n}

    @app.post("/api/open")
    def open_folder(body: dict = Body(...)):
        c = cfg()
        where = body.get("where")
        ep = ep_name(body["ep"]) if body.get("ep") else None
        paths = {"inbox": c["paths"]["inbox"] / ep if ep else c["paths"]["inbox"],
                 "work": c["paths"]["work"] / ep if ep else c["paths"]["work"],
                 "output": c["paths"]["output"]}
        if where not in paths:
            raise HTTPException(400, "where must be inbox, work or output")
        p = paths[where]
        p.mkdir(parents=True, exist_ok=True)
        opener(p)
        return {"opened": str(p)}

    # -- jobs
    def tables(job: Job, timer) -> None:
        job.steps += [[n, round(dt, 1), note] for n, dt, note in timer.rows]

    def do_analyze(job: Job, c: dict, ep: str, force: bool) -> None:
        from ..analyze import analyze
        job.begin_stage("analyze")
        tables(job, analyze(ep, c, force=force, transcript=True))
        job.end_stage("done")

    def do_select(job: Job, c: dict, ep: str, force: bool) -> None:
        from ..select import select
        job.begin_stage("select")
        mode = resolve_mode(c)
        if mode == "api" and not os.environ.get("ANTHROPIC_API_KEY"):
            raise RuntimeError("ยังไม่ได้ตั้ง ANTHROPIC_API_KEY: เปลี่ยนเป็นโหมด Claude Pro ในหน้า ตั้งค่า")
        timer, _ = select(ep, c, force=force, manual=(mode == "manual"))
        tables(job, timer)
        job.end_stage("done")

    def do_export(job: Job, c: dict, ep: str, force: bool) -> None:
        from ..exporters import get_exporter
        job.begin_stage("export")
        exporter = get_exporter(c)
        ok, why = exporter.available(c)
        if not ok:
            raise RuntimeError(f"exporter {exporter.name}: {why}")
        timer, info = exporter.export(ep, c, force=force)
        tables(job, timer)
        rep = info.get("validate")
        if rep and not rep["ok"]:
            job.message = "ตรวจไฟล์พบปัญหา: " + "; ".join(rep["errors"][:3])
        job.end_stage("done")

    def footage_hours(c: dict, ep: str) -> float:
        probe_p = c["paths"]["work"] / ep / "probe.json"
        if probe_p.exists():
            try:
                return json.loads(probe_p.read_text(encoding="utf-8"))["dur"] / 3600
            except (ValueError, KeyError):
                pass
        return sum(mon.file_duration(f, c["tools"]["ffprobe"]) or 0 for f in ep_files(c, ep)) / 3600

    def job_ended(job: Job, c: dict, hours: float) -> None:
        mon.run_marker(c, job.ep).unlink(missing_ok=True)
        if job.state in ("done", "needs_input", "cancelled") or job.done:
            t = mon.Timings(c["paths"]["work"] / "_timings.json")
            for name, dt, note in job.steps:
                if dt > 0.3 and note != "cached" and not str(note).startswith("waiting"):
                    t.learn(name, dt, hours, c["whisper_model"])
            t.save()

    @app.post("/api/jobs")
    def start_job(body: dict = Body(...)):
        c = cfg()
        ep = ep_name(body["ep"])
        kind = body.get("kind")
        force = bool(body.get("force"))
        steps = {"analyze": [do_analyze], "select": [do_select], "export": [do_export],
                 "run": [do_analyze, do_select, do_export]}.get(kind)
        if steps is None:
            raise HTTPException(400, "kind must be analyze, select, export or run")
        if kind in ("analyze", "run") and not ep_files(c, ep):
            raise HTTPException(400, f"ยังไม่มีวิดีโอใน inbox/{ep}/")
        hours = footage_hours(c, ep)
        timings = mon.Timings(c["paths"]["work"] / "_timings.json")
        manual = resolve_mode(c) == "manual"
        job = Job(ep, kind, mon.plan_for(kind, manual), manual,
                  lambda step: timings.expect(step, hours, c["whisper_model"]))
        st = mon.load_state(c)
        if ep in st.get("later", []):
            st["later"].remove(ep)
            mon.save_state(c, st)

        def fn(job: Job):
            marker = mon.run_marker(c, ep)
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(json.dumps({"kind": kind, "started": datetime.datetime.now().isoformat(
                timespec="seconds")}), encoding="utf-8")       # still there after a crash -> "resume" card
            for step in steps:
                step(job, c, ep, force)
        return runner.start(job, fn, on_end=lambda j: job_ended(j, c, hours)).view()

    @app.post("/api/jobs/cancel")
    def cancel_job():
        j = runner.busy()
        if not j:
            raise HTTPException(409, "ไม่มีงานที่กำลังทำ")
        runctl.request_cancel()
        return {"cancelling": j.id}

    @app.get("/api/jobs/current")
    def current_job():
        j = runner.current
        return j.view() if j else None

    @app.get("/api/jobs/{jid}")
    def job(jid: str, since: int = 0):
        j = runner.jobs.get(jid)
        if not j:
            raise HTTPException(404, "no such job")
        return j.view(since)

    @app.get("/api/events")
    async def events(request: Request, once: bool = False):
        """Server-sent events: the running job's status every second (only when it changed)."""
        async def gen():
            last, quiet = None, 0
            while True:
                j = runner.current
                v = j.view(len(j.log)) if j else None
                if v:
                    v.pop("log", None)
                payload = json.dumps({"job": v}, ensure_ascii=False)
                if payload != last:
                    yield f"data: {payload}\n\n"
                    last, quiet = payload, 0
                else:
                    quiet += 1
                    if quiet >= 15:
                        yield ": ping\n\n"
                        quiet = 0
                if once or await request.is_disconnected():
                    break
                await asyncio.sleep(1)
        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # -- inbox watch (the browser polls every 5 s)
    @app.get("/api/inbox")
    def inbox():
        c = cfg()
        j = runner.busy()
        return mon.scan_inbox(c, j.ep if j else None, EP_RE)

    @app.post("/api/inbox/{ep}/later")
    def inbox_later(ep: str):
        c = cfg()
        ep = ep_name(ep)
        st = mon.load_state(c)
        st["later"] = sorted(set(st.get("later", [])) | {ep})
        mon.save_state(c, st)
        mon.run_marker(c, ep).unlink(missing_ok=True)      # "later" on a resume card dismisses it too
        return {"later": st["later"]}

    # -- cost
    @app.get("/api/cost")
    def cost(ep: str | None = None):
        c = cfg()
        out = mon.cost_summary(c, ep_name(ep) if ep else None)
        out["mode"] = resolve_mode(c)
        out["thb_per_usd"] = c["thb_per_usd"]
        return out

    # -- review edits
    def work_of(ep: str) -> Path:
        return cfg()["paths"]["work"] / ep_name(ep)

    def guard(ep: str) -> None:
        j = runner.busy()
        if j and j.ep == ep:
            raise HTTPException(409, "ตอนนี้กำลังทำงานอยู่ รอให้เสร็จก่อน")

    @app.post("/api/episodes/{ep}/order")
    def order(ep: str, body: dict = Body(...)):
        guard(ep)
        work = work_of(ep)
        try:
            edit = mon.reorder(mon.load_edit(work), [int(i) for i in body.get("order", [])])
        except (ValueError, FileNotFoundError) as e:
            raise HTTPException(400, str(e))
        mon.save_edit(work, edit)
        return {"order": [x["i"] for x in edit["segments"]], "chapters_t": edit.get("chapters_t", [])}

    @app.get("/api/episodes/{ep}/dropped")
    def dropped(ep: str):
        try:
            return mon.dropped(work_of(ep))
        except FileNotFoundError as e:
            raise HTTPException(404, str(e))

    @app.post("/api/episodes/{ep}/add")
    def add(ep: str, body: dict = Body(...)):
        guard(ep)
        try:
            return mon.add_back(work_of(ep), int(body["cand"]), float(cfg()["select"]["handle_sec"]))
        except (ValueError, FileNotFoundError) as e:
            raise HTTPException(400, str(e))

    # -- game presets
    @app.get("/api/games")
    def games_list():
        from .. import games
        return games.list_games(cfg())

    @app.post("/api/episodes/{ep}/game")
    def set_game(ep: str, body: dict = Body(...)):
        from .. import games
        guard(ep)
        c = cfg()
        try:
            games.set_episode_game(c, ep_name(ep), body.get("game") or None)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"game": games.episode_game(c, ep)}

    # -- excitement layer (Phase 5): per-episode switches + what export will add
    @app.get("/api/episodes/{ep}/excitement")
    def excitement(ep: str):
        from .. import excite
        from ..export import parse_fps
        c = cfg()
        work = work_of(ep)
        try:
            edit = mon.load_edit(work)
        except FileNotFoundError as e:
            raise HTTPException(404, str(e))
        files = json.loads((work / "probe.json").read_text(encoding="utf-8"))["files"]
        signals, tsegs = excite.load_inputs(work)
        plan = excite.plan(edit, c, signals, tsegs, parse_fps(files[0].get("fps")), c["paths"]["presets"])
        pre = c["paths"]["presets"]
        sfx_names = sorted({p.stem for p in (pre / "sfx").glob("*") if p.suffix.lower() in excite.AUDIO_EXT})
        music = {m: len([p for p in (pre / "music" / m).glob("*") if p.suffix.lower() in excite.AUDIO_EXT])
                 for m in excite.MOODS}
        ex = c.get("excitement", {})
        return {"toggles": plan["enabled"], "defaults": {f: bool(ex.get(f, {}).get("enabled", True)) for f in excite.FEATURES},
                "summary": excite.summary(plan), "zoom_mode": ex.get("zoom", {}).get("mode", "both"),
                "place_music": bool(ex.get("music", {}).get("place_tracks", False)),
                "sfx_files": sfx_names, "music_files": music,
                "emphasis_from_claude": sum(1 for x in edit["segments"] if x.get("emphasis"))}

    @app.post("/api/episodes/{ep}/excitement")
    def set_excitement(ep: str, body: dict = Body(...)):
        from .. import excite
        guard(ep)
        work = work_of(ep)
        edit = mon.load_edit(work)
        ex = edit.setdefault("excitement", {})
        for f, v in body.items():
            if f not in excite.FEATURES:
                raise HTTPException(400, f"unknown feature {f}")
            ex[f] = bool(v)
        mon.save_edit(work, edit)
        return excitement(ep)

    # -- preview
    def preview_range(c: dict, ep: str, work: Path, name: str, ls: float, le: float, proxy: bool) -> dict:
        src = c["paths"]["inbox"] / ep / name
        if not src.exists():
            raise HTTPException(404, f"ไม่พบไฟล์ {name} ใน inbox/{ep}/")
        if not proxy and src.suffix.lower() in mon.BROWSER_EXT:
            return {"kind": "direct", "url": f"/media/{ep}/{name}", "t0": ls, "t1": le}
        try:
            px = mon.make_proxy(src, ls, le, work / "proxy", c["tools"]["ffmpeg"])
        except RuntimeError as e:
            raise HTTPException(500, f"ทำไฟล์ preview ไม่ได้: {e}")
        return {"kind": "proxy", "url": f"/proxy/{ep}/{px.name}", "t0": 0, "t1": le - ls}

    @app.get("/api/episodes/{ep}/preview/{i}")
    def preview(ep: str, i: int, proxy: bool = False):
        c = cfg()
        work = work_of(ep)
        edit = mon.load_edit(work)
        sg = next((x for x in edit["segments"] if x["i"] == i), None)
        if sg is None:
            raise HTTPException(404, "no such scene")
        files = json.loads((work / "probe.json").read_text(encoding="utf-8"))["files"]
        return preview_range(c, ep, work, files[sg["f"]]["name"], sg["ls"], sg["le"], proxy)

    @app.get("/api/episodes/{ep}/preview_clip/{cid}")
    def preview_clip(ep: str, cid: int, proxy: bool = False):
        """Preview an analyzed clip that is not in the cut (Review > clips that were cut out)."""
        c = cfg()
        work = work_of(ep)
        cand = next((x for x in json.loads((work / "candidates.json").read_text(encoding="utf-8"))["c"]
                     if x["id"] == cid), None)
        if cand is None:
            raise HTTPException(404, "no such clip")
        files = json.loads((work / "probe.json").read_text(encoding="utf-8"))["files"]
        f = files[cand["f"]]
        return preview_range(c, ep, work, f["name"], round(cand["s"] - f["off"], 2), round(cand["e"] - f["off"], 2),
                             proxy)

    @app.get("/media/{ep}/{name}")
    def media_file(ep: str, name: str):
        p = cfg()["paths"]["inbox"] / ep_name(ep) / Path(name).name
        if not p.exists() or p.suffix.lower() not in media.VIDEO_EXTS:
            raise HTTPException(404, "not found")
        return FileResponse(p)                      # supports Range requests: the player can seek

    @app.get("/proxy/{ep}/{name}")
    def proxy_file(ep: str, name: str):
        p = cfg()["paths"]["work"] / ep_name(ep) / "proxy" / Path(name).name
        if not p.exists():
            raise HTTPException(404, "not found")
        return FileResponse(p, media_type="video/mp4")

    # -- select helpers
    @app.get("/api/episodes/{ep}/estimate")
    def estimate(ep: str):
        from ..select import select
        timer, est = select(ep_name(ep), cfg(), dry_run=True)
        return est

    def manual_state(c: dict, ep: str, force: bool = False) -> dict:
        from ..manual import B_ANSWER, ManualStep
        from ..select import select
        try:
            select(ep, c, manual=True, force=force)
        except ManualStep as m:
            prompt = m.files[0]
            step = 2 if (prompt.name.startswith("2_") or B_ANSWER in m.files[-1].name) else 1
            a_info = {}
            a_p = c["paths"]["work"] / ep / "select_a.json"
            if step == 2 and a_p.exists():
                items = json.loads(a_p.read_text(encoding="utf-8"))["items"]
                a_info = {"a_total": len(items),
                          "a_keep": sum(1 for x in items if x["keep"] >= int(c["select"]["min_keep"]))}
            cand_p = c["paths"]["work"] / ep / "candidates.json"
            n_c = len(json.loads(cand_p.read_text(encoding="utf-8"))["c"]) if cand_p.exists() else 0
            return {"done": False, "step": step, "message": str(m), "prompt": prompt.read_text(encoding="utf-8"),
                    "progress": getattr(m, "progress", {}), "candidates": n_c,
                    **a_info,
                    "is_fix": prompt.name.startswith("fix_"), "answer_file": m.files[-1].name,
                    "error": getattr(m, "error_th", ""),
                    "answer": m.files[-1].read_text(encoding="utf-8") if m.files[-1].exists() else ""}
        return {"done": True}

    @app.get("/api/episodes/{ep}/manual")
    def manual_get(ep: str):
        ep = ep_name(ep)
        j = runner.busy()
        if j and j.ep == ep:
            raise HTTPException(409, "ตอนนี้กำลังทำงานอยู่ รอให้เสร็จก่อน")
        return manual_state(cfg(), ep)

    @app.post("/api/episodes/{ep}/manual")
    def manual_post(ep: str, body: dict = Body(...)):
        from ..manual import A_ANSWER, B_ANSWER
        ep = ep_name(ep)
        c = cfg()
        if body.get("reset"):
            for n in ("edit.json", "select_b.json"):
                (c["paths"]["work"] / ep / n).unlink(missing_ok=True)
            return manual_state(c, ep, force=True)
        name = body.get("answer_file")
        if name not in (A_ANSWER, B_ANSWER):
            raise HTTPException(400, "answer_file must be one of the answer files")
        text = str(body.get("text", ""))
        if not text.strip():
            raise HTTPException(400, "วางคำตอบจาก Claude ก่อน")
        md = c["paths"]["work"] / ep / "manual"
        md.mkdir(parents=True, exist_ok=True)
        (md / name).write_text(text, encoding="utf-8")
        return manual_state(c, ep)

    @app.get("/api/episodes/{ep}/candidates")
    def candidates(ep: str):
        """The analyzed clips, with Claude's rating when step 1 has one (finished or partial)."""
        c = cfg()
        work = c["paths"]["work"] / ep_name(ep)
        cand_p = work / "candidates.json"
        if not cand_p.exists():
            raise HTTPException(404, "ยังไม่ได้วิเคราะห์")
        doc = json.loads(cand_p.read_text(encoding="utf-8"))
        files = json.loads((work / "probe.json").read_text(encoding="utf-8"))["files"]
        ratings: dict[int, dict] = {}
        a_p, part_p = work / "select_a.json", work / "manual" / "1_pass_a_partial.json"
        if a_p.exists() and a_p.stat().st_mtime >= cand_p.stat().st_mtime:
            ratings = {r["id"]: r for r in json.loads(a_p.read_text(encoding="utf-8"))["items"]}
        elif part_p.exists():
            from ..manual import cand_signature
            part = json.loads(part_p.read_text(encoding="utf-8"))
            if part.get("sig") == cand_signature(doc["c"]):
                ratings = {int(k): v for k, v in part["items"].items()}
        used: set[int] = set()
        edit_p = work / "edit.json"
        if edit_p.exists():
            for sg in json.loads(edit_p.read_text(encoding="utf-8"))["segments"]:
                if not sg.get("skip"):
                    used.update(sg["cand"] if isinstance(sg["cand"], list) else [sg["cand"]])
        items = []
        for x in doc["c"]:
            f = files[x["f"]]
            r = ratings.get(x["id"], {})
            items.append({"id": x["id"], "file": f["name"], "ls": round(x["s"] - f["off"], 1),
                          "le": round(x["e"] - f["off"], 1), "dur": round(x["e"] - x["s"], 1), "score": x["score"],
                          "why": x["why"], "txt": x["txt"], "keep": r.get("keep"), "beat": r.get("beat"),
                          "title_th": r.get("title_th"), "used": x["id"] in used})
        return {"items": items, "rated": len(ratings), "total": len(items)}

    @app.post("/api/episodes/{ep}/segments/{i}")
    def toggle_segment(ep: str, i: int, body: dict = Body(...)):
        p = cfg()["paths"]["work"] / ep_name(ep) / "edit.json"
        if not p.exists():
            raise HTTPException(404, "no edit.json yet")
        edit = json.loads(p.read_text(encoding="utf-8"))
        hit = [sg for sg in edit["segments"] if sg.get("i") == i]
        if not hit:
            raise HTTPException(404, "no such segment")
        hit[0]["skip"] = bool(body.get("skip"))
        p.write_text(json.dumps(edit, ensure_ascii=False, indent=1), encoding="utf-8")
        on = [sg for sg in edit["segments"] if not sg.get("skip")]
        return {"i": i, "skip": hit[0]["skip"], "total_sec": round(sum(sg["e"] - sg["s"] for sg in on), 1)}

    return app


def _alive(url: str, timeout: float = 1.0) -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(url + "/api/episodes", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def open_browser(url: str) -> None:
    try:
        if sys.platform == "win32":
            os.startfile(url)  # noqa: S606 - default browser
        else:
            import webbrowser
            webbrowser.open(url)
    except Exception as e:
        print(f"Could not open the browser ({e}). Open {url} yourself.", flush=True)


def serve(config_path: str | None = None, host: str | None = None, port: int | None = None,
          open_browser_: bool = True) -> None:
    import socket

    import uvicorn
    c = load_config(config_path)
    host = "127.0.0.1"                            # localhost only, whatever the config says
    port = int(port or c["ui"].get("port", 8787))
    url = f"http://{host}:{port}"
    print(f"Pro-EditorX: folder {c['_root']}", flush=True)
    if _alive(url):
        print(f"Already running at {url} -> opening the browser.", flush=True)
        if open_browser_:
            open_browser(url)
        return
    with socket.socket() as sk:
        if sk.connect_ex((host, port)) == 0:
            raise SystemExit(f"Port {port} is used by another program. Set another port in config.yaml (ui: port:).")
    app = create_app(config_path)

    def opener():   # open the browser once the server really answers
        for _ in range(100):
            if _alive(url, 0.5):
                print(f"Ready: {url}  (keep this window open; close it to stop Pro-EditorX)", flush=True)
                if open_browser_:
                    open_browser(url)
                return
            time.sleep(0.2)
        print(f"The server did not answer at {url}", flush=True)
    threading.Thread(target=opener, daemon=True).start()
    print(f"Starting {url} ...", flush=True)
    uvicorn.run(app, host=host, port=port, log_level="warning")
