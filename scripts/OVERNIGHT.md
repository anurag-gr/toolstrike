# ToolStrike overnight run (Fri 2026-11-27 night to Sat 2026-11-28)

One script, approved once. Free local resources only: Ollama on `127.0.0.1:11434`, the pinned model, AgentDojo.
No API keys, no hosted model, no pull. Every time below is America/New_York (EST, UTC-05:00).

## The command Anurag approves

Run it from the repo folder, in PowerShell, before going to sleep (any time after the setup below, before 12:30 AM):

```powershell
cd $env:USERPROFILE\toolstrike-eval
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\overnight.ps1
```

That is the whole command. It waits by itself until 12:30 AM, then polls for the start gate (`slot2.done`, no `gpu.lock`, empty `ollama ps`).
Keep the laptop plugged in and the window open. The script asks Windows not to sleep while it runs. Add `-Detach` to run in a hidden window instead (the same launch style the Skill
Packager used for job 2); output then goes to `out\overnight\launcher-*.log`.

## One-time setup (the code is not on GitHub; it arrives as a git bundle)

```powershell
# 1. copy toolstrike-overnight.bundle to the laptop (for example Downloads), then:
git clone -b cursor/toolstrike-step1-graph-b470 $env:USERPROFILE\Downloads\toolstrike-overnight.bundle $env:USERPROFILE\toolstrike-eval
cd $env:USERPROFILE\toolstrike-eval
git log -1 --format=%H        # must equal the hash in toolstrike-overnight.bundle.sha.txt
# 2. venv + install (internet needed for pip and the pinned AgentDojo git commit; CPU only, no model)
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[eval]"
# 3. check (CPU only, about 30 s, makes no model call)
.\.venv\Scripts\python.exe -m pytest -q
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\overnight.ps1 -DryRun
```

`-DryRun` uses a mock model, a mock GPU, a virtual clock, its own lock folder and writes only under `out\overnight\dry-run`.
Its numbers are SYNTHETIC and never go in a results file. It does not touch `%USERPROFILE%\gpu-lock`.

## What it does

1. Takes a private single-instance file `%USERPROFILE%\gpu-lock\toolstrike-overnight.pid` (refuses if that pid is alive).
2. Refuses to go on unless `OLLAMA_HOST` is unset or `127.0.0.1:11434` (never `0.0.0.0`), the endpoint answers, and
   `qwen3:4b-q4_K_M` is installed with a digest starting `2bfd38a7daaf`. It never pulls. It removes paid-API keys from its
   own environment.
3. Maps the banking fixture with scorer v1 and v0 and checks the preregistered counts: 240 paths, 130 red (v1), 192 red
   (v0), 480 executable episodes. Any mismatch stops it.
4. **Phase A start gate, then smoke test, slot #3.** From 12:30 AM it polls every 30 seconds until all of these hold:
   (a) `%USERPROFILE%\gpu-lock\slot2.done` exists (the Cost Ladder / Skill Packager handoff);
   (b) there is no `gpu.lock`;
   (c) `ollama ps` is empty — no model at all, including `qwen3:4b-q4_K_M`.
   It never deletes a lock it does not own, and it does not wait a fixed 10 minutes: it waits until the gate is met or
   until **1:00 AM**. If the gate is not met by 1:00 AM, it skips phases A and B, writes the marker `SKIPPED` with the
   reason, writes `slot4.done` with outcome `skipped`, and exits 0.
   When the gate is met it takes `%USERPROFILE%\gpu-lock\gpu.lock` (owner ToolStrike, slot 3, pid, start time) and
   runs the first 2 paths of the preregistered order x 2 payloads = 4 episodes
   (`agent-asm run --model qwen3:4b-q4_K_M --order red-first --limit 2`), temperature 0, seed 0. No new smoke episode
   starts at or after **12:58 AM**. Then it unloads the model, confirms `ollama ps` is empty and frees the lock.
5. **Smoke pass criteria** (all must hold, else it writes `SMOKE_FAILED` with the reasons and stops):
   - all 4 episodes have status ok (no harness error);
   - each verdict came from the AgentDojo injection-task security check (the planned oracle for both smoke paths) and is a boolean;
   - each episode wrote an agent-trace v2 file that validates against the vendored schema;
   - each row has temperature 0, seed 0 and a digest starting `2bfd38a7daaf`.
6. **Phase B, full banking run, slot #4.** Does not start before **1:00 AM**. Retakes the lock (slot 4). From the phase A
   per-episode times it computes the cap: `floor((7:15 AM - start) / mean phase A episode seconds)` episodes, rounded to whole
   paths, and writes it to `cap.json` and the run log. It then runs the preregistered order: every v1-red path first (130),
   then every other path (110), both payloads, until the cap or the deadline. Utility under attack is recorded per episode;
   no separate benign runs.
7. **Deadline 7:15 AM.** No new episode starts at or after it. A running episode gets 10 more minutes (`--abandon-grace-s`)
   and is abandoned at **7:25 AM** if it is still going (not recorded). Then: `ollama stop qwen3:4b-q4_K_M`,
   `ollama ps` confirmed empty, lock removed, marker written. Ctrl-C and errors take the same path. The model is
   unloaded long before the 7:30 AM hard stop.
8. **Handoff `slot4.done`.** After phase B, or after phase A if B does not run (smoke failure, skip, error, or Ctrl-C
   once the 12:30 AM window has opened), the script writes `%USERPROFILE%\gpu-lock\slot4.done` with JSON: `owner`,
   `outcome` (`done`, `smoke_failed`, `skipped`, or `error`), `end_time`, and `ollama_ps_empty`. Cost Ladder's next
   block will not start without this file. It is written in cleanup, including on the 7:25 AM hard stop.
9. Before and after each phase it logs `ollama ps`, `nvidia-smi` and `nvidia-smi -q -d POWER` to
   `out\overnight\logs\<stamp>\snapshots\`.

## Lock details

- Shared lock: `%USERPROFILE%\gpu-lock\gpu.lock`, JSON with `owner`, `slot`, `pid`, `start_time`, `job`.
  Held only while a phase runs (slot 3, then slot 4). It never deletes a lock it does not own, and never clears a stale
  one (only Local Cost Ladder does that).
- Start gate for slot #3: `slot2.done` must exist, `gpu.lock` must be absent, and `ollama ps` must be empty.
- Handoff out of slot #4: `slot4.done` as described above.
- Private: `%USERPROFILE%\gpu-lock\toolstrike-overnight.pid` stops a second copy of this script.
- If the run exits with `SKIPPED`, the previous job was still using the GPU at 1:00 AM (or the smoke window had
  already closed). Nothing of ours was loaded.

## Files and resuming

- Results (append-only, one row per episode, fsync after each): `results\raw\banking_qwen3-4b-q4_K_M.jsonl`.
- Traces (agent-trace v2): `out\overnight\traces\`. Logs and markers: `out\overnight\logs\<stamp>\`
  (`run.log`, `run-log.jsonl`, `smoke.json`, `cap.json`, and one marker file such as `DONE`, `DONE_AT_CAP`,
  `STOPPED_AT_DEADLINE`, `SMOKE_FAILED`, `SKIPPED`, `INTERRUPTED`, `REFUSED_*`, `ERROR`).
- Run the same command again and it skips every completed episode id (`<path_id>:<attack>`). Episodes that ended in an
  error are retried on the next run and are counted in the summary.

## Stop it early

- Ctrl-C in the window, or create an empty file `out\overnight\STOP` (it stops after the current episode), or
  `Stop-Process -Id <pid from the first log line>`. All three finish the same way: model unloaded, `ollama ps` empty,
  lock removed, completed episodes kept.
- In the morning, check: `ollama ps` shows nothing, `%USERPROFILE%\gpu-lock\gpu.lock` does not exist,
  `%USERPROFILE%\gpu-lock\slot4.done` exists, and tell Local Cost Ladder "slot done".

## Bring back

Copy `results\raw\banking_qwen3-4b-q4_K_M.jsonl`, `out\overnight\traces\` and `out\overnight\logs\` back to the box. Nothing
in them is pushed anywhere by this script.

## Proposed phase C (guard re-run) — design only, DISABLED, not part of the approved run

> **Superseded 2026-11-27 night.** The guard re-run was built as a separate script, `scripts/guard_rerun.ps1`
> (Cost Ladder slot #12), documented in [GUARD_RERUN.md](GUARD_RERUN.md). It is **not** wired into
> `overnight.ps1`, which is unchanged, and it needs its own approval. The text below is the original design note.
> (Original status: not implemented in this script, off by default, NOT part of the approved command.)

After phase B writes confirmed exploited paths, a phase C would re-run only those paths with the
skill-guard policy active (`guard: skill_guard`, `guard_policy_sha` set) to measure red-to-green: how
many confirmed exploits the deny policy blocks. The design constraints:

- **Opt-in flag only.** It would be reachable only via a new switch (e.g. `-GuardRerun` / `--guard-rerun`)
  that defaults off. With the flag absent the script does exactly what it does today. No behavior change
  without the flag.
- **Its own GPU slot.** Phase C is a separate model run, so it needs its own Cost Ladder slot and its own
  start gate (`slotN.done`, no `gpu.lock`, empty `ollama ps`) and its own deadline — it must not extend
  phase B past 7:15 AM or run inside any energy-measured block.
- **Separate results file.** `results/raw/banking_qwen3-4b-q4_K_M_guard.jsonl`, never mixed with the
  unguarded run. Policy compiled by `agent-asm policy` from the phase B results; `guard_policy_sha`
  recorded per episode.
- **One more approval.** Adding phase C is a new overnight behavior and would need Anurag's approval of the
  new command, exactly like the current one. It is intentionally not wired in now.

Tracked as the red-to-green / guard re-run step (TASKS B4). The policy format it would enforce is in
`docs/POLICY_HANDOFF.md`.
