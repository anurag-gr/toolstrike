"""The SYNTHETIC execution-view preview renders (no browser needed)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_preview():
    path = ROOT / "scripts" / "make_execution_preview.py"
    spec = importlib.util.spec_from_file_location("make_execution_preview", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_preview_html_is_synthetic_and_has_toggle():
    module = _load_preview()
    module.main()
    html = module.OUT_HTML.read_text(encoding="utf-8")
    assert "synthetic-banner" in html
    assert "after-policy-toggle" in html
    assert "SYNTHETIC - not a result" in html
