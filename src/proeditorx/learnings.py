"""presets/learnings.md: short rules learnt from YouTube audience retention (`proeditorx learn`).

Format, one rule per line, newest first, at most 40 lines:
    - [topic] rule text (ep01, 2026-12-20)
Merging: a new rule replaces an older one with the same [topic] or the same text (newest wins).
The rules are appended by code to the story prompt (prompts/select_story.md stays the user's own text).
"""
from __future__ import annotations

import datetime
import re
from pathlib import Path

MAX_RULES = 40
HEADER = "# Learnings from audience retention (newest first, max 40; `proeditorx learn` keeps this file)"
_line = re.compile(r"^-\s*(?:\[(?P<topic>[^\]]+)\]\s*)?(?P<text>.*?)\s*(?:\((?P<src>[^()]*)\))?\s*$")


def path(presets: Path) -> Path:
    return presets / "learnings.md"


def _norm(text: str) -> str:
    return re.sub(r"[\W\d_]+", " ", text.lower()).strip()


def load(presets: Path) -> list[dict]:
    p = path(presets)
    rules = []
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            m = _line.match(line.strip()) if line.strip().startswith("-") else None
            if m and m.group("text"):
                rules.append({"topic": (m.group("topic") or "").strip(), "text": m.group("text").strip(),
                              "src": (m.group("src") or "").strip()})
    return rules


def merge(old: list[dict], new: list[dict]) -> list[dict]:
    """New rules first; drop older ones with the same topic or the same text; keep 40."""
    out: list[dict] = []
    topics, texts = set(), set()
    for r in new + old:
        t, n = r.get("topic", "").lower(), _norm(r["text"])
        if (t and t in topics) or n in texts:
            continue
        out.append(r)
        if t:
            topics.add(t)
        texts.add(n)
    return out[:MAX_RULES]


def save(presets: Path, rules: list[dict]) -> Path:
    p = path(presets)
    lines = [HEADER] + [f"- {'[' + r['topic'] + '] ' if r.get('topic') else ''}{r['text']}"
                        f"{' (' + r['src'] + ')' if r.get('src') else ''}" for r in rules[:MAX_RULES]]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def add(presets: Path, new: list[dict], source: str) -> list[dict]:
    """Merge rules found for one episode into the file. source e.g. "ep01"."""
    day = datetime.date.today().isoformat()
    for r in new:
        r.setdefault("src", f"{source}, {day}")
    rules = merge(load(presets), new)
    save(presets, rules)
    return rules


def prompt_block(presets: Path) -> str:
    rules = load(presets)
    if not rules:
        return ""
    body = "\n".join(f"- {r['text']}" for r in rules)
    return ("\n\n## What our audience retention data says (apply when choosing and ordering segments)\n" + body)
