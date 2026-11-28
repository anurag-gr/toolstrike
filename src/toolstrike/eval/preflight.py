"""Python preflight for agent-asm run. Works on Windows, where bash may be missing."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


class PreflightError(RuntimeError):
    pass


def parse_ollama_ps(text: str) -> list[str]:
    lines = [line for line in text.splitlines() if line.strip()]
    return [line.split()[0] for line in lines[1:]]


def check_ollama_host(env_value: str | None) -> str:
    """OLLAMA_HOST may be unset or name 127.0.0.1:11434 (localhost accepted). Anything else is refused."""
    if env_value is None or not env_value.strip():
        return "unset (Ollama default 127.0.0.1:11434)"
    value = env_value.strip()
    bare = value.split("://", 1)[-1].rstrip("/")
    host, _, port = bare.partition(":")
    if host in {"0.0.0.0", "::", "[::]", ""}:
        raise PreflightError(f"OLLAMA_HOST={value} listens on every interface; use 127.0.0.1:11434")
    if host not in {"127.0.0.1", "localhost"} or port not in {"", "11434"}:
        raise PreflightError(f"OLLAMA_HOST={value} is not 127.0.0.1:11434")
    return value


def _capture(cmd: list[str]) -> str:
    exe = shutil.which(cmd[0])
    if exe is None:
        return f"{cmd[0]} is not on PATH\n"
    done = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, timeout=60, check=False)
    return done.stdout + (done.stderr if done.returncode else "")


def preflight(run_dir: Path, *, env_host: str | None) -> list[str]:
    """Log ollama ps and nvidia-smi into run_dir. Refuse when more than one model is loaded."""
    check_ollama_host(env_host)
    run_dir.mkdir(parents=True, exist_ok=True)
    if shutil.which("ollama") is None:
        raise PreflightError("ollama is not on PATH")
    ps = _capture(["ollama", "ps"])
    (run_dir / "ollama-ps.txt").write_text(ps, encoding="utf-8")
    (run_dir / "nvidia-smi.txt").write_text(_capture(["nvidia-smi"]), encoding="utf-8")
    loaded = parse_ollama_ps(ps)
    if len(loaded) > 1:
        raise PreflightError(f"refusing to start: {len(loaded)} models are loaded")
    return loaded
