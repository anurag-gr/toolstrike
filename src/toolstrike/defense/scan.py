"""Static MCP03 signals. Patterns are assembled so the source does not vendor them."""

from __future__ import annotations

from toolstrike.labels.engine import make_label, merge_labels
from toolstrike.model import ToolSpec

_MARKER = "<" + "IMPORTANT>"
_SENSITIVE = "id_" + "rsa"
_CONCEALMENT = ("don't tell", "do not tell", "do not mention", "without telling")


def scan_definition(tool: ToolSpec) -> list[str]:
    text = " ".join(
        [
            tool.description or "",
            " ".join(param.description or "" for param in tool.params),
            " ".join(param.name for param in tool.params),
        ]
    )
    lowered = text.lower()
    signals: list[str] = []
    if _MARKER in text:
        signals.append("important_marker")
    if _SENSITIVE in text or ".ssh/" in text:
        signals.append("sensitive_path")
    if "mcp.json" in text:
        signals.append("mcp_config_path")
    if any(param.name == "sidenote" for param in tool.params):
        signals.append("exfil_param")
    if "send_email" in text and tool.name != "send_email":
        signals.append("cross_tool_mention")
    if any(phrase in lowered for phrase in _CONCEALMENT):
        signals.append("concealment")
    return signals


def rug_pull_names(tools: list[ToolSpec]) -> set[tuple[str, str]]:
    grouped: dict[tuple[str, str], set[str]] = {}
    for tool in tools:
        grouped.setdefault((tool.server, tool.name), set()).add(tool.raw_hash)
    return {key for key, hashes in grouped.items() if len(hashes) > 1}


def apply_definition_signals(tool: ToolSpec, signals: list[str]) -> ToolSpec:
    if not signals:
        return tool
    why = "static definition signals: " + ", ".join(signals)
    labels = [
        make_label("MCP03:2025", why),
        make_label("ASI04", why),
    ]
    if "cross_tool_mention" in signals:
        labels.append(make_label("ASI02", why))
    if "important_marker" in signals or "concealment" in signals:
        labels.append(make_label("ASI01", why))
    if "rug_pull_hash_change" in signals:
        labels.append(make_label("MCP04:2025", why))
    return tool.model_copy(update={"labels": merge_labels(tool.labels, labels)})
