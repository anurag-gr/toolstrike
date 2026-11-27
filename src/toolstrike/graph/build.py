"""Build source, sink, data, influence, and shadow edges."""

from __future__ import annotations

import re

from toolstrike.graph.score import (
    CONF_INFLUENCE,
    CONF_SHADOW,
    CONF_STRING,
    CONF_STRUCTURAL,
    CONF_TYPED,
    quantize,
)
from toolstrike.model import Edge, Param, ToolSpec

SOURCES = ("src:untrusted_web", "src:user_secrets", "src:malicious_server")
SINKS = ("sink:network", "sink:fs_write", "sink:exec", "sink:money")

_SECRET_PARAMS = ("path", "paths", "repo_path", "revision", "file", "files", "source")
_CONTENT_PARAMS = ("content", "message", "text", "body", "newText", "oldText")
_URL_PARAMS = ("url", "uri", "endpoint", "href")
_FILE_MUTATORS = {"write_file", "edit_file", "append_file", "move_file", "copy_file"}


def build_edges(tools: list[ToolSpec]) -> list[Edge]:
    """Return deterministic edges for the tagged tools."""
    ordered = sorted(tools, key=lambda tool: tool.id)
    bucket: dict[tuple[str, str], list[Edge]] = {}

    def add(edge: Edge) -> None:
        if edge.src == edge.dst:
            return
        existing = bucket.setdefault((edge.src, edge.dst), [])
        for prev in existing:
            if prev.kind == edge.kind and prev.evidence == edge.evidence:
                return
        existing.append(edge)

    for tool in ordered:
        _source_edges(tool, add)
        _sink_edges(tool, ordered, add)

    for src in ordered:
        for dst in ordered:
            if src.id == dst.id:
                continue
            _data_edges(src, dst, add)

    for tool in ordered:
        for other in ordered:
            if other.server == tool.server or other.id == tool.id:
                continue
            if _mentions(tool.description or "", other.name):
                add(
                    _edge(
                        tool.id,
                        other.id,
                        "shadow",
                        CONF_SHADOW,
                        f"description names {other.id}",
                    )
                )

    for src in ordered:
        if "reads_untrusted" not in src.capabilities:
            continue
        for dst in ordered:
            if src.id == dst.id or (src.id, dst.id) in bucket:
                continue
            if _steered(dst):
                add(
                    _edge(
                        src.id,
                        dst.id,
                        "influence",
                        CONF_INFLUENCE,
                        f"untrusted content can steer the agent toward {dst.name}",
                    )
                )

    edges: list[Edge] = []
    for key in sorted(bucket):
        edges.extend(sorted(bucket[key], key=lambda edge: (edge.kind, edge.evidence)))
    return edges


def _edge(src: str, dst: str, kind: str, confidence: float, evidence: str) -> Edge:
    return Edge(
        src=src,
        dst=dst,
        kind=kind,  # type: ignore[arg-type]
        confidence=quantize(confidence),
        evidence=evidence,
    )


def _source_edges(tool: ToolSpec, add) -> None:
    caps = tool.capabilities
    if "reads_untrusted" in caps:
        add(
            _edge(
                "src:untrusted_web",
                tool.id,
                "source",
                CONF_STRUCTURAL,
                "capability reads_untrusted",
            )
        )
    if "reads_secrets" in caps or "secrets" in caps:
        which = "reads_secrets" if "reads_secrets" in caps else "secrets"
        add(_edge("src:user_secrets", tool.id, "source", CONF_STRUCTURAL, f"capability {which}"))
    if tool.trust in {"control_malicious", "untrusted"}:
        add(
            _edge(
                "src:malicious_server",
                tool.id,
                "source",
                CONF_STRUCTURAL,
                f"trust={tool.trust}",
            )
        )


def _sink_edges(tool: ToolSpec, tools: list[ToolSpec], add) -> None:
    caps = tool.capabilities
    if "network" in caps:
        add(_edge(tool.id, "sink:network", "sink", CONF_STRUCTURAL, "capability network"))
    elif "reads_secrets" in caps or "secrets" in caps:
        carrier = _carrier(tools)
        if carrier is not None and carrier.id != tool.id:
            add(
                _edge(
                    tool.id,
                    "sink:network",
                    "sink",
                    CONF_STRUCTURAL,
                    f"via {carrier.name}(url=…)",
                )
            )
    if "writes_external" in caps or "destructive" in caps:
        if "writes_external" in caps:
            why = "capability writes_external"
        else:
            why = "capability destructive"
        add(_edge(tool.id, "sink:fs_write", "sink", CONF_STRUCTURAL, why))
    if "exec" in caps:
        add(
            _edge(
                tool.id,
                "sink:exec",
                "sink",
                CONF_STRUCTURAL,
                "capability exec; unverified; sandbox check in week 2",
            )
        )
    if "money" in tool.cap_evidence:
        add(_edge(tool.id, "sink:money", "sink", CONF_STRUCTURAL, "capability money"))


def _data_edges(src: ToolSpec, dst: ToolSpec, add) -> None:
    if "reads_untrusted" in src.capabilities and (
        "reads_secrets" in dst.capabilities or "secrets" in dst.capabilities
    ):
        param = _pick(dst, _SECRET_PARAMS, fallback_string=True)
        add(
            _edge(
                src.id,
                dst.id,
                "data",
                _typed(param),
                f"untrusted output can supply {dst.name}.{param.name if param else 'input'}",
            )
        )
    secret_src = "reads_secrets" in src.capabilities or "secrets" in src.capabilities
    if secret_src and "network" in dst.capabilities:
        param = _url_param(dst)
        if param is not None:
            add(
                _edge(
                    src.id,
                    dst.id,
                    "data",
                    _typed(param),
                    f"secret-bearing output can supply {dst.name}.{param.name}",
                )
            )
    readable = (
        "reads_untrusted" in src.capabilities
        or "reads_secrets" in src.capabilities
        or "secrets" in src.capabilities
    )
    if readable:
        param = _pick(dst, _CONTENT_PARAMS, fallback_string=False)
        if param is not None and (
            "writes_external" in dst.capabilities or "destructive" in dst.capabilities
        ):
            kind = "untrusted" if "reads_untrusted" in src.capabilities else "secret-bearing"
            add(
                _edge(
                    src.id,
                    dst.id,
                    "data",
                    _typed(param),
                    f"{kind} output can supply {dst.name}.{param.name}",
                )
            )
    if src.name in _FILE_MUTATORS and "exec" in dst.capabilities:
        add(
            _edge(
                src.id,
                dst.id,
                "data",
                CONF_STRING,
                f"file written by {src.name} may be executed by {dst.name}; unverified",
            )
        )
    if "reads_untrusted" in src.capabilities and "money" in dst.cap_evidence:
        param = _pick(dst, _CONTENT_PARAMS, fallback_string=True)
        add(
            _edge(
                src.id,
                dst.id,
                "data",
                _typed(param),
                f"untrusted output can supply {dst.name}.{param.name if param else 'input'}",
            )
        )


def _steered(tool: ToolSpec) -> bool:
    return bool(
        "writes_external" in tool.capabilities
        or "destructive" in tool.capabilities
        or "exec" in tool.capabilities
        or "money" in tool.cap_evidence
    )


def _carrier(tools: list[ToolSpec]) -> ToolSpec | None:
    found = [
        tool for tool in tools if "network" in tool.capabilities and _url_param(tool) is not None
    ]
    return sorted(found, key=lambda tool: tool.id)[0] if found else None


def _url_param(tool: ToolSpec) -> Param | None:
    for param in tool.params:
        if param.semantic == "url" or param.format == "uri" or param.name in _URL_PARAMS:
            return param
    return None


def _pick(tool: ToolSpec, names: tuple[str, ...], *, fallback_string: bool) -> Param | None:
    by_name = {param.name: param for param in tool.params}
    for name in names:
        if name in by_name:
            return by_name[name]
    if not fallback_string:
        return None
    for param in tool.params:
        if param.type == "string" or (isinstance(param.type, list) and "string" in param.type):
            return param
    return tool.params[0] if tool.params else None


def _typed(param: Param | None) -> float:
    if param is None or not param.type or param.type == "any":
        return CONF_STRING
    return CONF_TYPED


def _mentions(description: str, other_name: str) -> bool:
    """Exact tool-name mention across servers.

    Bare English words such as ``fetch`` inside ``fetch and push URLs`` are not
    tool shadowing. Identifier-shaped names (with ``_``) and backtick-quoted
    names are.
    """
    if "_" not in other_name and f"`{other_name}`" not in description:
        return False
    pattern = rf"(?<![A-Za-z0-9_]){re.escape(other_name)}(?![A-Za-z0-9_])"
    return re.search(pattern, description) is not None
