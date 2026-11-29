"""nvidia-smi compute-app parsing and the optional WDDM display-process allowlist."""

from __future__ import annotations

import os
from pathlib import Path

DISPLAY_PROCESS_NAMES = frozenset({"dwm.exe", "explorer.exe"})


def parse_compute_apps(text: str) -> list[str]:
    """Parse `nvidia-smi --query-compute-apps=pid,process_name --format=csv,noheader`."""
    found: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        lower = line.lower()
        if lower.startswith("pid") or "no running processes" in lower or lower.startswith("mock"):
            continue
        found.append(line)
    return found


def lookup_process_name(pid: int) -> str | None:
    """Resolve a PID to a process name. Used when nvidia-smi hides dwm.exe as Insufficient Permissions."""
    try:
        if os.name == "nt":
            import subprocess

            done = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            rows = (done.stdout or "").strip().splitlines()
            if rows:
                return rows[0].strip().strip('"').split('","')[0].strip('"') or None
        comm = Path(f"/proc/{pid}/comm")
        if comm.is_file():
            return comm.read_text(encoding="utf-8").strip() or None
    except Exception:
        return None
    return None


def is_display_compute_line(line: str, lookup=lookup_process_name) -> bool:
    """True when a compute-apps line is only dwm.exe or explorer.exe (including PID lookup)."""
    parts = [item.strip() for item in line.split(",", 1)]
    pid = int(parts[0]) if parts and parts[0].isdigit() else None
    raw = parts[1] if len(parts) > 1 else line
    name = Path(raw.replace("\\", "/")).name.lower()
    if name in DISPLAY_PROCESS_NAMES:
        return True
    if pid is not None and lookup is not None:
        resolved = lookup(pid)
        if resolved and Path(str(resolved).replace("\\", "/")).name.lower() in DISPLAY_PROCESS_NAMES:
            return True
    return False


def blocking_compute_apps(text: str, *, allow_display_procs: bool, lookup=lookup_process_name) -> list[str]:
    apps = parse_compute_apps(text)
    if allow_display_procs:
        return [line for line in apps if not is_display_compute_line(line, lookup=lookup)]
    return apps
