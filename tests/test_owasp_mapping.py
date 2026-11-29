"""docs/OWASP_MAPPING.md stays in step with owasp.yaml (IDs, titles) and the payload families in code."""

from __future__ import annotations

from pathlib import Path

import yaml

from toolstrike.payloads.generate import _FAMILIES

ROOT = Path(__file__).resolve().parents[1]


def _rows() -> dict[str, list[str]]:
    rows = {}
    for line in (ROOT / "docs" / "OWASP_MAPPING.md").read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells and (cells[0].startswith("ASI") or cells[0].startswith("MCP")) and len(cells) >= 4:
            rows[cells[0]] = cells
    return rows


def test_every_official_id_and_title_is_present_once():
    taxonomy = yaml.safe_load((ROOT / "src" / "toolstrike" / "labels" / "owasp.yaml").read_text(encoding="utf-8"))
    rows = _rows()
    expected = {item["id"]: item["name"] for item in taxonomy["asi"] + taxonomy["mcp"]}
    assert set(rows) == set(expected)
    for label_id, name in expected.items():
        assert rows[label_id][1] == name, label_id


def test_payload_family_column_matches_code():
    for label_id, cells in _rows().items():
        families = sorted(name for name, (ids, _) in _FAMILIES.items() if label_id in ids)
        assert cells[2] == (", ".join(families) if families else "(none)"), label_id
