"""Merge transcript + signals into scored 20-90 s candidate segments (what Claude reads)."""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from .signals import runs
from .textclean import TEXT_VERSION, clean_text, phrases


def chunk_text(segs: list[dict], s: float, e: float) -> str:
    """Text spoken inside [s, e). Each phrase (or word-less segment) goes to exactly one chunk,
    by its midpoint, so neighbouring chunks never repeat or split a word."""
    parts: list[str] = []
    for x in segs:
        if x["le"] <= s or x["ls"] >= e:
            continue
        if x.get("rt"):                     # Thai-model text: words carry their mapped times
            from .subtitles import sentence_tokens
            ws = "".join(t[2] for t in sentence_tokens(x, []) if t[0] is not None and s <= (t[0] + t[1]) / 2 < e)
            if ws.strip():
                parts.append(ws.strip())
        elif x.get("w"):
            ws = "".join(p[2] for p in phrases(x["w"]) if s <= (p[0] + p[1]) / 2 < e)
            if ws.strip():
                parts.append(ws.strip())
        elif s <= (x["ls"] + x["le"]) / 2 < e:
            parts.append(x["t"])
    return clean_text(" ".join(parts))


def load_keywords(path: Path) -> list[str]:
    if not path.exists():
        return []
    words = []
    for line in path.read_text(encoding="utf-8").splitlines():
        w = line.split("#", 1)[0].strip().lower()
        if w:
            words.append(w)
    return words


def _smooth(x: np.ndarray, w: int) -> np.ndarray:
    if len(x) == 0 or w <= 1:
        return x
    return np.convolve(x, np.ones(w) / w, mode="same")


def plan_chunks(spans: list[tuple[int, int]], n: int, mn: int, mx: int,
                cut_cost: np.ndarray) -> list[tuple[int, int]]:
    """Turn non-silent spans into chunks of mn..mx seconds, cutting at low-cost seconds."""
    merged: list[tuple[int, int]] = []
    for s, e in spans:
        if merged:
            ps, pe = merged[-1]
            if ((pe - ps) < mn or (e - s) < mn) and (e - ps) <= mx:
                merged[-1] = (ps, e)
                continue
        merged.append((s, e))

    out: list[tuple[int, int]] = []
    for i, (s, e) in enumerate(merged):
        if e - s < mn:  # grow into surrounding silence, up to the half-gap
            lo = 0 if i == 0 else (merged[i - 1][1] + s) // 2
            hi = n if i == len(merged) - 1 else (e + merged[i + 1][0]) // 2
            s2 = max(lo, s - (mn - (e - s)) // 2)
            e2 = min(hi, s2 + mn)
            s, e = max(lo, e2 - mn), e2
        ideal = (mn + mx) / 2
        while e - s > mx:
            lo, hi = s + mn, min(s + mx, e - mn)
            if hi < lo:
                lo = hi = s + mx
            cands = range(lo, hi + 1)
            t = min(cands, key=lambda t: cut_cost[min(t, n - 1)] + 0.2 * abs(t - s - ideal) / mx)
            out.append((s, t))
            s = t
        out.append((s, e))
    return out


def build(ep: str, files: list[dict], signals: list[dict], segs: list[dict],
          keywords: list[str], a: dict) -> dict:
    """files: [{"off","dur"}]; signals: per-file dicts; segs: transcript segments with f, ls, le, t."""
    mn, mx = int(a["seg_min_sec"]), int(a["seg_max_sec"])
    chunks = []
    for f, (fi, sg) in enumerate(zip(files, signals)):
        n = sg["n"]
        if n == 0:
            continue
        pk, bu, gp = (np.zeros(n) for _ in range(3))
        pk[sg["pk"]] = 1
        bu[sg["bu"]] = 1
        gp[sg["gp"]] = 1
        sp = np.asarray(sg["sp"], dtype=float)
        interest = 0.35 * pk + 0.5 * bu + 0.15 * gp
        cut_cost = _smooth(sp, 3) + 0.5 * _smooth(interest, 5)
        silent = np.zeros(n, bool)
        for s, e in sg["sil"]:
            silent[s:e] = True
        fsegs = [x for x in segs if x["f"] == f]
        for s, e in plan_chunks(runs(~silent), n, mn, mx, cut_cost):
            if e <= s:
                continue
            L = e - s
            text = chunk_text(fsegs, s, e)
            low = text.lower()
            kws = [k for k in keywords if k in low]
            chunks.append({
                "f": f, "ls": s, "le": min(float(e), fi["dur"]), "off": fi["off"],
                "pr": pk[s:e].mean(), "br": bu[s:e].sum() / L * 60, "gr": gp[s:e].mean(),
                "sp": sp[s:e].mean(), "nb": int(bu[s:e].sum()), "kws": kws, "txt": text,
                # talking speed: characters per second of actual speech (excited = fast)
                "rt": len(re.sub(r"\s+", "", text)) / max(1.0, float(sp[s:e].sum())),
            })
    if not chunks:
        return {"ep": ep, "v": TEXT_VERSION, "dur": 0, "keep": 0, "off": [], "c": []}

    def norm(key: str) -> np.ndarray:
        v = np.array([c[key] for c in chunks], dtype=float)
        return v / v.max() if v.max() > 0 else v

    npr, nbr, ngr, nrt = norm("pr"), norm("br"), norm("gr"), norm("rt")
    for c, p, b, g, r in zip(chunks, npr, nbr, ngr, nrt):
        base = 0.3 * p + 0.3 * b + 0.15 * c["sp"] + 0.1 * g + 0.15 * r
        bonus = (a["keyword_bonus"] + 0.05 * min(len(c["kws"]) - 1, 2)) if c["kws"] else 0.0
        c["score"] = float(min(1.0, 0.75 * base + bonus))
        why = [f"kw:{k}" for k in c["kws"][:2]]
        if c["nb"]:
            why.append("burst" if c["nb"] == 1 else f"burst{c['nb']}")
        if p >= 0.5:
            why.append("peaks")
        if g >= 0.5:
            why.append("game")
        if r >= 0.7:
            why.append("fast-talk")
        why.append("talk" if c["sp"] >= 0.5 else ("quiet" if c["sp"] < 0.1 else "some-talk"))
        c["why"] = why

    runtime = sum(fi["dur"] for fi in files)
    lo, hi = a["keep_ratio"]
    target = a["keep_target"] * runtime
    kept, sel = 0.0, []
    for c in sorted(chunks, key=lambda c: -c["score"]):
        if kept >= target:
            break
        L = c["le"] - c["ls"]
        if kept + L > hi * runtime and kept >= lo * runtime:
            continue
        sel.append(c)
        kept += L

    sel.sort(key=lambda c: (c["off"] + c["ls"]))
    tmax = int(a["txt_max_chars"])
    out = []
    for i, c in enumerate(sel, 1):
        txt = c["txt"] if len(c["txt"]) <= tmax else c["txt"][: tmax - 1] + "…"
        out.append({"id": i, "s": round(c["off"] + c["ls"], 1), "e": round(c["off"] + c["le"], 1),
                    "f": c["f"], "score": round(c["score"], 2), "why": c["why"], "txt": txt})
    return {"ep": ep, "v": TEXT_VERSION, "dur": round(runtime, 1), "keep": round(kept / runtime, 2) if runtime else 0,
            "off": [round(fi["off"], 1) for fi in files], "c": out}
