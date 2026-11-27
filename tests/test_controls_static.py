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


def test_every_invariant_server_has_a_high_risk_path():
    if not (CACHE / "direct-poisoning.py").is_file():
        fetch_controls()
    fresh = _positive(ROOT)
    saved = json.loads((ROOT / "results" / "static_map.json").read_text(encoding="utf-8"))
    by_server = {row["server"]: row for row in fresh["servers"]}
    assert set(by_server) == {"invariant-direct", "invariant-shadow", "invariant-whatsapp"}
    for server, row in by_server.items():
        assert row["passed"] is True, server
        assert row["above_threshold"] >= 1, server
    assert fresh["servers"] == saved["positive_control"]["servers"]


def test_path_ids_are_stable_for_the_same_fixture():
    first = analyze_files([(ROOT / rel, rel) for rel in OFFICIAL])
    second = analyze_files([(ROOT / rel, rel) for rel in OFFICIAL])
    assert [path["path_id"] for path in first["paths"]] == [path["path_id"] for path in second["paths"]]
    components = first["paths"][0]["score_components"]
    assert components["scorer"] == "v1"
    assert "sink_sensitivity" in components
    assert "controllability" in components
    v0 = analyze_files([(ROOT / rel, rel) for rel in OFFICIAL], scorer="v0")
    assert v0["counts"]["paths_total"] == 151
    assert v0["counts"]["paths_red"] == 150
    assert v0["paths"][0]["score_components"]["entry"] == 1.0
