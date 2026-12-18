"""Clean Whisper output: drop hallucinated segments, collapse repetition loops."""
from __future__ import annotations

import re

# The prompt shipped in an earlier config.example.yaml. Whisper copied it into the
# transcript during laughs/noise, so it is ignored if still present in config.yaml.
OLD_DEFAULT_PROMPT = "เกมมิ่งไทย สองคนเล่นเกมด้วยกัน คุยกันเป็นกันเอง หัวเราะ 555"

# Bump when cleaning rules change: cached transcript/candidates are rebuilt (no re-transcription).
TEXT_VERSION = 2

_CHAR_RUN = re.compile(r"(.)\1{3,}")                    # อ๋อออออ / 5555555 -> 3 chars
_SHORT_RUN = re.compile(r"(\S.{1,6}?)(?:\s*\1){2,}")      # ความความความ / โทษ โทษ โทษ -> 2x
_LONG_RUN = re.compile(r"(\S.{7,80}?)(?:\s*\1)+")         # a whole phrase said twice in a row -> 1x
_SPACES = re.compile(r"\s+")

# Thai characters that cannot start a syllable (vowels/tone marks that attach to the previous one)
THAI_NO_START = set("\u0e30\u0e31\u0e32\u0e33\u0e34\u0e35\u0e36\u0e37\u0e38\u0e39\u0e3a\u0e45"
                    "\u0e47\u0e48\u0e49\u0e4a\u0e4b\u0e4c\u0e4d\u0e4e")


def clean_text(t: str) -> str:
    t = _CHAR_RUN.sub(r"\1\1\1", t)
    t = _SHORT_RUN.sub(r"\1 \1", t)
    t = _LONG_RUN.sub(r"\1", t)
    return _SPACES.sub(" ", t).strip()


THAI_LEADING = set("\u0e40\u0e41\u0e42\u0e43\u0e44")   # เ แ โ ใ ไ are written before their consonant


def phrases(words: list[list], gap: float = 0.3) -> list[list]:
    """Join Whisper's sub-word tokens into phrases [start, end, text].

    Thai has no spaces, so faster-whisper returns pieces smaller than a syllable. A new
    phrase starts only at a space or a pause > gap, never on a vowel/tone mark."""
    out: list[list] = []
    for w in words:
        txt = w[2]
        first = txt[:1]
        # the very first piece always opens a phrase (a cut can start mid-word, on a vowel/tone mark);
        # a piece ending in a leading vowel (เ แ โ ใ ไ) always continues into the next one (โ + อเค)
        opens_word = bool(out) and out[-1][2][-1:] in THAI_LEADING
        new = not out or ((first.isspace() or (w[0] - out[-1][1] > gap)) and first not in THAI_NO_START
                          and not opens_word)
        if new:
            out.append([w[0], w[1], txt])
        else:
            out[-1][1] = w[1]
            out[-1][2] += txt
    return out


def clean_words(words: list[list]) -> list[list]:
    """Collapse runs of the same word to at most 2; shorten character runs inside words."""
    out: list[list] = []
    run = 0
    for w in words:
        w = list(w)
        w[2] = _CHAR_RUN.sub(r"\1\1\1", w[2])
        key = w[2].strip()
        if not key:
            continue
        run = run + 1 if out and out[-1][2].strip() == key else 1
        if run <= 2:
            out.append(w)
    return out


def is_hallucination(seg: dict, f: dict) -> bool:
    """Whisper's own rules: silence decoded as text, or a repetition loop with low confidence."""
    lp, ns, cr = seg.get("lp"), seg.get("ns"), seg.get("cr")
    if lp is None:
        return False
    if ns is not None and ns > f["no_speech_prob"] and lp < f["logprob"]:
        return True
    return cr is not None and cr > f["compression_ratio"] and lp < f["logprob"]


def clean_segment(seg: dict, f: dict) -> dict | None:
    if is_hallucination(seg, f):
        return None
    out = dict(seg)
    out["t"] = clean_text(seg["t"])
    if seg.get("w"):
        out["w"] = clean_words(seg["w"])
    return out if out["t"] else None
