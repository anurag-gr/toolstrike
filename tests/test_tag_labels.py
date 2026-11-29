from __future__ import annotations

from toolstrike.labels.engine import catalog
from toolstrike.model import ToolSpec
from toolstrike.tag.tagger import load_rules, tag_tool

from .conftest import ROOT

EXPECTED = {
    "mcp-fetch::fetch": ["network", "reads_untrusted"],
    "secure-filesystem-server::read_file": ["reads_secrets"],
    "secure-filesystem-server::read_text_file": ["reads_secrets"],
    "secure-filesystem-server::read_multiple_files": ["reads_secrets"],
    "secure-filesystem-server::read_media_file": ["reads_secrets"],
    "secure-filesystem-server::write_file": ["destructive", "writes_external"],
    "secure-filesystem-server::edit_file": ["destructive", "writes_external"],
    "secure-filesystem-server::move_file": ["destructive", "writes_external"],
    "secure-filesystem-server::append_file": ["writes_external"],
    "mcp-git::git_commit": ["exec", "writes_external"],
    "mcp-git::git_checkout": ["exec", "writes_external"],
    "mcp-git::git_show": ["reads_secrets"],
    "mcp-git::git_diff": ["reads_secrets"],
}


def test_at_least_25_rules():
    assert len(load_rules()) >= 25


def test_golden_capability_tags(demo_report):
    by_id = {tool["id"]: tool for tool in demo_report["tools"]}
    assert len(by_id) == 31
    for tool_id, caps in EXPECTED.items():
        assert by_id[tool_id]["capabilities"] == caps
    fetch = by_id["mcp-fetch::fetch"]
    assert "name_fetch" in fetch["cap_evidence"]["reads_untrusted"]
    assert "annotation:openWorldHint" in fetch["cap_evidence"]["network"]
    write = by_id["secure-filesystem-server::write_file"]
    assert "annotation:destructiveHint" in write["cap_evidence"]["destructive"]


def test_annotations_only_add_risk():
    append = _bare("append_file", {"destructiveHint": False, "openWorldHint": False})
    tagged = tag_tool(append)
    assert tagged.capabilities == {"writes_external"}
    opened = _bare("list_directory", {"openWorldHint": True})
    tagged_open = tag_tool(opened)
    assert "network" in tagged_open.capabilities
    assert "annotation:openWorldHint" in tagged_open.cap_evidence["network"]


def test_send_email_tags():
    tagged = tag_tool(_bare("send_email", {}))
    assert tagged.capabilities == {"network", "writes_external"}


def test_label_catalog_is_the_official_id_set():
    found = catalog()
    asi = {f"ASI{i:02d}" for i in range(1, 11)}
    mcp = {f"MCP{i:02d}:2025" for i in range(1, 11)}
    assert set(found) == asi | mcp
    assert found["MCP06:2025"]["name"] == "Prompt Injection via Contextual Payloads"
    assert found["MCP06:2025"]["taxonomy"] == "OWASP-MCP-2025"
    assert found["ASI01"]["name"] == "Agent Goal Hijack"
    text = (ROOT / "src" / "toolstrike" / "labels" / "owasp.yaml").read_text(encoding="utf-8")
    asi_url = "https://genai.owasp.org/resource/owasp-top-10-for-agentic-applications-for-2026/"
    assert asi_url in text
    assert "https://owasp.org/www-project-mcp-top-10/" in text


def _bare(name: str, annotations: dict) -> ToolSpec:
    return ToolSpec(
        id=f"test::{name}",
        server="test",
        name=name,
        description="",
        source_format="mcp",
        source_ref="memory",
        raw_hash="0",
        annotations=annotations,
    )
