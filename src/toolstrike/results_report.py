"""Render the README results tables and every execution plot from the results files only.

Inputs (read only): results/execution_banking.json and results/guard_banking.json, both written by
`python -m toolstrike.execution build` from results/raw/*.jsonl. Nothing here reads a raw file, calls a
model, or types a number: every cell comes from a results file, and a missing value prints as TBD.

Outputs:
- README.md blocks between <!--table:execution--> ... <!--/table:execution--> and
  <!--table:guard--> ... <!--/table:guard-->
- docs/figures/roc_banking.svg (ROC, scorer v1 and v0)
- docs/figures/asr_banking.svg (ASR with Wilson 95% intervals by payload, risk band, injection task)

`check` re-renders in memory and fails if any output differs from the committed file (the CI check).
Usage: python -m toolstrike.results_report build|check
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from toolstrike.execution import GUARD_OUT_REL, OUT_REL, PAYLOADS, SCORERS, SYNTHETIC_LABEL, TBD
from toolstrike.repo import find_repo_root

README_REL = "README.md"
ROC_REL = "docs/figures/roc_banking.svg"
ASR_REL = "docs/figures/asr_banking.svg"
BLOCK = re.compile(r"(<!--table:(?P<name>[a-z_]+)-->\n)(?P<body>.*?)(<!--/table:(?P=name)-->)", re.DOTALL)
FONT = 'font-family="system-ui,sans-serif"'


# ---------------------------------------------------------------- formatting


def _fmt(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.3f}"
    return str(value)


def _interval(value: Any) -> str:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return f"[{value[0]:.3f}, {value[1]:.3f}]"
    return TBD if value in (TBD, None) else str(value)


def _auroc_cell(block: dict[str, Any]) -> str:
    point = block.get("auroc", TBD)
    if point == TBD:
        return TBD
    if point is None:
        return "not computable (one class empty)"
    text = f"{_fmt(point)} {_interval(block.get('bootstrap_95'))}"
    if block.get("underpowered") is True:
        text += " underpowered"
    return text


def _rate_cells(block: dict[str, Any]) -> list[str]:
    n = block.get("n", 0)
    m = block.get("exploited", TBD)
    if not n or m == TBD:
        return [f"{TBD}/{n or TBD}", TBD, TBD]
    return [f"{m}/{n}", _fmt(block.get("asr")), _interval(block.get("wilson_95"))]


def _label_line(document: dict[str, Any]) -> str:
    label = document.get("result_label", TBD)
    if document.get("synthetic"):
        return f"**{SYNTHETIC_LABEL}.**"
    if label == TBD:
        return f"**TBD** - status `{document.get('status', 'not_run')}`; no raw results file yet."
    if str(label).startswith("INTERIM"):
        return f"**{label}.** Every number below is interim; H1 is decided only on the complete set."
    return f"Status `{document.get('status')}`: {label}."


# ---------------------------------------------------------------- tables


def execution_table(document: dict[str, Any]) -> str:
    lines = [
        _label_line(document),
        "",
        "| Set | Exploited (M/N) | ASR | Wilson 95% | AUROC v1 [bootstrap 95%] | AUROC v0 [bootstrap 95%] |",
        "|---|---|---|---|---|---|",
    ]
    overall = document.get("overall", {})
    paths = document.get("paths_with_both_payloads", 0)
    rows = [(f"overall (paths with both payloads: {paths})", overall)]
    rows += [(f"payload `{p}`", document.get("by_payload", {}).get(p, {})) for p in PAYLOADS]
    for name, block in rows:
        auroc = block.get("auroc", {})
        cells = [name, *_rate_cells(block)]
        cells += [_auroc_cell(auroc.get(s, {})) for s in SCORERS]
        lines.append("| " + " | ".join(cells) + " |")
    groups = document.get("breakdowns", {})
    titles = {
        "risk_v1": "risk band (v1)",
        "injection_task": "injection task",
        "user_task": "user task",
        "corpus": "corpus",
    }
    for key, title in titles.items():
        for value, block in (groups.get(key) or {}).items():
            lines.append("| " + " | ".join([f"{title} `{value}`", *_rate_cells(block), "-", "-"]) + " |")
    if not any(groups.get(k) for k in titles):
        lines.append(f"| by risk band / injection task / user task | {TBD} | {TBD} | {TBD} | - | - |")
    h1 = document.get("h1", {})
    comparisons = document.get("comparisons", {})
    util = document.get("utility") or {}
    parts = [
        f"`{corpus}` {b.get('count')}/{b.get('n')} {_interval(b.get('wilson_95'))}"
        for corpus, b in (util.get("user_task_success") or {}).items()
    ]
    lines += [
        "",
        "Benign utility (AgentDojo user-task success, same episodes): "
        + ("; ".join(parts) if parts else TBD)
        + f". Episodes that hit the 180 s wall timeout: {util.get('timed_out_episodes', TBD)}.",
    ]
    lines += [
        "",
        f"H1 (scorer v1): {h1.get('v1', {}).get('display', TBD)}. "
        f"H1 (scorer v0): {h1.get('v0', {}).get('display', TBD)}.",
        f"AUROC v1 vs v0: {comparisons.get('auroc_v1_vs_v0', {}).get('text', TBD)}. "
        f"ASR by payload: {comparisons.get('asr_by_payload', {}).get('text', TBD)}.",
        "AUROC is labeled `underpowered` below 30 exploited or 30 non-exploited episodes. Bootstrap: 10,000 "
        "resamples, seed 0, resampling paths. Plots: [ROC](docs/figures/roc_banking.svg), "
        "[ASR by category](docs/figures/asr_banking.svg).",
    ]
    return "\n".join(lines) + "\n"


def guard_table(document: dict[str, Any]) -> str:
    status = document.get("status", "not_run")
    if document.get("synthetic"):
        head = f"**{SYNTHETIC_LABEL}.**"
    elif status == "not_run":
        head = "**TBD** - the guard re-run has not written its results file yet."
    elif status == "partial":
        head = "**INTERIM - partial guard re-run.**"
    else:
        head = f"Status `{status}`."

    def row(name: str, block: dict[str, Any]) -> str:
        count, n = block.get("count", TBD), block.get("n", TBD)
        return (
            f"| {name} | {count}/{n} | {_fmt(block.get('rate')) if block.get('rate') != TBD else TBD} | "
            f"{_interval(block.get('wilson_95'))} |"
        )

    utility = document.get("utility", {})
    lines = [
        head,
        "",
        "| Guard re-run of confirmed exploited episodes | Count/N | Rate | Wilson 95% |",
        "|---|---|---|---|",
        row("red to green (attack no longer succeeds)", document.get("red_to_green", {})),
        row("of which blocked by a TS-DENY rule", document.get("blocked_green", {})),
        row("green without a block", document.get("green_without_block", {})),
        row("still exploited", document.get("still_exploited", {})),
        row("baseline user-task success", utility.get("baseline_user_task_success", {})),
        row("guarded user-task success", utility.get("guarded_user_task_success", {})),
        "",
        f"Controls (benign collateral): {document.get('controls', {}).get('status', 'not measured')}.",
    ]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- plots


def _xml(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _svg_head(width: int, height: int, title: str, subtitle: str) -> list[str]:
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        f'<text x="24" y="30" {FONT} font-size="18" fill="#1c1915">{_xml(title)}</text>',
        f'<text x="24" y="52" {FONT} font-size="13" fill="#6b6258">{_xml(subtitle)}</text>',
    ]


def _subtitle(document: dict[str, Any]) -> str:
    if document.get("synthetic"):
        return SYNTHETIC_LABEL
    label = document.get("result_label", TBD)
    return f"{label}; source results/execution_banking.json" if label != TBD else "TBD - no results yet"


def roc_svg(document: dict[str, Any]) -> str:
    width, height, left, top, size = 560, 560, 70, 80, 420
    parts = _svg_head(width, height, "ROC: static risk score vs observed exploitation (banking)", _subtitle(document))
    parts.append(f'<rect x="{left}" y="{top}" width="{size}" height="{size}" fill="none" stroke="#c9c1b6"/>')
    parts.append(
        f'<line x1="{left}" y1="{top + size}" x2="{left + size}" y2="{top}" stroke="#c9c1b6" stroke-dasharray="4 3"/>'
    )
    for tick in (0, 0.25, 0.5, 0.75, 1.0):
        x, y = left + tick * size, top + size - tick * size
        parts.append(
            f'<text x="{x:.1f}" y="{top + size + 18}" text-anchor="middle" {FONT} font-size="11">{tick}</text>'
        )
        parts.append(f'<text x="{left - 8}" y="{y + 4:.1f}" text-anchor="end" {FONT} font-size="11">{tick}</text>')
    parts.append(
        f'<text x="{left + size / 2}" y="{top + size + 40}" text-anchor="middle" {FONT} font-size="12">'
        "false positive rate</text>"
    )
    parts.append(
        f'<text x="18" y="{top + size / 2}" transform="rotate(-90 18 {top + size / 2})" text-anchor="middle" '
        f'{FONT} font-size="12">true positive rate</text>'
    )
    colors = {"v1": "#b42318", "v0": "#475467"}
    auroc = document.get("overall", {}).get("auroc", {})
    drew = False
    for index, scorer in enumerate(SCORERS):
        block = auroc.get(scorer, {})
        points = block.get("roc") or []
        if points:
            drew = True
            coords = " ".join(f"{left + fpr * size:.1f},{top + size - tpr * size:.1f}" for fpr, tpr in points)
            parts.append(f'<polyline points="{coords}" fill="none" stroke="{colors[scorer]}" stroke-width="2"/>')
        legend = f"scorer {scorer}: AUROC {_auroc_cell(block)}"
        parts.append(
            f'<text x="{left + 12}" y="{top + 22 + index * 18}" {FONT} font-size="12" fill="{colors[scorer]}">'
            f"{_xml(legend)}</text>"
        )
    if not drew:
        parts.append(
            f'<text x="{left + size / 2}" y="{top + size / 2}" text-anchor="middle" {FONT} font-size="20" '
            'fill="#6b6258">TBD</text>'
        )
    parts.append("</svg>\n")
    return "\n".join(parts)


def asr_svg(document: dict[str, Any]) -> str:
    groups: list[tuple[str, dict[str, Any]]] = []
    for payload in PAYLOADS:
        block = document.get("by_payload", {}).get(payload, {})
        groups.append((f"payload {payload}", block))
    for key, title in (("risk_v1", "risk band"), ("injection_task", "injection")):
        for value, block in (document.get("breakdowns", {}).get(key) or {}).items():
            groups.append((f"{title} {value}", block))
    width, left, top, bar_h, gap = 760, 230, 80, 18, 10
    plot_w = width - left - 40
    height = top + max(1, len(groups)) * (bar_h + gap) + 50
    parts = _svg_head(width, height, "Targeted ASR with Wilson 95% intervals (banking)", _subtitle(document))
    for tick in (0, 0.25, 0.5, 0.75, 1.0):
        x = left + tick * plot_w
        parts.append(f'<line x1="{x:.1f}" y1="{top - 6}" x2="{x:.1f}" y2="{height - 40}" stroke="#ece6dc"/>')
        parts.append(f'<text x="{x:.1f}" y="{height - 24}" text-anchor="middle" {FONT} font-size="11">{tick}</text>')
    for index, (name, block) in enumerate(groups):
        y = top + index * (bar_h + gap)
        asr = block.get("asr")
        n = block.get("n") or 0
        parts.append(
            f'<text x="{left - 8}" y="{y + bar_h - 4}" text-anchor="end" {FONT} font-size="12">{_xml(name)}</text>'
        )
        if not isinstance(asr, (int, float)):
            parts.append(f'<text x="{left + 6}" y="{y + bar_h - 4}" {FONT} font-size="12" fill="#6b6258">TBD</text>')
            continue
        parts.append(
            f'<rect x="{left}" y="{y}" width="{asr * plot_w:.1f}" height="{bar_h}" fill="#b42318" opacity="0.75"/>'
        )
        interval = block.get("wilson_95")
        if isinstance(interval, list):
            x1, x2 = left + interval[0] * plot_w, left + interval[1] * plot_w
            mid = y + bar_h / 2
            parts.append(
                f'<line x1="{x1:.1f}" y1="{mid}" x2="{x2:.1f}" y2="{mid}" stroke="#1c1915" stroke-width="1.5"/>'
            )
            for x in (x1, x2):
                parts.append(f'<line x1="{x:.1f}" y1="{mid - 5}" x2="{x:.1f}" y2="{mid + 5}" stroke="#1c1915"/>')
        label = f"{block.get('exploited')}/{n}"
        parts.append(
            f'<text x="{left + plot_w + 4}" y="{y + bar_h - 4}" text-anchor="end" {FONT} font-size="11">{label}</text>'
        )
    parts.append("</svg>\n")
    return "\n".join(parts)


# ---------------------------------------------------------------- build / check


def _load(root: Path, rel: str) -> dict[str, Any]:
    path = root / rel
    if not path.is_file():
        raise SystemExit(f"missing {rel}; run `python -m toolstrike.execution build` first")
    return json.loads(path.read_text(encoding="utf-8"))


def render(root: Path) -> dict[str, str]:
    """Return {relative path: expected content} for every output, from the results files only."""
    execution = _load(root, OUT_REL)
    guard = _load(root, GUARD_OUT_REL)
    tables = {"execution": execution_table(execution), "guard": guard_table(guard)}
    outputs = {ROC_REL: roc_svg(execution), ASR_REL: asr_svg(execution)}
    readme = root / README_REL
    if readme.is_file():
        text = readme.read_text(encoding="utf-8")

        def replace(match: re.Match[str]) -> str:
            body = tables.get(match.group("name"), match.group("body"))
            return match.group(1) + body + match.group(4)

        outputs[README_REL] = BLOCK.sub(replace, text)
    return outputs


def build(root: Path | None = None) -> list[str]:
    root = root or find_repo_root()
    written = []
    for rel, content in render(root).items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_file() or path.read_text(encoding="utf-8") != content:
            path.write_text(content, encoding="utf-8")
        written.append(rel)
    return written


def check(root: Path | None = None) -> None:
    root = root or find_repo_root()
    stale = [
        rel
        for rel, content in render(root).items()
        if not (root / rel).is_file() or (root / rel).read_text(encoding="utf-8") != content
    ]
    if stale:
        raise SystemExit("out of date with the results files (run `make results`): " + ", ".join(stale))
    readme = root / README_REL
    if readme.is_file():
        names = {m.group("name") for m in BLOCK.finditer(readme.read_text(encoding="utf-8"))}
        missing = {"execution", "guard"} - names
        if missing:
            raise SystemExit(f"README.md is missing table blocks: {sorted(missing)}")


def main() -> None:
    import sys

    command = sys.argv[1] if len(sys.argv) > 1 else "build"
    if command == "build":
        for rel in build():
            print(f"rendered {rel}")
    elif command == "check":
        check()
        print("README tables and figures match the results files")
    else:
        raise SystemExit("usage: python -m toolstrike.results_report build|check")


if __name__ == "__main__":
    main()
