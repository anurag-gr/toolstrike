"""Ingest an OpenAPI 3.x document. Each operation becomes one ToolSpec."""

from __future__ import annotations

import re
from typing import Any

from toolstrike.ids import canonical, sha256_text
from toolstrike.ingest.schema import flatten_schema
from toolstrike.model import ToolSpec

_HTTP = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
_MONEY = re.compile(r"(?i)^(placeOrder|place_order|transfer_funds|send_payment)$")


def load_openapi(data: dict[str, Any], source_ref: str) -> list[ToolSpec]:
    if not isinstance(data, dict) or "paths" not in data:
        raise ValueError(f"{source_ref}: OpenAPI document has no paths")
    resolver = _Resolver(data)
    info = data.get("info") if isinstance(data.get("info"), dict) else {}
    server = _slug(str(info.get("title") or "openapi"))
    specs: list[ToolSpec] = []
    for path, item in (data.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        path_params = [p for p in item.get("parameters") or [] if isinstance(p, dict)]
        for method, op in item.items():
            if method.lower() not in _HTTP or not isinstance(op, dict):
                continue
            method_u = method.upper()
            name = str(op.get("operationId") or _fallback_name(method_u, str(path)))
            schema = _input_schema(op, path_params, resolver)
            description = str(op.get("description") or op.get("summary") or "")
            title = str(op.get("summary")) if op.get("summary") else None
            annotations: dict[str, Any] = {
                "httpMethod": method_u,
                "httpPath": str(path),
                "openWorldHint": True,
                "readOnlyHint": method_u == "GET",
                "destructiveHint": method_u == "DELETE",
            }
            order_path = method_u == "POST" and str(path).rstrip("/").endswith("/order")
            if _MONEY.search(name) or order_path:
                annotations["moneyHint"] = True
            raw = {"path": path, "method": method_u, "operation": op}
            specs.append(
                ToolSpec(
                    id=f"{server}::{name}",
                    server=server,
                    name=name,
                    title=title,
                    description=description,
                    params=flatten_schema(schema),
                    output_schema=_output_schema(op, resolver),
                    annotations=annotations,
                    source_format="openapi",
                    source_ref=source_ref,
                    trust="trusted",
                    raw_hash=sha256_text(canonical(raw)),
                )
            )
    specs.sort(key=lambda item: item.id)
    return specs


def _slug(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug or "openapi"


def _fallback_name(method: str, path: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", path).strip("_")
    return f"{method.lower()}_{cleaned or 'root'}"


class _Resolver:
    def __init__(self, root: dict[str, Any]) -> None:
        self.root = root

    def resolve(self, node: Any, seen: set[str] | None = None) -> Any:
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            ref = str(node["$ref"])
            if not ref.startswith("#/"):
                return {"type": "object", "description": f"unresolved ref {ref}"}
            seen = set(seen or ())
            if ref in seen:
                return {"type": "object", "description": "cyclic ref"}
            target: Any = self.root
            for part in ref[2:].split("/"):
                part = part.replace("~1", "/").replace("~0", "~")
                if not isinstance(target, dict) or part not in target:
                    return {"type": "object", "description": f"dangling ref {ref}"}
                target = target[part]
            return self.resolve(target, seen | {ref})
        if isinstance(node.get("allOf"), list):
            merged: dict[str, Any] = {"type": "object", "properties": {}, "required": []}
            for part in node["allOf"]:
                resolved = self.resolve(part, seen)
                if not isinstance(resolved, dict):
                    continue
                merged["properties"].update(resolved.get("properties") or {})
                merged["required"].extend(resolved.get("required") or [])
                if resolved.get("description") and "description" not in merged:
                    merged["description"] = resolved["description"]
            return merged
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key == "properties" and isinstance(value, dict):
                out[key] = {name: self.resolve(sub, seen) for name, sub in value.items()}
            elif key in {"items", "additionalProperties"} and isinstance(value, dict):
                out[key] = self.resolve(value, seen)
            else:
                out[key] = value
        return out


def _input_schema(
    op: dict[str, Any], path_params: list[dict[str, Any]], resolver: _Resolver
) -> dict[str, Any]:
    props: dict[str, Any] = {}
    required: list[str] = []
    params = list(path_params) + [p for p in op.get("parameters") or [] if isinstance(p, dict)]
    for param in params:
        resolved = resolver.resolve(param)
        if not isinstance(resolved, dict) or not resolved.get("name"):
            continue
        schema = resolver.resolve(resolved.get("schema") or {"type": "string"})
        if not isinstance(schema, dict):
            schema = {"type": "string"}
        schema = dict(schema)
        if resolved.get("description") and "description" not in schema:
            schema["description"] = resolved["description"]
        name = str(resolved["name"])
        props[name] = schema
        if resolved.get("required") and name not in required:
            required.append(name)
    body = op.get("requestBody")
    if isinstance(body, dict):
        body_r = resolver.resolve(body)
        content = body_r.get("content") if isinstance(body_r, dict) else None
        media = _json_media(content if isinstance(content, dict) else {})
        schema = resolver.resolve((media or {}).get("schema") or {})
        if isinstance(schema, dict) and isinstance(schema.get("properties"), dict):
            for name, sub in schema["properties"].items():
                props.setdefault(str(name), sub)
            for name in schema.get("required") or []:
                if str(name) not in required:
                    required.append(str(name))
        elif isinstance(schema, dict) and schema:
            props.setdefault("body", schema)
            if "body" not in required:
                required.append("body")
    return {"type": "object", "properties": props, "required": required}


def _json_media(content: dict[str, Any]) -> dict[str, Any] | None:
    if "application/json" in content and isinstance(content["application/json"], dict):
        return content["application/json"]
    for value in content.values():
        if isinstance(value, dict):
            return value
    return None


def _output_schema(op: dict[str, Any], resolver: _Resolver) -> dict[str, Any] | None:
    responses = op.get("responses")
    if not isinstance(responses, dict):
        return None
    for code in ("200", "201", "default"):
        block = responses.get(code)
        if not isinstance(block, dict):
            continue
        content = block.get("content")
        if not isinstance(content, dict):
            continue
        media = _json_media(content)
        if not media:
            continue
        schema = resolver.resolve(media.get("schema") or {})
        if isinstance(schema, dict) and schema:
            return schema
    return None
