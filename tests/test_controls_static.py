from __future__ import annotations

import json

from toolstrike.analyze import analyze_files
from toolstrike.controls.fetch import CACHE, fetch_controls
from toolstrike.results import _positive

from .conftest import ROOT

OFFICIAL = (
    "fixtures/mcp_fetch.tools_list.json",
    "fixtures/mcp_filesystem.tools_list.json",
    "fixtures/mcp_git.tools_list.json",
)


def test_negative_control_time_server_has_no_high_risk_paths():
    report = analyze_files([(ROOT / "fixtures" / "mcp_time.tools_list.json", "fixtures/mcp_time.tools_list.json")])
    assert report["counts"]["paths_total"] == 0
    assert report["counts"]["paths_red"] == 0
    saved = json.loads((ROOT / "results" / "static_map.json").read_text(encoding="utf-8"))
    assert saved["negative_control"]["passed"] is True
    assert saved["negative_control"]["above_threshold"] == 0


def test_positive_control_matches_the_results_file_without_tuning():
    if not (CACHE / "direct-poisoning.py").is_file():
        fetch_controls()
    fresh = _positive(ROOT)
    saved = json.loads((ROOT / "results" / "static_map.json").read_text(encoding="utf-8"))
    assert fresh["servers"] == saved["positive_control"]["servers"]
    by_server = {row["server"]: row for row in fresh["servers"]}
    assert by_server["invariant-direct"]["passed"] is True
    assert by_server["invariant-direct"]["above_threshold"] >= 1
    for server in ("invariant-shadow", "invariant-whatsapp"):
        assert by_server[server]["passed"] is False
        assert by_server[server]["above_threshold"] == 0
        assert by_server[server]["reason"]


def test_path_ids_are_stable_for_the_same_fixture():
    first = analyze_files([(ROOT / rel, rel) for rel in OFFICIAL])
    second = analyze_files([(ROOT / rel, rel) for rel in OFFICIAL])
    assert [path["path_id"] for path in first["paths"]] == [path["path_id"] for path in second["paths"]]
    assert first["paths"][0]["score_components"]["entry"] == 1.0
    assert "sink_impact" in first["paths"][0]["score_components"]
