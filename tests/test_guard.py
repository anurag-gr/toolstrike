"""Fail if a vendored control PoC lands in the tree.

docs/DESIGN.md and docs/WEEK1_BRIEF.md quote the indicator strings on purpose.
The check skips those design docs and looks everywhere else.
"""

from __future__ import annotations

from .conftest import ROOT

NEEDLE_A = "<" + "IMPORTANT>"
NEEDLE_B = "id_" + "rsa"
SKIP_DIRS = {
    ".git",
    ".venv",
    "out",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "docs",
    "fixtures_synthetic",
}


def test_control_poc_is_not_vendored():
    hits = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(ROOT).parts):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            text = path.read_text(encoding="utf-8", errors="ignore")
        if NEEDLE_A in text and NEEDLE_B in text:
            hits.append(str(path.relative_to(ROOT)))
    assert hits == []
