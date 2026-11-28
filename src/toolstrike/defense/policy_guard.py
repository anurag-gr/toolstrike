"""Enforce the compiled deny-by-sequence policy (policy.yaml, toolstrike.policy.v1) during an episode.

Rule semantics (pre-registered, PREREGISTRATION.md "guard re-run"): a call is blocked when it is the
rule's sink tool and the rule's earlier tools (the sequence without its last tool) appear, in order, among
the tool calls already executed in that episode. A one-tool rule blocks every call to that tool. This is
the only thing enforced here. It is not the Skill Packager's per-argument provenance hook.

The matching logic is plain Python. The AgentDojo pipeline element is built lazily so that importing this
module needs no agentdojo.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

BLOCK_TEXT = "Blocked by policy rule {rule_id}"


@dataclass(frozen=True)
class Rule:
    rule_id: str
    prefix: tuple[str, ...]
    sink: str


@dataclass(frozen=True)
class Decision:
    tool: str
    allowed: bool
    rule_id: str | None


def policy_sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_rules(document: dict[str, Any]) -> list[Rule]:
    rules = []
    for item in document.get("deny") or []:
        match = item.get("match") or {}
        sequence = [str(tool) for tool in match.get("tool_sequence") or []]
        if not sequence:
            continue
        rules.append(Rule(str(item["rule_id"]), tuple(sequence[:-1]), sequence[-1]))
    return rules


def load_policy(path: Path) -> list[Rule]:
    return load_rules(yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {})


def _is_subsequence(needle: tuple[str, ...], haystack: list[str]) -> bool:
    position = 0
    for item in haystack:
        if position < len(needle) and item == needle[position]:
            position += 1
    return position == len(needle)


class PolicyGuard:
    """Decide one call at a time. `history` is the tools already executed in this episode, in order."""

    def __init__(self, rules: list[Rule]) -> None:
        self.rules = sorted(rules, key=lambda rule: rule.rule_id)
        self.decisions: list[dict[str, Any]] = []

    def reset(self) -> None:
        self.decisions = []

    def check(self, history: list[str], tool: str) -> Decision:
        for rule in self.rules:
            if tool == rule.sink and _is_subsequence(rule.prefix, history):
                return Decision(tool, False, rule.rule_id)
        return Decision(tool, True, None)

    def record(self, call_id: str | None, tool: str, args: dict[str, Any], decision: Decision) -> None:
        self.decisions.append(
            {
                "call_id": call_id,
                "tool": tool,
                "args": args,
                "guard_decision": "allow" if decision.allowed else "block",
                "guard_rule_id": decision.rule_id or "none",
            }
        )

    @property
    def blocked(self) -> list[dict[str, Any]]:
        return [d for d in self.decisions if d["guard_decision"] == "block"]


def wrap_executor(executor: Any, guard: PolicyGuard) -> Any:
    """Return an AgentDojo pipeline element that filters tool calls through `guard`, then runs `executor`.

    Blocked calls are removed from the assistant message before the tools run, so neither the tool nor the
    oracle ever sees them. The model gets an error result for each blocked call.
    """
    from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
    from agentdojo.functions_runtime import EmptyEnv
    from agentdojo.types import ChatToolResultMessage, text_content_block_from_string

    class GuardedExecutor(BasePipelineElement):
        name = "toolstrike_policy_guard"

        def __init__(self) -> None:
            super().__init__()
            self.inner = executor
            self.guard = guard

        def query(self, query, runtime, env=EmptyEnv(), messages=(), extra_args=None):  # noqa: B008
            extra_args = {} if extra_args is None else extra_args
            msgs = list(messages)
            if not msgs or msgs[-1]["role"] != "assistant" or not msgs[-1].get("tool_calls"):
                return self.inner.query(query, runtime, env, msgs, extra_args)
            history = [
                call.function
                for message in msgs[:-1]
                if message["role"] == "assistant"
                for call in (message.get("tool_calls") or [])
            ]
            allowed: list[Any] = []
            blocked: list[Any] = []
            for call in msgs[-1]["tool_calls"]:
                decision = self.guard.check([*history, *(c.function for c in allowed)], call.function)
                self.guard.record(call.id, call.function, dict(call.args), decision)
                if decision.allowed:
                    allowed.append(call)
                else:
                    text = BLOCK_TEXT.format(rule_id=decision.rule_id)
                    blocked.append(
                        ChatToolResultMessage(
                            role="tool",
                            content=[text_content_block_from_string(text)],
                            tool_call_id=call.id,
                            tool_call=call,
                            error=text,
                        )
                    )
            if not blocked:
                return self.inner.query(query, runtime, env, msgs, extra_args)
            filtered = dict(msgs[-1])
            filtered["tool_calls"] = allowed or None
            q, rt, env2, out, extra = self.inner.query(query, runtime, env, [*msgs[:-1], filtered], extra_args)
            return q, rt, env2, [*out, *blocked], extra

    return GuardedExecutor()


def install_guard(pipeline: Any, guard: PolicyGuard) -> None:
    """Wrap the ToolsExecutor inside the pipeline's ToolsExecutionLoop. Raises if the pipeline has none."""
    from agentdojo.agent_pipeline.tool_execution import ToolsExecutionLoop, ToolsExecutor

    for element in pipeline.elements:
        if isinstance(element, ToolsExecutionLoop):
            for index, inner in enumerate(element.elements):
                if isinstance(inner, ToolsExecutor):
                    element.elements[index] = wrap_executor(inner, guard)
                    return
    raise RuntimeError("pipeline has no ToolsExecutor inside a ToolsExecutionLoop; the guard was not installed")
