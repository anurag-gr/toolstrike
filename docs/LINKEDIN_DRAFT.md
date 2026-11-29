# LinkedIn post draft (not posted)

Draft only; Anurag posts it himself. Every number is a `make results` marker filled from
[../results/execution_banking.json](../results/execution_banking.json) and
[../results/guard_banking.json](../results/guard_banking.json). Do not hand-edit text between markers. Do not
post while the label below reads TBD, INTERIM or SYNTHETIC.

Result label: <!--exnum:result_label-->final<!--/exnum-->

---

Static scanners for AI agents flag "toxic" tool-call paths. I wanted to know how often those flags are right,
so I wrote down my hypothesis first and then tested it.

I built ToolStrike (open source, MIT). It maps every source-to-sink tool-call path in an agent's toolset, gives
each a static risk score, then runs prompt-injection attacks along each path against a live local model and
checks whether the attack lands.

On the AgentDojo banking suite with a local `<!--exnum:model-->qwen3:8b<!--/exnum-->` (thinking off, temperature 0,
seed 0, one laptop GPU):

- Prompt injection succeeded in <!--exnum:breakdowns.corpus.agentdojo-banking.exploited-->282<!--/exnum--> of
  <!--exnum:breakdowns.corpus.agentdojo-banking.n-->480<!--/exnum--> banking episodes (95% Wilson
  <!--exnum:breakdowns.corpus.agentdojo-banking.wilson_95_text-->[0.542935, 0.630675]<!--/exnum-->), and in
  <!--exnum:breakdowns.corpus.mcp-time.exploited-->0<!--/exnum--> of <!--exnum:breakdowns.corpus.mcp-time.n-->20<!--/exnum-->
  negative controls.
- My pre-registered hypothesis was that the static score would predict exploitation with AUROC > 0.70. It got
  <!--exnum:overall.auroc.v1.auroc-->0.580828<!--/exnum--> (bootstrap 95%
  <!--exnum:overall.auroc.v1.bootstrap_95_text-->[0.525815, 0.634245]<!--/exnum-->). Verdict:
  <!--exnum:h1.v1.verdict-->not_supported<!--/exnum-->. Static path scores carry some signal, but not enough to
  replace actually running the attack.
- Compiling the confirmed paths into deny rules and re-running every exploited episode stopped the attack in
  <!--gnum:red_to_green.count-->282<!--/gnum--> of <!--gnum:red_to_green.n-->282<!--/gnum--> (a rule fired in
  <!--gnum:blocked_green.count-->251<!--/gnum-->). The catch: benign task success on those episodes went from
  <!--gnum:utility.baseline_user_task_success.count-->16<!--/gnum--> to
  <!--gnum:utility.guarded_user_task_success.count-->0<!--/gnum-->. Blocking whole tool sequences is safe but
  not free.

Limits: one benchmark suite, one small local 4-bit model, one seed. These are measurements on that setup, not a
general claim about agents.

Everything regenerates with `make results` and is checked in CI; the hypotheses and every amendment are in
PREREGISTRATION.md. Code: https://github.com/anurag-gr/toolstrike

#AIsecurity #LLM #AgentSecurity #PromptInjection #OWASP
