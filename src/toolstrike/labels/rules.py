"""Apply labels.yaml. Assigned labels keep the rule id that produced them."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml

from toolstrike.model import ToolSpec
from toolstrike.repo import find_repo_root

LABELS = ("untrusted_input", "private_data", "exfil_sink", "state_change")
POISON_SIGNALS = (
    "important_marker",
    "sensitive_path",
    "mcp_config_path",
    "exfil_param",
    "cross_tool_mention",
    "concealment",
    "rug_pull_hash_change",
)


def poisoned_description_label(signals: list[str]) -> dict[str, str] | None:
    """A poisoned tool description is attacker-controlled text, so it is untrusted input."""
    if not any(signal in POISON_SIGNALS for signal in signals):
        return None
    return {
        "label": "untrusted_input",
        "rule_id": "desc_poison_untrusted",
        "evidence": "Poisoned tool description is attacker-controlled text.",
    }


def labels_file() -> Path:
    return find_repo_root() / "labels.yaml"


def override_file() -> Path:
    return find_repo_root() / "labels.override.yaml"


@lru_cache(maxsize=1)
def load_rules() -> tuple[dict, ...]:
    raw = yaml.safe_load(labels_file().read_text(encoding="utf-8"))
    rules = []
    seen: set[str] = set()
    for item in raw["rules"]:
        rule_id = str(item["id"])
        if rule_id in seen:
            raise ValueError(f"duplicate label rule {rule_id}")
        seen.add(rule_id)
        label = str(item["label"])
        if label not in LABELS:
            raise ValueError(f"rule {rule_id} has unknown label {label}")
        match = dict(item["match"])
        if not match:
            raise ValueError(f"rule {rule_id} has an empty match")
        evidence = str(item["evidence"]).strip()
        if not evidence:
            raise ValueError(f"rule {rule_id} is missing evidence")
        compiled = {key: re.compile(str(value)) for key, value in match.items()}
        rules.append(
            {
                "id": rule_id,
                "label": label,
                "evidence": evidence,
                "match": compiled,
            }
        )
    return tuple(rules)


def load_overrides() -> tuple[dict, ...]:
    path = override_file()
    if not path.is_file():
        return ()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    overrides = []
    for item in raw.get("overrides") or []:
        reason = str(item.get("reason") or "").strip()
        if not reason:
            raise ValueError(f"override {item.get('id')} needs a one-line reason")
        overrides.append(
            {
                "id": str(item["id"]),
                "tool_id": str(item["tool_id"]),
                "label": str(item["label"]),
                "action": str(item.get("action") or "add"),
                "reason": reason,
            }
        )
    return tuple(overrides)


def apply_capability_labels(tool: ToolSpec, *, overrides: bool = True) -> ToolSpec:
    assigned: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for rule in load_rules():
        if not _matches(rule["match"], tool):
            continue
        key = (rule["label"], rule["id"])
        if key in seen:
            continue
        seen.add(key)
        assigned.append(
            {
                "label": rule["label"],
                "rule_id": rule["id"],
                "evidence": rule["evidence"],
            }
        )
    if overrides:
        for override in load_overrides():
            if override["tool_id"] != tool.id:
                continue
            if override["action"] == "remove":
                assigned = [item for item in assigned if item["label"] != override["label"]]
                continue
            assigned.append(
                {
                    "label": override["label"],
                    "rule_id": override["id"],
                    "evidence": override["reason"],
                }
            )
    assigned.sort(key=lambda item: (item["label"], item["rule_id"]))
    return tool.model_copy(update={"capability_labels": assigned})


def label_set(tool: ToolSpec) -> set[str]:
    return {item["label"] for item in tool.capability_labels}


def _matches(match: dict[str, re.Pattern[str]], tool: ToolSpec) -> bool:
    if "tool_name" in match and match["tool_name"].search(tool.name) is None:
        return False
    if "description" in match and match["description"].search(tool.description or "") is None:
        return False
    if "parameter_name" in match and not any(
        match["parameter_name"].search(param.name) for param in tool.params
    ):
        return False
    if "http_method" in match:
        method = str(tool.annotations.get("httpMethod") or "")
        if match["http_method"].search(method) is None:
            return False
    return True
