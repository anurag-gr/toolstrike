# ToolStrike

Map and attack every tool-call path in your AI agent.

ToolStrike is an MIT-licensed defensive auditing tool. It reads an agent's own tool schemas (MCP `tools/list` JSON and OpenAPI) and draws the source-to-sink paths that can move untrusted data, secrets, writes, or exec, labelled with the OWASP Agentic Top 10 (2026) and the OWASP MCP Top 10.

## One-command demo

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
agent-asm demo --no-controls
```

That writes `out/toolstrike-report.html` and `out/report.json`. Open the HTML file locally. It does not load remote scripts, fonts, or images.

Counts in the report (tools, paths, high-risk paths) are generated from that run. They are not hard-coded in the source.

Design: [docs/DESIGN.md](docs/DESIGN.md). Week-1 brief: [docs/WEEK1_BRIEF.md](docs/WEEK1_BRIEF.md).

Payload generation and the demo GIF are later steps. The Invariant Labs positive control is not vendored; this step does not fetch it.
