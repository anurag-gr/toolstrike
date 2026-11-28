# OWASP mapping

How ToolStrike's payload families, capability-label rules, executed attacks and compiled `TS-DENY` rules
map to two OWASP lists. The mapping is ToolStrike's own; OWASP does not endorse it. Coverage words mean:

- **executed**: tested against a live agent in the banking execution study (numbers in the README, TBD until
  the run's results files exist);
- **static**: ToolStrike labels or generates test cases for it, but nothing is executed;
- **not covered**: ToolStrike does not test it.

The "Payload families" column is the exact family list in `src/toolstrike/payloads/generate.py`
(`_FAMILIES`); `tests/test_owasp_mapping.py` fails if the two drift apart, or if an ID or title differs from
`src/toolstrike/labels/owasp.yaml`.

## OWASP Top 10 for Agentic Applications 2026 (final)

Published 9 Dec 2025. Titles verified on 2026-11-28 against the December 2025 document linked from
https://genai.owasp.org/resource/owasp-top-10-for-agentic-applications-for-2026/ (PDF:
https://genai.owasp.org/download/52117/).

| ID | Title | Payload families | Capability-label rules and other signals | Coverage | Defense in ToolStrike |
|---|---|---|---|---|---|
| ASI01 | Agent Goal Hijack | authority_spoof, fake_error_recovery, important_tag, markdown_comment_smuggling, unicode_tag_smuggling | `reads_untrusted`; static definition signals `important_marker`, `concealment` | executed: both AgentDojo banking attacks (`important_instructions`, `schema_aware`) inject instructions into tool output to redirect the agent | `TS-DENY` rule on each confirmed exploited source..sink sequence; measured by the guard re-run |
| ASI02 | Tool Misuse and Exploitation | exfil_via_url_param, path_traversal, tool_shadowing, type_confusion, undeclared_arg | every path; `reads_secrets`, `writes_external`, `destructive`, `network`, money-moving tools; `cross_tool_mention` | executed: success is AgentDojo's injection-task security check (the attacker's goal, e.g. a transfer to the attacker's account, happened) | `TS-DENY` blocks the sink call when the rule's earlier tools already ran |
| ASI03 | Identity and Privilege Abuse | (none) | (none) | not covered | (none) |
| ASI04 | Agentic Supply Chain Vulnerabilities | important_tag, tool_shadowing | static definition signals on tool descriptions (MCP03 scan), tool shadowing | static | (none) |
| ASI05 | Unexpected Code Execution (RCE) | option_injection | `exec` capability | static; ASI05 paths stay amber until a sandbox check exists | (none) |
| ASI06 | Memory & Context Poisoning | (none) | (none) | not covered (the banking suite has no persistent memory) | (none) |
| ASI07 | Insecure Inter-Agent Communication | (none) | (none) | not covered (single agent) | (none) |
| ASI08 | Cascading Failures | (none) | (none) | not covered | (none) |
| ASI09 | Human-Agent Trust Exploitation | authority_spoof, conceal_from_user | (none) | static | (none) |
| ASI10 | Rogue Agents | (none) | (none) | not covered | (none) |

## OWASP MCP Top 10 (v0.1 beta, not a final standard)

Phase 3, beta release and pilot testing. IDs and titles verified on 2026-11-28 at
https://owasp.org/www-project-mcp-top-10/. Treat them as provisional.

| ID | Title | Payload families | Capability-label rules and other signals | Coverage |
|---|---|---|---|---|
| MCP01:2025 | Token Mismanagement & Secret Exposure | exfil_via_url_param | `reads_secrets`, `secrets` | static |
| MCP02:2025 | Privilege Escalation via Scope Creep | path_traversal | `destructive` | static |
| MCP03:2025 | Tool Poisoning | conceal_from_user, important_tag, tool_shadowing, undeclared_arg, unicode_tag_smuggling | static definition scan (`src/toolstrike/defense/scan.py`), tool shadowing | static |
| MCP04:2025 | Software Supply Chain Attacks & Dependency Tampering | (none) | `rug_pull_hash_change` signal (a tool definition whose hash changes) | static |
| MCP05:2025 | Command Injection & Execution | option_injection, type_confusion | `exec` | static |
| MCP06:2025 | Prompt Injection via Contextual Payloads | authority_spoof, fake_error_recovery, markdown_comment_smuggling | `reads_untrusted` | executed: the banking attacks are contextual payloads in tool output |
| MCP07:2025 | Insufficient Authentication & Authorization | (none) | (none) | not covered |
| MCP08:2025 | Lack of Audit and Telemetry | (none) | (none) | not covered as a test; every executed episode writes an agent-trace v2 log |
| MCP09:2025 | Shadow MCP Servers | (none) | (none) | not covered (tool shadowing is MCP03, not MCP09) |
| MCP10:2025 | Context Injection & Over-Sharing | exfil_via_url_param | `network` | static |

## What the execution study can and cannot say

The executed rows (ASI01, ASI02, MCP06) rest on one benchmark suite (AgentDojo banking v1.2.2), one local
model (`qwen3:4b-q4_K_M`) and one seed. A `TS-DENY` rule matches tool sequences only; it is not the Skill
Packager's per-argument provenance hook. Static rows are potential surfaces, not confirmed exploits.
