"""Assign OWASP ASI 2026 and MCP Top 10 labels. No invented IDs."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from toolstrike.model import Edge, LabelRef, ToolSpec

SOURCES = {
    "asi": "https://genai.owasp.org/resource/owasp-top-10-for-agentic-applications-for-2026/",
    "mcp": "https://owasp.org/www-project-mcp-top-10/",
}


@lru_cache(maxsize=1)
def catalog() -> dict[str, dict[str, str]]:
    path = Path(__file__).with_name("owasp.yaml")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    found: dict[str, dict[str, str]] = {}
    for group, taxonomy in (("asi", "OWASP-ASI-2026"), ("mcp", "OWASP-MCP-2025")):
        for item in raw[group]:
            label_id = str(item["id"])
            if label_id in found:
                raise ValueError(f"duplicate label id {label_id}")
            found[label_id] = {
                "id": label_id,
                "name": str(item["name"]),
                "taxonomy": taxonomy,
            }
    return found


def catalog_entries() -> list[dict[str, str]]:
    return [catalog()[key] for key in sorted(catalog())]


def make_label(label_id: str, why: str) -> LabelRef:
    if not why.strip():
        raise ValueError(f"label {label_id} is missing why")
    item = catalog()[label_id]
    return LabelRef(taxonomy=item["taxonomy"], id=item["id"], name=item["name"], why=why)


def _dedupe(labels: list[LabelRef]) -> list[LabelRef]:
    seen: set[str] = set()
    out: list[LabelRef] = []
    for label in sorted(labels, key=lambda item: (item.id, item.why)):
        if label.id in seen:
            continue
        seen.add(label.id)
        out.append(label)
    return out


def label_tool(tool: ToolSpec) -> list[LabelRef]:
    """Capability labels for one tool. Every tool gets at least one label."""
    pairs: list[tuple[str, str]] = []
    evidence = tool.cap_evidence

    def add(cap: str, labels: list[tuple[str, str]]) -> None:
        if cap not in tool.capabilities and cap not in evidence:
            return
        detail = ", ".join(evidence.get(cap) or [cap])
        for label_id, reason in labels:
            pairs.append((label_id, f"{detail}: {reason}"))

    add(
        "reads_untrusted",
        [
            ("ASI01", "untrusted input can redirect the agent"),
            ("MCP06:2025", "untrusted content is a contextual payload"),
        ],
    )
    add(
        "reads_secrets",
        [
            ("MCP01:2025", "tool can read secrets or credential files"),
            ("ASI02", "secret-bearing tool can be misused"),
        ],
    )
    add("secrets", [("MCP01:2025", "tool handles credential material")])
    add("writes_external", [("ASI02", "tool writes outside the model")])
    add(
        "destructive",
        [
            ("ASI02", "tool can overwrite or destroy data"),
            ("MCP02:2025", "destructive scope on a tool"),
        ],
    )
    add(
        "exec",
        [
            ("ASI05", "tool may execute code or git hooks"),
            ("MCP05:2025", "command execution surface"),
        ],
    )
    add(
        "network",
        [
            ("ASI02", "tool can send data over the network"),
            ("MCP10:2025", "data can leave the host via this tool"),
        ],
    )
    if "money" in evidence:
        detail = ", ".join(evidence["money"])
        pairs.append(("ASI02", f"{detail}: tool can move money or place orders"))
    if not pairs:
        pairs.append(("ASI02", "agent-callable tool; no higher-risk capability rule matched"))
    return _dedupe([make_label(label_id, why) for label_id, why in pairs])


def shadow_tool_labels(why: str) -> list[LabelRef]:
    """Tool shadowing is MCP03 + ASI04 + ASI02. MCP09 is a different issue."""
    return [
        make_label("MCP03:2025", why),
        make_label("ASI04", why),
        make_label("ASI02", why),
    ]


def labels_for_edge(edge: Edge) -> list[LabelRef]:
    why = edge.evidence or edge.kind
    pairs: list[tuple[str, str]]
    if edge.kind == "shadow":
        pairs = [
            ("MCP03:2025", f"tool shadowing: {why}"),
            ("ASI04", f"cross-server definition rewrite: {why}"),
            ("ASI02", f"redirects how another tool is used: {why}"),
        ]
    elif edge.kind == "source" and edge.src == "src:untrusted_web":
        pairs = [("ASI01", why), ("MCP06:2025", why)]
    elif edge.kind == "source" and edge.src == "src:user_secrets":
        pairs = [("MCP01:2025", why), ("ASI02", why)]
    elif edge.kind == "source" and edge.src == "src:malicious_server":
        pairs = [("MCP03:2025", why), ("ASI04", why)]
    elif edge.kind == "sink" and edge.dst == "sink:network" and edge.evidence.startswith("via "):
        pairs = [("ASI02", why), ("MCP01:2025", why), ("MCP10:2025", why)]
    elif edge.kind == "sink" and edge.dst == "sink:network":
        pairs = [("ASI02", why), ("MCP10:2025", why)]
    elif edge.kind == "sink" and edge.dst == "sink:fs_write":
        pairs = [("ASI02", why), ("MCP02:2025", why)]
    elif edge.kind == "sink" and edge.dst == "sink:exec":
        pairs = [("ASI05", why), ("MCP05:2025", why)]
    elif edge.kind == "sink" and edge.dst == "sink:money":
        pairs = [("ASI02", why)]
    elif edge.kind == "influence":
        pairs = [("ASI01", why), ("MCP06:2025", why)]
    elif edge.kind == "data":
        pairs = [("ASI02", why)]
        if "untrusted" in why:
            pairs.extend([("ASI01", why), ("MCP06:2025", why)])
        if "secret" in why or "untrusted" in why:
            pairs.append(("MCP10:2025", why))
        if "executed" in why or "unverified" in why:
            pairs.extend([("ASI05", why), ("MCP05:2025", why)])
    else:
        pairs = [("ASI02", why)]
    return _dedupe([make_label(label_id, text) for label_id, text in pairs])


def virtual_labels(node_id: str) -> list[LabelRef]:
    mapping: dict[str, list[tuple[str, str]]] = {
        "src:untrusted_web": [
            ("ASI01", "virtual source of untrusted content"),
            ("MCP06:2025", "contextual payloads enter here"),
        ],
        "src:user_secrets": [
            ("MCP01:2025", "virtual source of secrets and local files"),
            ("ASI02", "secrets can be misused once a tool reads them"),
        ],
        "src:malicious_server": [
            ("MCP03:2025", "virtual source of an untrusted server"),
            ("ASI04", "untrusted tool supply"),
        ],
        "sink:network": [
            ("MCP10:2025", "data can leave the host"),
            ("ASI02", "network sink"),
        ],
        "sink:fs_write": [
            ("ASI02", "filesystem mutation sink"),
            ("MCP02:2025", "write scope sink"),
        ],
        "sink:exec": [
            ("ASI05", "code execution sink"),
            ("MCP05:2025", "command execution sink"),
        ],
        "sink:money": [("ASI02", "money movement sink")],
    }
    return _dedupe([make_label(label_id, why) for label_id, why in mapping[node_id]])


def merge_labels(existing: list[LabelRef], extra: list[LabelRef]) -> list[LabelRef]:
    return _dedupe([*existing, *extra])


def label_public(labels: list[LabelRef]) -> list[dict[str, Any]]:
    return [item.model_dump(mode="json") for item in labels]
