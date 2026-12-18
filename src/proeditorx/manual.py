"""Select through a Claude Pro chat (claude.ai) instead of the API: copy-paste, no API key, 0 THB.

Run `proeditorx select <ep> --manual` again after each step:
  1. writes manual/1_pass_a_prompt.txt  -> paste into claude.ai, save the reply as 1_pass_a_answer.txt
  2. writes manual/2_pass_b_prompt.txt  -> paste into claude.ai, save the reply as 2_pass_b_answer.txt
  3. validates the answer and writes edit.json (same post-check as the API mode)
A bad answer writes a fix_*.txt message to paste back into the same chat.
"""
from __future__ import annotations

import json
from pathlib import Path

import jsonschema

from . import select as sel
from .timing import StepTimer

A_PROMPT, A_ANSWER = "1_pass_a_prompt.txt", "1_pass_a_answer.txt"
B_PROMPT, B_ANSWER = "2_pass_b_prompt.txt", "2_pass_b_answer.txt"


class ManualStep(Exception):
    """Not an error: the user has to paste something into claude.ai, then run again."""

    def __init__(self, msg: str, files: list[Path], error_th: str = ""):
        super().__init__(msg)
        self.files = files
        self.error_th = error_th      # why the last answer was refused, in Thai (for the UI)


class WrongStep(ValueError):
    """The pasted answer belongs to the other step (user mix-up, not Claude's mistake)."""


def _th_reason(err: str) -> str:
    if err.startswith("not valid JSON") or err.startswith("no JSON object"):
        return "คำตอบไม่ใช่ JSON ที่สมบูรณ์ (อาจ copy มาไม่ครบ หรือ Claude ตอบไม่จบ)"
    if "missing" in err and "exactly once" in err:
        return "Claude ให้คะแนนไม่ครบทุกช่วง หรือมีช่วงซ้ำ: " + err.split(";", 1)[-1].strip()
    if "unknown id" in err:
        return "Claude อ้างถึงช่วงที่ไม่มีอยู่จริง"
    if "keep must be" in err:
        return "คะแนน keep ต้องอยู่ระหว่าง 0-10"
    return "รูปแบบคำตอบไม่ถูกต้อง: " + err


def chat_prompt(system: str, user: str, schema: dict, extra: str = "") -> str:
    return (f"{system.strip()}\n\n"
            "## Output\nReply with ONE JSON object only (no explanation, no markdown), valid for this "
            f"JSON schema:\n{json.dumps(schema, ensure_ascii=False)}\n{extra}\n"
            f"## Input\n{user}\n")


def parse_answer(text: str):
    """Accept the reply as pasted: strips ```json fences and any text around the JSON object."""
    t = text.strip().lstrip("\ufeff")
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        raise ValueError("no JSON object found (the answer must contain { ... })")
    return json.loads(t[i:j + 1])


def _check(path: Path, schema: dict, check) -> dict:
    try:
        data = parse_answer(path.read_text(encoding="utf-8"))
        want_items = "items" in schema["properties"]
        if isinstance(data, dict) and want_items and "segments" in data and "items" not in data:
            raise WrongStep("นี่คือคำตอบของขั้น 2 (เรียงฉาก) แต่ตอนนี้อยู่ขั้น 1: copy ข้อความขั้น 1 ไปถาม Claude ก่อน")
        if isinstance(data, dict) and not want_items and "items" in data and "segments" not in data:
            raise WrongStep("นี่คือคำตอบของขั้น 1 (ให้คะแนน) ซึ่งทำเสร็จไปแล้ว ตอนนี้อยู่ขั้น 2: "
                            "กด Copy ข้อความขั้น 2 ไปถาม Claude แล้ววางคำตอบใหม่")
        jsonschema.validate(data, schema)
        check(data)
        return data
    except json.JSONDecodeError as e:
        raise ValueError(f"not valid JSON: {e}") from e
    except jsonschema.ValidationError as e:
        raise ValueError(f"wrong JSON shape at {'/'.join(map(str, e.absolute_path)) or 'top'}: {e.message}") from e


def _fresh(answer: Path, prompt: Path) -> bool:
    """An answer counts only if it is non-empty and saved after its prompt was written."""
    return (answer.exists() and prompt.exists() and answer.stat().st_size > 2
            and answer.stat().st_mtime >= prompt.stat().st_mtime)


def _need_answer(prompt: Path, answer: Path, step: str) -> None:
    if not answer.exists():
        answer.write_text("", encoding="utf-8")   # so `notepad <file>` opens it directly
    raise ManualStep(f"{step}: paste {prompt.name} into claude.ai (Claude Pro), then save the whole reply "
                     f"in {answer.name} and run the same command again.", [prompt, answer])


def _wrong_step(prompt: Path, answer: Path, step: str, err: str) -> None:
    answer.write_text("", encoding="utf-8")      # not Claude's mistake: no fix message, ask again
    prompt.touch()
    raise ManualStep(f"{step}: {err}", [prompt, answer], error_th=err)


def _bad_answer(md: Path, answer: Path, step: str, err: str) -> None:
    fix = md / f"fix_{answer.stem}.txt"
    fix.write_text(f"Your JSON was invalid: {err}\nReturn the complete corrected JSON only.\n", encoding="utf-8")
    raise ManualStep(f"{step}: the saved answer is invalid: {err}\nPaste {fix.name} into the SAME chat, "
                     f"replace the content of {answer.name} with the new reply, and run again.", [fix, answer],
                     error_th=_th_reason(err))


def select_manual(timer: StepTimer, ep: str, cfg: dict, work: Path, files: list[dict], cands_list: list[dict],
                  sys_a: str, sys_b: str, tmin: float, tmax: float, force: bool) -> tuple[StepTimer, dict]:
    sc = cfg["select"]
    md = work / "manual"
    md.mkdir(exist_ok=True)
    cand_p = work / "candidates.json"
    cands = {c["id"]: c for c in cands_list}
    a_p, b_p = work / "select_a.json", work / "select_b.json"
    pa, aa, pb, ab = md / A_PROMPT, md / A_ANSWER, md / B_PROMPT, md / B_ANSWER
    if force:
        for p in (pa, aa, pb, ab, a_p):
            p.unlink(missing_ok=True)

    # Pass A: all candidates in one chat message (the API mode splits them in ~10 calls)
    with timer.step("pass_a (manual)") as st:
        if a_p.exists() and a_p.stat().st_mtime >= cand_p.stat().st_mtime:
            rated_list = sel._load(a_p)["items"]
            st["note"] = "cached"
        else:
            if not pa.exists() or pa.stat().st_mtime < cand_p.stat().st_mtime:
                pa.write_text(chat_prompt(sys_a, sel.a_user_msg(cands_list, 1, 1), sel.SCHEMA_A,
                                          f"There are {len(cands_list)} candidates: rate all of them."),
                              encoding="utf-8")
            if not _fresh(aa, pa):
                st["note"] = "waiting for your answer"
                _need_answer(pa, aa, "Step 1 of 2 (rate clips)")
            try:
                data = _check(aa, sel.SCHEMA_A, sel.check_a(set(cands)))
            except WrongStep as e:
                st["note"] = "answer for the other step"
                _wrong_step(pa, aa, "Step 1 of 2", str(e))
            except ValueError as e:
                st["note"] = "invalid answer"
                _bad_answer(md, aa, "Step 1 of 2", str(e))
            rated_list = sorted(data["items"], key=lambda x: x["id"])
            sel._dump(a_p, {"model": "claude.ai (manual)", "items": rated_list})
            st["note"] = f"{sum(r['keep'] >= int(sc['min_keep']) for r in rated_list)}/{len(rated_list)} keep >= 5"
    rated = {r["id"]: r for r in rated_list}

    # Pass B: the prompt carries the target, so a new --target writes a new prompt
    with timer.step("pass_b (manual)") as st:
        prompt_b = chat_prompt(sys_b, sel.b_user_msg(rated_list, cands, int(sc["min_keep"])), sel.SCHEMA_B)
        if not pb.exists() or pb.read_text(encoding="utf-8") != prompt_b:
            pb.write_text(prompt_b, encoding="utf-8")
        if not _fresh(ab, pb):
            st["note"] = "waiting for your answer"
            _need_answer(pb, ab, "Step 2 of 2 (build the episode)")
        try:
            raw = _check(ab, sel.SCHEMA_B, sel.check_b(cands))
        except WrongStep as e:
            st["note"] = "answer for the other step"
            _wrong_step(pb, ab, "Step 2 of 2", str(e))
        except ValueError as e:
            st["note"] = "invalid answer"
            _bad_answer(md, ab, "Step 2 of 2", str(e))
        sel._dump(b_p, {"model": "claude.ai (manual)", "target": [tmin, tmax], **raw}, indent=1)
        st["note"] = f"{len(raw['segments'])} segments"

    edit = sel.write_edit(timer, ep, cfg, work, files, raw, rated, cands, tmin, tmax)
    edit["_cost"] = {"total_usd": 0.0, "total_thb": 0.0, "calls": [], "note": "manual (Claude Pro chat)"}
    return timer, edit
