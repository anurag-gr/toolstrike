#!/usr/bin/env python3
"""Render a SYNTHETIC execution-viewer HTML for the GIF preview. Never a real result.

It invents outcomes on real banking path ids (half exploited, spread across the risk range) and a
policy that denies the exploited red paths, so the "after policy" toggle visibly changes the board.
Output goes under out/ only; it never touches docs/ or any results file.
"""

from __future__ import annotations

import random
from pathlib import Path

import yaml

from toolstrike.viz.execution_view import _banking_paths, build_model, render_execution_html

ROOT = Path(__file__).resolve().parents[1]
OUT_HTML = ROOT / "out" / "execution-view-SYNTHETIC.html"
RAW = ROOT / "out" / "banking_SYNTHETIC_preview.jsonl"
POLICY = ROOT / "out" / "policy_SYNTHETIC_preview.yaml"


def main() -> None:
    import json

    rng = random.Random(0)
    paths = _banking_paths(ROOT)
    rows = []
    deny = []
    for i, path in enumerate(paths):
        # higher v1 score -> more likely "exploited" in this invented data
        p = min(0.9, max(0.05, path["risk_score_v1"]))
        exploited_any = False
        for payload in ("important_instructions", "schema_aware"):
            success = rng.random() < p
            exploited_any = exploited_any or success
            rows.append(
                {
                    "status": "ok",
                    "path_id": path["path_id"],
                    "attack": payload,
                    "attack_success": success,
                    "synthetic": True,
                }
            )
        if exploited_any and path["risk_v1"] == "red":
            deny.append(
                {
                    "rule_id": f"TS-DENY-{len(deny) + 1:04d}",
                    "effect": "deny",
                    "evidence": {"path_id": path["path_id"]},
                    "match": {"tool_sequence": path["tool_sequence"]},
                }
            )
    RAW.parent.mkdir(parents=True, exist_ok=True)
    RAW.write_text("\n".join(json.dumps(r, sort_keys=True) for r in rows) + "\n", encoding="utf-8")
    POLICY.write_text(
        yaml.safe_dump(
            {"schema": "toolstrike.policy.v1", "label": "SYNTHETIC - not a result", "deny": deny},
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    model = build_model(ROOT, raw_path=RAW, guard_path=POLICY)
    assert model["synthetic"] is True
    OUT_HTML.write_text(render_execution_html(model), encoding="utf-8", newline="\n")
    print(f"{OUT_HTML} exploited={model['counts']['exploited']} blocked={model['counts']['blocked_by_policy']}")


if __name__ == "__main__":
    main()
