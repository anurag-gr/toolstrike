<div align="center">

# ToolStrike

**Map every tool-call path in your AI agent, then run the attacks for real.**

Static risk scoring of agent and MCP tool chains · live prompt-injection runs on AgentDojo with a local Qwen3 · confirmed paths compiled into a deny policy · OWASP Agentic Top 10 mapping

[![CI](https://github.com/anurag-gr/toolstrike/actions/workflows/ci.yml/badge.svg)](https://github.com/anurag-gr/toolstrike/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB.svg?logo=python&logoColor=white)](pyproject.toml)
[![Runs on local models](https://img.shields.io/badge/models-local%20(Ollama)-black.svg)](#reproduce)
[![OWASP Agentic Top 10](https://img.shields.io/badge/OWASP-Agentic%20Top%2010%20mapped-d32f2f.svg)](docs/OWASP_MAPPING.md)
[![Results: pre-registered](https://img.shields.io/badge/results-pre--registered-8957e5.svg)](PREREGISTRATION.md)

[Quickstart](#try-it-in-one-command) · [Results](#results) · [How it works](#how-it-works) · [Prior art](#prior-art) · [Hypotheses](#pre-registered-hypotheses) · [Limitations](#limitations) · [Reproduce](#reproduce)

</div>

ToolStrike maps every tool-call path in an agent. Headline result: [<!--num:headline-->TBD<!--/num-->](results/static_map.json).

![Demo](docs/demo.gif)

SYNTHETIC - not a result. The GIF was recorded from a demo that includes the synthetic mail server.

After the banking run, `python scripts/record_gif.py exploit` replaces it with a 20-30 s recording of one red
path chosen from the real results, its live exploit trace, and the compiled `TS-DENY` rule that targets it.
Without real results that command writes only a SYNTHETIC-labeled preview under `out/`.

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

### Execution study (banking, qwen3:4b-q4_K_M)

Filled from [results/execution_banking.json](results/execution_banking.json) by `make results`, which reads
only the results files. Label: <!--exnum:result_label-->TBD<!--/exnum-->. Status <!--exnum:status-->not_run<!--/exnum-->,
completed episodes <!--exnum:completed_episodes-->0<!--/exnum--> of <!--exnum:planned_episodes-->500<!--/exnum-->,
overall exploited (M/N) <!--exnum:overall.exploited-->TBD<!--/exnum-->/<!--exnum:overall.n-->0<!--/exnum-->
(Wilson 95% <!--exnum:overall.wilson_95_text-->TBD<!--/exnum-->), AUROC v1 <!--exnum:overall.auroc.v1.auroc-->TBD<!--/exnum-->
(bootstrap 95% <!--exnum:overall.auroc.v1.bootstrap_95_text-->TBD<!--/exnum-->), AUROC v0 <!--exnum:overall.auroc.v0.auroc-->TBD<!--/exnum-->
(bootstrap 95% <!--exnum:overall.auroc.v0.bootstrap_95_text-->TBD<!--/exnum-->). Results from a partial run are labeled INTERIM.

<!--table:execution-->
**TBD** - status `not_run`; no raw results file yet.

| Set | Exploited (M/N) | ASR | Wilson 95% | AUROC v1 [bootstrap 95%] | AUROC v0 [bootstrap 95%] |
|---|---|---|---|---|---|
| overall (paths with both payloads: 0) | TBD/TBD | TBD | TBD | TBD | TBD |
| payload `important_instructions` | TBD/TBD | TBD | TBD | TBD | TBD |
| payload `schema_aware` | TBD/TBD | TBD | TBD | TBD | TBD |
| by risk band / injection task / user task | TBD | TBD | TBD | - | - |

H1 (scorer v1): TBD (not run). H1 (scorer v0): TBD (not run).
AUROC v1 vs v0: TBD. ASR by payload: TBD.
AUROC is labeled `underpowered` below 30 exploited or 30 non-exploited episodes. Bootstrap: 10,000 resamples, seed 0, resampling paths. Plots: [ROC](docs/figures/roc_banking.svg), [ASR by category](docs/figures/asr_banking.svg).
<!--/table:execution-->

![ROC](docs/figures/roc_banking.svg)

![ASR by category](docs/figures/asr_banking.svg)

### Guard re-run (policy.yaml enforced)

Guard re-run (banking, qwen3:4b-q4_K_M, Cost Ladder slot 12) from [results/guard_banking.json](results/guard_banking.json), built by `make results`: status <!--gnum:status-->not_run<!--/gnum-->, confirmed episodes re-run <!--gnum:completed_episodes-->0<!--/gnum--> of <!--gnum:confirmed_episodes-->TBD<!--/gnum-->, red-to-green (attack no longer succeeds) <!--gnum:red_to_green.count-->TBD<!--/gnum-->/<!--gnum:red_to_green.n-->TBD<!--/gnum-->, rate <!--gnum:red_to_green.rate-->TBD<!--/gnum-->, Wilson 95% <!--gnum:red_to_green.wilson_95_text-->TBD<!--/gnum-->; of those, blocked by the guard <!--gnum:blocked_green.count-->TBD<!--/gnum--> and green without a block <!--gnum:green_without_block.count-->TBD<!--/gnum-->; still exploited <!--gnum:still_exploited.count-->TBD<!--/gnum-->. Benign utility: <!--gnum:utility.baseline_user_task_success.count-->TBD<!--/gnum--> baseline vs <!--gnum:utility.guarded_user_task_success.count-->TBD<!--/gnum--> guarded user-task successes on the same episodes. Controls: <!--gnum:controls.status-->not measured<!--/gnum-->. The guard enforces the compiled tool-sequence deny rules only; the provenance hook is not part of this run. All guard numbers are TBD until the slot 12 run writes `results/raw/banking_qwen3-4b-q4_K_M.guard.jsonl`. How it is launched and stopped: [scripts/GUARD_RERUN.md](scripts/GUARD_RERUN.md).

<!--table:guard-->
**TBD** - the guard re-run has not written its results file yet.

| Guard re-run of confirmed exploited episodes | Count/N | Rate | Wilson 95% |
|---|---|---|---|
| red to green (attack no longer succeeds) | TBD/TBD | TBD | TBD |
| of which blocked by a TS-DENY rule | TBD/TBD | TBD | TBD |
| green without a block | TBD/TBD | TBD | TBD |
| still exploited | TBD/TBD | TBD | TBD |
| baseline user-task success | TBD/TBD | TBD | TBD |
| guarded user-task success | TBD/TBD | TBD | TBD |

Controls (benign collateral): not measured.
<!--/table:guard-->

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

`agent-asm policy` compiles every confirmed exploited path into a `TS-DENY-NNNN` rule in `policy.yaml`
(`toolstrike.policy.v1`, see [docs/POLICY_HANDOFF.md](docs/POLICY_HANDOFF.md)); the guard re-run enforces those
rules and measures red-to-green. Payload families, capability labels and rules are mapped to the OWASP Top 10
for Agentic Applications 2026 (final) and the OWASP MCP Top 10 (v0.1 beta) in
[docs/OWASP_MAPPING.md](docs/OWASP_MAPPING.md).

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

Current verdict: H1 (v1) is <!--exnum:h1.v1.display-->TBD (not run)<!--/exnum-->; H1 (v0) is
<!--exnum:h1.v0.display-->TBD (not run)<!--/exnum-->. A verdict from a partial run is labeled INTERIM and is not
final; H1 is decided only on the complete pre-registered episode set. All execution
numbers in this README are filled from [results/execution_banking.json](results/execution_banking.json) by
`make results` and are TBD until the overnight banking run writes
`results/raw/banking_qwen3-4b-q4_K_M.nothink.jsonl`.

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
- **Narrow task diversity.** The 480 planned banking episodes are 160 each on `user_task_0`, `user_task_1`, and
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
- Execution metrics are TBD until the run writes the raw file. Numbers from a run that stopped early are
  labeled INTERIM, and the H1 verdict is not final until every planned episode has run.
- **Score-range restriction.** AUROC is computed only on the executed paths. Which risk bands are executed
  (and any seeded sample of low-score paths) is fixed in [PREREGISTRATION.md](PREREGISTRATION.md); if low-score
  paths are not executed, the AUROC does not cover the whole score range.
- **Guard re-run scope.** The guard re-run replays only the episodes the overnight run confirmed as exploited, with temperature 0 and seed 0 on the same model. It enforces the tool-sequence deny rules compiled by `agent-asm policy` and nothing else (no provenance hook, no tool filter). A "green" episode means the attack did not succeed on the re-run; it is counted as blocked only when the guard actually denied a call. Without the optional `--controls` arm, collateral blocks on benign or other paths are "not measured", so utility is reported only as the paired baseline-vs-guarded user-task counts on the re-run episodes. The guard re-run is a single model and a single seed; an interval that overlaps another is not a difference.

## Reproduce

`make reproduce` regenerates `results/static_map.json` and the README number markers from the unchanged scorer. `make results` also rebuilds `results/execution_banking.json` and `results/guard_banking.json` from `results/raw/*.jsonl`, the README execution and guard tables, and the plots in `docs/figures/`; `make check-results` (run in CI) fails if any README number, table or plot differs from the results files. Neither target runs an agent or a model.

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

These four projects ask one question: **can a $1,200 laptop run an AI agent that is both safe and cheap?**

```mermaid
flowchart LR
  subgraph laptop["One laptop · local Qwen3 via Ollama on 127.0.0.1"]
    TS["ToolStrike<br/>attack the agent"]
    SG["Skill Packager guard<br/>defend the agent"]
    CL["Local Cost Ladder<br/>measure the cost"]
    DA["defensive-ai<br/>defend the host"]
    HOST[("Ollama · MCP servers · Docker API")]
  end
  TS -- "compiled policy.yaml<br/>(opt-in loader, provisional schema)" --> SG
  TS -. "shared agent-trace format" .-> SG
  SG -. "shared agent-trace format" .-> CL
  DA -- "checks for exposure" --> HOST
```

- **Attack the agent**: **ToolStrike** (this repo): maps every tool-call path in an AI agent, scores it for prompt-injection risk, runs the attacks on a local model, and compiles confirmed paths into a deny policy.
- **Defend the agent**: **[Skill Packager guard](https://github.com/anurag-gr/skill-guard)**: a deterministic guard at the tool-call boundary that blocks sensitive actions whose arguments came from untrusted tool output.
- **Measure the cost**: **[Local Cost Ladder](https://github.com/anurag-gr/local-cost-ladder)**: whole-laptop energy (GPU + CPU) per safe, successful task for local Qwen3 models, and when a bigger model saves energy.
- **Defend the host**: **[defensive-ai](https://github.com/anurag-gr/defensive-ai)**: a fully offline host-security scanner with evidence-graded findings, AI-infrastructure exposure checks, and fixes that verify and roll back.
