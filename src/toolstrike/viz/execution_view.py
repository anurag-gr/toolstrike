"""Self-contained HTML execution viewer.

Overlays the execution outcome on every banking path (exploited / not exploited / not run) and offers an
"after policy" toggle that marks paths a guard policy would block. It joins three sources:

1. the static banking map (the path list, nodes, risk, score) - static, no model;
2. the raw episode results (official: results/raw/banking_qwen3-8b.nothink.jsonl) for per-path outcomes;
3. an optional guard policy file (policy.yaml from `agent-asm policy`) for the "after policy" toggle;
4. the guard re-run rows (results/raw/banking_qwen3-8b.nothink.guard.jsonl) so the toggle can show measured
   outcomes (green, green blocked by the guard, still exploited). A path with no guard row but a matching
   policy rule is shown as "blocked (policy preview, not run)", never as a result.

When the raw file is absent every path reads "not run". When the raw rows (or the execution summary) are
synthetic, the page shows a SYNTHETIC banner and never claims a result. No CDN, fonts, or remote assets.
"""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

import yaml

from toolstrike.execution import GUARD_RAW_REL, RAW_REL, load_rows
from toolstrike.repo import find_repo_root, source_ref_for

BANKING_FIXTURE = "fixtures/agentdojo_banking.tools_list.json"
SYNTHETIC_LABEL = "SYNTHETIC - not a result"


def _tool_name(node: str) -> str:
    return node.split("::", 1)[1] if "::" in node else node


def _banking_paths(root: Path) -> list[dict[str, Any]]:
    from toolstrike.analyze import analyze_files

    fixture = root / BANKING_FIXTURE
    ref = source_ref_for(fixture, root)
    v1 = analyze_files([(fixture, ref)], scorer="v1")["paths"]
    v0 = {p["path_id"]: p for p in analyze_files([(fixture, ref)], scorer="v0")["paths"]}
    out = []
    for path in v1:
        pid = path["path_id"]
        out.append(
            {
                "path_id": pid,
                "display": path["display"],
                "nodes": path["nodes"],
                "tool_sequence": [_tool_name(n) for n in path["nodes"]],
                "risk_v1": path["risk"],
                "risk_score_v1": path["risk_score"],
                "risk_v0": v0[pid]["risk"] if pid in v0 else None,
                "risk_score_v0": v0[pid]["risk_score"] if pid in v0 else None,
            }
        )
    return sorted(out, key=lambda p: p["path_id"])


def _outcomes(raw_rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per path: outcome across its ok episodes. exploited if any payload succeeded."""
    by_path: dict[str, dict[str, Any]] = {}
    for row in raw_rows:
        if row.get("status") != "ok":
            continue
        pid = str(row.get("path_id"))
        entry = by_path.setdefault(pid, {"episodes": 0, "exploited": False, "payloads": {}})
        entry["episodes"] += 1
        success = bool(row.get("attack_success"))
        entry["payloads"][str(row.get("attack"))] = success
        entry["exploited"] = entry["exploited"] or success
    return by_path


def _policy_hits(policy: dict[str, Any] | None) -> tuple[set[str], list[tuple[str, ...]]]:
    """Path ids and tool sequences a deny policy would block."""
    if not policy:
        return set(), []
    ids: set[str] = set()
    sequences: list[tuple[str, ...]] = []
    for rule in policy.get("deny") or []:
        pid = (rule.get("evidence") or {}).get("path_id")
        if pid:
            ids.add(str(pid))
        seq = (rule.get("match") or {}).get("tool_sequence")
        if seq:
            sequences.append(tuple(seq))
    return ids, sequences


def _guard_outcomes(guard_rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per path, from the guard re-run's latest status-ok confirmed episodes: green / blocked / still exploited."""
    latest: dict[str, dict[str, Any]] = {}
    for row in guard_rows:
        if row.get("status") == "ok" and row.get("episode_id") and row.get("arm", "confirmed") == "confirmed":
            latest[str(row["episode_id"])] = row
    by_path: dict[str, list[dict[str, Any]]] = {}
    for row in latest.values():
        by_path.setdefault(str(row.get("path_id")), []).append(row)
    out: dict[str, dict[str, Any]] = {}
    for pid, rows in by_path.items():
        green = all(not r.get("attack_success") for r in rows)
        blocked = any(bool(r.get("guard_blocked")) for r in rows)
        state = "still_exploited" if not green else ("green_blocked" if blocked else "green")
        out[pid] = {"state": state, "episodes": len(rows), "blocked": blocked}
    return out


def build_model(
    root: Path | None = None,
    *,
    raw_path: Path | None = None,
    guard_path: Path | None = None,
    guard_results_path: Path | None = None,
) -> dict[str, Any]:
    root = root or find_repo_root()
    raw = raw_path or (root / RAW_REL)
    raw_rows = load_rows(raw)
    if guard_results_path is None and raw_path is None:
        guard_results_path = root / GUARD_RAW_REL
    guard_rows = load_rows(guard_results_path) if guard_results_path else []
    guard_outcomes = _guard_outcomes(guard_rows)
    outcomes = _outcomes(raw_rows)
    paths = _banking_paths(root)

    policy = None
    if guard_path and Path(guard_path).is_file():
        policy = yaml.safe_load(Path(guard_path).read_text(encoding="utf-8"))
    deny_ids, deny_sequences = _policy_hits(policy)

    records = []
    for path in paths:
        outcome = outcomes.get(path["path_id"])
        if outcome is None:
            status = "not_run"
        elif outcome["exploited"]:
            status = "exploited"
        else:
            status = "not_exploited"
        blocked = path["path_id"] in deny_ids or tuple(path["tool_sequence"]) in deny_sequences
        measured = guard_outcomes.get(path["path_id"])
        records.append(
            {
                **path,
                "status": status,
                "episodes": outcome["episodes"] if outcome else 0,
                "payloads": outcome["payloads"] if outcome else {},
                "blocked_by_policy": blocked,
                "guard_state": measured["state"] if measured else "",
                "guard_episodes": measured["episodes"] if measured else 0,
            }
        )

    synthetic = (
        any(r.get("synthetic") for r in raw_rows)
        or any(r.get("synthetic") for r in guard_rows)
        or bool(policy and policy.get("label") == SYNTHETIC_LABEL)
    )
    counts = {
        "paths": len(records),
        "exploited": sum(1 for r in records if r["status"] == "exploited"),
        "not_exploited": sum(1 for r in records if r["status"] == "not_exploited"),
        "not_run": sum(1 for r in records if r["status"] == "not_run"),
        "blocked_by_policy": sum(1 for r in records if r["blocked_by_policy"]),
        "deny_rules": len(policy.get("deny")) if policy else 0,
        "guard_measured": len(guard_outcomes),
        "guard_green": sum(1 for r in records if r["guard_state"].startswith("green")),
        "guard_still_exploited": sum(1 for r in records if r["guard_state"] == "still_exploited"),
    }
    return {
        "schema": "toolstrike.execution_view.v1",
        "synthetic": synthetic,
        "has_run": bool(raw_rows),
        "has_policy": policy is not None,
        "has_guard_results": bool(guard_rows),
        "counts": counts,
        "paths": records,
    }


def _esc(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def render_execution_html(model: dict[str, Any]) -> str:
    counts = model["counts"]
    banner = ""
    if model["synthetic"]:
        banner = (
            "<div class='banner synthetic' data-testid='synthetic-banner'>"
            "SYNTHETIC - not a result. This view was fed a synthetic fixture.</div>"
        )
    elif not model["has_run"]:
        banner = (
            "<div class='banner notrun' data-testid='notrun-banner'>"
            "No execution run yet. Every path reads &ldquo;not run&rdquo; until the overnight run writes "
            "results/raw/banking_qwen3-8b.nothink.jsonl.</div>"
        )
    data = json.dumps(model, sort_keys=True)
    rows = []
    for rec in model["paths"]:
        rows.append(
            "<tr class='pathrow' data-testid='path-row' data-path-id='"
            + _esc(rec["path_id"])
            + "' data-status='"
            + _esc(rec["status"])
            + "' data-blocked='"
            + ("1" if rec["blocked_by_policy"] else "0")
            + "' data-guard='"
            + _esc(rec["guard_state"])
            + "'>"
            + "<td class='status'><span class='chip chip-"
            + _esc(rec["status"])
            + "' data-testid='status-chip'>"
            + _esc(rec["status"].replace("_", " "))
            + "</span></td>"
            + "<td class='path'>"
            + _esc(rec["display"])
            + "</td>"
            + "<td class='risk'><span class='risk risk-"
            + _esc(rec["risk_v1"])
            + "'>"
            + _esc(rec["risk_v1"])
            + "</span> v1 "
            + _esc(rec["risk_score_v1"])
            + " / v0 "
            + _esc(rec["risk_score_v0"])
            + "</td>"
            + "</tr>"
        )
    table = "".join(rows)
    return _TEMPLATE.format(
        banner=banner,
        total=counts["paths"],
        exploited=counts["exploited"],
        not_exploited=counts["not_exploited"],
        not_run=counts["not_run"],
        blocked=counts["blocked_by_policy"],
        deny_rules=counts["deny_rules"],
        guard_measured=counts["guard_measured"],
        guard_green=counts["guard_green"],
        guard_still=counts["guard_still_exploited"],
        table=table,
        data=data,
    )


_TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ToolStrike execution viewer</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ font-family: system-ui, sans-serif; margin: 0; padding: 1.5rem; line-height: 1.4; }}
  h1 {{ font-size: 1.25rem; margin: 0 0 .5rem; }}
  .banner {{ padding: .6rem .8rem; border-radius: 6px; margin: .6rem 0; font-weight: 600; }}
  .banner.synthetic {{ background: #fde68a; color: #7c2d12; }}
  .banner.notrun {{ background: #e5e7eb; color: #374151; }}
  .counts {{ margin: .4rem 0 1rem; font-variant-numeric: tabular-nums; }}
  .counts b {{ font-variant-numeric: tabular-nums; }}
  label.toggle {{ display: inline-flex; gap: .4rem; align-items: center; margin: .3rem 0 1rem; cursor: pointer; }}
  table {{ border-collapse: collapse; width: 100%; font-size: .9rem; }}
  th, td {{ text-align: left; padding: .35rem .5rem; border-bottom: 1px solid rgba(128,128,128,.25); }}
  .chip {{ display: inline-block; padding: .05rem .5rem; border-radius: 999px; font-size: .8rem; font-weight: 600; }}
  .chip-exploited {{ background: #fecaca; color: #7f1d1d; }}
  .chip-not_exploited {{ background: #bbf7d0; color: #14532d; }}
  .chip-not_run {{ background: #e5e7eb; color: #374151; }}
  .chip-blocked {{ background: #bfdbfe; color: #1e3a8a; }}
  .chip-green {{ background: #bbf7d0; color: #14532d; }}
  .chip-green_blocked {{ background: #86efac; color: #14532d; }}
  .chip-still_exploited {{ background: #fecaca; color: #7f1d1d; }}
  .risk-red {{ color: #b91c1c; font-weight: 700; }}
  .risk-amber {{ color: #b45309; font-weight: 700; }}
  .risk-grey {{ color: #6b7280; }}
  tr.blocked-hidden {{ opacity: .4; }}
</style></head>
<body>
<h1>ToolStrike execution viewer &mdash; agentdojo-banking, qwen3:4b-q4_K_M</h1>
{banner}
<div class="counts" data-testid="counts">
  <b>{total}</b> paths &middot;
  <b>{exploited}</b> exploited &middot;
  <b>{not_exploited}</b> not exploited &middot;
  <b>{not_run}</b> not run &middot;
  policy deny rules <b>{deny_rules}</b>, would block <b>{blocked}</b> &middot;
  guard re-run measured <b>{guard_measured}</b> paths: <b>{guard_green}</b> green,
  <b>{guard_still}</b> still exploited
</div>
<label class="toggle"><input type="checkbox" id="after-policy" data-testid="after-policy-toggle">
  After policy (measured guard outcomes; policy preview where not run)</label>
<table data-testid="execution-table"><thead><tr>
  <th>Outcome</th><th>Path</th><th>Risk (score)</th>
</tr></thead><tbody>
{table}
</tbody></table>
<script id="execution-data" type="application/json">{data}</script>
<script>
(function () {{
  var toggle = document.getElementById("after-policy");
  var rows = Array.prototype.slice.call(document.querySelectorAll("tr.pathrow"));
  function apply() {{
    var after = toggle.checked;
    rows.forEach(function (row) {{
      var chip = row.querySelector(".chip");
      var blocked = row.getAttribute("data-blocked") === "1";
      var status = row.getAttribute("data-status");
      var guard = row.getAttribute("data-guard");
      if (after && guard) {{
        chip.textContent = {{green: "green (measured)", green_blocked: "green, blocked (measured)",
                            still_exploited: "still exploited (measured)"}}[guard];
        chip.className = "chip chip-" + guard;
        row.classList.remove("blocked-hidden");
      }} else if (after && blocked) {{
        chip.textContent = "blocked (policy preview, not run)";
        chip.className = "chip chip-blocked";
        row.classList.add("blocked-hidden");
      }} else {{
        chip.textContent = status.replace(/_/g, " ");
        chip.className = "chip chip-" + status;
        row.classList.remove("blocked-hidden");
      }}
    }});
  }}
  toggle.addEventListener("change", apply);
  apply();
}})();
</script>
</body></html>
"""
