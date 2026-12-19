"""Thin wrapper around the Anthropic SDK: JSON output with schema validation, one retry,
prompt caching on the system prompt, and token/cost accounting."""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import jsonschema

log = logging.getLogger("proeditorx")

FALLBACK_BETA = "server-side-fallback-2026-07-01"
SMART_FALLBACK_MODELS = ("claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-2", "claude-fable-5-1")


class SelectError(RuntimeError):
    pass


@dataclass
class Usage:
    step: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    seconds: float = 0.0

    def add(self, u: Any) -> None:
        self.input_tokens += getattr(u, "input_tokens", 0) or 0
        self.output_tokens += getattr(u, "output_tokens", 0) or 0
        self.cache_write_tokens += getattr(u, "cache_creation_input_tokens", 0) or 0
        self.cache_read_tokens += getattr(u, "cache_read_input_tokens", 0) or 0

    def usd(self, pricing: dict) -> float:
        p = pricing.get(self.model)
        if p is None:
            log.warning("no price for model %s in config pricing; counting it as 0", self.model)
            return 0.0
        return (self.input_tokens * p["input"] + self.output_tokens * p["output"]
                + self.cache_write_tokens * p["input"] * 1.25
                + self.cache_read_tokens * p["cache_read"]) / 1e6


@dataclass
class CallResult:
    data: Any
    usage: Usage
    attempts: int = 1
    extra: dict = field(default_factory=dict)


def make_client():
    import anthropic
    return anthropic.Anthropic()  # ANTHROPIC_API_KEY or an `ant auth login` profile


def _text(resp) -> str:
    return next((b.text for b in resp.content if getattr(b, "type", None) == "text"), "")


def call_json(client, *, step: str, model: str, system: str, user: str, schema: dict,
              check: Callable[[Any], None] | None = None, effort: str = "medium",
              max_tokens: int = 16000, stream: bool = False) -> CallResult:
    """One request that must return JSON valid for `schema` (+ `check`). Retries once with the error."""
    usage = Usage(step, model)
    messages: list[dict] = [{"role": "user", "content": user}]
    kwargs: dict[str, Any] = dict(
        model=model, max_tokens=max_tokens,
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
    )
    use_fallback = model in SMART_FALLBACK_MODELS
    t0 = time.perf_counter()
    from . import runctl
    for attempt in (1, 2):
        runctl.check()
        api = client.beta.messages if use_fallback else client.messages
        extra = {"betas": [FALLBACK_BETA], "fallbacks": "default"} if use_fallback else {}
        if stream:
            with api.stream(messages=messages, **kwargs, **extra) as s:
                resp = s.get_final_message()
        else:
            resp = api.create(messages=messages, **kwargs, **extra)
        usage.add(resp.usage)
        if getattr(resp, "model", model) != model:
            log.warning("%s: answered by fallback model %s", step, resp.model)
        if resp.stop_reason == "refusal":
            raise SelectError(f"{step}: the model declined the request ({getattr(resp, 'stop_details', None)})")
        if resp.stop_reason == "max_tokens":
            raise SelectError(f"{step}: output hit max_tokens={max_tokens}")
        text = _text(resp)
        try:
            data = json.loads(text)
            jsonschema.validate(data, schema)
            if check:
                check(data)
            usage.seconds = time.perf_counter() - t0
            return CallResult(data, usage, attempt)
        except (json.JSONDecodeError, jsonschema.ValidationError, ValueError) as e:
            err = getattr(e, "message", None) or str(e)
            if attempt == 2:
                raise SelectError(f"{step}: invalid JSON after retry: {err}") from e
            log.warning("%s: invalid output (%s) -> retrying once", step, err[:200])
            messages = messages + [
                {"role": "assistant", "content": resp.content},
                {"role": "user", "content": f"Your JSON was invalid: {err}\nReturn the complete corrected JSON."},
            ]
    raise AssertionError("unreachable")


def estimate_tokens(text: str) -> int:
    """Rough offline estimate (no API call). Thai text costs far more tokens per character."""
    ascii_n = sum(1 for ch in text if ord(ch) < 128)
    return int(ascii_n / 3.5 + (len(text) - ascii_n) / 1.5) + 1
