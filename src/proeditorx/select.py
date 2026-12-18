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
ROLES = ["hook_cold_open", "intro", "build", "peak", "resolution", "outro"]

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
SCHEMA_B = {
    "type": "object",
    "properties": {
        "title_th": {"type": "string"},
        "summary_th": {"type": "string"},
        "segments": {"type": "array", "items": {
            "type": "object",
            "properties": {"id": {"type": "integer"}, "s": {"type": "number"}, "e": {"type": "number"},
                           "role": {"type": "string", "enum": ROLES}, "reason": {"type": "string"}},
            "required": ["id", "s", "e", "role", "reason"], "additionalProperties": False}},
    },
    "required": ["title_th", "summary_th", "segments"], "additionalProperties": False,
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
        errs = []
        for i, sg in enumerate(segs):
            c = cands.get(sg["id"])
            if c is None:
                errs.append(f"segment {i}: unknown id {sg['id']}")
            elif sg["e"] <= sg["s"]:
                errs.append(f"segment {i}: e must be > s")
        if sum(sg["role"] == "hook_cold_open" for sg in segs) > 1:
            errs.append("at most one hook_cold_open segment")
        if errs:
            raise ValueError("; ".join(errs[:10]))
    return check


def story_system(template: str, tmin: float, tmax: float) -> str:
    return template.replace("{target_min}", f"{tmin:g}").replace("{target_max}", f"{tmax:g}")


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
        s, e = max(sg["s"], c["s"]), min(sg["e"], c["e"])   # stay inside the candidate
        s, ok1 = snap(s, gaps, window)
        if sg["role"] == "hook_cold_open" and e - s > hook_max:
            # end the teaser at the last pause before the cap (not mid-word)
            ends = [a for a, b in gaps if s + 5 <= a <= s + hook_max]
            e = max(ends) if ends else s + hook_max
        e, ok2 = snap(e, gaps, window)
        if not (ok1 and ok2):
            sg_n = sum(not x for x in (ok1, ok2))
            warn.append(f"id {sg['id']}: {sg_n} cut(s) not near a pause")
        lo, hi = file_bounds(c["f"])
        s, e = max(lo, s - handle), min(hi, e + handle)
        if e - s < 2.0:
            warn.append(f"id {sg['id']}: dropped (shorter than 2 s after checks)")
            return None
        r = rated.get(sg["id"], {})
        return {"cand": sg["id"], "f": c["f"], "s": round(s, 2), "e": round(e, 2), "role": sg["role"],
                "beat": r.get("beat", ""), "title_th": r.get("title_th", ""), "keep": r.get("keep", 0),
                "score": c["score"], "reason": sg.get("reason", "")}

    hooks = [x for x in (finish(sg) for sg in raw["segments"] if sg["role"] == "hook_cold_open") if x]
    body = [x for x in (finish(sg) for sg in raw["segments"] if sg["role"] != "hook_cold_open") if x]
    if not hooks:
        warn.append("no hook_cold_open from the model")

    def merge(segs: list[dict]) -> list[dict]:
        segs = sorted(segs, key=lambda x: x["s"])
        out: list[dict] = []
        for sg in segs:
            if out and sg["f"] == out[-1]["f"] and sg["s"] < out[-1]["e"]:
                prev = out[-1]
                prev["e"] = max(prev["e"], sg["e"])
                prev["cand"] = prev["cand"] if isinstance(prev["cand"], list) else [prev["cand"]]
                prev["cand"].append(sg["cand"])
                prev["keep"] = max(prev["keep"], sg["keep"])
                continue
            out.append(dict(sg))
        return out

    def total(segs: list[dict]) -> float:
        return sum(x["e"] - x["s"] for x in segs) + sum(x["e"] - x["s"] for x in hooks)

    body = merge(body)
    lo_s, hi_s = tmin * 60, tmax * 60
    # too long: drop the weakest body segments (never the intro/outro if avoidable)
    while total(body) > hi_s and len(body) > 1:
        protect = {"intro", "outro"}
        pool = [x for x in body if x["role"] not in protect] or body
        weakest = min(pool, key=lambda x: (x["keep"], x["score"]))
        body.remove(weakest)
        warn.append(f"dropped cand {weakest['cand']} to fit {tmax:g} min")
    # too short: add the best unused candidates rated keep >= min_keep
    used = set()
    for x in body + hooks:
        used.update(x["cand"] if isinstance(x["cand"], list) else [x["cand"]])
    spare = sorted((r for r in rated.values() if r["id"] not in used and r["keep"] >= int(sc["min_keep"])),
                   key=lambda r: (-r["keep"], -cands[r["id"]]["score"]))
    while total(body) < lo_s and spare:
        r = spare.pop(0)
        c = cands[r["id"]]
        x = finish({"id": r["id"], "s": c["s"], "e": c["e"], "role": "build", "reason": "added by post-check"})
        if x:
            body = merge(body + [x])
            warn.append(f"added cand {r['id']} to reach {tmin:g} min")
    t = total(body)
    if t < lo_s:
        warn.append(f"total {t / 60:.1f} min is below {tmin:g} min: not enough good material")
    if t > hi_s:
        warn.append(f"total {t / 60:.1f} min is above {tmax:g} min")
    return hooks[:1] + body, warn


# ---------------------------------------------------------------- cost
def summarize_cost(usages: list[llm.Usage], cfg: dict) -> dict:
    pricing, rate = cfg["pricing"], float(cfg["thb_per_usd"])
    rows = []
    for u in usages:
        usd = u.usd(pricing)
        rows.append({"step": u.step, "model": u.model, "input": u.input_tokens, "output": u.output_tokens,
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
        edit = {"ep": ep, "target": [tmin, tmax], "total_sec": round(tot, 1),
                "title_th": raw["title_th"], "summary_th": raw["summary_th"],
                "files": [{"name": f["name"], "off": f["off"], "dur": f["dur"], "fps": f.get("fps")} for f in files],
                "segments": final, "warnings": warns}
        _dump(work / "edit.json", edit, indent=1)
        st["note"] = f"{len(final)} segments, {tot / 60:.1f} min, {len(warns)} warning(s)"
    return edit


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
    tmin, tmax = target_range(cfg, target)
    sys_a = (paths["prompts"] / "select_chunk.md").read_text(encoding="utf-8")
    sys_b = story_system((paths["prompts"] / "select_story.md").read_text(encoding="utf-8"), tmin, tmax)
    timer = StepTimer()

    if dry_run:
        with timer.step("estimate") as st:
            est = estimate(cfg, cands_list, sys_a, sys_b)
            st["note"] = f"~{est['total_usd']:.3f} USD = ~{est['total_thb']:.2f} THB"
        return timer, est

    edit_p, a_p, b_p, cost_p = (work / n for n in ("edit.json", "select_a.json", "select_b.json", "cost.json"))
    if (not force and edit_p.exists() and edit_p.stat().st_mtime >= cand_p.stat().st_mtime
            and _load(edit_p).get("target") == [tmin, tmax]):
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
