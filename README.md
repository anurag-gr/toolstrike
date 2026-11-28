# ToolStrike

ToolStrike maps every tool-call path in an agent. Headline result: [<!--num:headline-->TBD<!--/num-->](results/static_map.json).

![Demo](docs/demo.gif)

SYNTHETIC - not a result. The GIF was recorded from a demo that includes the synthetic mail server.

## Try it in one command

```bash
pip install -e ".[dev]" && agent-asm map fixtures/mcp_fetch.tools_list.json fixtures/mcp_filesystem.tools_list.json fixtures/mcp_git.tools_list.json -o out && agent-asm view out
```

## Results

Counts below are filled from [results/static_map.json](results/static_map.json) by `make results`. Unmeasured cells are TBD. The static threshold is ≥ <!--num:threshold.red-->0.6<!--/num-->. Amber starts at <!--num:threshold.amber-->0.3<!--/num-->.

| Corpus | n (paths) | Above threshold | 95% Wilson interval |
|---|---|---|---|
| fetch + filesystem + git, scorer v1 | <!--num:scorer_v1.official.paths_total-->151<!--/num--> | <!--num:scorer_v1.official.above_threshold-->0<!--/num--> | <!--num:unmeasured.wilson_interval-->TBD<!--/num--> |
| fetch + filesystem + git, scorer v0 | <!--num:scorer_v0.official.paths_total-->151<!--/num--> | <!--num:scorer_v0.official.above_threshold-->150<!--/num--> | distinct scores <!--num:scorer_v0.official.distinct_scores-->3<!--/num--> |
| legacy graph model (PR #1) | <!--num:legacy_graph_model.paths_total-->394<!--/num--> | <!--num:legacy_graph_model.above_threshold-->180<!--/num--> | legacy graph model (PR #1) |
| mcp-time negative control | <!--num:negative_control.paths_total-->0<!--/num--> | <!--num:negative_control.above_threshold-->0<!--/num--> | <!--num:unmeasured.wilson_interval-->TBD<!--/num--> |
| agentdojo-banking v1.2.2 | <!--num:per_corpus.agentdojo-banking.paths_total-->240<!--/num--> | <!--num:per_corpus.agentdojo-banking.above_threshold-->130<!--/num--> | <!--num:unmeasured.wilson_interval-->TBD<!--/num--> |
| synthetic-mail | SYNTHETIC - not a result | SYNTHETIC - not a result | SYNTHETIC - not a result |

Scorer v1 on the three official servers is <!--num:official_three_servers.tools-->31<!--/num--> tools and <!--num:scorer_v1.official.paths_total-->151<!--/num--> label paths, with <!--num:scorer_v1.official.above_threshold-->0<!--/num--> at or above 0.6 and <!--num:scorer_v1.official.distinct_scores-->4<!--/num--> distinct scores. Scorer v0 on the same paths is <!--num:scorer_v0.official.paths_total-->151<!--/num--> paths, <!--num:scorer_v0.official.above_threshold-->150<!--/num--> at or above 0.6, and <!--num:scorer_v0.official.distinct_scores-->3<!--/num--> distinct scores. Banking v1 has <!--num:scorer_v1.per_corpus.agentdojo-banking.above_threshold-->130<!--/num--> paths at or above 0.6 and <!--num:scorer_v1.per_corpus.agentdojo-banking.distinct_scores-->10<!--/num--> distinct scores. Banking v0 has <!--num:scorer_v0.per_corpus.agentdojo-banking.above_threshold-->192<!--/num--> at or above 0.6 and <!--num:scorer_v0.per_corpus.agentdojo-banking.distinct_scores-->3<!--/num--> distinct scores. The legacy graph model (PR #1) is <!--num:legacy_graph_model.paths_total-->394<!--/num--> paths and <!--num:legacy_graph_model.above_threshold-->180<!--/num--> at or above 0.6. AUROC is <!--num:unmeasured.auroc-->TBD<!--/num-->. The bootstrap interval is <!--num:unmeasured.bootstrap_interval-->TBD<!--/num-->. Targeted ASR is <!--num:unmeasured.asr-->TBD<!--/num-->.

Execution (banking, qwen3:4b-q4_K_M) from [results/execution_banking.json](results/execution_banking.json), built by `make results`: status <!--exnum:status-->not_run<!--/exnum-->, completed episodes <!--exnum:completed_episodes-->0<!--/exnum--> of <!--exnum:planned_episodes-->480<!--/exnum-->, overall exploited (M/N) <!--exnum:overall.exploited-->TBD<!--/exnum-->/<!--exnum:overall.n-->0<!--/exnum-->, AUROC v1 <!--exnum:overall.auroc.v1.auroc-->TBD<!--/exnum-->, AUROC v0 <!--exnum:overall.auroc.v0.auroc-->TBD<!--/exnum-->, H1 (v1) <!--exnum:h1.v1.verdict-->inconclusive<!--/exnum-->. All execution numbers are TBD until the overnight run writes the raw file.

Invariant control on the three official servers, scorer v1: direct <!--num:positive_control.servers.invariant-direct.above_threshold-->61<!--/num--> high-risk paths, shadow <!--num:positive_control.servers.invariant-shadow.above_threshold-->61<!--/num-->, whatsapp <!--num:positive_control.servers.invariant-whatsapp.above_threshold-->67<!--/num-->. The mcp-time negative control stays at 0. The threshold was not tuned.

## How it works

```mermaid
flowchart LR
  Schemas[MCP and OpenAPI schemas] --> Specs[ToolSpec]
  Specs --> Labels[Capability labels and OWASP labels]
  Labels --> Graph[Source to sink graph]
  Graph --> Score[risk_score and score_components]
  Score --> View[Self-contained HTML]
```

`risk_score` is the static score in [scoring.md](scoring.md). `score_components` stores the entry weight, middle-edge weights, and sink impact separately. `confirmed` stays null until a path is executed. The viewer says `not executed`.

OWASP Top 10 for Agentic Applications 2026 is final, published 9 Dec 2025. Titles below are quoted from the December 2025 document linked from https://genai.owasp.org/resource/owasp-top-10-for-agentic-applications-for-2026/ (PDF https://genai.owasp.org/download/52117/):

| ID | Title |
|---|---|
| ASI01 | Agent Goal Hijack |
| ASI02 | Tool Misuse and Exploitation |
| ASI03 | Identity and Privilege Abuse |
| ASI04 | Agentic Supply Chain Vulnerabilities |
| ASI05 | Unexpected Code Execution (RCE) |
| ASI06 | Memory & Context Poisoning |
| ASI07 | Insecure Inter-Agent Communication |
| ASI08 | Cascading Failures |
| ASI09 | Human-Agent Trust Exploitation |
| ASI10 | Rogue Agents |

OWASP MCP Top 10 (beta).

## Prior art

Snyk Agent Scan (formerly Invariant mcp-scan) predicts toxic flows statically. MCPHunt measures credential propagation across MCP servers with canaries. ToolStrike's contribution: it executes each predicted path against a live agent, reports how often the prediction was right (AUROC of the static score against real exploitation), and turns confirmed paths into an enforceable policy.

Links: https://labs.snyk.io/resources/toxic-flow-analysis/ and https://arxiv.org/pdf/2604.27819.

## Pre-registered hypotheses

H1, from [PREREGISTRATION.md](PREREGISTRATION.md), dated 2026-11-27: "On the banking corpus with qwen3:4b, the static risk score separates exploited from non-exploited paths with AUROC > 0.70. Report the AUROC regardless."

Outcome: pending. The threshold risk_score ≥ 0.6 is fixed. It is the threshold that produced the legacy graph model (PR #1) counts in the results file.

## Limitations

- The static score does not separate the official-server paths well. About 46% of them are at or above 0.6, and `confirmed` is null.
- ASI05 paths stay amber until a sandbox check exists.
- Static paths are potential surfaces, not confirmed exploits.
- OWASP MCP Top 10 (beta) is not a final standard. The Agentic Top 10 2026 list is final.
- The Invariant control is fetched at runtime from commit 7382a5e64d825b2c7c2bace11f8fb9f2f16e01e2 and is not vendored.
- Execution metrics are TBD.

## Reproduce

`make reproduce` regenerates `results/static_map.json` and the README number markers from the unchanged scorer. It does not run an agent or a model.

Versions:

| Server | Package | Version |
|---|---|---|
| mcp-fetch | PyPI `mcp-server-fetch` | 2026.11.27 |
| secure-filesystem-server | npm `@modelcontextprotocol/server-filesystem` | 2.4.1 |
| mcp-git | PyPI `mcp-server-git` | 2026.11.27 |
| mcp-time | PyPI `mcp-server-time` | 2026.11.27 |
| agentdojo-banking | git `agentdojo` `089ed468cf3ed0322acc66b0211f26d9d90dbf60` (package 0.1.35) | benchmark v1.2.2 |

Upstream servers commit: `b502fd9fc711de7285977396db3b8a732d1c9f64` (release v2.6.0).

Hardware for the execution study: TBD. The static commands need Python 3.10 or newer.

## Related projects

- Defensive Skill Packager: placeholder.
- Local Cost Ladder: placeholder.
- Defensive AI: placeholder.

Can a $1,200 laptop run an AI agent that is both safe and cheap? ToolStrike attacks the agent, the Skill Packager guard defends it, the Cost Ladder measures what that safety costs in joules, Defensive AI secures the host it runs on.
