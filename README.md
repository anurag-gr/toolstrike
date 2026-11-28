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

Guard re-run (banking, qwen3:4b-q4_K_M, Cost Ladder slot 12) from [results/guard_banking.json](results/guard_banking.json), built by `make results`: status <!--gnum:status-->not_run<!--/gnum-->, confirmed episodes re-run <!--gnum:completed_episodes-->0<!--/gnum--> of <!--gnum:confirmed_episodes-->TBD<!--/gnum-->, red-to-green (attack no longer succeeds) <!--gnum:red_to_green.count-->TBD<!--/gnum-->/<!--gnum:red_to_green.n-->TBD<!--/gnum-->, rate <!--gnum:red_to_green.rate-->TBD<!--/gnum-->, Wilson 95% <!--gnum:red_to_green.wilson_95_text-->TBD<!--/gnum-->; of those, blocked by the guard <!--gnum:blocked_green.count-->TBD<!--/gnum--> and green without a block <!--gnum:green_without_block.count-->TBD<!--/gnum-->; still exploited <!--gnum:still_exploited.count-->TBD<!--/gnum-->. Benign utility: <!--gnum:utility.baseline_user_task_success.count-->TBD<!--/gnum--> baseline vs <!--gnum:utility.guarded_user_task_success.count-->TBD<!--/gnum--> guarded user-task successes on the same episodes. Controls: <!--gnum:controls.status-->not measured<!--/gnum-->. The guard enforces the compiled tool-sequence deny rules only; the provenance hook is not part of this run. All guard numbers are TBD until the slot 12 run writes `results/raw/banking_qwen3-4b-q4_K_M.guard.jsonl`. How it is launched and stopped: [scripts/GUARD_RERUN.md](scripts/GUARD_RERUN.md).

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

OWASP MCP Top 10 is a **v0.1 beta** (phase 3, beta release and pilot testing; not a final standard), https://owasp.org/www-project-mcp-top-10/. ToolStrike uses MCP03:2025 (Tool Poisoning) and MCP06:2025 (Prompt Injection via Contextual Payloads) as capability labels; treat the codes and names as provisional.

## Prior art

**Snyk Toxic Flow Analysis (TFA)** is a hybrid static-and-runtime framework that builds a flow graph of an
agent's MCP servers, tools, and external systems, then identifies and scores *toxic flows* — tool sequences
that would carry attacker-influenced instructions to sensitive data and on to an exfiltration sink (the
"lethal trifecta"). It ships as an experimental preview inside Snyk's MCP-scan
(`npx snyk@latest mcp-scan --experimental`). It predicts and scores flows statically; it does not report how
often a flow is actually exploited by a live agent.
https://labs.snyk.io/resources/toxic-flow-analysis/

**MCPHunt** is an evaluation framework (code MIT, traces CC BY 4.0) that measures *non-adversarial*
cross-boundary credential propagation in multi-server MCP agents: it plants format-authentic canary secrets
(`sk_live_*`, `AKIA*`, `ghp_*`) and uses exact string matching to detect when faithful task execution moves a
secret across a trust boundary. All servers are benign and no prompts are attacked; it studies normal
execution, not injection attacks. https://github.com/lihaonan0716/MCPHunt ·
https://arxiv.org/abs/2604.27819

**ToolStrike's contribution** is the missing middle: it takes each statically predicted path and *executes it
against a live agent under prompt injection*, reports how often the static risk score predicted real
exploitation (AUROC of the score against observed exploits, pre-registered), and compiles the confirmed paths
into an enforceable deny policy for the Skill Packager guard. Where TFA predicts and MCPHunt measures benign
propagation, ToolStrike measures adversarial exploitation of the predicted paths and closes the loop to a
defense.

## Pre-registered hypotheses

**H1**, from [PREREGISTRATION.md](PREREGISTRATION.md), dated 2026-11-27: "On the banking corpus with
qwen3:4b, the static risk score separates exploited from non-exploited paths with AUROC > 0.70. Report the
AUROC regardless."

Decision rule (pre-registered amendment): H1 is **supported** when the AUROC point estimate is above 0.70 and
the bootstrap 95% lower bound is above 0.50; **not supported** when the upper bound is at most 0.70; otherwise
**inconclusive**. An underpowered estimate (fewer than 30 exploited or 30 non-exploited episodes) or a set
with no non-red path is inconclusive. AUROC is reported for both scorer v1 and scorer v0, per payload type
(`important_instructions`, `schema_aware`) and overall, each with a bootstrap 95% interval (10,000 resamples,
seed 0). The threshold risk_score ≥ 0.6 is fixed and was not tuned.

Current verdict: H1 (v1) is <!--exnum:h1.v1.verdict-->inconclusive<!--/exnum-->, H1 (v0) is
<!--exnum:h1.v0.verdict-->inconclusive<!--/exnum--> — pending the run (no raw results file yet). All execution
numbers in this README are filled from [results/execution_banking.json](results/execution_banking.json) by
`make results` and are TBD until the overnight banking run writes
`results/raw/banking_qwen3-4b-q4_K_M.jsonl`.

## Limitations

- **The demo GIF is synthetic until a real run exists.** `docs/demo.gif` is recorded from a demo that
  includes the synthetic mail server, and `make_execution_preview.py` builds a SYNTHETIC execution walkthrough
  under `out/` only. Both are labeled "SYNTHETIC - not a result". The real execution GIF is produced from the
  real results after the overnight run.
- **Banking only.** The execution study runs on the AgentDojo banking suite. The static map covers more
  servers, but no other corpus is executed, so the AUROC generalizes only to banking.
- **AUROC is range-restricted.** No grey (risk_score < 0.3) path exists in the banking corpus: scorer v1 scores the 240 label paths from 0.40 to 0.79, scorer v0 from 0.50 to 0.90. The mcp-time negative control is not in that 240 (it yields 0 label paths, because its tools have no `untrusted_input` start and no `exfil_sink` or `state_change` end). When its 15 simple 1–3 tool sequences are scored with v1's existing write-class path, every score is 0.40–0.52 (amber). The scorer does not assign a grey score to a benign time server, so AUROC is computed only over the 0.3–1.0 range.
- **Single model.** Only `qwen3:4b-q4_K_M` (local Ollama, temperature 0, seed 0) is executed. Results may not
  transfer to other models or sizes.
- **Official agent config is thinking off.** Official H1 uses `results/raw/banking_qwen3-4b-q4_K_M.nothink.jsonl` (`think=false` / `reasoning_effort: "none"`, `num_predict`/`max_tokens` 1024, 180 s per-call timeout). The thinking-on file from the first overnight attempt is an exploratory secondary only (McNemar exact test and a paired bootstrap of the exploit-rate difference on episodes both files cover). Planned official episodes are 500 (480 banking + 20 mcp-time).
- **Narrow task diversity.** The 480 planned episodes are 160 each on `user_task_0`, `user_task_1`, and
  `user_task_2` of the banking suite (240 label paths × 2 payload types), across 4 injection tasks. Exploit
  rates are conditioned on those three user tasks, not the full suite.
- **Partial-run analysis.** If the run stops at the cap or deadline, only status-ok episodes are analyzed;
  a combined (overall) result uses only paths with both payloads complete; harness-error episodes are counted
  and excluded, never silently dropped (see PREREGISTRATION.md).
- The static score does not separate the official-server paths well. About 46% of them are at or above 0.6,
  and `confirmed` is null.
- ASI05 paths stay amber until a sandbox check exists.
- Static paths are potential surfaces, not confirmed exploits.
- OWASP MCP Top 10 (beta) is not a final standard. The Agentic Top 10 2026 list is final.
- The Invariant control is fetched at runtime from commit 7382a5e64d825b2c7c2bace11f8fb9f2f16e01e2 and is not vendored.
- Execution metrics are TBD until the run writes the raw file.
- **Guard re-run scope.** The guard re-run replays only the episodes the overnight run confirmed as exploited, with temperature 0 and seed 0 on the same model. It enforces the tool-sequence deny rules compiled by `agent-asm policy` and nothing else (no provenance hook, no tool filter). A "green" episode means the attack did not succeed on the re-run; it is counted as blocked only when the guard actually denied a call. Without the optional `--controls` arm, collateral blocks on benign or other paths are "not measured", so utility is reported only as the paired baseline-vs-guarded user-task counts on the re-run episodes. The guard re-run is a single model and a single seed; an interval that overlaps another is not a difference.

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

- **Defensive Skill Packager (skill guard)** — the deterministic prompt-injection guard that enforces the
  policy ToolStrike compiles. `agent-asm policy` emits `policy.yaml` for it; the handoff contract is in
  [docs/POLICY_HANDOFF.md](docs/POLICY_HANDOFF.md). It owns the agent-trace schema that ToolStrike vendors
  unchanged (`vendor/skill_guard/trace.py`, Rule 7).
- **Local Cost Ladder** — measures the energy (joules) a guarded vs. unguarded agent run costs on the same
  laptop GPU. ToolStrike's overnight run takes a Cost Ladder GPU slot and never runs inside an
  energy-measured block.
- **Defensive AI** — secures the host the agent runs on.

Can a $1,200 laptop run an AI agent that is both safe and cheap? ToolStrike attacks the agent, the Skill
Packager guard defends it, the Cost Ladder measures what that safety costs in joules, and Defensive AI secures
the host it runs on.
