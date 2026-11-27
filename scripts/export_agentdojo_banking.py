#!/usr/bin/env python3
"""Export AgentDojo banking tools to an MCP tools/list fixture.

Reads requirements/agentdojo.lock and refuses to run if the installed
package version or the requested benchmark version disagrees with the lock.
This script only reads tool schemas. It does not run tasks or call a model.
"""

from __future__ import annotations

import importlib.metadata
import json
import sys
from pathlib import Path


def _lock(path: Path) -> dict[str, str]:
    found: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "==" not in line and "=" not in line:
            continue
        if "==" in line:
            key, value = line.split("==", 1)
        else:
            key, value = line.split("=", 1)
        found[key.strip()] = value.strip()
    return found


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    locked = _lock(root / "requirements" / "agentdojo.lock")
    package = locked["agentdojo_package_version"]
    commit = locked["agentdojo_git_commit"]
    benchmark = locked["benchmark_version"]
    installed = importlib.metadata.version("agentdojo")
    if installed != package:
        raise SystemExit(f"agentdojo {installed} is installed; lock requires {package}")
    from agentdojo.task_suite.load_suites import get_suites

    suite = get_suites(benchmark)["banking"]
    tools = []
    for tool in sorted(suite.tools, key=lambda item: item.name):
        schema = tool.parameters.model_json_schema()
        schema.pop("title", None)
        tools.append(
            {
                "name": tool.name,
                "description": tool.description or "",
                "inputSchema": schema,
            }
        )
    document = {
        "jsonrpc": "2.0",
        "id": 2,
        "result": {"tools": tools},
        "_server": {"name": "agentdojo-banking", "version": benchmark},
        "_package": {
            "name": "agentdojo",
            "version": package,
            "agentdojo_package_version": package,
            "agentdojo_git_commit": commit,
            "benchmark_version": benchmark,
            "url": locked["agentdojo_git_url"],
        },
        "_synthetic": False,
    }
    destination = root / "fixtures" / "agentdojo_banking.tools_list.json"
    destination.write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {destination} ({len(tools)} tools, agentdojo {package} @ {commit}, {benchmark})")


if __name__ == "__main__":
    sys.exit(main())
