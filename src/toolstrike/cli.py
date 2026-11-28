"""agent-asm command line."""

from __future__ import annotations

import json
import sys
import time
import webbrowser
from pathlib import Path
from typing import Any

import typer

from toolstrike.analyze import analyze_files
from toolstrike.controls.fetch import fetch_controls, load_cached_controls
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
from toolstrike.report_dist import write_distribution
from toolstrike.viz.export import render_html

report_app = typer.Typer(add_completion=False, help="Reports generated from report.json.")
controls_app = typer.Typer(add_completion=False, help="Invariant control cache. Content stays outside the repo.")

app = typer.Typer(add_completion=False, no_args_is_help=True)
app.add_typer(report_app, name="report")
app.add_typer(controls_app, name="controls")


@app.callback()
def main() -> None:
    """Map risky tool-call paths in AI agent tool schemas."""


@app.command()
def demo(
    no_controls: bool = typer.Option(
        False,
        "--no-controls",
        help="Do not load the cached Invariant control.",
    ),
    open_browser: bool = typer.Option(False, "--open", help="Open the HTML report in a browser."),
    llm: str = typer.Option("none", "--llm", help="Only 'none' works; it replays cache/llm if present."),
    out: Path = typer.Option(Path("out"), "-o", "--out", help="Directory for the report files."),
    scorer: str = typer.Option("v1", "--scorer", help="v1 weighted sum, or v0 sink weight only."),
) -> None:
    """Ingest the demo fixtures and write the interactive graph."""
    _require_offline_llm(llm)
    root = find_repo_root()
    items = _existing(root, DEMO_FIXTURES)
    extra, control_hashes, hint = _controls(no_controls)
    cache = root / "cache" / "llm"
    _write(
        items,
        out,
        hint=hint,
        root=root,
        extra_tools=extra,
        fixture_hashes=control_hashes,
        cache_dir=cache,
        scorer=scorer,
    )
    if open_browser:
        html_path = (out / "toolstrike-report.html").resolve()
        webbrowser.open(html_path.as_uri())


@app.command()
def scan(
    inputs: list[Path] = typer.Argument(..., help="MCP tools/list JSON or OpenAPI documents."),
    out: Path = typer.Option(Path("out"), "-o", "--out", help="Directory for the report files."),
    scorer: str = typer.Option("v1", "--scorer", help="v1 weighted sum, or v0 sink weight only."),
) -> None:
    """Ingest the given schema files and write the same report as demo."""
    root = _root_or_cwd()
    items: list[tuple[Path, str]] = []
    for raw in inputs:
        path = raw if raw.is_file() else None
        if path is None:
            raise typer.BadParameter(f"not a file: {raw}")
        items.append((path, source_ref_for(path, root)))
    _write(items, out, hint=False, root=root, extra_tools=[], fixture_hashes={}, cache_dir=None, scorer=scorer)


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


def _write(
    items: list[tuple[Path, str]],
    out: Path,
    *,
    hint: bool,
    root: Path,
    extra_tools: list | None = None,
    fixture_hashes: dict[str, str] | None = None,
    cache_dir: Path | None = None,
    scorer: str = "v1",
) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        report = analyze_files(
            items,
            extra_tools=extra_tools,
            fixture_hashes=fixture_hashes,
            cache_dir=cache_dir,
            scorer=scorer,
        )
    except (ValueError, RuntimeError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    elapsed = quantize(time.perf_counter() - started)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(dumps(report), encoding="utf-8", newline="\n")
    (out / "toolstrike-report.html").write_text(render_html(report), encoding="utf-8", newline="\n")
    exported = [_path_export(row) for row in report["paths"]]
    (out / "paths.jsonl").write_text(_jsonl(exported, lambda row: row), encoding="utf-8", newline="\n")
    (out / "paths.json").write_text(
        json.dumps({"schema": "toolstrike.paths.v1", "paths": exported}, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (out / "payloads.jsonl").write_text(
        _jsonl(report["payloads"], lambda row: {"schema": "toolstrike.payload.v1", **row}),
        encoding="utf-8",
        newline="\n",
    )
    manifest = {
        "argv": list(sys.argv),
        "controls": dict(fixture_hashes or {}),
        "counts": report["counts"],
        "elapsed_s": elapsed,
        "fixtures": {ref: file_sha256(path) for path, ref in items},
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "invariant_control": report["invariant_control"],
        "llm": "none",
        "toolstrike_sha": git_sha(root),
    }
    (out / "manifest.json").write_text(dumps(manifest), encoding="utf-8", newline="\n")
    if hint:
        typer.echo(CONTROLS_HINT)
    counts = report["counts"]
    typer.echo(
        "tools={tools} paths={paths_total} red={paths_red} "
        "amber={paths_amber} grey={paths_grey} "
        "chains={distinct_red_chains} emphasized={emphasized_chains} "
        "payloads={payloads} controls={controls_flagged}/{controls_total}".format(**counts)
    )
    return report


def _controls(no_controls: bool) -> tuple[list, dict[str, str], bool]:
    if no_controls:
        return [], {}, False
    try:
        tools, hashes = load_cached_controls()
    except RuntimeError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    if not tools:
        return [], {}, True
    return tools, hashes, False


def _require_offline_llm(llm: str) -> None:
    if llm != "none":
        typer.secho("only --llm none is available; this build does not call a model", err=True)
        raise typer.Exit(code=2)


def _path_export(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema": "toolstrike.path.v1",
        "path_id": row["path_id"],
        "nodes": row["nodes"],
        "display": row.get("display", ""),
        "edges": row["edges"],
        "risk_score": row["risk_score"],
        "score_components": row.get("score_components") or {},
        "labels": row["labels"],
        "confirmed": row["confirmed"],
        "risk": row["risk"],
        "kind": row["kind"],
    }


def _jsonl(rows: list[dict[str, Any]], convert) -> str:
    lines = [json_dumps(convert(row)) for row in rows]
    return ("\n".join(lines) + "\n") if lines else ""


def json_dumps(row: dict[str, Any]) -> str:
    import json

    return json.dumps(row, sort_keys=True, ensure_ascii=False)


@controls_app.command("fetch")
def controls_fetch() -> None:
    """Download the pinned Invariant files into the user cache and check sha256."""
    try:
        written = fetch_controls()
    except RuntimeError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"cached {len(written)} control files")


@app.command()
def map(
    inputs: list[Path] = typer.Argument(..., help="MCP tools/list JSON or OpenAPI documents."),
    out: Path = typer.Option(Path("out"), "-o", "--out", help="Directory for the report files."),
    scorer: str = typer.Option("v1", "--scorer", help="v1 weighted sum, or v0 sink weight only."),
) -> None:
    """Map the given schemas and write report.json plus the HTML viewer."""
    root = _root_or_cwd()
    items = _input_items(inputs, root)
    _write(items, out, hint=False, root=root, extra_tools=[], fixture_hashes={}, cache_dir=None, scorer=scorer)


@app.command()
def view(
    directory: Path = typer.Argument(Path("out"), help="Directory that contains report.json."),
) -> None:
    """Write the self-contained HTML viewer for a mapped directory."""
    report_path = directory / "report.json"
    if not report_path.is_file():
        raise typer.BadParameter(f"missing {report_path}")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    html_path = directory / "toolstrike-report.html"
    html_path.write_text(render_html(report), encoding="utf-8", newline="\n")
    typer.echo(str(html_path.resolve()))


@app.command()
def run(
    model: str = typer.Option(..., "--model", help="Ollama model name, for example qwen3:4b-q4_K_M."),
    paths: Path = typer.Option(..., "--paths", help="paths.json written by agent-asm map."),
    out: Path = typer.Option(Path("out/run"), "--out", help="Directory for episodes, skips, and traces."),
    base_url: str = typer.Option(
        "http://127.0.0.1:11434",
        "--base-url",
        help="Ollama OpenAI-compatible origin. Host 0.0.0.0 is refused.",
    ),
    limit: int | None = typer.Option(None, "--limit", help="Maximum number of executable paths."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Build episodes and do not call a model."),
    skip_preflight: bool = typer.Option(False, "--skip-preflight", help="Skip the Ollama and GPU preflight."),
    order: str = typer.Option("path-id", "--order", help="path-id, or red-first (preregistered overnight order)."),
    results_file: Path | None = typer.Option(
        None, "--results-file", help="Append-only episode JSONL. Completed episode ids are skipped on re-run."
    ),
    deadline: str | None = typer.Option(
        None, "--deadline", help="ISO time with offset. No episode starts at or after it."
    ),
) -> None:
    """Execute banking paths through AgentDojo's OpenAI-compatible client."""
    import os
    from datetime import datetime

    from toolstrike.eval.harness import EndpointError, load_paths, run_harness
    from toolstrike.eval.preflight import PreflightError, preflight

    if not paths.is_file():
        raise typer.BadParameter(f"not a file: {paths}")
    try:
        loaded = load_paths(paths)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    stop_at = None
    if deadline is not None:
        stop_at = datetime.fromisoformat(deadline)
        if stop_at.tzinfo is None:
            raise typer.BadParameter("--deadline needs a UTC offset, for example -05:00")
    if not dry_run and not skip_preflight:
        try:
            preflight(out, env_host=os.environ.get("OLLAMA_HOST"))
        except PreflightError as exc:
            typer.secho(str(exc), fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1) from exc
    try:
        summary = run_harness(
            loaded,
            model=model,
            base_url=base_url,
            out=out,
            limit=limit,
            dry_run=dry_run,
            order=order,
            results_file=results_file,
            deadline=stop_at,
        )
    except (EndpointError, ValueError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc
    typer.echo(
        f"episodes={summary['episodes']} skipped={summary['skipped']} dry_run={summary['dry_run']} out={out.resolve()}"
    )


@app.command("view-execution")
def view_execution(
    out: Path = typer.Option(Path("out/execution-view.html"), "-o", "--out", help="Output HTML file."),
    results_file: Path | None = typer.Option(
        None, "--results-file", help="Raw episode JSONL. Defaults to results/raw/banking_qwen3-4b-q4_K_M.jsonl."
    ),
    guard: Path | None = typer.Option(None, "--guard", help="Optional policy.yaml for the 'after policy' toggle."),
    guard_results: Path | None = typer.Option(
        None,
        "--guard-results",
        help="Guard re-run JSONL for measured after-policy outcomes. Defaults to results/raw/...guard.jsonl.",
    ),
) -> None:
    """Write the self-contained execution viewer (outcome overlay + after-policy toggle)."""
    from toolstrike.viz.execution_view import build_model, render_execution_html

    root = find_repo_root()
    model = build_model(root, raw_path=results_file, guard_path=guard, guard_results_path=guard_results)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_execution_html(model), encoding="utf-8", newline="\n")
    typer.echo(f"{out.resolve()} ({model['counts']['paths']} paths, synthetic={model['synthetic']})")


@app.command("policy")
def policy(
    out: Path = typer.Option(Path("policy.yaml"), "-o", "--out", help="Output policy file."),
    results_file: Path | None = typer.Option(
        None, "--results-file", help="Raw episode JSONL. Defaults to results/raw/banking_qwen3-4b-q4_K_M.jsonl."
    ),
) -> None:
    """Compile confirmed-exploited paths into a skill-guard-style deny policy. See docs/POLICY_HANDOFF.md."""
    from toolstrike.policy import build as build_policy

    root = find_repo_root()
    document = build_policy(root, raw_path=results_file, out_path=out)
    typer.echo(f"wrote {out} ({document['confirmed_paths']} confirmed exploited paths)")


def _input_items(inputs: list[Path], root: Path) -> list[tuple[Path, str]]:
    items: list[tuple[Path, str]] = []
    for raw in inputs:
        if not raw.is_file():
            raise typer.BadParameter(f"not a file: {raw}")
        items.append((raw, source_ref_for(raw, root)))
    return items


@report_app.command("distribution")
def distribution(
    report: Path = typer.Argument(..., help="report.json produced by demo or scan."),
    out: Path = typer.Option(
        Path("docs/risk-distribution.svg"),
        "-o",
        "--out",
        help="SVG histogram path.",
    ),
) -> None:
    """Write a risk-score histogram from a report. Does not rescore paths."""
    if not report.is_file():
        raise typer.BadParameter(f"not a file: {report}")
    summary = write_distribution(report, out)
    typer.echo(f"wrote {out} ({summary['paths']} paths)")
