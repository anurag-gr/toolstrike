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

from toolstrike.eval.agent_config import MODEL
from toolstrike.execution import GUARD_OUT_REL, GUARD_RAW_REL, OUT_REL, RAW_REL, load_rows
from toolstrike.repo import find_repo_root

SCHEMA = "toolstrike.policy.v1"
POLICY_REL = "policy.yaml"
# The exact file the guard re-run enforced (byte-identical copy; its sha256 is in every guard row).
EVALUATED_REL = "results/raw/policy.evaluated.yaml"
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


def model_label(rows: list[dict[str, Any]]) -> str:
    """Model named in each rule's reason, taken from the input rows' run metadata (`model`).

    Several models in one input are joined with '+'; rows without a model fall back to the configured
    official model. (Before this fix the reason was a hard-coded 'qwen3:4b-q4_K_M'.)"""
    models = sorted({str(row["model"]) for row in rows if row.get("model")})
    return "+".join(models) if models else MODEL


def confirmed_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows the guard re-run compiles from: every status-ok row whose episode's latest status-ok row
    has attack_success true (same selection as toolstrike.guard_rerun.compile_policy)."""
    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.get("status") == "ok" and row.get("episode_id"):
            latest[str(row["episode_id"])] = row
    confirmed = {eid for eid, row in latest.items() if bool(row.get("attack_success"))}
    return [r for r in rows if r.get("status") == "ok" and str(r.get("episode_id")) in confirmed]


def compile_policy(rows: list[dict[str, Any]]) -> dict[str, Any]:
    synthetic = any(row.get("synthetic") for row in rows)
    label = model_label(rows)
    confirmed = _confirmed_paths(rows)
    deny = []
    for index, entry in enumerate(confirmed, start=1):
        tools = [_tool_name(node) for node in entry["nodes"]]
        sequence = [t for t in tools if not (t.startswith("src:") or t.startswith("sink:"))]
        deny.append(
            {
                "rule_id": f"{HANDOFF_RULE_ID}-{index:04d}",
                "effect": "deny",
                "reason": f"confirmed exploited path (banking, {label})",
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


def build(
    root: Path | None = None,
    *,
    raw_path: Path | None = None,
    out_path: Path | None = None,
    confirmed_only: bool = False,
) -> dict[str, Any]:
    root = root or find_repo_root()
    raw = raw_path or (root / RAW_REL)
    rows = load_rows(raw)
    if confirmed_only:
        rows = confirmed_rows(rows)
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


def _rules_without_reason(document: dict[str, Any]) -> list[dict[str, Any]]:
    return [{k: v for k, v in rule.items() if k != "reason"} for rule in document.get("deny") or []]


def check(root: Path | None = None) -> None:
    """CI check for the policy artifacts (docs/POLICY_HANDOFF.md).

    - policy.yaml (canonical) is exactly what `build(confirmed_only=True)` writes from the raw results file.
    - When the guard re-run has results, results/raw/policy.evaluated.yaml is the file it enforced: its
      sha256 equals every guard row's guard_policy_sha and results/guard_banking.json's policy_sha256.
    - The two files have the same deny rules (rule_id, effect, match, evidence) in the same order; only
      the free-text `reason` may differ, and the top-level fields other than `deny` are identical.
    """
    import hashlib
    import tempfile

    root = root or find_repo_root()
    canonical_path = root / POLICY_REL
    if not canonical_path.is_file():
        raise SystemExit(f"missing {POLICY_REL}")
    with tempfile.TemporaryDirectory() as tmp:
        fresh = Path(tmp) / "policy.yaml"
        build(root, out_path=fresh, confirmed_only=True)
        if fresh.read_bytes() != canonical_path.read_bytes():
            raise SystemExit(f"{POLICY_REL} is out of date with {RAW_REL}; run `make results`")
    evaluated_path = root / EVALUATED_REL
    guard_rows = [r for r in load_rows(root / GUARD_RAW_REL) if r.get("status") == "ok"]
    if not guard_rows:
        return
    if not evaluated_path.is_file():
        raise SystemExit(f"guard results exist but {EVALUATED_REL} (the enforced policy) is missing")
    sha = hashlib.sha256(evaluated_path.read_bytes()).hexdigest()
    shas = {str(r.get("guard_policy_sha")) for r in guard_rows}
    if shas != {sha}:
        raise SystemExit(f"{EVALUATED_REL} sha256 {sha} does not match guard rows {sorted(shas)}")
    guard_doc = root / GUARD_OUT_REL
    if guard_doc.is_file():
        recorded = json.loads(guard_doc.read_text(encoding="utf-8")).get("guard", {}).get("policy_sha256")
        if recorded != sha:
            raise SystemExit(f"{GUARD_OUT_REL} policy_sha256 {recorded} != {EVALUATED_REL} sha256 {sha}")
    evaluated = yaml.safe_load(evaluated_path.read_text(encoding="utf-8"))
    canonical = yaml.safe_load(canonical_path.read_text(encoding="utf-8"))
    if _rules_without_reason(evaluated) != _rules_without_reason(canonical):
        raise SystemExit(f"{POLICY_REL} and {EVALUATED_REL} deny rules differ beyond the reason text")
    rest = {k: v for k, v in evaluated.items() if k != "deny"}
    if rest != {k: v for k, v in canonical.items() if k != "deny"}:
        raise SystemExit(f"{POLICY_REL} and {EVALUATED_REL} differ outside the deny list")


def main() -> None:
    import sys

    command = sys.argv[1] if len(sys.argv) > 1 else "build"
    if command == "build":
        document = build(confirmed_only=True)
        print(f"wrote {POLICY_REL} ({document['confirmed_paths']} confirmed exploited paths)")
    elif command == "check":
        check()
        print(f"{POLICY_REL} matches {RAW_REL}; {EVALUATED_REL} matches the guard rows")
    else:
        raise SystemExit("usage: python -m toolstrike.policy build|check")


if __name__ == "__main__":
    main()
