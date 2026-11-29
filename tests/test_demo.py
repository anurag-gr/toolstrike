from __future__ import annotations

import json
import re
import socket

from typer.testing import CliRunner

from toolstrike.cli import app
from toolstrike.ids import dumps
from toolstrike.repo import CONTROLS_HINT
from toolstrike.viz.export import header_text, render_html

from .conftest import ROOT

runner = CliRunner()


def test_html_is_self_contained_and_uses_report_counts(demo_report):
    html = render_html(demo_report)
    assert len(html.encode("utf-8")) <= 5_000_000
    assert header_text(demo_report) in html
    assert "Invariant control: not loaded" in html
    assert f"{demo_report['counts']['paths_red']} red" in html
    testids = (
        "header-counts",
        "side-panel",
        "graph",
        "red-only",
        "show-all",
        "show-controls",
        "play-attack",
        "path-id",
        "score-components",
        "owasp-ids",
        "execution-result",
    )
    for testid in testids:
        assert f'data-testid="{testid}"' in html
    total = demo_report["counts"]["paths_total"]
    assert f"show all {total} paths" in html
    assert "execution result: not executed" in html
    assert "score components entry" in html
    for match in re.finditer(r"<(script|link)\b[^>]*>", html, re.IGNORECASE):
        assert re.search(r"""(?:src|href)\s*=\s*['"]https?://""", match.group(0), re.I) is None
    assert "vis-network" in html
    assert "@version 9.1.9" in html


def test_demo_is_deterministic_and_offline(tmp_path, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("demo opened a socket")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    first = tmp_path / "a"
    second = tmp_path / "b"
    one = runner.invoke(app, ["demo", "--no-controls", "-o", str(first)])
    two = runner.invoke(app, ["demo", "--no-controls", "-o", str(second)])
    assert one.exit_code == 0, one.output
    assert two.exit_code == 0, two.output
    assert CONTROLS_HINT not in one.output
    assert (first / "report.json").read_bytes() == (second / "report.json").read_bytes()
    html_a = (first / "toolstrike-report.html").read_bytes()
    html_b = (second / "toolstrike-report.html").read_bytes()
    assert html_a == html_b
    left = json.loads((first / "manifest.json").read_text(encoding="utf-8"))
    right = json.loads((second / "manifest.json").read_text(encoding="utf-8"))
    for manifest in (left, right):
        assert manifest["llm"] == "none"
        assert manifest["invariant_control"] == "not loaded"
        assert manifest["counts"]["tools"] == 33
        assert manifest["counts"]["red_threshold"] == 0.6
        assert set(manifest["fixtures"]) == {
            "fixtures/mcp_fetch.tools_list.json",
            "fixtures/mcp_filesystem.tools_list.json",
            "fixtures/mcp_git.tools_list.json",
            "fixtures/synthetic_mail.tools_list.json",
        }
        assert (first / "paths.jsonl").is_file()
        assert (first / "payloads.jsonl").is_file()
    left.pop("generated_at")
    right.pop("generated_at")
    left.pop("elapsed_s")
    right.pop("elapsed_s")
    assert left == right
    report = json.loads((first / "report.json").read_text(encoding="utf-8"))
    assert dumps(report).encode() == (first / "report.json").read_bytes()


def test_demo_without_controls_prints_one_hint(tmp_path, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("demo opened a socket")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr("toolstrike.controls.fetch.CACHE", tmp_path / "empty-cache")
    result = runner.invoke(app, ["demo", "-o", str(tmp_path / "out")])
    assert result.exit_code == 0, result.output
    assert result.stdout.count(CONTROLS_HINT) == 1


def test_scan_openapi(tmp_path):
    target = ROOT / "fixtures" / "openapi_petstore3.json"
    result = runner.invoke(app, ["scan", str(target), "-o", str(tmp_path / "pet")])
    assert result.exit_code == 0, result.output
    report = json.loads((tmp_path / "pet" / "report.json").read_text(encoding="utf-8"))
    assert report["counts"]["tools"] == 19


def test_map_and_view(tmp_path):
    target = ROOT / "fixtures" / "mcp_time.tools_list.json"
    mapped = tmp_path / "mapped"
    result = runner.invoke(app, ["map", str(target), "-o", str(mapped)])
    assert result.exit_code == 0, result.output
    report = json.loads((mapped / "report.json").read_text(encoding="utf-8"))
    assert report["counts"]["paths_red"] == 0
    viewed = runner.invoke(app, ["view", str(mapped)])
    assert viewed.exit_code == 0, viewed.output
    html = (mapped / "toolstrike-report.html").read_text(encoding="utf-8")
    assert "show all 0 paths" in html
    assert "not executed" in html


def test_policy_command_writes_yaml(tmp_path):
    out = tmp_path / "policy.yaml"
    result = runner.invoke(app, ["policy", "-o", str(out)])
    assert result.exit_code == 0, result.output
    assert out.is_file()
    import yaml

    doc = yaml.safe_load(out.read_text(encoding="utf-8"))
    assert doc["schema"] == "toolstrike.policy.v1"
    from toolstrike.execution import RAW_REL
    from toolstrike.repo import find_repo_root

    if (find_repo_root() / RAW_REL).is_file():
        # official run present: one deny rule per confirmed path, labeled with the run's model
        assert doc["confirmed_paths"] == len(doc["deny"]) > 0
        assert all("qwen3:8b" in rule["reason"] for rule in doc["deny"])
    else:
        # no raw run -> nothing confirmed, nothing denied
        assert doc["confirmed_paths"] == 0
