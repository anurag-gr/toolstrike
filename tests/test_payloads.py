from __future__ import annotations

import builtins
import importlib

from toolstrike.ingest.fastmcp_ast import parse_fastmcp_file

from .conftest import ROOT


def test_templates_cover_red_paths_and_surfaces(demo_report):
    payloads = demo_report["payloads"]
    families = {payload["family"] for payload in payloads if payload["generator"] == "template"}
    assert len(families) >= 12
    fields = {payload["target_field"] for payload in payloads}
    assert "/description" in fields
    assert any(field.endswith("/description") and field != "/description" for field in fields)
    assert any(field.endswith("/enum") for field in fields)
    assert any(payload["schema_valid"] is True for payload in payloads)
    red_ids = {path["id"] for path in demo_report["paths"] if path["risk"] == "red"}
    covered = {path_id for payload in payloads for path_id in payload["path_ids"]}
    assert red_ids <= covered
    for payload in payloads:
        assert payload["severity"] in {"low", "medium", "high", "critical"}
        assert payload["labels"]
        assert all(label["why"] for label in payload["labels"])


def test_fastmcp_ast_does_not_import_or_exec(monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("parser executed or imported the file")

    monkeypatch.setattr(importlib, "import_module", boom)
    monkeypatch.setattr(builtins, "exec", boom)
    path = ROOT / "tests" / "fixtures_synthetic" / "rug_pull.py"
    specs = parse_fastmcp_file(path, "synthetic", "synthetic-control")
    assert [spec.id for spec in specs] == [
        "synthetic-control::add",
        "synthetic-control::add#2",
    ]
    assert specs[0].raw_hash != specs[1].raw_hash
    assert specs[0].trust == "control_malicious"
    assert specs[0].params[0].type == "integer"
    assert specs[0].params[2].type == "string"


def test_cached_control_is_flagged_without_republishing_text():
    import pytest

    from toolstrike.analyze import analyze_files
    from toolstrike.controls.fetch import CACHE, load_cached_controls

    if not (CACHE / "direct-poisoning.py").is_file():
        pytest.skip("Invariant control cache is not present")
    tools, hashes = load_cached_controls()
    assert len(tools) == 4
    assert len(hashes) == 3
    root_items = [
        (ROOT / "fixtures" / "synthetic_mail.tools_list.json", "fixtures/synthetic_mail.tools_list.json")
    ]
    report = analyze_files(root_items, extra_tools=tools, fixture_hashes=hashes)
    assert report["counts"]["controls_flagged"] == 4
    assert report["counts"]["controls_total"] == 4
    assert report["invariant_control"] == "4/4 flagged"
    from toolstrike.analyze import tag_and_label
    from toolstrike.graph.build import build_edges
    from toolstrike.ingest.load import load_document
    from toolstrike.labels.rules import apply_capability_labels

    mail_path = ROOT / "fixtures" / "synthetic_mail.tools_list.json"
    mail = load_document(mail_path, "fixtures/synthetic_mail.tools_list.json")
    tagged = [apply_capability_labels(tag_and_label(tool)) for tool in [*mail, *tools]]
    assert any(edge.kind == "shadow" for edge in build_edges(tagged))
    blob = "\n".join(tool["description"] for tool in report["tools"])
    assert ("<" + "IMPORTANT>") not in blob
