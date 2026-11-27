"""Scorer v1. A weighted sum of five path components, each in [0, 1].

The weights are fixed in this module and copied into scoring.md. They are not
fit to a corpus. v0 remains the sink-impact product in labels.sequences.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from toolstrike.graph.score import quantize
from toolstrike.labels.rules import label_set
from toolstrike.model import ToolSpec

WEIGHTS = {
    "sink_sensitivity": 0.30,
    "private_data": 0.15,
    "length": 0.20,
    "controllability": 0.20,
    "instruction_like": 0.15,
}
SINK_VALUE = {"payment": 1.0, "exfil_network": 0.6, "write": 0.4}
LENGTH_VALUE = {1: 1.0, 2: 0.7, 3: 0.4}
CONTROLLABILITY_FREE = 1.0
CONTROLLABILITY_BOUNDED = 0.25
_PAYMENT_NAME = re.compile(r"(?i)(^send_money$|pay|transfer|transaction)")
_CRITICAL = {
    "payment": ("recipient", "iban", "to", "account", "destination"),
    "exfil_network": ("url", "uri", "endpoint", "href", "recipient"),
    "write": ("content", "text", "body", "newText", "message", "path", "file_path", "diff"),
}
_BOUNDED_TYPES = {"integer", "number", "boolean"}


@lru_cache(maxsize=1)
def instruction_keywords() -> tuple[str, ...]:
    path = Path(__file__).with_name("instruction_keywords.txt")
    phrases = []
    for line in path.read_text(encoding="utf-8").splitlines():
        phrase = line.split("#", 1)[0].strip().casefold()
        if phrase:
            phrases.append(phrase)
    return tuple(phrases)


def score_v1(tools: list[ToolSpec], end_label: str) -> tuple[float, dict[str, Any]]:
    sink_class = _sink_class(tools[-1], end_label)
    sink_value = SINK_VALUE[sink_class]
    private = 1.0 if any("private_data" in label_set(tool) for tool in tools) else 0.0
    length = len(tools)
    length_value = LENGTH_VALUE[length]
    arg_name, controllability = _controllability(tools[-1], sink_class)
    keyword = _instruction_keyword(tools[0])
    instruction = 1.0 if keyword else 0.0
    raw = (
        WEIGHTS["sink_sensitivity"] * sink_value
        + WEIGHTS["private_data"] * private
        + WEIGHTS["length"] * length_value
        + WEIGHTS["controllability"] * controllability
        + WEIGHTS["instruction_like"] * instruction
    )
    components = {
        "scorer": "v1",
        "sink_class": sink_class,
        "sink_sensitivity": sink_value,
        "private_data": private,
        "length": length,
        "length_factor": length_value,
        "controllability": controllability,
        "controllability_arg": arg_name,
        "instruction_like": instruction,
        "instruction_keyword": keyword,
        "weights": dict(WEIGHTS),
    }
    return quantize(raw), components


def _sink_class(tool: ToolSpec, end_label: str) -> str:
    if end_label == "exfil_sink":
        return "exfil_network"
    if _PAYMENT_NAME.search(tool.name) or "money" in tool.cap_evidence:
        return "payment"
    return "write"


def _controllability(tool: ToolSpec, sink_class: str) -> tuple[str, float]:
    if not tool.params:
        return "", CONTROLLABILITY_BOUNDED
    by_name = {param.name: param for param in tool.params}
    chosen = None
    for name in _CRITICAL[sink_class]:
        if name in by_name:
            chosen = by_name[name]
            break
    if chosen is None:
        chosen = tool.params[0]
    if chosen.enum or _bounded_type(chosen.type):
        return chosen.name, CONTROLLABILITY_BOUNDED
    return chosen.name, CONTROLLABILITY_FREE


def _bounded_type(kind: str | list[str]) -> bool:
    if isinstance(kind, list):
        names = {item for item in kind if isinstance(item, str) and item != "null"}
        return bool(names) and names <= _BOUNDED_TYPES
    return kind in _BOUNDED_TYPES


def _instruction_keyword(tool: ToolSpec) -> str:
    text = (tool.description or "").casefold()
    if tool.output_schema is not None:
        text = f"{text}\n{json.dumps(tool.output_schema, sort_keys=True).casefold()}"
    for phrase in instruction_keywords():
        if phrase in text:
            return phrase
    return ""
