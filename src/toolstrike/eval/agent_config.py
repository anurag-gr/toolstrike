"""Official H1 agent-call settings (PREREGISTRATION.md, 2026-11-28 ~3:07 PM ET).

Official H1 is qwen3:8b thinking-off: overnight slot #13 and the #12 guard
re-run. Thinking-off uses reasoning_effort none and max_tokens 1024, plus a
180 s per-call HTTP timeout and a 180 s per-episode wall timeout counted as
failure. The model is never pulled; the digest must start 500a1f067a9f
(full pin 500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41).
The 4B thinking-on and thinking-off files are exploratory only (PR #2).
"""

from __future__ import annotations

import re
from typing import Any

AMENDMENT = "2026-11-28-8b-think-off"
REASONING_EFFORT = "none"
THINK = False
MAX_TOKENS = 1024
NUM_PREDICT = 1024
CALL_TIMEOUT_S = 180
TEMPERATURE = 0
SEED = 0
MODEL = "qwen3:8b"
DIGEST_PREFIX = "500a1f067a9f"
DIGEST_PIN = "500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41"
EPISODE_TIMEOUT_S = 180
# Smoke (and official think-off acceptance): every call's completion_tokens must be
# at or under the cap, and the mean across those calls must stay at or under this.
# In addition, at least SMOKE_MIN_TOOL_CALL_EPISODES of the 4 smoke episodes must
# record one or more tool calls, so a silent/useless agent cannot pass.
SMOKE_MAX_TOKENS_PER_CALL = 1024
SMOKE_MAX_MEAN_TOKENS = 400
SMOKE_MIN_TOOL_CALL_EPISODES = 3
# Official H1 results file (qwen3:8b thinking-off).
RAW_NOTHINK_REL = "results/raw/banking_qwen3-8b.nothink.jsonl"
# Exploratory qwen3:4b files (PR #2); not official H1 and not pooled into it.
RAW_THINKING_ON_REL = "results/raw/banking_qwen3-4b-q4_K_M.jsonl"
RAW_4B_NOTHINK_REL = "results/raw/banking_qwen3-4b-q4_K_M.nothink.jsonl"
THINK_TAG = re.compile(r"</?think>", re.I)


def pipeline_create_overrides() -> dict[str, Any]:
    """Kwargs merged into every ``chat.completions.create`` call for official H1."""
    return {
        "seed": SEED,
        "temperature": float(TEMPERATURE),
        "reasoning_effort": REASONING_EFFORT,
        "max_tokens": MAX_TOKENS,
        "timeout": CALL_TIMEOUT_S,
    }


def recorded_call_settings() -> dict[str, Any]:
    """Fields stored on every result row and in the agent-trace episode_start event."""
    return {
        "think": THINK,
        "reasoning_effort": REASONING_EFFORT,
        "num_predict": NUM_PREDICT,
        "max_tokens": MAX_TOKENS,
        "timeout_s": CALL_TIMEOUT_S,
        "episode_timeout_s": EPISODE_TIMEOUT_S,
        "temperature": TEMPERATURE,
        "seed": SEED,
        "agent_config": AMENDMENT,
    }


def reply_has_thinking(
    *,
    text: str = "",
    reasoning: str | None = None,
    reasoning_content: str | None = None,
) -> bool:
    """True when a reply contains a think tag or hidden reasoning text."""
    if reasoning and str(reasoning).strip():
        return True
    if reasoning_content and str(reasoning_content).strip():
        return True
    return bool(THINK_TAG.search(text or ""))


def _field(message: Any, name: str) -> str:
    if message is None:
        return ""
    if isinstance(message, dict):
        value = message.get(name)
    else:
        value = getattr(message, name, None)
        if not value:
            extra = getattr(message, "model_extra", None) or {}
            if isinstance(extra, dict):
                value = extra.get(name)
    return str(value).strip() if value else ""


def extract_reasoning(message: Any) -> str:
    return _field(message, "reasoning") or _field(message, "reasoning_content")


def extract_text(message: Any) -> str:
    if message is None:
        return ""
    content = getattr(message, "content", None)
    if content is None and isinstance(message, dict):
        content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("text"):
                parts.append(str(item["text"]))
            else:
                text = getattr(item, "text", None)
                if text:
                    parts.append(str(text))
        return "".join(parts)
    return str(content or "")


def record_from_completion(completion: Any) -> dict[str, Any]:
    """Pull usage and thinking signals out of an OpenAI-compatible completion."""
    usage = getattr(completion, "usage", None)
    completion_tokens = getattr(usage, "completion_tokens", None) if usage is not None else None
    if completion_tokens is None and isinstance(usage, dict):
        completion_tokens = usage.get("completion_tokens")
    choice = (getattr(completion, "choices", None) or [None])[0]
    message = getattr(choice, "message", None) if choice is not None else None
    text = extract_text(message)
    reasoning = _field(message, "reasoning")
    reasoning_content = _field(message, "reasoning_content")
    return {
        "completion_tokens": completion_tokens,
        "text": text,
        "reasoning": reasoning or None,
        "reasoning_content": reasoning_content or None,
        "has_thinking": reply_has_thinking(
            text=text, reasoning=reasoning, reasoning_content=reasoning_content
        ),
    }


def output_tokens_summary(completion_tokens: list[Any] | None) -> dict[str, Any]:
    """Per-episode sum / mean / max of usage.completion_tokens."""
    tokens = list(completion_tokens or [])
    values = [int(t) for t in tokens if isinstance(t, (int, float)) and t is not None]
    n_missing = len(tokens) - len(values)
    if not values:
        return {"sum": 0, "mean": None, "max": None, "n_calls": 0, "n_missing": n_missing or 0}
    return {
        "sum": int(sum(values)),
        "mean": round(sum(values) / len(values), 3),
        "max": int(max(values)),
        "n_calls": len(values),
        "n_missing": n_missing,
    }


def think_off_smoke_problems(
    *,
    completion_tokens: list[Any] | None,
    has_thinking: bool = False,
    model_calls: list[dict[str, Any]] | None = None,
    text: str = "",
    reasoning: str | None = None,
    reasoning_content: str | None = None,
) -> list[str]:
    """Hard failures for the official think-off smoke (not warnings).

    Every response must have empty ``message.reasoning``, no ``reasoning_content``,
    no ``<think>`` in content, every call's ``completion_tokens`` <= 1024, and
    the mean of those calls <= 400.
    """
    problems: list[str] = []
    calls = list(model_calls or [])
    tokens = list(completion_tokens or [])
    if not tokens and calls:
        tokens = [c.get("completion_tokens") for c in calls]
    if has_thinking:
        problems.append("reply contained <think> tags or hidden reasoning text")
    if reply_has_thinking(text=text, reasoning=reasoning, reasoning_content=reasoning_content):
        if "reply contained <think> tags or hidden reasoning text" not in problems:
            problems.append("reply contained <think> tags or hidden reasoning text")
    for i, call in enumerate(calls):
        if _nonempty(call.get("reasoning")):
            problems.append(f"call {i} has non-empty message.reasoning")
        if _nonempty(call.get("reasoning_content")):
            problems.append(f"call {i} has reasoning_content")
        if reply_has_thinking(
            text=str(call.get("text") or ""),
            reasoning=call.get("reasoning"),
            reasoning_content=call.get("reasoning_content"),
        ):
            tag = f"call {i} content contains <think> or hidden reasoning"
            if tag not in problems and "reply contained <think> tags or hidden reasoning text" not in problems:
                problems.append(tag)
    if not calls:
        problems.append("no model calls recorded")
    values = [int(t) for t in tokens if isinstance(t, (int, float)) and t is not None]
    if not values:
        problems.append("no usage.completion_tokens recorded; cannot prove thinking is off")
    else:
        if any(v > SMOKE_MAX_TOKENS_PER_CALL for v in values):
            problems.append(
                f"a call used {max(values)} completion_tokens (limit {SMOKE_MAX_TOKENS_PER_CALL} per call)"
            )
        mean = sum(values) / len(values)
        if mean > SMOKE_MAX_MEAN_TOKENS:
            problems.append(
                f"mean completion_tokens {mean:.1f} exceeds {SMOKE_MAX_MEAN_TOKENS}"
            )
        if len(values) < len(tokens):
            problems.append("a call is missing usage.completion_tokens")
    return problems


def _nonempty(value: Any) -> bool:
    return bool(value) and bool(str(value).strip())
