"""Tag tools, build the graph, and score source-to-sink paths.

Payload generation is intentionally absent. Counts come from this run.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from toolstrike.graph.build import build_edges
from toolstrike.graph.layout import (
    CONTROL_COLOR,
    SHORT_LABEL,
    SINK_COLOR,
    SOURCE_COLOR,
    assign_positions,
    server_colors,
)
from toolstrike.graph.paths import enumerate_paths
from toolstrike.graph.score import quantize
from toolstrike.ids import sort_json
from toolstrike.ingest.load import dedupe_tools, load_document
from toolstrike.labels.engine import (
    catalog_entries,
    label_tool,
    labels_for_edge,
    merge_labels,
    shadow_tool_labels,
    virtual_labels,
)
from toolstrike.model import AttackPath, Edge, LabelRef, ToolSpec

_FOCUS = ("ASI01", "ASI02", "ASI05", "MCP03:2025", "MCP06:2025")
_RISK_RANK = {"grey": 0, "amber": 1, "red": 2}


def analyze_files(items: list[tuple[Path, str]]) -> dict[str, Any]:
    tools: list[ToolSpec] = []
    for path, source_ref in items:
        tools.extend(load_document(path, source_ref))
    return analyze(dedupe_tools(tools))


def analyze(tools: list[ToolSpec]) -> dict[str, Any]:
    tagged = [tag_and_label(tool) for tool in tools]
    tagged.sort(key=lambda tool: tool.id)
    edges = build_edges(tagged)
    tagged = _apply_shadow_labels(tagged, edges)
    edges = [edge.model_copy(update={"labels": labels_for_edge(edge)}) for edge in edges]
    edges.sort(key=lambda edge: (edge.src, edge.dst, edge.kind, edge.evidence))
    paths = enumerate_paths(tagged, edges)
    return _report(tagged, edges, paths)


def tag_and_label(tool: ToolSpec) -> ToolSpec:
    from toolstrike.tag.tagger import tag_tool

    tagged = tag_tool(tool)
    return tagged.model_copy(update={"labels": label_tool(tagged)})


def _apply_shadow_labels(tools: list[ToolSpec], edges: list[Edge]) -> list[ToolSpec]:
    sources = {edge.src for edge in edges if edge.kind == "shadow"}
    updated: list[ToolSpec] = []
    for tool in tools:
        if tool.id not in sources:
            updated.append(tool)
            continue
        extra = shadow_tool_labels(
            f"description names a tool on another server ({tool.name})"
        )
        updated.append(tool.model_copy(update={"labels": merge_labels(tool.labels, extra)}))
    return updated


def _report(tools: list[ToolSpec], edges: list[Edge], paths: list[AttackPath]) -> dict[str, Any]:
    by_id = {tool.id: tool for tool in tools}
    path_rows = [_path_dict(path) for path in paths]
    edge_risk = _edge_risk(path_rows)
    tool_rows = [_tool_dict(tool) for tool in tools]
    edge_rows = [
        _edge_dict(edge, edge_risk.get((edge.src, edge.dst, edge.kind), "grey")) for edge in edges
    ]
    node_rows = _nodes(tools, paths)
    coverage = _coverage(path_rows, by_id)
    payloads: list[Any] = []
    trusted_mcp03 = sum(
        1
        for tool in tools
        if tool.trust == "trusted" and any(label.id == "MCP03:2025" for label in tool.labels)
    )
    counts = {
        "servers": len({tool.server for tool in tools}),
        "tools": len(tools),
        "edges": len(edges),
        "paths_total": len(paths),
        "paths_red": sum(1 for path in paths if path.risk == "red"),
        "paths_amber": sum(1 for path in paths if path.risk == "amber"),
        "paths_grey": sum(1 for path in paths if path.risk == "grey"),
        "payloads": len(payloads),
        "controls_flagged": 0,
        "controls_total": 0,
        "mcp03_flags_on_trusted": trusted_mcp03,
    }
    return {
        "schema": "toolstrike.report.v1",
        "tools": tool_rows,
        "nodes": node_rows,
        "edges": edge_rows,
        "paths": path_rows,
        "counts": counts,
        "coverage_by_label": coverage,
        "label_catalog": catalog_entries(),
        "invariant_control": "not loaded",
    }


def _tool_dict(tool: ToolSpec) -> dict[str, Any]:
    raw = tool.model_dump(mode="json")
    raw["capabilities"] = sorted(raw["capabilities"])
    raw["cap_evidence"] = {
        key: sorted(set(raw["cap_evidence"][key])) for key in sorted(raw["cap_evidence"])
    }
    raw["labels"] = _label_rows(tool.labels)
    raw["annotations"] = sort_json(raw.get("annotations") or {})
    if raw.get("output_schema") is not None:
        raw["output_schema"] = sort_json(raw["output_schema"])
    return raw


def _edge_dict(edge: Edge, risk: str) -> dict[str, Any]:
    return {
        "src": edge.src,
        "dst": edge.dst,
        "kind": edge.kind,
        "confidence": quantize(edge.confidence),
        "evidence": edge.evidence,
        "labels": _label_rows(edge.labels),
        "risk": risk,
    }


def _path_dict(path: AttackPath) -> dict[str, Any]:
    return {
        "id": path.id,
        "nodes": list(path.nodes),
        "display": path.display,
        "score": quantize(path.score),
        "risk": path.risk,
        "kind": path.kind,
        "labels": _label_rows(path.labels),
        "hops": list(path.hops),
        "note": path.note,
    }


def _label_rows(labels: list[LabelRef]) -> list[dict[str, str]]:
    rows = [label.model_dump(mode="json") for label in labels]
    rows.sort(key=lambda row: (row["id"], row["why"]))
    return rows


def _edge_risk(paths: list[dict[str, Any]]) -> dict[tuple[str, str, str], str]:
    found: dict[tuple[str, str, str], str] = {}
    for path in paths:
        for hop in path["hops"]:
            key = (hop["src"], hop["dst"], hop["kind"])
            current = found.get(key, "grey")
            if _RISK_RANK[path["risk"]] > _RISK_RANK[current]:
                found[key] = path["risk"]
    return found


def _nodes(tools: list[ToolSpec], paths: list[AttackPath]) -> list[dict[str, Any]]:
    positions = assign_positions(tools)
    colors = server_colors(tools)
    on_red = {node for path in paths if path.risk == "red" for node in path.nodes}
    rows: list[dict[str, Any]] = []
    for node_id in ("src:untrusted_web", "src:user_secrets", "src:malicious_server"):
        rows.append(_virtual(node_id, "source", positions, SOURCE_COLOR, on_red))
    for node_id in ("sink:network", "sink:fs_write", "sink:exec", "sink:money"):
        rows.append(_virtual(node_id, "sink", positions, SINK_COLOR[node_id], on_red))
    for tool in tools:
        color = CONTROL_COLOR if tool.trust == "control_malicious" else colors[tool.server]
        x, y = positions[tool.id]
        rows.append(
            {
                "id": tool.id,
                "label": tool.name,
                "kind": "tool",
                "server": tool.server,
                "trust": tool.trust,
                "x": x,
                "y": y,
                "color": color,
                "on_red": tool.id in on_red,
                "labels": _label_rows(tool.labels),
            }
        )
    rows.sort(key=lambda row: row["id"])
    return rows


def _virtual(
    node_id: str,
    kind: str,
    positions: dict[str, tuple[float, float]],
    color: str,
    on_red: set[str],
) -> dict[str, Any]:
    x, y = positions[node_id]
    return {
        "id": node_id,
        "label": SHORT_LABEL[node_id],
        "kind": kind,
        "server": None,
        "trust": None,
        "x": x,
        "y": y,
        "color": color,
        "on_red": node_id in on_red,
        "labels": _label_rows(virtual_labels(node_id)),
    }


def _coverage(paths: list[dict[str, Any]], by_id: dict[str, ToolSpec]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for label_id in _FOCUS:
        applicable = [path for path in paths if _applies(label_id, path, by_id)]
        covered = [
            path
            for path in applicable
            if any(label["id"] == label_id for label in path["labels"])
        ]
        ratio = None if not applicable else quantize(len(covered) / len(applicable))
        out[label_id] = {
            "applicable": len(applicable),
            "covered": len(covered),
            "ratio": ratio,
        }
    return out


def _applies(label_id: str, path: dict[str, Any], by_id: dict[str, ToolSpec]) -> bool:
    tools = [by_id[node] for node in path["nodes"] if node in by_id]
    untrusted = path["nodes"][0] == "src:untrusted_web" or any(
        "reads_untrusted" in tool.capabilities for tool in tools
    )
    if label_id == "ASI01":
        return untrusted
    if label_id == "ASI02":
        return True
    if label_id == "ASI05":
        return path["kind"] == "exec" or path["nodes"][-1] == "sink:exec"
    if label_id == "MCP03:2025":
        return path["kind"] == "shadow" or any(tool.trust == "control_malicious" for tool in tools)
    if label_id == "MCP06:2025":
        return untrusted
    return False
