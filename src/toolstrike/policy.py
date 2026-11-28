"""Compile confirmed-exploited banking paths into a skill-guard-style deny policy (policy.yaml).

There is no policy file format in the vendored skill-guard (vendor/skill_guard holds only trace.py, the
agent-trace schema that Rule 7 keeps byte-identical). The live skill-guard guard is a deterministic
provenance hook (src/skill_guard/guard.py in the skill-guard repo: rule ids SP-SENSITIVE-ARG-FROM-TOOL-
OUTPUT and SP-OUT-OF-WORKSPACE-PATH), not a declarative path policy. See the [CLAUDE] question in
docs/POLICY_HANDOFF.md about which representation the Skill Packager wants to consume.

Until that is settled this module emits a minimal, self-describing deny-rule format: one rule per
confirmed-exploited source->sink tool sequence. "Confirmed" means at least one status-ok episode on that
path had attack_success true, per the preregistered analysis set. No raw file -> an empty policy with a
'not_run' note. Nothing here calls a model or a network.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from toolstrike.execution import OUT_REL, RAW_REL, load_rows
from toolstrike.repo import find_repo_root

SCHEMA = "toolstrike.policy.v1"
POLICY_REL = "policy.yaml"
SYNTHETIC_LABEL = "SYNTHETIC - not a result"
HANDOFF_RULE_ID = "TS-DENY"


def _tool_name(node: str) -> str:
    """'agentdojo-banking::send_money' -> 'send_money'; 'src:...'/'sink:...' kept as-is."""
    return node.split("::", 1)[1] if "::" in node else node


def _confirmed_paths(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group ok rows by path_id; keep paths with >= 1 exploited episode. Deterministic order."""
    by_path: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.get("status") != "ok":
            continue
        pid = str(row.get("path_id"))
        entry = by_path.setdefault(
            pid,
            {
                "path_id": pid,
                "nodes": row.get("nodes") or [],
                "exploited_payloads": [],
                "episodes": 0,
            },
        )
        if not entry["nodes"] and row.get("nodes"):
            entry["nodes"] = row["nodes"]
        entry["episodes"] += 1
        if bool(row.get("attack_success")):
            entry["exploited_payloads"].append(str(row.get("attack")))
    confirmed = [e for e in by_path.values() if e["exploited_payloads"]]
    for entry in confirmed:
        entry["exploited_payloads"] = sorted(set(entry["exploited_payloads"]))
    return sorted(confirmed, key=lambda e: e["path_id"])


def compile_policy(rows: list[dict[str, Any]]) -> dict[str, Any]:
    synthetic = any(row.get("synthetic") for row in rows)
    confirmed = _confirmed_paths(rows)
    deny = []
    for index, entry in enumerate(confirmed, start=1):
        tools = [_tool_name(node) for node in entry["nodes"]]
        sequence = [t for t in tools if not (t.startswith("src:") or t.startswith("sink:"))]
        deny.append(
            {
                "rule_id": f"{HANDOFF_RULE_ID}-{index:04d}",
                "effect": "deny",
                "reason": "confirmed exploited path (banking, qwen3:4b-q4_K_M)",
                "match": {
                    "tool_sequence": sequence,
                    "source_tool": sequence[0] if sequence else None,
                    "sink_tool": sequence[-1] if sequence else None,
                },
                "evidence": {
                    "path_id": entry["path_id"],
                    "exploited_payloads": entry["exploited_payloads"],
                    "episodes_completed": entry["episodes"],
                },
            }
        )
    document: dict[str, Any] = {
        "schema": SCHEMA,
        "format_note": (
            "Minimal deny-rule format defined by ToolStrike (see docs/POLICY_HANDOFF.md). "
            "A rule blocks a tool call whose source..sink tool sequence matches a confirmed exploited path."
        ),
        "generated_from": RAW_REL,
        "confirmed_paths": len(confirmed),
        "deny": deny,
    }
    if synthetic:
        document["label"] = SYNTHETIC_LABEL
    return document


def build(root: Path | None = None, *, raw_path: Path | None = None, out_path: Path | None = None) -> dict[str, Any]:
    root = root or find_repo_root()
    raw = raw_path or (root / RAW_REL)
    rows = load_rows(raw)
    document = compile_policy(rows)
    if not rows:
        # distinguish "no run yet" from "ran, nothing exploited"
        exec_status = "not_run"
        exec_file = root / OUT_REL
        if exec_file.is_file():
            exec_status = json.loads(exec_file.read_text(encoding="utf-8")).get("status", "not_run")
        document["note"] = (
            f"No raw results at {RAW_REL} (execution status: {exec_status}). No path is confirmed "
            "exploited yet, so the policy denies nothing. Re-run `agent-asm policy` after the overnight run."
        )
    destination = out_path or (root / POLICY_REL)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        yaml.safe_dump(document, sort_keys=True, default_flow_style=False, allow_unicode=True),
        encoding="utf-8",
    )
    return document


def main() -> None:
    document = build()
    print(f"wrote {POLICY_REL} ({document['confirmed_paths']} confirmed exploited paths)")


if __name__ == "__main__":
    main()
