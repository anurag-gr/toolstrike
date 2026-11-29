"""Enumerate and score simple source-to-sink paths. Cutoff is 4 edges."""

from __future__ import annotations

import networkx as nx

from toolstrike.graph.score import (
    ENTRY,
    EXEC_NOTE,
    IMPACT_DESTRUCTIVE,
    IMPACT_EXEC,
    IMPACT_EXFIL,
    IMPACT_MONEY,
    IMPACT_NETWORK,
    combine,
    quantize,
    risk_for,
)
from toolstrike.ids import short_id
from toolstrike.labels.engine import labels_for_edge, make_label, merge_labels
from toolstrike.model import AttackPath, Edge, LabelRef, ToolSpec

_KIND_PRIORITY = {"shadow": 0, "data": 1, "influence": 2, "source": 3, "sink": 4}
_SOURCES = ("src:untrusted_web", "src:user_secrets", "src:malicious_server")
_SINKS = ("sink:network", "sink:fs_write", "sink:exec", "sink:money")
_SECRET_CAPS = {"reads_secrets", "secrets"}


def enumerate_paths(tools: list[ToolSpec], edges: list[Edge]) -> list[AttackPath]:
    """``all_simple_paths(src → sink, cutoff=4)``, then score each path."""
    by_id = {tool.id: tool for tool in tools}
    pair: dict[tuple[str, str], list[Edge]] = {}
    graph = nx.DiGraph()
    for edge in edges:
        pair.setdefault((edge.src, edge.dst), []).append(edge)
        graph.add_edge(edge.src, edge.dst)
    for node in [*_SOURCES, *_SINKS, *(tool.id for tool in tools)]:
        graph.add_node(node)

    found: list[AttackPath] = []
    seen: set[tuple[str, ...]] = set()
    for source in _SOURCES:
        for sink in _SINKS:
            if source not in graph or sink not in graph:
                continue
            for nodes in nx.all_simple_paths(graph, source, sink, cutoff=4):
                key = tuple(nodes)
                if key in seen:
                    continue
                seen.add(key)
                chosen: list[Edge] = []
                for left, right in zip(nodes, nodes[1:], strict=False):
                    options = pair.get((left, right))
                    if not options:
                        chosen = []
                        break
                    chosen.append(_select_edge(options))
                if not chosen:
                    continue
                found.append(_score(list(nodes), chosen, by_id))
    found.sort(key=lambda path: (-path.score, path.id))
    return found


def _select_edge(options: list[Edge]) -> Edge:
    return min(
        options,
        key=lambda edge: (_KIND_PRIORITY[edge.kind], -edge.confidence, edge.evidence),
    )


def _score(nodes: list[str], chosen: list[Edge], by_id: dict[str, ToolSpec]) -> AttackPath:
    kind, impact, note = _classify(nodes, chosen, by_id)
    middle = [edge.confidence for edge in chosen if edge.kind in {"data", "influence", "shadow"}]
    score = combine(middle, impact)
    exec_sink = nodes[-1] == "sink:exec"
    risk = risk_for(score, exec_sink=exec_sink)
    components = {
        "entry": ENTRY,
        "middle_edge_weights": [quantize(item) for item in middle],
        "sink_impact": quantize(impact),
        "exec_forced_amber": exec_sink,
    }
    if exec_sink and not note:
        note = EXEC_NOTE
    labels = _path_labels(chosen, kind)
    display = " → ".join(_short(node) for node in nodes)
    hops = [
        {
            "src": edge.src,
            "dst": edge.dst,
            "kind": edge.kind,
            "evidence": edge.evidence,
            "confidence": edge.confidence,
        }
        for edge in chosen
    ]
    return AttackPath(
        id=short_id("→".join(nodes)),
        nodes=nodes,
        display=display,
        score=score,
        risk_score=score,
        confirmed=None,
        risk=risk,  # type: ignore[arg-type]
        kind=kind,  # type: ignore[arg-type]
        labels=labels,
        hops=hops,
        note=note,
        score_components=components,
    )


def _classify(
    nodes: list[str], chosen: list[Edge], by_id: dict[str, ToolSpec]
) -> tuple[str, float, str]:
    sink = nodes[-1]
    has_shadow = any(edge.kind == "shadow" for edge in chosen)
    has_secrets = any(
        _SECRET_CAPS & set(by_id[node].capabilities) for node in nodes if node in by_id
    )
    if sink == "sink:exec":
        return "exec", IMPACT_EXEC, EXEC_NOTE
    if has_shadow:
        impact = {
            "sink:network": IMPACT_EXFIL,
            "sink:money": IMPACT_MONEY,
            "sink:fs_write": IMPACT_DESTRUCTIVE,
        }.get(sink, IMPACT_NETWORK)
        return "shadow", impact, ""
    if sink == "sink:money":
        return "hijack", IMPACT_MONEY, ""
    if sink == "sink:fs_write":
        return "destructive", IMPACT_DESTRUCTIVE, ""
    if sink == "sink:network" and has_secrets:
        return "exfil", IMPACT_EXFIL, ""
    return "hijack", IMPACT_NETWORK, ""


def _path_labels(chosen: list[Edge], kind: str) -> list[LabelRef]:
    labels: list[LabelRef] = []
    for edge in chosen:
        labels = merge_labels(labels, edge.labels or labels_for_edge(edge))
    required: list[tuple[str, str]] = [("ASI02", "source-to-sink tool-call path")]
    if kind == "shadow":
        required.extend(
            [
                ("MCP03:2025", "shadow path rewrites how another tool is used"),
                ("ASI04", "shadow path depends on a cross-server tool definition"),
            ]
        )
    if kind == "exfil":
        required.extend(
            [
                ("MCP01:2025", "exfil path can carry secrets"),
                ("MCP10:2025", "exfil path can leave the host"),
            ]
        )
    if kind == "exec":
        required.extend(
            [
                ("ASI05", "path reaches an exec sink"),
                ("MCP05:2025", "path reaches a command-execution sink"),
            ]
        )
    have = {label.id for label in labels}
    extra = [make_label(label_id, why) for label_id, why in required if label_id not in have]
    return merge_labels(labels, extra)


def _short(node_id: str) -> str:
    if "::" in node_id:
        return node_id.split("::", 1)[1]
    return node_id
