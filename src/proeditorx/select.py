"""Phase 2: candidates.json -> edit.json (Claude picks; code enforces the rules)."""
from __future__ import annotations

import json
import logging
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from . import llm
from .timing import StepTimer

log = logging.getLogger("proeditorx")

BEATS = ["hook", "goal", "tension", "peak", "funny", "ending", "filler"]   # as in prompts/select_chunk.md
# beat -> marker colour, as in prompts/select_story.md (code applies it, whatever the model wrote)
MARKER_COLOR = {"hook": "red", "goal": "blue", "tension": "yellow", "peak": "purple", "funny": "green",
                "ending": "cyan", "filler": "cream"}
EVENT_BEATS = {"hook", "tension", "peak", "funny"}          # "something happens"

# Schemas sent to the API (structural only; ranges and ids are checked in code).
SCHEMA_A = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "integer"}, "keep": {"type": "integer"},
                       "beat": {"type": "string", "enum": BEATS}, "title_th": {"type": "string"}},
        "required": ["id", "keep", "beat", "title_th"], "additionalProperties": False}}},
    "required": ["items"], "additionalProperties": False,
}
SCHEMA_B = {   # the output format of prompts/select_story.md
    "type": "object",
    "properties": {
        "episode_title_th": {"type": "string"},
        "thumbnail_idea_th": {"type": "string"},
        "chapters": {"type": "array", "items": {
            "type": "object", "properties": {"t": {"type": "string"}, "title_th": {"type": "string"}},
            "required": ["t", "title_th"], "additionalProperties": False}},
        "segments": {"type": "array", "items": {
            "type": "object",
            "properties": {"id": {"type": "integer"}, "beat": {"type": "string", "enum": BEATS},
                           "marker_color": {"type": "string"}, "note_th": {"type": "string"},
                           "hook_cold_open": {"type": "boolean"},
                           "emphasis_th": {"type": "array", "items": {"type": "string"}}},   # optional (Phase 5)
            "required": ["id", "beat", "marker_color", "note_th", "hook_cold_open"], "additionalProperties": False}},
    },
    "required": ["episode_title_th", "thumbnail_idea_th", "chapters", "segments"], "additionalProperties": False,
}


def _dump(path: Path, obj, indent: int | None = None) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    kw = {"indent": indent} if indent else {"separators": (",", ":")}
    tmp.write_text(json.dumps(obj, ensure_ascii=False, **kw), encoding="utf-8")
    tmp.replace(path)


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def target_range(cfg: dict, target: float | None) -> tuple[float, float]:
    if target:
        return (target - 2.5, target + 2.5)
    lo, hi = cfg["target_minutes"]
    return float(lo), float(hi)


# ---------------------------------------------------------------- Pass A
def chunk_list(items: list, n_chunks: int) -> list[list]:
    size = max(1, math.ceil(len(items) / max(1, n_chunks)))
    return [items[i:i + size] for i in range(0, len(items), size)]


def check_a(ids: set[int]):
    def check(data: dict) -> None:
        got = [x["id"] for x in data["items"]]
        if sorted(got) != sorted(ids):
            missing, extra = sorted(ids - set(got)), sorted(set(got) - ids)
            raise ValueError(f"items must cover each id exactly once; missing {missing}, unknown {extra}, "
                             f"duplicates {len(got) - len(set(got))}")
        bad = [x["id"] for x in data["items"] if not 0 <= x["keep"] <= 10]
        if bad:
            raise ValueError(f"keep must be 0-10 (ids {bad})")
    return check


def a_user_msg(chunk: list[dict], k: int, n: int) -> str:
    rows = [{"id": c["id"], "s": c["s"], "e": c["e"], "dur": round(c["e"] - c["s"], 1),
             "score": c["score"], "why": c["why"], "txt": c["txt"]} for c in chunk]
    return f"Batch {k} of {n}. Candidates:\n" + "\n".join(json.dumps(r, ensure_ascii=False) for r in rows)


def run_pass_a(client, cfg: dict, cands: list[dict], system: str) -> tuple[list[dict], list[llm.Usage]]:
    sc = cfg["select"]
    chunks = chunk_list(cands, int(sc["pass_a_chunks"]))
    n = len(chunks)

    def job(k: int) -> llm.CallResult:
        ch = chunks[k]
        return llm.call_json(client, step=f"pass_a.{k + 1}", model=cfg["claude_model_fast"], system=system,
                             user=a_user_msg(ch, k + 1, n), schema=SCHEMA_A,
                             check=check_a({c["id"] for c in ch}), effort=sc["effort_fast"],
                             max_tokens=int(sc["max_tokens_fast"]))

    # first call alone writes the system-prompt cache; the rest read it, max 5 at once
    results = [job(0)]
    if n > 1:
        with ThreadPoolExecutor(max_workers=int(sc["max_parallel"])) as ex:
            results += list(ex.map(job, range(1, n)))
    rated = sorted((x for r in results for x in r.data["items"]), key=lambda x: x["id"])
    return rated, [r.usage for r in results]


# ---------------------------------------------------------------- Pass B
def b_user_msg(rated: list[dict], cands: dict[int, dict], min_keep: int) -> str:
    rated_rows = [{"id": r["id"], "keep": r["keep"], "beat": r["beat"], "title_th": r["title_th"]} for r in rated]
    clips = [{"id": c["id"], "s": c["s"], "e": c["e"], "dur": round(c["e"] - c["s"], 1), "score": c["score"],
              "why": c["why"], "txt": c["txt"]}
             for c in (cands[r["id"]] for r in rated if r["keep"] >= min_keep)]
    return ("rated:\n" + "\n".join(json.dumps(r, ensure_ascii=False) for r in rated_rows)
            + "\n\nclips:\n" + "\n".join(json.dumps(c, ensure_ascii=False) for c in clips))


def check_b(cands: dict[int, dict]):
    def check(data: dict) -> None:
        segs = data["segments"]
        if not segs:
            raise ValueError("segments is empty")
        errs = [f"segment {i}: unknown id {sg['id']}" for i, sg in enumerate(segs) if sg["id"] not in cands]
        if sum(bool(sg["hook_cold_open"]) for sg in segs) > 1:
            errs.append("at most one segment may have hook_cold_open true")
        if errs:
            raise ValueError("; ".join(errs[:10]))
    return check


EMPHASIS_ASK = ("\n\nAlso, for each segment, add \"emphasis_th\": up to 4 short key words or phrases copied exactly "
                "from that clip's transcript (screams, the key thing that happens). They are highlighted in the "
                "subtitles, at most 2 per line.")


def story_system(template: str, tmin: float, tmax: float, emphasis: bool = False) -> str:
    """The user's story prompt (verbatim) with the target filled in; code adds the emphasis request."""
    out = template.replace("{target_min}", f"{tmin:g}").replace("{target_max}", f"{tmax:g}")
    return out + EMPHASIS_ASK if emphasis else out


# ---------------------------------------------------------------- post-check (code, not Claude)
def silence_gaps(segs: list[dict], files: list[dict], min_gap: float = 0.25) -> list[tuple[float, float]]:
    """Pauses in speech (global seconds) from word timestamps, plus gaps between segments."""
    spans = []
    for x in segs:
        off = files[x["f"]]["off"]
        if x.get("w"):
            spans += [(off + w[0], off + w[1]) for w in x["w"]]
        else:
            spans.append((x["s"], x["e"]))
    spans.sort()
    gaps, end = [], 0.0
    for s, e in spans:
        if s - end >= min_gap:
            gaps.append((end, s))
        end = max(end, e)
    total = sum(f["dur"] for f in files)
    if total - end >= min_gap:
        gaps.append((end, total))
    return gaps


def snap(t: float, gaps: list[tuple[float, float]], window: float) -> tuple[float, bool]:
    best, dist = t, window + 1
    for a, b in gaps:
        if b < t - window:
            continue
        if a > t + window:
            break
        p = min(max(t, a), b)          # closest point of this pause to t
        if abs(p - t) < dist:
            best, dist = p, abs(p - t)
    return (best, True) if dist <= window else (t, False)


def postcheck(raw: dict, rated: dict[int, dict], cands: dict[int, dict], files: list[dict],
              gaps: list[tuple[float, float]], tmin: float, tmax: float, sc: dict) -> tuple[list[dict], list[str]]:
    warn: list[str] = []
    handle, window = float(sc["handle_sec"]), float(sc["snap_window_sec"])
    hook_max = float(sc["hook_max_sec"])

    def file_bounds(f: int) -> tuple[float, float]:
        return files[f]["off"], files[f]["off"] + files[f]["dur"]

    def finish(sg: dict) -> dict | None:
        c = cands[sg["id"]]
        s, e = max(sg.get("s", c["s"]), c["s"]), min(sg.get("e", c["e"]), c["e"])   # stay inside the candidate
        s, ok1 = snap(s, gaps, window)
        if sg["role"] == "hook_cold_open" and e - s > hook_max:
            # end the teaser at the last pause before the cap (not mid-word)
            ends = [a for a, b in gaps if s + 5 <= a <= s + hook_max]
            e = max(ends) if ends else s + hook_max
        e, ok2 = snap(e, gaps, window)
        if not (ok1 and ok2):
            sg_n = sum(not x for x in (ok1, ok2))
            warn.append(f"ช่วง {sg['id']}: จุดตัด {sg_n} จุดไม่ตรงช่วงหยุดพูด (ฟังตรงนี้ใน DaVinci)")
        lo, hi = file_bounds(c["f"])
        s, e = max(lo, s - handle), min(hi, e + handle)
        if e - s < 2.0:
            warn.append(f"ช่วง {sg['id']}: ตัดทิ้ง (สั้นกว่า 2 วินาที)")
            return None
        r = rated.get(sg["id"], {})
        beat = "hook" if sg["role"] == "hook_cold_open" else (sg.get("beat") or r.get("beat") or "filler")
        return {"cand": sg["id"], "f": c["f"], "s": round(s, 2), "e": round(e, 2), "role": sg["role"],
                "beat": beat, "marker_color": MARKER_COLOR.get(beat, "cream"),
                "title_th": r.get("title_th", ""), "keep": r.get("keep", 0),
                "score": c["score"], "reason": sg.get("reason", ""), "emphasis": sg.get("emphasis", [])}

    plan = [{"id": sg["id"], "beat": sg["beat"], "reason": sg.get("note_th", ""),
             "emphasis": [w for w in sg.get("emphasis_th", []) if isinstance(w, str) and w.strip()][:4],
             "role": "hook_cold_open" if sg.get("hook_cold_open") else sg["beat"]} for sg in raw["segments"]]
    hooks = [x for x in (finish(sg) for sg in plan if sg["role"] == "hook_cold_open") if x]
    body = [x for x in (finish(sg) for sg in plan if sg["role"] != "hook_cold_open") if x]
    if not hooks:
        warn.append("ไม่มี cold open (hook_cold_open) จาก Claude")

    def merge(segs: list[dict]) -> list[dict]:
        """Chronological; where two scenes of the same file overlap (handles), the later one starts
        where the earlier ends: a seamless cut, and each scene keeps its own beat and marker."""
        out: list[dict] = []
        for sg in sorted((dict(x) for x in segs), key=lambda x: x["s"]):
            if out and sg["f"] == out[-1]["f"] and sg["s"] < out[-1]["e"]:
                if sg["e"] <= out[-1]["e"] + 0.5:          # fully inside the previous scene
                    continue
                sg["s"] = out[-1]["e"]
            out.append(sg)
        return out

    def total(segs: list[dict]) -> float:
        return sum(x["e"] - x["s"] for x in merge(segs)) + sum(x["e"] - x["s"] for x in hooks)

    lo_s, hi_s = tmin * 60, tmax * 60
    # too long: drop the weakest body segments (never the intro/outro if avoidable)
    while total(body) > hi_s and len(body) > 1:
        protect = {"goal", "ending", "peak"}
        pool = [x for x in body if x["role"] not in protect] or body
        weakest = min(pool, key=lambda x: (x["keep"], x["score"]))
        body.remove(weakest)
        warn.append(f"ตัดช่วง {weakest['cand']} ออก ให้ไม่เกิน {tmax:g} นาที")
    # too short: add the best unused candidates rated keep >= min_keep
    used = set()
    for x in body + hooks:
        used.update(x["cand"] if isinstance(x["cand"], list) else [x["cand"]])
    spare = sorted((r for r in rated.values() if r["id"] not in used and r["keep"] >= int(sc["min_keep"])),
                   key=lambda r: (-r["keep"], -cands[r["id"]]["score"]))
    while total(body) < lo_s and spare:
        r = spare.pop(0)
        c = cands[r["id"]]
        x = finish({"id": r["id"], "role": r.get("beat", "filler"), "beat": r.get("beat", "filler"),
                    "reason": "โปรแกรมเติมให้ครบความยาว"})
        if x:
            body.append(x)
            warn.append(f"เติมช่วง {r['id']} ให้ครบ {tmin:g} นาที")
    t = total(body)
    if t < lo_s:
        warn.append(f"รวม {t / 60:.1f} นาที สั้นกว่า {tmin:g} นาที: ช่วงดีๆ มีไม่พอ")
    if t > hi_s:
        warn.append(f"รวม {t / 60:.1f} นาที ยาวกว่า {tmax:g} นาที")
    final = hooks[:1] + merge(body)
    warn += structure_warnings(final)
    return final, warn


def structure_warnings(final: list[dict]) -> list[str]:
    """The prompt's structure rules that code can measure (reported, not forced)."""
    out: list[str] = []
    starts, t = [], 0.0
    for x in final:
        starts.append(t)
        t += x["e"] - x["s"]
    total = t or 1.0
    body = [(x, st) for x, st in zip(final, starts) if x["role"] != "hook_cold_open"]
    if final and final[0]["role"] == "hook_cold_open" and final[0]["e"] - final[0]["s"] > 31:
        out.append("cold open ยาวเกิน 30 วินาที")
    if not any(x["beat"] == "goal" and st <= 150 for x, st in body):
        out.append("ไม่มีฉาก goal ใน 2 นาทีแรก (คนดูอาจไม่รู้ว่าตอนนี้จะทำอะไร)")
    peaks = [(x, st) for x, st in body if x["beat"] == "peak"]
    if not peaks:
        out.append("ไม่มีฉาก peak")
    else:
        x, st = max(peaks, key=lambda p: (p[0]["keep"], p[0]["score"]))
        if not 0.70 <= st / total <= 0.85:
            out.append(f"peak หลักอยู่ที่ {100 * st / total:.0f}% ของตอน (แนะนำ 70-85%)")
    for (a, _), (b, st) in zip(body, body[1:]):
        if a["beat"] not in EVENT_BEATS and b["beat"] not in EVENT_BEATS:
            out.append(f"ฉากเรียบๆ ติดกัน 2 ฉาก ที่ {int(st // 60)}:{int(st % 60):02d}")
    last = 0.0
    for x, st in [(x, st) for x, st in zip(final, starts) if x["beat"] in EVENT_BEATS] + [(None, total)]:
        if st - last > 180:
            out.append(f"ไม่มีอะไรเกิดขึ้นนานกว่า 3 นาที ช่วง {int(last // 60)}:{int(last % 60):02d}-{int(st // 60)}:{int(st % 60):02d}")
        if x is not None:
            last = st + (x["e"] - x["s"])
    return out


def _parse_t(t: str) -> float | None:
    try:
        parts = [float(p) for p in str(t).strip().split(":")]
    except ValueError:
        return None
    v = 0.0
    for p in parts:
        v = v * 60 + p
    return v


def fmt_t(sec: float) -> str:
    sec = int(round(sec))
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def anchor_chapters(chapters: list[dict], final: list[dict]) -> list[dict]:
    """Tie Claude's chapters to the nearest scene start of the real cut ("i" = scene number)."""
    starts, t = [], 0.0
    for x in final:
        starts.append(t)
        t += x["e"] - x["s"]
    out: dict[int, str] = {}
    for ch in chapters:
        sec = _parse_t(ch.get("t", ""))
        if sec is None or not final:
            continue
        k = min(range(len(final)), key=lambda j: abs(starts[j] - sec))
        out.setdefault(final[k]["i"], ch.get("title_th", "").strip())
    if final and final[0]["i"] not in out:
        out[final[0]["i"]] = "เปิดตอน"
    return [{"i": i, "title_th": tt} for i, tt in sorted(out.items())]


def chapter_times(edit: dict) -> list[dict]:
    """Chapter times on the timeline as exported (list order, turned-off scenes removed), YouTube
    rules: first at 00:00, at least 10 s apart. A chapter on a turned-off scene moves to the next one."""
    allseg = edit["segments"]
    pos = {x["i"]: k for k, x in enumerate(allseg)}
    starts, t = {}, 0.0
    for x in allseg:
        if not x.get("skip"):
            starts[x["i"]] = t
            t += x["e"] - x["s"]
    placed = []
    for ch in edit.get("chapters", []):
        k = pos.get(ch["i"])
        if k is None:
            continue
        nxt = next((x["i"] for x in allseg[k:] if not x.get("skip")), None)
        if nxt is not None:
            placed.append((starts[nxt], ch["title_th"]))
    out: list[dict] = []
    for sec, title in sorted(placed, key=lambda p: p[0]):
        sec = 0.0 if not out else sec
        if out and sec - out[-1]["sec"] < 10:
            continue
        out.append({"t": fmt_t(sec), "sec": round(sec, 1), "title_th": title})
    return out


# ---------------------------------------------------------------- cost
def summarize_cost(usages: list[llm.Usage], cfg: dict) -> dict:
    import datetime
    pricing, rate = cfg["pricing"], float(cfg["thb_per_usd"])
    now = datetime.datetime.now().isoformat(timespec="seconds")
    rows = []
    for u in usages:
        usd = u.usd(pricing)
        rows.append({"at": now, "step": u.step, "model": u.model, "input": u.input_tokens, "output": u.output_tokens,
                     "cache_write": u.cache_write_tokens, "cache_read": u.cache_read_tokens,
                     "seconds": round(u.seconds, 1), "usd": round(usd, 5), "thb": round(usd * rate, 3)})
    usd = sum(r["usd"] for r in rows)
    return {"calls": rows, "total_usd": round(usd, 4), "total_thb": round(usd * rate, 2),
            "thb_per_usd": rate}


def estimate(cfg: dict, cands: list[dict], system_a: str, system_b: str) -> dict:
    sc, pricing = cfg["select"], cfg["pricing"]
    chunks = chunk_list(cands, int(sc["pass_a_chunks"]))
    sys_a = llm.estimate_tokens(system_a)
    a_in = sum(llm.estimate_tokens(a_user_msg(ch, 1, len(chunks))) for ch in chunks)
    a_out = len(cands) * 40 + len(chunks) * int(sc["est_thinking_fast"])
    # assume ~60% of candidates reach keep >= min_keep
    fake_rated = [{"id": c["id"], "keep": 6 if i % 5 < 3 else 3, "beat": "funny", "title_th": "ช่วงตัวอย่างสั้นๆ"}
                  for i, c in enumerate(cands)]
    b_in = llm.estimate_tokens(system_b) + llm.estimate_tokens(
        b_user_msg(fake_rated, {c["id"]: c for c in cands}, int(sc["min_keep"])))
    b_out = 60 * 40 + int(sc["est_thinking_smart"])
    ua = llm.Usage("pass_a (est.)", cfg["claude_model_fast"], input_tokens=a_in + sys_a,
                   output_tokens=a_out, cache_write_tokens=0, cache_read_tokens=sys_a * (len(chunks) - 1))
    ub = llm.Usage("pass_b (est.)", cfg["claude_model_smart"], input_tokens=b_in, output_tokens=b_out)
    out = summarize_cost([ua, ub], cfg)
    out["note"] = "offline estimate (no API call); Thai token counts and thinking length are approximate"
    out["chunks"] = len(chunks)
    return out


def write_edit(timer: StepTimer, ep: str, cfg: dict, work: Path, files: list[dict], raw: dict,
               rated: dict[int, dict], cands: dict[int, dict], tmin: float, tmax: float) -> dict:
    """Post-check the story in code and write edit.json."""
    with timer.step("postcheck") as st:
        tr_p = work / "transcript.json"
        segs = _load(tr_p)["segs"] if tr_p.exists() else []
        gaps = silence_gaps(segs, files)
        final, warns = postcheck(raw, rated, cands, files, gaps, tmin, tmax, cfg["select"])
        tot = sum(x["e"] - x["s"] for x in final)
        for i, x in enumerate(final, 1):
            off = files[x["f"]]["off"]
            x.update({"i": i, "ls": round(x["s"] - off, 2), "le": round(x["e"] - off, 2)})
        chapters = anchor_chapters(raw.get("chapters", []), final)
        from .manual import cand_signature
        edit = {"ep": ep, "target": [tmin, tmax], "total_sec": round(tot, 1),
                "cand_sig": cand_signature(list(cands.values())),
                "title_th": raw["episode_title_th"], "thumbnail_idea_th": raw.get("thumbnail_idea_th", ""),
                "chapters": chapters,
                "files": [{"name": f["name"], "off": f["off"], "dur": f["dur"], "fps": f.get("fps")} for f in files],
                "segments": final, "warnings": warns}
        edit["chapters_t"] = chapter_times(edit)
        _dump(work / "edit.json", edit, indent=1)
        st["note"] = f"{len(final)} segments, {tot / 60:.1f} min, {len(warns)} warning(s)"
    return edit


def edit_stale(edit: dict, cands_list: list[dict], edit_p: Path, cand_p: Path) -> bool:
    """True when the analysis changed the clips after this selection was made. Same clips (a re-analysis
    that found the same ones) -> the selection and the review edits stay."""
    from .manual import cand_signature
    if edit.get("cand_sig"):
        return edit["cand_sig"] != cand_signature(cands_list)
    return edit_p.stat().st_mtime < cand_p.stat().st_mtime      # selections made before the fingerprint


# ---------------------------------------------------------------- main
def select(ep: str, cfg: dict, target: float | None = None, force: bool = False,
           dry_run: bool = False, client=None, manual: bool = False) -> tuple[StepTimer, dict]:
    paths, sc = cfg["paths"], cfg["select"]
    work = paths["work"] / ep
    cand_p = work / "candidates.json"
    if not cand_p.exists():
        raise FileNotFoundError(f"{cand_p} not found: run `proeditorx analyze {ep}` first")
    cand_doc = _load(cand_p)
    cands_list = cand_doc["c"]
    if not cands_list:
        raise llm.SelectError("candidates.json has no candidates")
    cands = {c["id"]: c for c in cands_list}
    probe = _load(work / "probe.json")
    files = probe["files"]
    from . import games, learnings
    game = games.load(cfg, games.episode_game(cfg, ep))
    if target is None and game.get("target_minutes"):
        tmin, tmax = (float(x) for x in game["target_minutes"])
    else:
        tmin, tmax = target_range(cfg, target)
    # the user's prompts stay verbatim; code appends the game's beat meanings and the learnt rules
    sys_a = (paths["prompts"] / "select_chunk.md").read_text(encoding="utf-8") + games.prompt_block(game)
    sys_b = story_system((paths["prompts"] / "select_story.md").read_text(encoding="utf-8"), tmin, tmax,
                         emphasis=bool(cfg.get("excitement", {}).get("emphasis", {}).get("enabled", True))) \
        + games.prompt_block(game) + learnings.prompt_block(paths["presets"])
    timer = StepTimer()

    if dry_run:
        with timer.step("estimate") as st:
            est = estimate(cfg, cands_list, sys_a, sys_b)
            st["note"] = f"~{est['total_usd']:.3f} USD = ~{est['total_thb']:.2f} THB"
        return timer, est

    edit_p, a_p, b_p, cost_p = (work / n for n in ("edit.json", "select_a.json", "select_b.json", "cost.json"))
    if not force and edit_p.exists() and not edit_stale(_load(edit_p), cands_list, edit_p, cand_p) \
            and _load(edit_p).get("target") == [tmin, tmax]:
        with timer.step("select") as st:
            st["note"] = "cached"
        return timer, _load(edit_p)

    if manual:
        from .manual import select_manual
        return select_manual(timer, ep, cfg, work, files, cands_list, sys_a, sys_b, tmin, tmax, force)

    if client is None:
        client = llm.make_client()
    usages: list[llm.Usage] = []
    prior_cost = _load(cost_p)["calls"] if cost_p.exists() and not force else []

    try:
        with timer.step("pass_a") as st:
            if not force and a_p.exists() and a_p.stat().st_mtime >= cand_p.stat().st_mtime:
                rated_list = _load(a_p)["items"]
                st["note"] = "cached"
            else:
                rated_list, ua = run_pass_a(client, cfg, cands_list, sys_a)
                usages += ua
                _dump(a_p, {"model": cfg["claude_model_fast"], "items": rated_list})
                keep_n = sum(r["keep"] >= int(sc["min_keep"]) for r in rated_list)
                st["note"] = f"{len(ua)} calls, {keep_n}/{len(rated_list)} rated keep >= {sc['min_keep']}"
        rated = {r["id"]: r for r in rated_list}

        with timer.step("pass_b") as st:
            res = llm.call_json(client, step="pass_b", model=cfg["claude_model_smart"], system=sys_b,
                                user=b_user_msg(rated_list, cands, int(sc["min_keep"])), schema=SCHEMA_B,
                                check=check_b(cands), effort=sc["effort_smart"],
                                max_tokens=int(sc["max_tokens_smart"]), stream=True)
            usages.append(res.usage)
            raw = res.data
            _dump(b_p, {"model": cfg["claude_model_smart"], "target": [tmin, tmax], **raw}, indent=1)
            st["note"] = f"{len(raw['segments'])} segments" + (" (after 1 retry)" if res.attempts > 1 else "")

        edit = write_edit(timer, ep, cfg, work, files, raw, rated, cands, tmin, tmax)
    finally:  # cost.json is written even when a later call fails
        cost = summarize_cost(usages, cfg)
        cost["history"] = prior_cost + cost["calls"]
        _dump(cost_p, cost, indent=1)
    edit["_cost"] = cost
    return timer, edit
