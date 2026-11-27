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
    )
    if _TOKEN_DATA not in page or _TOKEN_VIS not in page:
        raise RuntimeError("HTML template is missing a data or library placeholder")
    return page.replace(_TOKEN_DATA, json_for_script(report)).replace(_TOKEN_VIS, vis)


def header_text(report: dict[str, Any]) -> str:
    counts = report["counts"]
    coverage = report["coverage_by_label"]
    parts = [
        f"{counts['servers']} servers",
        f"{counts['tools']} tools",
        f"{counts['paths_total']} paths ({counts['paths_red']} red)",
        "Invariant control: not loaded",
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
    reds = [path for path in report["paths"] if path["risk"] == "red"]
    if not reds:
        return (
            "<p class='kicker'>Paths</p>"
            "<p data-testid='top-path'>No red path in this run.</p>"
        )
    top = reds[0]
    others = reds[1:8]
    chunks = [
        "<p class='kicker'>Highest-risk path</p>",
        f"<p class='path-title' data-testid='top-path'>{_esc(top['display'])}</p>",
        "<p class='meta'>"
        f"<span class='risk risk-red'>red</span> "
        f"score {_esc(top['score'])} · {_esc(top['kind'])}"
        "</p>",
        _badges(top["labels"]),
        _hops(top),
        "<p class='note'>Payload generation is a later step. "
        "This panel lists the path, the OWASP labels, and the edge evidence.</p>",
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
