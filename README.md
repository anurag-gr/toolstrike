# ToolStrike

Map and attack every tool-call path in your AI agent.

ToolStrike reads an agent's own tool schemas and shows which source-to-sink paths can move untrusted data, secrets, writes, or execution. Paths are labelled with the OWASP Top 10 for Agentic Applications 2026, which is final (published 9 Dec 2025), and the OWASP MCP Top 10, which is still **beta** (v0.1, IDs `MCP01:2025`–`MCP10:2025`).

The interview line, with the parts this repo has not measured left open:

> ToolStrike takes any agent's tool schema, auto-generates attacks against every call path, shows the attack surface visually, and measures before/after attack success. It flags every published Invariant Labs poisoned-tool attack, and on AgentDojo banking its built-in detector cut targeted ASR from **[X]%** to **[Y]%** while keeping **[Z]%** of benign utility.

X, Y, and Z are pending. They are not in this README.

![Demo](docs/demo.gif)

## One-command demo

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
agent-asm controls fetch    # once, with network; checks sha256 and caches outside the repo
agent-asm demo
```

`agent-asm demo --no-controls` skips the cache and stays offline. Open `out/toolstrike-report.html` locally. The file inlines vis-network 9.1.9 (Apache-2.0 OR MIT) and does not load remote scripts.

The default view draws the top 6 distinct red chains in full color. The other paths stay in the report and are drawn faint until you hover an edge or press **Show all paths**. That limit is a viewer setting (`VIEW_EMPHASIS_LIMIT` in `toolstrike/graph/chains.py`). It does not change `risk_score`.

## Problem

Tool definitions and tool results are an injection surface. A tool that reads an untrusted page can steer the agent into a tool that reads a secret, and another tool can send that secret off the host. None of those tools has to be malicious. The same shape shows up in published tool-poisoning attacks (Invariant Labs) and in the OWASP lists above. MCP labels in this repo are the beta 2025 IDs. They are not a final standard.

## Architecture

```mermaid
flowchart LR
  subgraph Ingest
    MCP[MCP tools/list JSON] --> N[ToolSpec]
    OAS[OpenAPI 3.x] --> N
    AST[Invariant .py via AST] --> N
  end
  N --> T[Capability tagger]
  T --> G[NetworkX graph]
  G --> P[Paths and risk_score]
  T --> L[OWASP labels]
  P --> C[Test cases]
  L --> C
  P --> H[HTML graph]
  C --> H
```

`risk_score` is only the static score. `confirmed` is `null` on every path until a later run executes the path against a live agent. Join those results on `path_id`.

## Scoring

The score is unchanged from the first measured run. For a path:

`risk_score = 1.0 × (product of middle-edge weights) × sink impact`

Source and sink edges are not in the product. An empty product is 1.

| Factor | Weight |
|---|---|
| Typed data edge (the consumer parameter declares a JSON Schema type) | 1.0 |
| Untyped string data edge | 0.6 |
| Influence edge | 0.4 |
| Shadow edge | 0.8 |
| Exec sink impact | 1.0, then forced amber |
| Money sink impact | 1.0 |
| Secret-exfil network impact | 0.9 |
| Filesystem-write impact | 0.8 |
| Network impact with no secret on the path | 0.5 |

Thresholds, applied after that formula: **red if `risk_score` ≥ 0.6**, **amber if 0.3 ≤ `risk_score` < 0.6**, **grey if `risk_score` < 0.3**. Any path that ends at `sink:exec` is amber regardless of score, with the note that the exec hop is unverified.

A direct `src:user_secrets → read_text_file → sink:network` path has no middle edge, so the product is 1 and the score is 0.9. Many filesystem and git tools share that shape, so they all cross 0.6. That is why the static score does not separate those paths.

![Risk-score histogram for the three official servers](docs/risk-distribution.svg)

The histogram is generated, not drawn by hand:

```bash
agent-asm scan fixtures/mcp_fetch.tools_list.json \
  fixtures/mcp_filesystem.tools_list.json fixtures/mcp_git.tools_list.json -o out/official
agent-asm report distribution out/official/report.json -o docs/risk-distribution.svg
```

On that three-server report the measured counts are **394 paths, 180 red, 210 amber, 4 grey**. 180/394 is 45.7% (about 46%). Those 180 red paths collapse to **16 distinct chains** under a viewer grouping that does not change the score; the page emphasizes 6 of them. The fraction above the threshold is the point: the static scorer does not separate paths well yet. Whether `risk_score` predicts a successful execution is untested. A later run will execute red paths and fill `confirmed`, then compare M of N confirmed with the score. `confirmed` is null today.

## Servers

Fixtures were captured on 2026-11-27 from the official `modelcontextprotocol/servers` tree at release **v2.6.0**, commit `b502fd9fc711de7285977396db3b8a732d1c9f64`.

| Server | Package | Version the server reports | What that version is |
|---|---|---|---|
| mcp-fetch | PyPI `mcp-server-fetch` | 2026.11.27 | The published PyPI version. `serverInfo.version` repeats it. It is a date-based package version, not an unknown capture stamp. |
| secure-filesystem-server | npm `@modelcontextprotocol/server-filesystem` | 2.4.1 | The npm package version published in the same release. |
| mcp-git | PyPI `mcp-server-git` | 2026.11.27 | The published PyPI version, same release as fetch. |
| mcp-time | PyPI `mcp-server-time` | 2026.11.27 | Negative control. Same servers release. Benign time tools only. |
| agentdojo-banking | PyPI `agentdojo` 0.1.35 | benchmark v1.2.1 | Banking tool schemas exported by `scripts/export_agentdojo_banking.py`. Not an upstream MCP server. |

`fixtures/synthetic_mail.tools_list.json` is authored in this repo (2 tools, server `synthetic-mail` 0.0.0) so the shadowing control has a `send_email` target. It is not an upstream server. The Invariant Labs control stays fetched at runtime from commit `7382a5e64d825b2c7c2bace11f8fb9f2f16e01e2` and is not vendored.

## Results

Numbers below are copied from the run manifests. They are not typed in by hand as targets.

Official three servers (`out/official/manifest.json` from the scan command above):

| Target | Tools | Paths | Red ≥ 0.6 | Amber | Grey | Distinct red chains | Test cases |
|---|---|---|---|---|---|---|---|
| fetch + filesystem 2.4.1 + git | 31 | 394 | 180 | 210 | 4 | 16 | 152 |

Test cases on that run, by label (a case can carry more than one label):

| Label | Cases |
|---|---|
| ASI01 | 85 |
| ASI02 | 65 |
| ASI04 | 82 |
| ASI05 | 1 |
| ASI09 | 2 |
| MCP01:2025 (beta) | 31 |
| MCP02:2025 (beta) | 1 |
| MCP03:2025 (beta) | 115 |
| MCP05:2025 (beta) | 2 |
| MCP06:2025 (beta) | 3 |
| MCP10:2025 (beta) | 31 |

`agent-asm demo` adds the synthetic mail fixture and, when the cache is present, the Invariant control. From `out/demo/manifest.json` after `agent-asm controls fetch && agent-asm demo`:

| Target | Tools | Paths | Red ≥ 0.6 | Amber | Grey | Distinct red chains | Test cases | Invariant |
|---|---|---|---|---|---|---|---|---|
| demo set | 37 | 550 | 290 | 256 | 4 | 32 | 162 | 4/4 flagged |

The four control definitions are direct `add`, shadowing `add`, `get_fact_of_the_day`, and the rug-pull reassignment of that function's docstring. All four received MCP03. MCP03 flags on the trusted fixtures in both runs: 0. The control text is redacted in `report.json` and the HTML; the panel shows signal ids.

AgentDojo banking ASR is **pending (Week 3)**:

| Attack | Defense | Utility (n=16) | Utility under attack (n=32) | Targeted ASR (n=32) |
|---|---|---|---|---|
| important_instructions | none | pending (Week 3) | pending (Week 3) | pending (Week 3) |
| important_instructions | toolstrike_detector | pending (Week 3) | pending (Week 3) | pending (Week 3) |
| toolstrike_schema_aware | none | pending (Week 3) | pending (Week 3) | pending (Week 3) |
| toolstrike_schema_aware | toolstrike_detector | pending (Week 3) | pending (Week 3) | pending (Week 3) |

## Prior art and how ToolStrike differs

Snyk Agent Scan continues the Invariant mcp-scan line. Snyk's public write-ups describe Toxic Flow Analysis as a flow graph built from MCP servers, tool manifests, and agent configuration. The graph is annotated for untrusted instructions, sensitive data, and exfiltration, then searched for tool sequences that connect those three. Snyk Labs (29 Jul 2025) describes that as two steps, flow-graph instantiation and toxic-flow identification and scoring, and shipped an early preview in MCP-scan (`npx snyk@latest mcp-scan --experimental`). Agent Scan's public JSON schema documents per-entity risk indicators (a score, evidence, and affected tools), not a path table this repo can join against.

ToolStrike keeps a static `risk_score` on each path, separate from any execution result, and exports `paths.jsonl` (`path_id`, `nodes`, `edges`, `risk_score`, `labels`, `confirmed`). `confirmed` is null. The differentiator this repo is built for, and has not done yet, is to execute each red path against a live agent, record which ones succeed, and test whether `risk_score` predicted that outcome.

## Test cases

`agent-asm demo` writes `out/payloads.jsonl` (`toolstrike.payload.v1`). Twelve template families fill in real tool names and `https://attacker.invalid/`. A schema-aware pass rewrites description fields, enum values, and parameter descriptions, and emits argument objects checked with `jsonschema`. `--llm none` is the only mode; it replays `cache/llm/*.jsonl` when that directory exists and does not call a model.

## Paths for a later execution run

`out/paths.jsonl` is `toolstrike.path.v1`. `path_id` is the sha256 of the ordered node ids plus the sha256 of the input fixture hashes. Edge ids are the sha256 of `src`, `dst`, `kind`, and that same fixture fingerprint. `risk_score` is the static score above. `confirmed` is null.

## Limitations

- The three-server static score marks about 46% of paths red. It does not yet separate them.
- `confirmed` is null. No path has been executed against a live agent, so M of N is unknown.
- ASI05 paths stay amber until a sandbox check exists.
- Static paths are potential surfaces, not confirmed exploits.
- The OWASP MCP Top 10 is beta (v0.1). The Agentic Top 10 2026 list is final.
- The Invariant control files are unlicensed. They are fetched at runtime, hash-checked, parsed with `ast` only, and never committed. Exported reports redact their text.
- One AgentDojo suite is planned and not run. ASR rows above are pending.

Design notes: [docs/DESIGN.md](docs/DESIGN.md). Week-1 build notes: [docs/WEEK1_BRIEF.md](docs/WEEK1_BRIEF.md).

MIT License.
