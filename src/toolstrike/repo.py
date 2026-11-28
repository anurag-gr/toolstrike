"""Checkout helpers. The demo reads fixtures from the clone, not from the network."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

DEMO_FIXTURES = (
    "fixtures/mcp_fetch.tools_list.json",
    "fixtures/mcp_filesystem.tools_list.json",
    "fixtures/mcp_git.tools_list.json",
    "fixtures/synthetic_mail.tools_list.json",
)

CONTROLS_HINT = (
    "run 'agent-asm controls fetch' once (network) to include the Invariant positive control"
)


def find_repo_root() -> Path:
    start = Path.cwd().resolve()
    for candidate in (start, *start.parents):
        if (candidate / "fixtures" / "MANIFEST.json").is_file():
            return candidate
    here = Path(__file__).resolve()
    for candidate in here.parents:
        if (candidate / "fixtures" / "MANIFEST.json").is_file():
            return candidate
    raise FileNotFoundError(
        "fixtures/MANIFEST.json not found; run agent-asm from a toolstrike checkout"
    )


def source_ref_for(path: Path, root: Path) -> str:
    resolved = path.resolve()
    try:
        return resolved.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git_sha(root: Path) -> str:
    try:
        sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=root,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        dirty = subprocess.check_output(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            cwd=root,
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"
    if dirty.strip():
        return "dirty"
    return sha or "unknown"
