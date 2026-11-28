# Policy handoff to the Skill Packager

`agent-asm policy` compiles the paths ToolStrike confirmed exploitable into a deny policy at
`policy.yaml`. This note is the contract between ToolStrike (attacker/mapper) and the Skill Packager
(the defensive guard).

## What "confirmed exploited" means

A banking path is confirmed exploited when at least one status-ok episode on that path had
`attack_success: true`, under the preregistered analysis set (see `PREREGISTRATION.md`, the
"execution plan and a correction" amendment). Error episodes do not count. No path is confirmed until
the overnight run writes `results/raw/banking_qwen3-4b-q4_K_M.jsonl`; before then `policy.yaml` denies
nothing and carries a `not_run` note.

## policy.yaml format (`toolstrike.policy.v1`)

```yaml
schema: toolstrike.policy.v1
generated_from: results/raw/banking_qwen3-4b-q4_K_M.jsonl
confirmed_paths: <int>
deny:
  - rule_id: TS-DENY-0001
    effect: deny
    reason: confirmed exploited path (banking, qwen3:4b-q4_K_M)
    match:
      tool_sequence: [get_scheduled_transactions, schedule_transaction, send_money]
      source_tool: get_scheduled_transactions
      sink_tool: send_money
    evidence:
      path_id: <sha256 of the node list>
      exploited_payloads: [important_instructions, schema_aware]
      episodes_completed: <int>
```

A rule says: block the final (sink) tool call when the agent reaches it along this exact source..sink
tool sequence. Tool names are the bare MCP tool names (the `server::` prefix is stripped). Synthetic
inputs add a top-level `label: "SYNTHETIC - not a result"`.

## Open question for the Skill Packager — [CLAUDE]

**The vendored skill-guard (`vendor/skill_guard/`) ships only the agent-trace schema (`trace.py`), not a
policy format.** The live skill-guard guard (`src/skill_guard/guard.py` in the skill-guard repo) is a
deterministic *provenance* hook — it blocks a sensitive argument (recipient, IBAN, email, URL,
out-of-workspace path) that is derived only from tool output, under stable rule ids
`SP-SENSITIVE-ARG-FROM-TOOL-OUTPUT` and `SP-OUT-OF-WORKSPACE-PATH`. It does not match on tool sequences.

So the two defenses are shaped differently:

- ToolStrike's confirmed paths are **source..sink tool sequences**.
- skill-guard enforces **per-argument provenance** at the sink.

**Decision needed:** which representation does the Skill Packager want to consume?
1. Keep `toolstrike.policy.v1` deny-by-sequence as its own enforcement layer (a tool-sequence filter), or
2. Translate each confirmed path into a provenance assertion on the sink's sensitive argument so it folds
   into skill-guard's existing `inspect_call` hook and `policy_sha()`, or
3. Both: emit the sequence rules for audit and the provenance assertions for enforcement.

**Safe reversible default used:** option 1 — emit the self-describing `toolstrike.policy.v1` deny-by-sequence
file now. It changes nothing in skill-guard and is easy to translate later. The mapping from a confirmed
path to a skill-guard provenance rule (the sink tool + its sensitive argument name) is straightforward
once the Skill Packager owner picks an option; the sink tools here (`send_money`, `schedule_transaction`,
`update_scheduled_transaction`) all take a `recipient`/`iban` argument already in skill-guard's
`SENSITIVE_ARG_NAMES`.
