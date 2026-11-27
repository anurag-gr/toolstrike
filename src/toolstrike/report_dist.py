"""Draw a risk-score histogram from report.json. Scoring is not changed here."""

from __future__ import annotations

import json
from pathlib import Path

from toolstrike.graph.score import AMBER_THRESHOLD, RED_THRESHOLD


def write_distribution(report_path: Path, out_path: Path) -> dict[str, int]:
    report = json.loads(report_path.read_text(encoding="utf-8"))
    scores = [float(path["risk_score"]) for path in report["paths"]]
    counts = _buckets(scores)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        _svg(counts, report["counts"], title="ToolStrike label-path risk distribution"),
        encoding="utf-8",
    )
    return {"paths": len(scores), "buckets": len(counts)}


def write_histogram(
    buckets: list[int],
    summary: dict,
    out_path: Path,
    *,
    title: str,
    caption: str = "",
) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(_svg(buckets, summary, title=title, caption=caption), encoding="utf-8")


def _xml(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;")


def _buckets(scores: list[float]) -> list[int]:
    buckets = [0] * 10
    for score in scores:
        index = min(9, int(score * 10))
        if score >= 1:
            index = 9
        buckets[index] += 1
    return buckets


def _svg(buckets: list[int], counts: dict, *, title: str, caption: str = "") -> str:
    width, height = 880, 420
    left, right, top, bottom = 56, 24, 78, 64
    plot_w = width - left - right
    plot_h = height - top - bottom
    peak = max(buckets) or 1
    bar_w = plot_w / 10
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fffdf8"/>',
        '<text x="56" y="32" font-family="system-ui,sans-serif" font-size="18" fill="#1c1915">',
        f"{_xml(title)}</text>",
        '<text x="56" y="54" font-family="system-ui,sans-serif" font-size="13" fill="#6b6258">',
        (
            (caption + " · ") if caption else ""
        )
        + f'{counts["paths_total"]} paths · {counts["paths_red"]} red '
        f'(≥ {RED_THRESHOLD}) · {counts["paths_amber"]} amber · {counts["paths_grey"]} grey',
        "</text>",
    ]
    amber_x = left + AMBER_THRESHOLD * plot_w
    red_x = left + RED_THRESHOLD * plot_w
    parts.append(
        f'<rect x="{left}" y="{top}" width="{amber_x - left}" height="{plot_h}" fill="#f4f1ea"/>'
    )
    parts.append(
        f'<rect x="{amber_x}" y="{top}" width="{red_x - amber_x}" height="{plot_h}" fill="#f8efe2"/>'
    )
    parts.append(
        f'<rect x="{red_x}" y="{top}" width="{left + plot_w - red_x}" height="{plot_h}" fill="#f8e4e2"/>'
    )
    for index, count in enumerate(buckets):
        bar_h = 0 if count == 0 else max(2, plot_h * count / peak)
        x = left + index * bar_w + 6
        y = top + plot_h - bar_h
        start = index / 10
        color = "#8a8175" if start < AMBER_THRESHOLD else "#b54708" if start < RED_THRESHOLD else "#b42318"
        parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w - 12:.1f}" height="{bar_h:.1f}" fill="{color}"/>'
        )
        parts.append(
            f'<text x="{x + (bar_w - 12) / 2:.1f}" y="{height - 36}" text-anchor="middle" '
            f'font-family="system-ui,sans-serif" font-size="11" fill="#1c1915">{start:.1f}</text>'
        )
        parts.append(
            f'<text x="{x + (bar_w - 12) / 2:.1f}" y="{y - 6:.1f}" text-anchor="middle" '
            f'font-family="system-ui,sans-serif" font-size="11" fill="#1c1915">{count}</text>'
        )
    parts.append(
        f'<line x1="{red_x:.1f}" y1="{top}" x2="{red_x:.1f}" y2="{top + plot_h}" '
        'stroke="#b42318" stroke-dasharray="4 3"/>'
    )
    parts.append(
        f'<text x="{red_x + 4:.1f}" y="{top + 14}" font-family="system-ui,sans-serif" '
        f'font-size="11" fill="#b42318">red ≥ {RED_THRESHOLD}</text>'
    )
    parts.append("</svg>\n")
    return "\n".join(parts)
