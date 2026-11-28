# LinkedIn post draft (not posted)

Draft only. Anurag posts it himself, after the full run. Every number is a `make results` placeholder filled
from [../results/execution_banking.json](../results/execution_banking.json) and
[../results/guard_banking.json](../results/guard_banking.json); it reads TBD until those files hold real
results. Do not hand-edit text between markers. Do not post while the label below reads TBD, INTERIM or
SYNTHETIC.

Result label: <!--exnum:result_label-->TBD<!--/exnum-->

---

Static scanners for AI agents flag "toxic" tool-call paths. I wanted to know how often those flags are right.

I built ToolStrike (open source, MIT). It maps every source-to-sink tool-call path in an agent's toolset,
gives each a static risk score, then runs each predicted path against a live local agent under prompt
injection and checks whether the attack actually lands.

On the AgentDojo banking suite with a 4B local model (qwen3:4b-q4_K_M, temperature 0, seed 0, on one laptop GPU):

- <!--exnum:overall.exploited-->TBD<!--/exnum--> of <!--exnum:overall.n-->0<!--/exnum--> episodes were exploited (95% Wilson interval <!--exnum:overall.wilson_95_text-->TBD<!--/exnum-->).
- The static score predicted real exploitation with AUROC <!--exnum:overall.auroc.v1.auroc-->TBD<!--/exnum--> (bootstrap 95% <!--exnum:overall.auroc.v1.bootstrap_95_text-->TBD<!--/exnum-->). My pre-registered hypothesis (AUROC > 0.70) was: <!--exnum:h1.v1.display-->TBD (not run)<!--/exnum-->.
- The confirmed paths compile into deny rules for a tool-call guard. Re-running the exploited episodes with the guard on, <!--gnum:red_to_green.count-->TBD<!--/gnum--> of <!--gnum:red_to_green.n-->TBD<!--/gnum--> no longer succeeded (95% Wilson <!--gnum:red_to_green.wilson_95_text-->TBD<!--/gnum-->).

Limits: one benchmark suite, one small model, one seed. These are measurements on that setup, not a general
claim about agents.

Everything is reproducible with `make reproduce` and `make results`; the hypotheses were written down before
the run. Code and pre-registration: https://github.com/anurag-gr/toolstrike

#AIsecurity #LLM #AgentSecurity #PromptInjection #OWASP
