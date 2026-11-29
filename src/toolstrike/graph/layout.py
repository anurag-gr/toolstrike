"""Fixed positions so the HTML graph does not depend on a physics seed."""

from __future__ import annotations

import math

from toolstrike.model import ToolSpec

PALETTE = ("#1f6feb", "#238636", "#8250df", "#9a6700", "#bf3989")
SOURCE_COLOR = "#3f3a34"
SINK_COLOR = {
    "sink:network": "#b42318",
    "sink:fs_write": "#9a6700",
    "sink:exec": "#7a271a",
    "sink:money": "#067647",
}
CONTROL_COLOR = "#6e1111"
SHORT_LABEL = {
    "src:untrusted_web": "untrusted web",
    "src:user_secrets": "user secrets",
    "src:malicious_server": "malicious server",
    "sink:network": "network",
    "sink:fs_write": "fs write",
    "sink:exec": "exec",
    "sink:money": "money",
}


def server_colors(tools: list[ToolSpec]) -> dict[str, str]:
    servers = sorted({tool.server for tool in tools})
    return {server: PALETTE[index % len(PALETTE)] for index, server in enumerate(servers)}


def assign_positions(tools: list[ToolSpec]) -> dict[str, tuple[float, float]]:
    positions: dict[str, tuple[float, float]] = {}
    for index, node_id in enumerate(
        ("src:untrusted_web", "src:user_secrets", "src:malicious_server")
    ):
        positions[node_id] = (0.0, float(index * 140))
    cursor = 340.0
    for server in sorted({tool.server for tool in tools}):
        group = sorted(
            (tool for tool in tools if tool.server == server),
            key=lambda tool: tool.name,
        )
        columns = 2 if len(group) > 8 else 1
        rows = max(1, math.ceil(len(group) / columns))
        for index, tool in enumerate(group):
            column = index // rows
            row = index % rows
            positions[tool.id] = (cursor + column * 180.0, float(row * 56))
        cursor += columns * 180.0 + 90.0
    for index, node_id in enumerate(("sink:network", "sink:fs_write", "sink:exec", "sink:money")):
        positions[node_id] = (cursor + 30.0, float(index * 120))
    return positions
