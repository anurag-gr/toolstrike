# Official raw results: provenance

`SHA256SUMS` in this folder is checked by `make check-results` (`sha256sum -c`). All files are byte-for-byte
copies of what the laptop runs wrote; nothing here is edited.

| File | What it is | Source |
|---|---|---|
| `banking_qwen3-8b.nothink.jsonl` | Official H1 run, qwen3:8b thinking off, 500 rows | slot #13, laptop checkout at commit `9d5aaf2db19dc65cc0179ae434d43bbbcf19955d`, finished 2026-11-28 11:04:24 PM ET |
| `banking_qwen3-8b.nothink.guard.jsonl` | Guard re-run of the confirmed episodes, 282 rows | slot #12t, finished 2026-11-28 11:31:52 PM ET |
| `policy.evaluated.yaml` | The exact policy the guard re-run enforced (CRLF, 191 deny rules). Every guard row's `guard_policy_sha` equals its sha256 | `C:\Users\anura\toolstrike-guard\out\guard-rerun\policy.yaml` |
| `slot13.done.json`, `slot12t.done.json` | Completion markers written by the two slots | `%USERPROFILE%\gpu-lock\` |

The canonical `../../policy.yaml` is regenerated from the official run by `make results` and differs from
`policy.evaluated.yaml` only in each rule's `reason` text (see `docs/POLICY_HANDOFF.md`).
