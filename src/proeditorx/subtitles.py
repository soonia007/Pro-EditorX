"""Thai subtitles for the cut (used by export).

Text comes from Whisper's sentence text (cleaned, + presets/subtitle_fixes.txt), never from gluing
its word pieces (that put spaces inside words: "อั นนี้"). Lines are cut at real Thai word
boundaries (PyThaiNLP newmm), at most 42 characters. Timing: Whisper's word timestamps give a
time for every character of the sentence; each Thai word takes the time of its first and last
character (scaled when cleaning changed the length), so text and timing stay together.
"""
from __future__ import annotations

import re
from fractions import Fraction
from pathlib import Path

from .textclean import THAI_LEADING, THAI_NO_START

_ws = re.compile(r"\s+")


def load_fixes(presets: Path | None) -> list[tuple[str, str]]:
    """presets/subtitle_fixes.txt: one "wrong => right" per line (# comments)."""
    p = presets / "subtitle_fixes.txt" if presets else None
    out = []
    if p and p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip()
            if "=>" in line:
                a, b = (x.strip() for x in line.split("=>", 1))
                if a:
                    out.append((a, b))
    return sorted(out, key=lambda x: -len(x[0]))      # longer phrases first


def apply_fixes(text: str, fixes: list[tuple[str, str]]) -> str:
    for a, b in fixes:
        text = text.replace(a, b)
    return text


def thai_words(text: str) -> list[str]:
    """Words and spaces, in order ("".join(result) == text)."""
    try:
        from pythainlp.tokenize import word_tokenize
        toks = word_tokenize(text, engine="newmm", keep_whitespace=True)
    except ImportError:                                 # fallback: split at spaces only
        toks = re.split(r"(\s+)", text)
    return [t for t in toks if t]


def char_times(words: list[list], n_chars: int) -> list[tuple[float, float, int]]:
    """Start/end time of each non-space character of a sentence with n_chars such characters,
    from Whisper word pieces [start, end, text, prob]."""
    pieces = [(w[0], w[1], len(_ws.sub("", w[2]))) for w in words if _ws.sub("", w[2])]
    total = sum(n for _, _, n in pieces)
    if not pieces or not n_chars:
        return []
    times = []
    for j, (s, e, n) in enumerate(pieces):
        for k in range(n):
            times.append((s + (e - s) * k / n, s + (e - s) * (k + 1) / n, j))   # j = which Whisper piece
    if total == n_chars:
        return times
    return [times[min(total - 1, int(i * total / n_chars))] for i in range(n_chars)]   # cleaning changed length


def sentence_tokens(seg: dict, fixes: list[tuple[str, str]]) -> list[tuple]:
    """One transcript sentence -> [(start, end, word or space)] in file-local seconds."""
    text = (seg.get("t") or "").strip() or "".join(w[2] for w in seg.get("w") or []).strip()
    text = apply_fixes(text, fixes).strip()
    if not text:
        return []
    toks = thai_words(text)
    n = len(_ws.sub("", text))
    ct = char_times(seg.get("w") or [], n)
    ls, le = seg["ls"], seg["le"]
    out, k = [], 0
    sid = id(seg)
    for t in toks:
        m = len(_ws.sub("", t))
        if m == 0:
            out.append((None, None, " ", None))
            continue
        if ct:
            s, e, piece = ct[k][0], ct[k + m - 1][1], (sid, ct[k][2])
        else:                                           # no word timestamps: share the sentence time
            s = ls + (le - ls) * k / n
            e = ls + (le - ls) * (k + m) / n
            piece = (sid, k)
        out.append((s, e, t, piece))
        k += m
    return out


def cut_line(words: list[str], max_chars: int) -> list[str]:
    """Join words into lines of <= max_chars, breaking only between words."""
    lines, cur = [], ""
    for w in words:
        if cur and len((cur + w).strip()) > max_chars:
            lines.append(cur.strip())
            cur = w.lstrip()
        else:
            cur += w
    if cur.strip():
        lines.append(cur.strip())
    out = []
    for ln in lines:                                    # a single word longer than the limit
        while len(ln) > max_chars:
            k = next((j for j in range(max_chars, 0, -1)
                      if ln[j] not in THAI_NO_START and ln[j - 1] not in THAI_LEADING), max_chars)
            out.append(ln[:k])
            ln = ln[k:]
        out.append(ln)
    return [x for x in out if x]


def cues_for_window(segs: list[dict], lo: float, hi: float, fixes: list[tuple[str, str]], max_chars: int = 42,
                    gap: float = 0.6, max_sec: float = 5.0) -> list[tuple[float, float, str]]:
    """Subtitle cues (file-local seconds) for the part [lo, hi) of one file kept in the cut."""
    toks: list[tuple] = []
    for seg in sorted(segs, key=lambda x: x["ls"]):
        if seg["le"] <= lo or seg["ls"] >= hi:
            continue
        sent = sentence_tokens(seg, fixes)
        sent = [t for t in sent if t[0] is None or (t[1] > lo + 0.05 and t[0] < hi - 0.05)]
        if toks and sent and sent[0][0] is not None:
            toks.append((None, None, "\n", None))       # sentence boundary
        toks += sent
    cues, cur, start, end, last_piece = [], [], None, None, None

    def flush():
        nonlocal cur, start, end
        words = [w for w in cur if w != "\n"]
        if words and "".join(words).strip():
            cues.append((start, end, words))
        cur, start, end = [], None, None

    for s, e, w, piece in toks:
        if s is None:
            if w == "\n":
                cur.append(" ")
            elif cur:
                cur.append(w)
            continue
        text_now = "".join(cur) + w
        new_piece = piece != last_piece               # never break inside one Whisper piece
        if cur and ((new_piece and (s - end > gap or e - start > max_sec)) or len(text_now.strip()) > 2 * max_chars):
            flush()
        if start is None:
            start = s
        cur.append(w)
        end, last_piece = e, piece
    flush()
    out = []
    for k, (s, e, words) in enumerate(cues):
        lines = cut_line(words, max_chars)
        nxt = cues[k + 1][0] if k + 1 < len(cues) else hi
        s = max(s, lo)
        e = min(max(e + 0.3, s + min(1.0, 0.25 + 0.07 * len("".join(lines)))), nxt, hi)  # readable, no overlap
        e = min(e, s + (2.5 if len("".join(lines)) <= 4 else 6.0))
        letters = "".join(lines).replace(" ", "").replace("ๆ", "")
        if e - s < 0.2 or (len(letters) <= 1 and not letters.isdigit()):
            continue
        for j, ln in enumerate(lines):                  # one line per cue, time shared by length
            a = s + (e - s) * sum(len(x) for x in lines[:j]) / max(1, len("".join(lines)))
            b = s + (e - s) * sum(len(x) for x in lines[:j + 1]) / max(1, len("".join(lines)))
            out.append((a, b, ln))
    return out


def build(edit: dict, segs: list[dict], fps: Fraction, presets: Path | None = None, max_chars: int = 42,
          emphasis: dict | None = None, max_emph: int = 2) -> tuple[str, int]:
    """SRT text for the whole cut (timeline times) and the number of lines."""
    from .export import srt_time, timeline
    fixes = load_fixes(presets)
    by_file: dict[int, list[dict]] = {}
    for x in segs:
        by_file.setdefault(x["f"], []).append(x)
    lines, n = [], 0
    for c in timeline(edit, fps):
        lo = float(Fraction(c["src_in"]) / fps)
        hi = float(Fraction(c["src_in"] + c["dur_f"]) / fps)
        tl0 = float(Fraction(c["tl_in"]) / fps)
        for s, e, text in cues_for_window(by_file.get(c["f"], []), lo, hi, fixes, max_chars):
            if emphasis is not None:
                from .excite import emphasize
                text = emphasize(text, emphasis.get(c["pos"], []), max_emph)
            n += 1
            lines += [str(n), f"{srt_time(tl0 + s - lo)} --> {srt_time(tl0 + e - lo)}", text, ""]
    return "\n".join(lines), n
