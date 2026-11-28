# Résumé / portfolio line

A one-sentence, numbers-backed line for a résumé or portfolio. **Every number below is a
`make results` placeholder, filled from [../results/execution_banking.json](../results/execution_banking.json)
by `make results`, and reads TBD until the banking run writes `results/raw/banking_qwen3-4b-q4_K_M.nothink.jsonl`.**
Do not hand-edit the numbers between the markers; run `make results`.

## Line (fill with `make results`)

> Built **ToolStrike**, an agent attack-surface mapper that statically scores every tool-call path in an
> MCP/agent toolset, then executes each predicted banking path against a live local agent
> (`qwen3:4b-q4_K_M`, temperature 0, seed 0) under prompt injection: across
> <!--exnum:completed_episodes-->0<!--/exnum--> of <!--exnum:planned_episodes-->500<!--/exnum--> pre-registered
> episodes, <!--exnum:overall.exploited-->TBD<!--/exnum--> of <!--exnum:overall.n-->0<!--/exnum--> confirmed
> exploited (ASR <!--exnum:overall.asr-->TBD<!--/exnum-->), and the static risk score predicted real
> exploitation with AUROC <!--exnum:overall.auroc.v1.auroc-->TBD<!--/exnum--> (scorer v1) /
> <!--exnum:overall.auroc.v0.auroc-->TBD<!--/exnum--> (scorer v0); pre-registered hypothesis H1 was
> <!--exnum:h1.v1.verdict-->inconclusive<!--/exnum-->.

## Three résumé bullets (fill with `make results`)

Result label: <!--exnum:result_label-->TBD<!--/exnum-->. Use these only when the label reads `final`.

- Built ToolStrike, an open-source (MIT) attack-surface mapper that statically scores every source-to-sink
  tool-call path in an MCP/agent toolset and executes the predicted paths against a live local agent under
  prompt injection (<!--exnum:completed_episodes-->0<!--/exnum--> pre-registered AgentDojo banking episodes on
  qwen3:4b, temperature 0, seed 0).
- Measured how well the static score predicts real exploitation: AUROC
  <!--exnum:overall.auroc.v1.auroc-->TBD<!--/exnum--> (bootstrap 95% <!--exnum:overall.auroc.v1.bootstrap_95_text-->TBD<!--/exnum-->,
  10,000 resamples) with <!--exnum:overall.exploited-->TBD<!--/exnum--> of <!--exnum:overall.n-->0<!--/exnum-->
  episodes exploited; the pre-registered hypothesis (AUROC > 0.70) was <!--exnum:h1.v1.display-->TBD (not run)<!--/exnum-->.
- Compiled the confirmed exploited paths into an enforceable deny policy for a tool-call guard; with the guard
  on, <!--gnum:red_to_green.count-->TBD<!--/gnum--> of <!--gnum:red_to_green.n-->TBD<!--/gnum--> exploited
  episodes no longer succeeded (Wilson 95% <!--gnum:red_to_green.wilson_95_text-->TBD<!--/gnum-->), every number
  regenerated from results files by one `make results` command and checked in CI.

## Supporting facts (all `make results` placeholders)

| Field | Value |
|---|---|
| Run status | <!--exnum:status-->not_run<!--/exnum--> |
| Model | qwen3:4b-q4_K_M (local Ollama, temp 0, seed 0) |
| Completed episodes | <!--exnum:completed_episodes-->0<!--/exnum--> / <!--exnum:planned_episodes-->500<!--/exnum--> |
| Paths with both payloads | <!--exnum:paths_with_both_payloads-->0<!--/exnum--> |
| Overall exploited (M/N) | <!--exnum:overall.exploited-->TBD<!--/exnum--> / <!--exnum:overall.n-->0<!--/exnum--> |
| Overall ASR | <!--exnum:overall.asr-->TBD<!--/exnum--> |
| AUROC v1 | <!--exnum:overall.auroc.v1.auroc-->TBD<!--/exnum--> |
| AUROC v0 | <!--exnum:overall.auroc.v0.auroc-->TBD<!--/exnum--> |
| H1 verdict (v1) | <!--exnum:h1.v1.verdict-->inconclusive<!--/exnum--> |
| H1 verdict (v0) | <!--exnum:h1.v0.verdict-->inconclusive<!--/exnum--> |

H1 decision rule, AUROC method (bootstrap 10,000 resamples, seed 0; `underpowered` below 30 per class) and
the partial-run analysis rule are in [../PREREGISTRATION.md](../PREREGISTRATION.md). No number here is real
until the run writes a results file (SPEC 01, Rule 3).
