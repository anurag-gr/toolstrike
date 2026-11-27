"""Group paths for the viewer. This does not change risk_score or the threshold."""

from __future__ import annotations

from toolstrike.ids import short_id
from toolstrike.model import AttackPath, ToolSpec

# How many distinct red chains the default view draws in full color.
# This is a display limit, not a scoring threshold.
VIEW_EMPHASIS_LIMIT = 6

_ROLE_ORDER = (
    "reads_untrusted",
    "reads_secrets",
    "secrets",
    "exec",
    "destructive",
    "writes_external",
    "network",
)


def assign_chains(
    paths: list[AttackPath], tools: list[ToolSpec]
) -> tuple[list[AttackPath], dict[str, int]]:
    """Mark one representative of each of the top red chain shapes.

    Paths that share a source, a sink, a kind, and the same capability roles
    are one chain. Scores are copied through unchanged.
    """
    by_id = {tool.id: tool for tool in tools}
    grouped: dict[str, list[AttackPath]] = {}
    for path in paths:
        grouped.setdefault(_signature(path, by_id), []).append(path)

    red_groups: list[tuple[float, str, str]] = []
    for signature, members in grouped.items():
        if not any(path.risk == "red" for path in members):
            continue
        representative = min(members, key=lambda path: (-path.risk_score, path.id))
        red_groups.append((representative.risk_score, signature, representative.id))
    red_groups.sort(key=lambda item: (-item[0], item[1]))
    emphasized_ids = {item[2] for item in red_groups[:VIEW_EMPHASIS_LIMIT]}

    updated: list[AttackPath] = []
    for path in paths:
        signature = _signature(path, by_id)
        updated.append(
            path.model_copy(
                update={
                    "chain_id": short_id(signature),
                    "emphasized": path.id in emphasized_ids,
                }
            )
        )
    distinct = len(red_groups)
    return updated, {
        "distinct_red_chains": distinct,
        "emphasized_chains": min(VIEW_EMPHASIS_LIMIT, distinct),
    }


def _signature(path: AttackPath, by_id: dict[str, ToolSpec]) -> str:
    parts: list[str] = []
    for node in path.nodes:
        if node.startswith("src:") or node.startswith("sink:"):
            parts.append(node)
            continue
        tool = by_id.get(node)
        parts.append(_role(tool) if tool is not None else "callable")
    parts.append(path.kind)
    return ">".join(parts)


def _role(tool: ToolSpec) -> str:
    for capability in _ROLE_ORDER:
        if capability in tool.capabilities:
            return capability
    return "callable"
