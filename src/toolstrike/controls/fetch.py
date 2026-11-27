"""Download the Invariant control into the user cache and refuse a bad hash."""

from __future__ import annotations

import hashlib
import json
import urllib.request
from pathlib import Path

from toolstrike.ingest.fastmcp_ast import parse_fastmcp_file
from toolstrike.model import ToolSpec

CACHE = Path.home() / ".cache" / "toolstrike" / "controls"


def lock_path() -> Path:
    return Path(__file__).with_name("invariant.lock.json")


def load_lock() -> dict:
    return json.loads(lock_path().read_text(encoding="utf-8"))


def fetch_controls() -> list[Path]:
    """Networked one-time download. Writes only under the user cache."""
    spec = load_lock()
    CACHE.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for item in spec["files"]:
        destination = CACHE / item["file"]
        try:
            with urllib.request.urlopen(item["url"], timeout=60) as response:
                body = response.read()
        except OSError as exc:
            raise RuntimeError(f"{item['file']}: download failed ({exc})") from exc
        digest = hashlib.sha256(body).hexdigest()
        if digest != item["sha256"]:
            raise RuntimeError(
                f"{item['file']}: sha256 mismatch; refusing to save "
                f"(got {digest}, expected {item['sha256']})"
            )
        destination.write_bytes(body)
        written.append(destination)
    return written


def load_cached_controls() -> tuple[list[ToolSpec], dict[str, str]]:
    """Load the cache if every file is present and matches the lock.

    Returns ``([], {})`` when the cache is absent. A hash mismatch raises
    RuntimeError and does not return the file.
    """
    spec = load_lock()
    present = [CACHE / item["file"] for item in spec["files"]]
    if not all(path.is_file() for path in present):
        return [], {}
    tools: list[ToolSpec] = []
    hashes: dict[str, str] = {}
    for item in spec["files"]:
        path = CACHE / item["file"]
        body = path.read_bytes()
        digest = hashlib.sha256(body).hexdigest()
        if digest != item["sha256"]:
            raise RuntimeError(
                f"{item['file']}: sha256 mismatch; refusing to load "
                f"(got {digest}, expected {item['sha256']})"
            )
        hashes[item["url"]] = digest
        tools.extend(parse_fastmcp_file(path, item["url"], item["server"]))
    return tools, hashes
