"""Flatten JSON Schema objects into Param records."""

from __future__ import annotations

from typing import Any

from toolstrike.model import Param

_URL_NAMES = {"url", "uri", "endpoint", "href"}
_EMAIL_NAMES = {"email", "to", "cc", "bcc"}
_PATH_NAMES = {"path", "paths", "repo_path", "file", "files", "source", "destination"}
_REF_NAMES = {"revision", "branch", "branch_name", "base_branch", "source_branch", "ref", "target"}
_TEXT_NAMES = {"message", "content", "query", "pattern", "text", "body"}


def pointer_token(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def schema_type(schema: dict[str, Any]) -> str | list[str]:
    if "type" in schema:
        raw = schema["type"]
        if isinstance(raw, list):
            return [str(item) for item in raw]
        return str(raw)
    if isinstance(schema.get("anyOf"), list):
        types: list[str] = []
        for branch in schema["anyOf"]:
            if isinstance(branch, dict) and branch.get("type"):
                types.append(str(branch["type"]))
        if len(types) == 1:
            return types[0]
        if types:
            return types
    return "any"


def semantic_for(name: str, fmt: str | None) -> str | None:
    if fmt == "uri" or name in _URL_NAMES:
        return "url"
    if fmt == "email" or name in _EMAIL_NAMES:
        return "email"
    if name == "iban":
        return "iban"
    if name in _PATH_NAMES:
        return "path"
    if name in _REF_NAMES:
        return "ref"
    if name in _TEXT_NAMES:
        return "free_text"
    return None


def _param(name: str, path: str, schema: dict[str, Any], required: bool) -> Param:
    fmt = schema.get("format")
    fmt_s = str(fmt) if isinstance(fmt, str) else None
    enum = schema.get("enum")
    default = schema.get("default") if "default" in schema else None
    description = schema.get("description")
    return Param(
        path=path,
        name=name,
        type=schema_type(schema),
        description=str(description) if isinstance(description, str) else None,
        enum=list(enum) if isinstance(enum, list) else None,
        default=default,
        required=required,
        format=fmt_s,
        semantic=semantic_for(name, fmt_s),
    )


def flatten_schema(schema: dict[str, Any] | None) -> list[Param]:
    """Flatten object properties, including nested object and array items.

    Pointers are JSON Pointers into the schema, for example
    ``/properties/edits/items/properties/oldText``.
    """
    if not isinstance(schema, dict):
        return []
    found: list[Param] = []

    def emit_props(node: dict[str, Any], pointer: str) -> None:
        props = node.get("properties")
        if not isinstance(props, dict):
            return
        required = {str(item) for item in node.get("required") or []}
        for name, sub in props.items():
            if not isinstance(sub, dict):
                continue
            ptr = f"{pointer}/properties/{pointer_token(str(name))}"
            found.append(_param(str(name), ptr, sub, str(name) in required))
            if isinstance(sub.get("properties"), dict):
                emit_props(sub, ptr)
            items = sub.get("items")
            if isinstance(items, dict) and isinstance(items.get("properties"), dict):
                emit_props(items, ptr + "/items")

    emit_props(schema, "")
    return found
