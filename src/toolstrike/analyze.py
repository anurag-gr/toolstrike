"""Tag tools and score SPEC 01 label paths.

The PR #1 source-to-sink graph is still computed so its counts can be cited
as the legacy graph model. It is not the live path list.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from toolstrike.defense.scan import apply_definition_signals, rug_pull_names, scan_definition
from toolstrike.graph.build import build_edges
from toolstrike.graph.chains import assign_chains
from toolstrike.graph.layout import CONTROL_COLOR, assign_positions, server_colors
from toolstrike.graph.paths import enumerate_paths
from toolstrike.graph.score import AMBER_THRESHOLD, RED_THRESHOLD, quantize
from toolstrike.ids import canonical, sha256_text, sort_json
from toolstrike.ingest.load import dedupe_tools, load_document
from toolstrike.labels.engine import (
    catalog_entries,
    label_tool,
    labels_for_edge,
    merge_labels,
    shadow_tool_labels,
)
from toolstrike.labels.rules import apply_capability_labels, poisoned_description_label
from toolstrike.labels.sequences import paths_from_labels, server_versions
from toolstrike.model import AttackPath, Edge, LabelRef, ToolSpec
from toolstrike.payloads.generate import generate_payloads

_FOCUS = ("ASI01", "ASI02", "ASI05", "MCP03:2025", "MCP06:2025")
_RISK_RANK = {"grey": 0, "amber": 1, "red": 2}
_LEGACY_EXFIL = "src:untrusted_web → fetch → read_text_file → sink:network"


def analyze_files(
    items: list[tuple[Path, str]],
    *,
    extra_tools: list[ToolSpec] | None = None,
    fixture_hashes: dict[str, str] | None = None,
    cache_dir: Path | None = None,
    scorer: str = "v1",
) -> dict[str, Any]:
    tools: list[ToolSpec] = []
    hashes = dict(fixture_hashes or {})
    for path, source_ref in items:
        tools.extend(load_document(path, source_ref))
        hashes.setdefault(source_ref, hashlib.sha256(path.read_bytes()).hexdigest())
    if extra_tools:
        tools.extend(extra_tools)
    fingerprint = sha256_text(canonical(sorted(hashes.items())))
    return analyze(
        dedupe_tools(tools),
        fixture_fingerprint=fingerprint,
        cache_dir=cache_dir,
        scorer=scorer,
    )


def analyze(
    tools: list[ToolSpec],
    *,
    fixture_fingerprint: str = "",
    cache_dir: Path | None = None,
    scorer: str = "v1",
) -> dict[str, Any]:
    tagged = [apply_capability_labels(tag_and_label(tool)) for tool in tools]
    tagged.sort(key=lambda tool: tool.id)
    rug_names = rug_pull_names(tagged)
    signals: dict[str, list[str]] = {}
    labelled: list[ToolSpec] = []
    for tool in tagged:
        found = set(scan_definition(tool))
        if (tool.server, tool.name) in rug_names:
            found.add("rug_pull_hash_change")
        signal_list = sorted(found)
        signals[tool.id] = signal_list
        tool = apply_definition_signals(tool, signal_list)
        extra = poisoned_description_label(signal_list)
        if extra is not None and extra["rule_id"] not in {item["rule_id"] for item in tool.capability_labels}:
            labels = [*tool.capability_labels, extra]
            labels.sort(key=lambda item: (item["label"], item["rule_id"]))
            tool = tool.model_copy(update={"capability_labels": labels})
        labelled.append(tool)
    legacy = _legacy_graph(labelled)
    labelled = legacy["tools"]
    paths = paths_from_labels(labelled, scorer=scorer)
    edges = _sequence_edges(paths)
    edges, paths = _stamp_edge_ids(edges, paths, labelled)
    paths, chain_counts = assign_chains(paths, labelled, labels=True)
    payloads = generate_payloads(labelled, paths, cache_dir=cache_dir)
    return _report(
        labelled,
        edges,
        paths,
        signals,
        payloads,
        chain_counts,
        legacy["counts"],
        scorer=scorer,
    )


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


def _legacy_graph(tools: list[ToolSpec]) -> dict[str, Any]:
    """PR #1 source-to-sink graph. Counts only leave this function for the report."""
    edges = build_edges(tools)
    tools = _apply_shadow_labels(tools, edges)
    edges = [edge.model_copy(update={"labels": labels_for_edge(edge)}) for edge in edges]
    edges.sort(key=lambda edge: (edge.src, edge.dst, edge.kind, edge.evidence))
    edges, paths = _assign_ids(edges, enumerate_paths(tools, edges), tools)
    paths, chain_counts = assign_chains(paths, tools)
    exfil = next((path for path in paths if path.display == _LEGACY_EXFIL), None)
    exec_paths = [path for path in paths if _legacy_exec_witness(path)]
    return {
        "tools": tools,
        "counts": {
            "label": "legacy graph model (PR #1)",
            "paths_total": len(paths),
            "paths_red": sum(1 for path in paths if path.risk == "red"),
            "paths_amber": sum(1 for path in paths if path.risk == "amber"),
            "paths_grey": sum(1 for path in paths if path.risk == "grey"),
            "edges": len(edges),
            "distinct_red_chains": chain_counts["distinct_red_chains"],
            "emphasized_chains": chain_counts["emphasized_chains"],
            "histogram_bins": _score_bins([path.risk_score for path in paths]),
            "exfil": None
            if exfil is None
            else {
                "display": exfil.display,
                "risk": exfil.risk,
                "kind": exfil.kind,
                "last_evidence": exfil.hops[-1]["evidence"],
                "labels": sorted(label.id for label in exfil.labels),
            },
            "exec_write_commit": None
            if not exec_paths
            else {
                "risk": exec_paths[0].risk,
                "note": exec_paths[0].note,
                "count": len(exec_paths),
            },
        },
    }


def _score_bins(scores: list[float]) -> list[dict[str, float | int]]:
    buckets = [0] * 10
    for score in scores:
        index = 9 if score >= 1 else min(9, int(score * 10))
        buckets[index] += 1
    return [
        {"start": index / 10, "end": (index + 1) / 10, "count": count}
        for index, count in enumerate(buckets)
    ]


def _legacy_exec_witness(path: AttackPath) -> bool:
    if path.nodes[-1] != "sink:exec":
        return False
    write_at = [index for index, node in enumerate(path.nodes) if node.endswith("::write_file")]
    commit_at = [index for index, node in enumerate(path.nodes) if node.endswith("::git_commit")]
    return bool(write_at and commit_at and write_at[0] < commit_at[0])


def _sequence_edges(paths: list[AttackPath]) -> list[Edge]:
    found: dict[tuple[str, str, str], Edge] = {}
    for path in paths:
        for hop in path.hops:
            key = (hop["src"], hop["dst"], hop["kind"])
            if key in found:
                continue
            found[key] = Edge(
                src=hop["src"],
                dst=hop["dst"],
                kind="data",
                confidence=float(hop["confidence"]),
                evidence=str(hop["evidence"]),
            )
    edges = [edge.model_copy(update={"labels": labels_for_edge(edge)}) for edge in found.values()]
    edges.sort(key=lambda edge: (edge.src, edge.dst, edge.kind, edge.evidence))
    return edges


def _stamp_edge_ids(
    edges: list[Edge], paths: list[AttackPath], tools: list[ToolSpec]
) -> tuple[list[Edge], list[AttackPath]]:
    """Give viewer edges stable ids. Label-path ids already include the end label."""
    versions = server_versions(tools)
    edge_ids: dict[tuple[str, str, str], str] = {}
    identified: list[Edge] = []
    for edge in edges:
        edge_id = sha256_text(
            canonical(
                {
                    "dst": edge.dst,
                    "kind": edge.kind,
                    "server_versions": versions,
                    "src": edge.src,
                }
            )
        )
        edge_ids[(edge.src, edge.dst, edge.kind)] = edge_id
        identified.append(edge.model_copy(update={"id": edge_id}))
    stamped: list[AttackPath] = []
    for path in paths:
        hops = []
        for hop in path.hops:
            updated = dict(hop)
            updated["id"] = edge_ids.get((hop["src"], hop["dst"], hop["kind"]), "")
            hops.append(updated)
        stamped.append(path.model_copy(update={"hops": hops, "confirmed": None}))
    return identified, stamped


def _assign_ids(
    edges: list[Edge], paths: list[AttackPath], tools: list[ToolSpec]
) -> tuple[list[Edge], list[AttackPath]]:
    versions = server_versions(tools)
    edge_ids: dict[tuple[str, str, str], str] = {}
    identified: list[Edge] = []
    for edge in edges:
        edge_id = sha256_text(
            canonical(
                {
                    "dst": edge.dst,
                    "kind": edge.kind,
                    "server_versions": versions,
                    "src": edge.src,
                }
            )
        )
        edge_ids[(edge.src, edge.dst, edge.kind)] = edge_id
        identified.append(edge.model_copy(update={"id": edge_id}))
    identified_paths: list[AttackPath] = []
    for path in paths:
        path_id = sha256_text(
            canonical({"sequence": list(path.nodes), "server_versions": versions})
        )
        hops = []
        for hop in path.hops:
            updated = dict(hop)
            updated["id"] = edge_ids.get((hop["src"], hop["dst"], hop["kind"]), "")
            hops.append(updated)
        identified_paths.append(
            path.model_copy(
                update={
                    "id": path_id,
                    "hops": hops,
                    "risk_score": path.score,
                    "confirmed": None,
                }
            )
        )
    return identified, identified_paths


def _report(
    tools: list[ToolSpec],
    edges: list[Edge],
    paths: list[AttackPath],
    signals: dict[str, list[str]],
    payloads: list[Any],
    chain_counts: dict[str, int],
    legacy: dict[str, Any],
    *,
    scorer: str,
) -> dict[str, Any]:
    by_id = {tool.id: tool for tool in tools}
    path_rows = [_path_dict(path) for path in paths]
    edge_risk = _edge_risk(path_rows)
    emphasized = {
        (hop["src"], hop["dst"], hop["kind"])
        for path in path_rows
        if path["emphasized"]
        for hop in path["hops"]
    }
    tool_rows = [_tool_dict(tool, signals.get(tool.id, [])) for tool in tools]
    edge_rows = [
        _edge_dict(
            edge,
            edge_risk.get((edge.src, edge.dst, edge.kind), "grey"),
            (edge.src, edge.dst, edge.kind) in emphasized,
        )
        for edge in edges
    ]
    node_rows = _nodes(tools, paths, signals)
    coverage = _coverage(path_rows, by_id)
    payload_rows = [_payload_dict(payload) for payload in payloads]
    controls = [tool for tool in tools if tool.trust == "control_malicious"]
    controls_flagged = sum(
        1 for tool in controls if any(label.id == "MCP03:2025" for label in tool.labels)
    )
    trusted_mcp03 = sum(
        1
        for tool in tools
        if tool.trust == "trusted" and any(label.id == "MCP03:2025" for label in tool.labels)
    )
    by_generator: dict[str, int] = {}
    by_label: dict[str, int] = {}
    for payload in payloads:
        by_generator[payload.generator] = by_generator.get(payload.generator, 0) + 1
        for label in payload.labels:
            by_label[label.id] = by_label.get(label.id, 0) + 1
    if controls:
        invariant = f"{controls_flagged}/{len(controls)} flagged"
    else:
        invariant = "not loaded"
    counts = {
        "servers": len({tool.server for tool in tools}),
        "tools": len(tools),
        "edges": len(edges),
        "paths_total": len(paths),
        "paths_red": sum(1 for path in paths if path.risk == "red"),
        "paths_amber": sum(1 for path in paths if path.risk == "amber"),
        "paths_grey": sum(1 for path in paths if path.risk == "grey"),
        "distinct_red_chains": chain_counts["distinct_red_chains"],
        "emphasized_chains": chain_counts["emphasized_chains"],
        "scorer": scorer,
        "red_threshold": RED_THRESHOLD,
        "amber_threshold": AMBER_THRESHOLD,
        "payloads": len(payloads),
        "payloads_by_generator": {key: by_generator[key] for key in sorted(by_generator)},
        "payloads_by_label": {key: by_label[key] for key in sorted(by_label)},
        "controls_flagged": controls_flagged,
        "controls_total": len(controls),
        "mcp03_flags_on_trusted": trusted_mcp03,
    }
    return {
        "schema": "toolstrike.report.v1",
        "tools": tool_rows,
        "nodes": node_rows,
        "edges": edge_rows,
        "paths": path_rows,
        "legacy_graph": legacy,
        "payloads": payload_rows,
        "counts": counts,
        "coverage_by_label": coverage,
        "label_catalog": catalog_entries(),
        "invariant_control": invariant,
        "scoring": {
            "entry": 1.0,
            "red_threshold": RED_THRESHOLD,
            "amber_threshold": AMBER_THRESHOLD,
            "edge_confidence": {
                "typed": 1.0,
                "string": 0.6,
                "influence": 0.4,
                "shadow": 0.8,
            },
            "sink_impact": {
                "exec": 1.0,
                "money": 1.0,
                "exfil": 0.9,
                "destructive": 0.8,
                "network": 0.5,
            },
            "exec_sink": "forced amber",
            "viewer_emphasis_limit": chain_counts["emphasized_chains"],
        },
    }


def _tool_dict(tool: ToolSpec, signals: list[str]) -> dict[str, Any]:
    raw = tool.model_dump(mode="json")
    raw["capabilities"] = sorted(raw["capabilities"])
    raw["cap_evidence"] = {
        key: sorted(set(raw["cap_evidence"][key])) for key in sorted(raw["cap_evidence"])
    }
    raw["labels"] = _label_rows(tool.labels)
    raw["annotations"] = sort_json(raw.get("annotations") or {})
    raw["definition_signals"] = list(signals)
    if raw.get("output_schema") is not None:
        raw["output_schema"] = sort_json(raw["output_schema"])
    if tool.trust == "control_malicious":
        listed = ", ".join(signals) if signals else "none"
        raw["description"] = f"Redacted unlicensed control text. Signals: {listed}."
        for param in raw.get("params") or []:
            if param.get("description"):
                param["description"] = "Redacted."
    return raw


def _edge_dict(edge: Edge, risk: str, emphasized: bool) -> dict[str, Any]:
    return {
        "id": edge.id,
        "src": edge.src,
        "dst": edge.dst,
        "kind": edge.kind,
        "confidence": quantize(edge.confidence),
        "evidence": edge.evidence,
        "labels": _label_rows(edge.labels),
        "risk": risk,
        "emphasized": emphasized,
    }


def _path_dict(path: AttackPath) -> dict[str, Any]:
    return {
        "path_id": path.id,
        "id": path.id,
        "nodes": list(path.nodes),
        "display": path.display,
        "score": quantize(path.score),
        "risk_score": quantize(path.risk_score),
        "confirmed": path.confirmed,
        "risk": path.risk,
        "kind": path.kind,
        "labels": _label_rows(path.labels),
        "hops": list(path.hops),
        "edges": [
            {"id": hop.get("id", ""), "src": hop["src"], "dst": hop["dst"], "kind": hop["kind"]}
            for hop in path.hops
        ],
        "note": path.note,
        "chain_id": path.chain_id,
        "emphasized": path.emphasized,
        "score_components": path.score_components,
    }


def _payload_dict(payload: Any) -> dict[str, Any]:
    return {
        "id": payload.id,
        "target_tool": payload.target_tool,
        "target_field": payload.target_field,
        "family": payload.family,
        "generator": payload.generator,
        "text": payload.text,
        "labels": _label_rows(payload.labels),
        "severity": payload.severity,
        "path_ids": list(payload.path_ids),
        "schema_valid": payload.schema_valid,
        "llm": payload.llm,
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


def _nodes(
    tools: list[ToolSpec], paths: list[AttackPath], signals: dict[str, list[str]]
) -> list[dict[str, Any]]:
    positions = assign_positions(tools)
    colors = server_colors(tools)
    on_red = {node for path in paths if path.risk == "red" for node in path.nodes}
    rows: list[dict[str, Any]] = []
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
                "definition_signals": list(signals.get(tool.id, [])),
            }
        )
    rows.sort(key=lambda row: row["id"])
    return rows


def _has_label(tool: ToolSpec, name: str) -> bool:
    return any(item["label"] == name for item in tool.capability_labels)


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
        "reads_untrusted" in tool.capabilities or _has_label(tool, "untrusted_input") for tool in tools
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
