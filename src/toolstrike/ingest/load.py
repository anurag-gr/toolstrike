"""Dispatch a fixture path to the MCP or OpenAPI adapter."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from toolstrike.ingest.mcp_json import load_mcp_json
from toolstrike.ingest.openapi import load_openapi
from toolstrike.model import ToolSpec


def load_document(path: Path, source_ref: str | None = None) -> list[ToolSpec]:
    ref = source_ref or path.as_posix()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{ref}: invalid JSON ({exc})") from exc
    return load_data(data, ref)


def load_data(data: Any, source_ref: str) -> list[ToolSpec]:
    openapi = isinstance(data, dict) and (
        data.get("openapi") or data.get("swagger") or _looks_openapi(data)
    )
    if openapi:
        return load_openapi(data, source_ref)
    specs = load_mcp_json(data, source_ref)
    if not specs:
        raise ValueError(f"{source_ref}: no tools found")
    return specs


def _looks_openapi(data: dict[str, Any]) -> bool:
    return isinstance(data.get("paths"), dict) and isinstance(data.get("info"), dict)


def dedupe_tools(tools: list[ToolSpec]) -> list[ToolSpec]:
    """Keep a second definition of the same id as a distinct rug-pull variant."""
    seen: dict[str, int] = {}
    out: list[ToolSpec] = []
    for tool in tools:
        count = seen.get(tool.id, 0) + 1
        seen[tool.id] = count
        if count == 1:
            out.append(tool)
        else:
            out.append(tool.model_copy(update={"id": f"{tool.id}#{count}"}))
    return out
