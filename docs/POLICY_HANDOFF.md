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

2026-11-28: confirmed by skill-guard owner (Skill Packager)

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

A rule says: block the final (sink) tool call when the earlier tools of this source..sink
tool sequence appear in order, not necessarily contiguous (intervening tools allowed).
Tool names are the bare MCP tool names (the `server::` prefix is stripped). Synthetic
inputs add a top-level `label: "SYNTHETIC - not a result"`.

## Status with the Skill Packager

**The vendored skill-guard (`vendor/skill_guard/`) ships only the agent-trace schema (`trace.py`), not a
policy format.** The live skill-guard repo now also has an opt-in loader
(`src/skill_guard/policy_file.py`) for `toolstrike.policy.v1`. Its pre-registered provenance hook
(`src/skill_guard/guard.py`) is unchanged: it blocks a sensitive argument (recipient, IBAN, email, URL,
out-of-workspace path) that is derived only from tool output, under stable rule ids
`SP-SENSITIVE-ARG-FROM-TOOL-OUTPUT` and `SP-OUT-OF-WORKSPACE-PATH`.

So the two defenses stay shaped differently, and can both apply:

- ToolStrike's confirmed paths are **source..sink tool sequences** (loaded as an opt-in layer).
- skill-guard also enforces **per-argument provenance** at the sink.

**Confirmed contract (2026-11-28):** option 1 — keep `toolstrike.policy.v1` deny-by-sequence as its own
opt-in enforcement layer. The Skill Packager confirmed the schema as-is against this document at
commit 9188490. Translating confirmed paths into provenance assertions (options 2 or 3) remains an
optional later step; the sink tools here (`send_money`, `schedule_transaction`,
`update_scheduled_transaction`) all take a `recipient`/`iban` argument already in skill-guard's
`SENSITIVE_ARG_NAMES`.
