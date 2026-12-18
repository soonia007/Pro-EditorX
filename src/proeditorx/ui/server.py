"""Phase 4: local web UI. `proeditorx ui` -> http://127.0.0.1:8765

Everything the CLI does, from the browser: episodes, add videos, analyze, select (Claude API
or copy-paste through a Claude Pro chat), review/turn off segments, export, open folders.
One heavy job at a time; the browser polls its log. Binds to localhost only.
"""
from __future__ import annotations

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
from fastapi.responses import FileResponse, JSONResponse

from .. import doctor, media
from ..config import load_config, select_mode

log = logging.getLogger("proeditorx")
STATIC = Path(__file__).parent / "static"
EP_RE = re.compile(r"^[\w][\w\-. ]{0,63}$")
WHISPER_MODELS = ["large-v3", "turbo", "large-v3-turbo", "medium"]
MIN_PER_HOUR = {"large-v3": 3.6, "turbo": 0.7, "large-v3-turbo": 0.7, "medium": 2.0}  # RTX 3070 measured


# ---------------------------------------------------------------- jobs
class Job:
    def __init__(self, ep: str, kind: str):
        self.id = uuid.uuid4().hex[:8]
        self.ep, self.kind = ep, kind
        self.state = "running"            # running | done | error | needs_input
        self.log: list[str] = []
        self.steps: list[list] = []
        self.message = ""
        self.started, self.ended = time.time(), None

    def view(self, since: int = 0) -> dict:
        return {"id": self.id, "ep": self.ep, "kind": self.kind, "state": self.state, "message": self.message,
                "log": self.log[since:], "next": len(self.log), "steps": self.steps,
                "elapsed": round((self.ended or time.time()) - self.started, 1)}


class Runner:
    """One job at a time (the GPU and the files of an episode are shared)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.current: Job | None = None
        self.jobs: dict[str, Job] = {}

    def busy(self) -> Job | None:
        j = self.current
        return j if j and j.state == "running" else None

    def start(self, ep: str, kind: str, fn: Callable[[Job], None]) -> Job:
        with self.lock:
            if self.busy():
                raise HTTPException(409, f"กำลังทำงานอื่นอยู่: {self.current.kind} {self.current.ep}")
            job = Job(ep, kind)
            self.current = job
            self.jobs[job.id] = job
            for old in list(self.jobs)[:-20]:
                self.jobs.pop(old, None)

        def body():
            from ..manual import ManualStep
            try:
                fn(job)
                job.state = "done"
            except ManualStep as m:
                job.state, job.message = "needs_input", str(m)
            except Exception as e:  # shown in the UI, full trace in the console
                log.exception("job %s failed", kind)
                job.state, job.message = "error", f"{type(e).__name__}: {e}"
            finally:
                job.ended = time.time()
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


# ---------------------------------------------------------------- config.yaml edits (keep comments)
def set_config_values(cfg_path: Path, example: Path, values: dict[str, Any]) -> None:
    if not cfg_path.exists():
        if example.exists():
            shutil.copyfile(example, cfg_path)
        else:
            cfg_path.write_text("", encoding="utf-8")
    text = cfg_path.read_text(encoding="utf-8")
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
    lg.addHandler(handler)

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
                "whisper_models": WHISPER_MODELS, "api_key": bool(os.environ.get("ANTHROPIC_API_KEY"))}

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
        s = {"name": ep, "files": len(files), "gb": round(sum(f.stat().st_size for f in files) / 1e9, 2),
             "analyzed": cand.exists(), "selected": edit.exists(),
             "exported": fx.exists() and (not edit.exists() or fx.stat().st_mtime >= edit.stat().st_mtime)}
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
        info.update(file_list=rows, hours=round(hours, 2),
                    analyze_min=round(hours * MIN_PER_HOUR.get(c["whisper_model"], 3.6) + 1, 1),
                    mode=resolve_mode(c), target=c["target_minutes"],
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
        alt = [p for p in sorted(out.glob(f"{ep}_fcpxml*.fcpxml"))]
        info["outputs"] = [str(p) for p in (out / f"{ep}.fcpxml", out / f"{ep}.srt", out / f"{ep}_markers.edl",
                                             out / f"{ep}_youtube.txt", *alt[:1]) if p.exists()]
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
        tables(job, analyze(ep, c, force=force, transcript=True))

    def do_select(job: Job, c: dict, ep: str, force: bool) -> None:
        from ..select import select
        mode = resolve_mode(c)
        if mode == "api" and not os.environ.get("ANTHROPIC_API_KEY"):
            raise RuntimeError("ยังไม่ได้ตั้ง ANTHROPIC_API_KEY: เปลี่ยนเป็นโหมด Claude Pro ในหน้า ตั้งค่า")
        timer, _ = select(ep, c, force=force, manual=(mode == "manual"))
        tables(job, timer)

    def do_export(job: Job, c: dict, ep: str, force: bool) -> None:
        from ..export import export
        tables(job, export(ep, c, force=force)[0])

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

        def fn(job: Job):
            for st in steps:
                st(job, c, ep, force)
        return runner.start(ep, kind, fn).view()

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
    host = host or c["ui"]["host"]
    port = int(port or c["ui"]["port"])
    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '::') else host}:{port}"
    print(f"Pro-EditorX: folder {c['_root']}", flush=True)
    if _alive(url):
        print(f"Already running at {url} -> opening the browser.", flush=True)
        if open_browser_:
            open_browser(url)
        return
    with socket.socket() as sk:
        if sk.connect_ex(("127.0.0.1" if host in ("0.0.0.0", "::") else host, port)) == 0:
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
