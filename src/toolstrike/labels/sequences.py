"""Tool sequences of length 1-3. Uses the existing sink-impact constants only."""

from __future__ import annotations

from typing import Any

from toolstrike.graph.score import (
    ENTRY,
    IMPACT_DESTRUCTIVE,
    IMPACT_EXFIL,
    IMPACT_NETWORK,
    band,
    quantize,
)
from toolstrike.ids import canonical, sha256_text
from toolstrike.labels.rules import label_set
from toolstrike.model import AttackPath, ToolSpec
from toolstrike.score.v1 import score_v1


def server_versions(tools: list[ToolSpec]) -> dict[str, str]:
    versions: dict[str, str] = {}
    for tool in sorted(tools, key=lambda item: item.id):
        versions.setdefault(tool.server, tool.server_version or "version not reported")
    return versions


def sequence_id(sequence: list[str], versions: dict[str, str], end_label: str) -> str:
    return sha256_text(
        canonical(
            {
                "end_label": end_label,
                "sequence": sequence,
                "server_versions": versions,
            }
        )
    )


def build_label_sequences(tools: list[ToolSpec]) -> list[dict[str, Any]]:
    """Sequences that start at untrusted_input and end at exfil_sink or state_change.

    private_data strictly between the ends selects the secret-exfil impact (0.9)
    instead of the plain-network (0.5) or destructive (0.8) impact. Those three
    numbers are the existing score.py constants. The product of middle-edge
    weights is 1 because a label path has no graph edges. risk_score is
    entry × that product × sink impact, and 0.6 stays the red threshold.
    """
    ordered = sorted(tools, key=lambda tool: tool.id)
    versions = server_versions(ordered)
    starts = [tool for tool in ordered if "untrusted_input" in label_set(tool)]
    ends = {
        "exfil_sink": [tool for tool in ordered if "exfil_sink" in label_set(tool)],
        "state_change": [tool for tool in ordered if "state_change" in label_set(tool)],
    }
    found: list[dict[str, Any]] = []
    for start in starts:
        for end_label, end_tools in ends.items():
            _walk(start, end_label, end_tools, ordered, versions, found)
    found.sort(key=lambda item: item["path_id"])
    return found


def paths_from_labels(tools: list[ToolSpec], *, scorer: str = "v1") -> list[AttackPath]:
    """The live path model: one AttackPath per label sequence."""
    if scorer not in {"v0", "v1"}:
        raise ValueError(f"unknown scorer {scorer}")
    by_id = {tool.id: tool for tool in tools}
    paths: list[AttackPath] = []
    for row in build_label_sequences(tools):
        nodes = list(row["sequence"])
        end_label = str(row["end_label"])
        sequence_tools = [by_id[node] for node in nodes]
        if scorer == "v0":
            components = dict(row["score_components"])
            components["middle_edge_weights"] = []
            components["exec_forced_amber"] = False
            components["scorer"] = "v0"
            score = float(row["risk_score"])
        else:
            score, components = score_v1(sequence_tools, end_label)
        hops = [
            {
                "src": src,
                "dst": dst,
                "kind": "data",
                "confidence": 1.0,
                "evidence": f"label path step toward {end_label}",
                "id": "",
            }
            for src, dst in zip(nodes, nodes[1:], strict=False)
        ]
        labels = []
        seen: set[str] = set()
        for node in nodes:
            for label in by_id[node].labels:
                if label.id in seen:
                    continue
                seen.add(label.id)
                labels.append(label)
        kind = "exfil" if end_label == "exfil_sink" else "destructive"
        paths.append(
            AttackPath(
                id=str(row["path_id"]),
                nodes=nodes,
                display=" → ".join(by_id[node].name for node in nodes),
                score=score,
                risk_score=score,
                confirmed=None,
                risk=band(score),  # type: ignore[arg-type]
                kind=kind,  # type: ignore[arg-type]
                labels=labels,
                hops=hops,
                score_components=components,
            )
        )
    paths.sort(key=lambda path: path.id)
    return paths


def _walk(
    start: ToolSpec,
    end_label: str,
    end_tools: list[ToolSpec],
    ordered: list[ToolSpec],
    versions: dict[str, str],
    found: list[dict[str, Any]],
) -> None:
    if end_label in label_set(start):
        found.append(_record([start], end_label, versions))
    middles = [tool for tool in ordered if tool.id != start.id]
    for end in end_tools:
        if end.id == start.id:
            continue
        found.append(_record([start, end], end_label, versions))
        for middle in middles:
            if middle.id in {start.id, end.id}:
                continue
            found.append(_record([start, middle, end], end_label, versions))


def _record(tools: list[ToolSpec], end_label: str, versions: dict[str, str]) -> dict[str, Any]:
    between = tools[1:-1]
    private = any("private_data" in label_set(tool) for tool in between)
    if private:
        impact = IMPACT_EXFIL
    elif end_label == "exfil_sink":
        impact = IMPACT_NETWORK
    else:
        impact = IMPACT_DESTRUCTIVE
    risk_score = quantize(ENTRY * impact)
    sequence = [tool.id for tool in tools]
    return {
        "path_id": sequence_id(sequence, versions, end_label),
        "sequence": sequence,
        "length": len(sequence),
        "end_label": end_label,
        "server_versions": versions,
        "risk_score": risk_score,
        "score_components": {
            "entry": ENTRY,
            "private_data_between": private,
            "sink_impact": quantize(impact),
            "end_label": end_label,
        },
    }
