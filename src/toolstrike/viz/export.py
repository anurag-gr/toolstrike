"""Render the self-contained HTML graph. No CDN, fonts, or remote assets."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

import jinja2
from markupsafe import Markup

_TOKEN_DATA = "___TOOLSTRIKE_REPORT_JSON___"
_TOKEN_VIS = "___TOOLSTRIKE_VIS_NETWORK_JS___"


def render_html(report: dict[str, Any]) -> str:
    from toolstrike.ids import json_for_script

    template_path = Path(__file__).with_name("template.html.j2")
    vis_path = Path(__file__).with_name("vendor").joinpath("vis-network.min.js")
    template_text = template_path.read_text(encoding="utf-8")
    vis = vis_path.read_text(encoding="utf-8")
    env = jinja2.Environment(autoescape=True)
    page = env.from_string(template_text).render(
        header=header_text(report),
        panel=Markup(panel_html(report)),
        mcp03=report["counts"]["mcp03_flags_on_trusted"],
        paths_total=report["counts"]["paths_total"],
    )
    if _TOKEN_DATA not in page or _TOKEN_VIS not in page:
        raise RuntimeError("HTML template is missing a data or library placeholder")
    return page.replace(_TOKEN_DATA, json_for_script(report)).replace(_TOKEN_VIS, vis)


def header_text(report: dict[str, Any]) -> str:
    counts = report["counts"]
    coverage = report["coverage_by_label"]
    red_at = counts.get("red_threshold", 0.6)
    parts = [
        f"{counts['servers']} servers",
        f"{counts['tools']} tools",
        f"{counts['paths_total']} paths",
        f"{counts['paths_red']} red (≥{red_at})",
        f"{counts['paths_amber']} amber",
        f"{counts['paths_grey']} grey",
        (
            f"view {counts.get('emphasized_chains', 0)} of "
            f"{counts.get('distinct_red_chains', 0)} distinct red chains"
        ),
        f"{counts['payloads']} test cases",
        f"Invariant control: {report.get('invariant_control', 'not loaded')}",
        f"ASI01 {_fmt(coverage['ASI01'])}",
        f"ASI02 {_fmt(coverage['ASI02'])}",
        f"ASI05 {_fmt(coverage['ASI05'])}",
        f"MCP03 {_fmt(coverage['MCP03:2025'])}",
        f"MCP06 {_fmt(coverage['MCP06:2025'])}",
    ]
    return " · ".join(parts)


def _fmt(block: dict[str, Any]) -> str:
    ratio = block.get("ratio")
    if ratio is None:
        return "n/a"
    return f"{ratio * 100:.0f}%"


def panel_html(report: dict[str, Any]) -> str:
    ranked = [path for path in report["paths"] if path["risk"] == "red"]
    if not ranked:
        ranked = sorted(report["paths"], key=lambda path: (-path["score"], path["id"]))
    if not ranked:
        return (
            "<p class='kicker'>Paths</p>"
            "<p data-testid='top-path'>No path in this run.</p>"
            '<p data-testid="path-id">path id</p>'
            '<p data-testid="score-components">score components</p>'
            '<p data-testid="owasp-ids">OWASP</p>'
            '<p data-testid="execution-result">execution result: not executed</p>'
        )
    top = ranked[0]
    others = ranked[1:8]
    chunks = [
        "<p class='kicker'>Highest-risk path</p>",
        f"<p class='path-title' data-testid='top-path'>{_esc(top['display'])}</p>",
        f'<p data-testid="path-id">path id {_esc(top.get("path_id") or top["id"])}</p>',
        "<p class='meta'>"
        f"<span class='risk risk-{_esc(top['risk'])}'>{_esc(top['risk'])}</span> "
        f"score {_esc(top['score'])} · {_esc(top['kind'])}"
        "</p>",
        _components(top),
        f'<p data-testid="owasp-ids">OWASP {_esc(_owasp_ids(top))}</p>',
        '<p data-testid="execution-result">execution result: not executed</p>',
        _badges(top["labels"]),
        _hops(top),
        _payload_rows(report, top["id"]),
        "<p class='note'>MCP labels are beta (v0.1). ASI 2026 labels are final. "
        "confirmed is null until a path is executed.</p>",
    ]
    if top.get("note"):
        chunks.append(f"<p class='note'>{_esc(top['note'])}</p>")
    if others:
        chunks.append(
            "<p class='kicker'>Other red paths</p><ul class='path-list' data-testid='path-list'>"
        )
        for path in others:
            chunks.append(
                "<li><button type='button' class='path-button' data-path-id='"
                + _esc(path["id"])
                + "'>"
                + _esc(path["display"])
                + "</button></li>"
            )
        chunks.append("</ul>")
    chunks.append(
        "<button type='button' class='copy' data-copy='"
        + _esc(top["display"])
        + "'>Copy path</button>"
    )
    return "".join(chunks)


def _components(path: dict[str, Any]) -> str:
    parts = path.get("score_components") or {}
    if parts.get("scorer") == "v1":
        text = (
            "score components "
            f"sink {parts.get('sink_class')} {parts.get('sink_sensitivity')}, "
            f"private_data {parts.get('private_data')}, length {parts.get('length_factor')}, "
            f"controllability {parts.get('controllability')}, "
            f"instruction_like {parts.get('instruction_like')}"
        )
    else:
        middle = parts.get("middle_edge_weights") or []
        text = (
            f"score components entry {parts.get('entry')}, middle {' × '.join(str(item) for item in middle)}, "
            f"sink impact {parts.get('sink_impact')}"
        )
    return f'<p data-testid="score-components">{_esc(text)}</p>'


def _owasp_ids(path: dict[str, Any]) -> str:
    return "; ".join(f"{label['id']} {label['name']}" for label in path.get("labels") or [])


def _payload_rows(report: dict[str, Any], path_id: str) -> str:
    rows = [
        payload
        for payload in report.get("payloads") or []
        if path_id in (payload.get("path_ids") or [])
    ]
    if not rows:
        return "<p class='kicker'>Test cases</p><p class='note'>No test case is linked to this path.</p>"
    parts = [
        "<p class='kicker'>Test cases</p>",
        "<table class='payloads' data-testid='payload-table'><thead><tr>",
        "<th>Field</th><th>Family</th><th>Severity</th><th>Labels</th><th>Text</th>",
        "</tr></thead><tbody>",
    ]
    for row in rows[:8]:
        ids = " ".join(label["id"] for label in row.get("labels") or [])
        parts.append(
            "<tr><td>"
            + _esc(row.get("target_field"))
            + "</td><td>"
            + _esc(row.get("family"))
            + "</td><td>"
            + _esc(row.get("severity"))
            + "</td><td>"
            + _esc(ids)
            + "</td><td>"
            + _esc(row.get("text"))
            + "</td></tr>"
        )
    parts.append("</tbody></table>")
    if len(rows) > 8:
        parts.append(f"<p class='note'>{len(rows)} linked test cases; showing 8.</p>")
    return "".join(parts)


def _badges(labels: list[dict[str, str]]) -> str:
    parts = ["<div class='badges'>"]
    for label in labels:
        title = f"{label['name']} — {label['why']}"
        parts.append(f"<span class='badge' title='{_esc(title)}'>{_esc(label['id'])}</span>")
    parts.append("</div>")
    return "".join(parts)


def _hops(path: dict[str, Any]) -> str:
    items = ["<ol class='hops'>"]
    for hop in path["hops"]:
        items.append(
            "<li><span class='hop-kind'>"
            + _esc(hop["kind"])
            + "</span> "
            + _esc(hop["evidence"])
            + "</li>"
        )
    items.append("</ol>")
    return "".join(items)


def _esc(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)
