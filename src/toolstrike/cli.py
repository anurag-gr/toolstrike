"""agent-asm command line."""

from __future__ import annotations

import sys
import time
import webbrowser
from pathlib import Path
from typing import Any

import typer

from toolstrike.analyze import analyze_files
from toolstrike.graph.score import quantize
from toolstrike.ids import dumps
from toolstrike.repo import (
    CONTROLS_HINT,
    DEMO_FIXTURES,
    file_sha256,
    find_repo_root,
    git_sha,
    source_ref_for,
)
from toolstrike.viz.export import render_html

app = typer.Typer(add_completion=False, no_args_is_help=True)


@app.callback()
def main() -> None:
    """Map risky tool-call paths in AI agent tool schemas."""


@app.command()
def demo(
    no_controls: bool = typer.Option(
        False,
        "--no-controls",
        help="Skip the Invariant control hint and use the official fixtures only.",
    ),
    open_browser: bool = typer.Option(False, "--open", help="Open the HTML report in a browser."),
    out: Path = typer.Option(Path("out"), "-o", "--out", help="Directory for the report files."),
) -> None:
    """Ingest the week-1 MCP fixtures and write the interactive graph."""
    root = find_repo_root()
    items = _existing(root, DEMO_FIXTURES)
    _write(items, out, hint=not no_controls, root=root)
    if open_browser:
        html_path = (out / "toolstrike-report.html").resolve()
        webbrowser.open(html_path.as_uri())


@app.command()
def scan(
    inputs: list[Path] = typer.Argument(..., help="MCP tools/list JSON or OpenAPI documents."),
    out: Path = typer.Option(Path("out"), "-o", "--out", help="Directory for the report files."),
) -> None:
    """Ingest the given schema files and write the same report as demo."""
    root = _root_or_cwd()
    items: list[tuple[Path, str]] = []
    for raw in inputs:
        path = raw if raw.is_file() else None
        if path is None:
            raise typer.BadParameter(f"not a file: {raw}")
        items.append((path, source_ref_for(path, root)))
    _write(items, out, hint=False, root=root)


def _existing(root: Path, relative: tuple[str, ...]) -> list[tuple[Path, str]]:
    items: list[tuple[Path, str]] = []
    for rel in relative:
        path = root / rel
        if not path.is_file():
            raise typer.BadParameter(f"missing fixture {rel}")
        items.append((path, rel))
    return items


def _root_or_cwd() -> Path:
    try:
        return find_repo_root()
    except FileNotFoundError:
        return Path.cwd()


def _write(items: list[tuple[Path, str]], out: Path, *, hint: bool, root: Path) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        report = analyze_files(items)
    except ValueError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    elapsed = quantize(time.perf_counter() - started)
    out.mkdir(parents=True, exist_ok=True)
    report_path = out / "report.json"
    html_path = out / "toolstrike-report.html"
    manifest_path = out / "manifest.json"
    report_path.write_text(dumps(report), encoding="utf-8")
    html_path.write_text(render_html(report), encoding="utf-8")
    manifest = {
        "argv": list(sys.argv),
        "controls": {},
        "counts": report["counts"],
        "elapsed_s": elapsed,
        "fixtures": {ref: file_sha256(path) for path, ref in items},
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "invariant_control": "not loaded",
        "llm": "none",
        "toolstrike_sha": git_sha(root),
    }
    manifest_path.write_text(dumps(manifest), encoding="utf-8")
    if hint:
        typer.echo(CONTROLS_HINT)
    counts = report["counts"]
    typer.echo(
        "tools={tools} paths={paths_total} red={paths_red} "
        "amber={paths_amber} grey={paths_grey}".format(**counts)
    )
    return report
