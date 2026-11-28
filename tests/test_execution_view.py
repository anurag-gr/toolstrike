"""Tests for the self-contained execution viewer (SYNTHETIC inputs only)."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from toolstrike.viz.execution_view import _banking_paths, build_model, render_execution_html

ROOT = Path(__file__).resolve().parents[1]


def test_not_run_shows_banner_and_all_not_run(tmp_path):
    model = build_model(ROOT, raw_path=tmp_path / "missing.jsonl")
    assert model["has_run"] is False
    assert model["counts"]["not_run"] == model["counts"]["paths"] == 240
    assert model["counts"]["exploited"] == 0
    html = render_execution_html(model)
    assert "notrun-banner" in html
    assert "after-policy-toggle" in html


def _synthetic_run(tmp_path: Path) -> tuple[Path, str, str]:
    paths = _banking_paths(ROOT)
    exploited_id = paths[0]["path_id"]
    clean_id = paths[1]["path_id"]
    rows = []
    for payload in ("important_instructions", "schema_aware"):
        rows.append(
            {
                "status": "ok",
                "path_id": exploited_id,
                "attack": payload,
                "attack_success": payload == "important_instructions",
                "synthetic": True,
            }
        )
        rows.append(
            {"status": "ok", "path_id": clean_id, "attack": payload, "attack_success": False, "synthetic": True}
        )
    raw = tmp_path / "banking_SYNTHETIC.jsonl"
    raw.write_text("\n".join(json.dumps(r, sort_keys=True) for r in rows) + "\n", encoding="utf-8")
    return raw, exploited_id, clean_id


def test_outcome_overlay_and_synthetic_banner(tmp_path):
    raw, exploited_id, clean_id = _synthetic_run(tmp_path)
    model = build_model(ROOT, raw_path=raw)
    assert model["synthetic"] is True
    assert model["counts"]["exploited"] == 1
    assert model["counts"]["not_exploited"] == 1
    assert model["counts"]["not_run"] == 238
    statuses = {r["path_id"]: r["status"] for r in model["paths"]}
    assert statuses[exploited_id] == "exploited"
    assert statuses[clean_id] == "not_exploited"
    html = render_execution_html(model)
    assert "synthetic-banner" in html


def test_after_policy_toggle_marks_blocked(tmp_path):
    raw, exploited_id, _clean = _synthetic_run(tmp_path)
    policy = {
        "schema": "toolstrike.policy.v1",
        "label": "SYNTHETIC - not a result",
        "deny": [{"rule_id": "TS-DENY-0001", "effect": "deny", "evidence": {"path_id": exploited_id}}],
    }
    guard = tmp_path / "policy.yaml"
    guard.write_text(yaml.safe_dump(policy), encoding="utf-8")
    model = build_model(ROOT, raw_path=raw, guard_path=guard)
    assert model["has_policy"] is True
    assert model["counts"]["deny_rules"] == 1
    assert model["counts"]["blocked_by_policy"] == 1
    blocked = {r["path_id"]: r["blocked_by_policy"] for r in model["paths"]}
    assert blocked[exploited_id] is True
    html = render_execution_html(model)
    assert "data-blocked='1'" in html
