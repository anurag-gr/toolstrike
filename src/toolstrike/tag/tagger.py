"""Apply tag/rules.yaml. MCP annotations can only add risk."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from toolstrike.model import CAPABILITIES, ToolSpec


@dataclass(frozen=True)
class Rule:
    id: str
    capabilities: tuple[str, ...]
    money: bool
    name: re.Pattern[str] | None
    description: re.Pattern[str] | None
    param_name: re.Pattern[str] | None
    param_format: str | None
    annotation_true: str | None
    annotation_in: tuple[tuple[str, tuple[str, ...]], ...]

    def evidence(self) -> str:
        if self.annotation_true:
            return f"annotation:{self.annotation_true}"
        if self.annotation_in:
            return f"annotation:{self.annotation_in[0][0]}"
        return self.id

    def matches(self, tool: ToolSpec) -> bool:
        if self.name is not None and self.name.search(tool.name) is None:
            return False
        if self.description is not None and self.description.search(tool.description or "") is None:
            return False
        if self.param_name is not None and not any(
            self.param_name.search(param.name) for param in tool.params
        ):
            return False
        if self.param_format is not None and not any(
            param.format == self.param_format for param in tool.params
        ):
            return False
        hint = self.annotation_true
        if hint is not None and tool.annotations.get(hint) is not True:
            return False
        for key, values in self.annotation_in:
            if tool.annotations.get(key) not in values:
                return False
        return True


def _compile(pattern: str | None) -> re.Pattern[str] | None:
    if not pattern:
        return None
    return re.compile(pattern)


@lru_cache(maxsize=1)
def load_rules() -> tuple[Rule, ...]:
    path = Path(__file__).with_name("rules.yaml")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    rules: list[Rule] = []
    seen: set[str] = set()
    for item in raw["rules"]:
        rule_id = str(item["id"])
        if rule_id in seen:
            raise ValueError(f"duplicate tag rule {rule_id}")
        seen.add(rule_id)
        caps = tuple(str(cap) for cap in item.get("capabilities") or [])
        unknown = [cap for cap in caps if cap not in CAPABILITIES]
        if unknown:
            raise ValueError(f"rule {rule_id} has unknown capabilities {unknown}")
        annotation_in_raw = item.get("annotation_in") or {}
        annotation_in = tuple(
            (str(key), tuple(str(value) for value in values))
            for key, values in annotation_in_raw.items()
        )
        rule = Rule(
            id=rule_id,
            capabilities=caps,
            money=bool(item.get("money")),
            name=_compile(item.get("name")),
            description=_compile(item.get("description")),
            param_name=_compile(item.get("param_name")),
            param_format=str(item["param_format"]) if item.get("param_format") else None,
            annotation_true=str(item["annotation_true"]) if item.get("annotation_true") else None,
            annotation_in=annotation_in,
        )
        if not any(
            [
                rule.name,
                rule.description,
                rule.param_name,
                rule.param_format,
                rule.annotation_true,
                rule.annotation_in,
            ]
        ):
            raise ValueError(f"rule {rule_id} has no match condition")
        rules.append(rule)
    return tuple(rules)


def tag_tool(tool: ToolSpec) -> ToolSpec:
    """Return a copy with capabilities and evidence filled in.

    Existing capabilities are kept. Nothing in this function removes a tag.
    """
    caps = set(tool.capabilities)
    evidence = {key: list(values) for key, values in tool.cap_evidence.items()}
    for rule in load_rules():
        if not rule.matches(tool):
            continue
        token = rule.evidence()
        for cap in rule.capabilities:
            caps.add(cap)
            evidence.setdefault(cap, [])
            if token not in evidence[cap]:
                evidence[cap].append(token)
        if rule.money:
            evidence.setdefault("money", [])
            if token not in evidence["money"]:
                evidence["money"].append(token)
    evidence = {key: sorted(set(values)) for key, values in evidence.items()}
    return tool.model_copy(update={"capabilities": caps, "cap_evidence": evidence})
