from __future__ import annotations

from pathlib import Path

import pytest

from toolstrike.analyze import analyze_files

ROOT = Path(__file__).resolve().parents[1]
DEMO = (
    "fixtures/mcp_fetch.tools_list.json",
    "fixtures/mcp_filesystem.tools_list.json",
    "fixtures/mcp_git.tools_list.json",
)


@pytest.fixture(scope="session")
def demo_report():
    items = [(ROOT / rel, rel) for rel in DEMO]
    return analyze_files(items)
