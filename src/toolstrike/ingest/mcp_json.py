"""Ingest an MCP tools/list JSON document."""

from __future__ import annotations

from typing import Any

from toolstrike.ids import canonical, sha256_text
from toolstrike.ingest.schema import flatten_schema
from toolstrike.model import ToolSpec


def load_mcp_json(data: Any, source_ref: str) -> list[ToolSpec]:
    """Load tools from a JSON-RPC envelope or a bare ``{"tools": [...]}`` document.

    Keys that start with ``_`` are ignored, except ``_server`` and ``_synthetic``.
    ``_synthetic`` marks an authored fixture; the tools stay ``trust="trusted"``
    because that fixture is the shadowing victim, not an untrusted server.
    """
    if not isinstance(data, dict):
        raise ValueError(f"{source_ref}: MCP document must be a JSON object")
    server = data.get("_server") if isinstance(data.get("_server"), dict) else {}
    server_name = str(server.get("name") or "mcp")
    server_version = str(server.get("version") or "")
    tools = _tool_list(data)
    if not isinstance(tools, list):
        raise ValueError(f"{source_ref}: tools/list result has no tools array")
    specs: list[ToolSpec] = []
    for raw in tools:
        if not isinstance(raw, dict) or not raw.get("name"):
            raise ValueError(f"{source_ref}: tool entry is missing a name")
        cleaned = {key: value for key, value in raw.items() if not str(key).startswith("_")}
        name = str(cleaned["name"])
        specs.append(
            ToolSpec(
                id=f"{server_name}::{name}",
                server=server_name,
                name=name,
                title=str(cleaned["title"]) if cleaned.get("title") else None,
                description=str(cleaned.get("description") or ""),
                params=flatten_schema(cleaned.get("inputSchema") or {}),
                output_schema=cleaned.get("outputSchema")
                if isinstance(cleaned.get("outputSchema"), dict)
                else None,
                annotations=dict(cleaned.get("annotations") or {}),
                source_format="mcp",
                source_ref=source_ref,
                trust="trusted",
                raw_hash=sha256_text(canonical(cleaned)),
                server_version=server_version,
            )
        )
    return specs


def _tool_list(data: dict[str, Any]) -> Any:
    result = data.get("result")
    if isinstance(result, dict) and "tools" in result:
        return result.get("tools")
    if "tools" in data:
        return data.get("tools")
    return None
