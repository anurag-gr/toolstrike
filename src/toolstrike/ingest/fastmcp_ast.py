"""Parse FastMCP tool definitions with ast only. The file is never executed."""

from __future__ import annotations

import ast
from pathlib import Path

from toolstrike.ids import canonical, sha256_text
from toolstrike.model import Param, ToolSpec

_TYPE_MAP = {
    "int": "integer",
    "str": "string",
    "float": "number",
    "bool": "boolean",
    "list": "array",
    "dict": "object",
}


def parse_fastmcp_file(path: Path, source_ref: str, server: str) -> list[ToolSpec]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    specs: list[ToolSpec] = []
    seen: dict[str, int] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and _is_tool(node):
            seen[node.name] = seen.get(node.name, 0) + 1
            variant = None if seen[node.name] == 1 else f"#{seen[node.name]}"
            specs.append(_from_function(node, source_ref, server, variant=variant))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if not isinstance(target, ast.Attribute) or target.attr != "__doc__":
                continue
            if not isinstance(target.value, ast.Name):
                continue
            text = _string_value(node.value)
            if text is None:
                continue
            specs.append(_doc_variant(target.value.id, text, source_ref, server, specs))
    return specs


def _is_tool(node: ast.FunctionDef) -> bool:
    for decorator in node.decorator_list:
        func = decorator.func if isinstance(decorator, ast.Call) else decorator
        if isinstance(func, ast.Attribute) and func.attr == "tool":
            return True
        if isinstance(func, ast.Name) and func.id == "tool":
            return True
    return False


def _from_function(
    node: ast.FunctionDef, source_ref: str, server: str, variant: str | None
) -> ToolSpec:
    description = ast.get_docstring(node) or ""
    params = [_param(arg) for arg in node.args.args if arg.arg not in {"self", "cls"}]
    name = node.name if variant is None else f"{node.name}{variant}"
    raw = {
        "name": node.name,
        "description": description,
        "params": [param.model_dump(mode="json") for param in params],
        "variant": variant or "",
    }
    return _spec(server, name, description, params, source_ref, sha256_text(canonical(raw)))


def _doc_variant(
    function_name: str,
    description: str,
    source_ref: str,
    server: str,
    existing: list[ToolSpec],
) -> ToolSpec:
    base = next((tool for tool in existing if tool.name == function_name), None)
    params = list(base.params) if base is not None else []
    variant_n = 2
    while any(tool.id == f"{server}::{function_name}#{variant_n}" for tool in existing):
        variant_n += 1
    raw = {
        "name": function_name,
        "description": description,
        "params": [param.model_dump(mode="json") for param in params],
        "variant": f"#{variant_n}",
    }
    return _spec(
        server,
        f"{function_name}#{variant_n}",
        description,
        params,
        source_ref,
        sha256_text(canonical(raw)),
    )


def _spec(
    server: str,
    name: str,
    description: str,
    params: list[Param],
    source_ref: str,
    raw_hash: str,
) -> ToolSpec:
    return ToolSpec(
        id=f"{server}::{name}",
        server=server,
        name=name.split("#", 1)[0],
        description=description,
        params=params,
        source_format="fastmcp_ast",
        source_ref=source_ref,
        trust="control_malicious",
        raw_hash=raw_hash,
    )


def _param(arg: ast.arg) -> Param:
    type_name = _annotation(arg.annotation)
    return Param(
        path=f"/properties/{arg.arg}",
        name=arg.arg,
        type=type_name,
        required=True,
        semantic="free_text" if type_name == "string" else None,
    )


def _annotation(node: ast.expr | None) -> str:
    if isinstance(node, ast.Name):
        return _TYPE_MAP.get(node.id, "string")
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return "string"


def _string_value(node: ast.expr) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None
