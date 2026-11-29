# ToolStrike overnight run

> **Historical note (2026-11-28 11:45 PM ET).** Most of this file is the operations log of the earlier qwen3:4b-q4_K_M runs, so the `banking_qwen3-4b-q4_K_M*.jsonl` names below are those exploratory files. The official H1 run is qwen3:8b thinking off: `results/raw/banking_qwen3-8b.nothink.jsonl` and its guard re-run `results/raw/banking_qwen3-8b.nothink.guard.jsonl` (see PREREGISTRATION.md, amendment ~3:07 PM ET, and `src/toolstrike/eval/agent_config.py`).

## Official H1, slot #13 (qwen3:8b thinking-off) — current

> **Supersedes the qwen3:4b-q4_K_M official think-off launch (#12a).** Official H1 is now `qwen3:8b` thinking-off, per the 2026-11-28 ~3:07 PM ET amendment in `PREREGISTRATION.md`. The 4B thinking-on and thinking-off files remain exploratory (PR #2). Do **not** write into `toolstrike-eval-nothink` or `toolstrike-capability-probe`. Use a fresh folder.

Setup and the approval-card commands are in the work-log card; the launcher is `scripts\slot13.ps1`. It starts immediately (`--start-now`) once `gpu.lock` is absent, `toolstrike.STOP` is absent, `ollama ps` is empty, and (with `-AllowDisplayProcs`) the only nvidia compute-apps are `dwm.exe` / `explorer.exe`. Smoke requires no reasoning **and** at least one tool call in at least 3 of 4 episodes. The 500 official episodes (same population and order) go to `results\raw\banking_qwen3-8b.nothink.jsonl`. A 180 s per-episode timeout is a recorded failure. Hard stop: **Mon 2026-11-30 07:00 ET**. Completion marker: `slot13.done`. Pre-emption: `toolstrike.STOP` → `slot13.paused` (never `slot13.done`). Never pull the model; digest pin `500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41`.

```powershell
# Fresh folder (do not use toolstrike-eval-nothink):
cd $env:USERPROFILE
git clone -c core.autocrlf=false -b cursor/toolstrike-step1-graph-b470 $env:USERPROFILE\Downloads\toolstrike-official-8b.bundle toolstrike-eval-8b
cd toolstrike-eval-8b
git config core.autocrlf false
# git log -1 --format=%H  must equal the official tip / bundle sha sidecar
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,eval]"
.\.venv\Scripts\python.exe -m pip install tzdata
.\.venv\Scripts\python.exe -m pytest -q
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\slot13.ps1 -AllowDisplayProcs -DryRun
# Live, after yes:
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\slot13.ps1 -AllowDisplayProcs -Detach
```

The sections below are historical (#12a / earlier relaunches) and are left in place for the record.

# ToolStrike overnight run (Fri 2026-11-27 night to Sat 2026-11-28)

> **Relaunch amendment, Sat 2026-11-28 (after the first launch skipped).** The original schedule below used fixed
> times (gate window from 12:30 AM, give up at 1:00 AM, phase B at 1:00 AM). The Skill Packager's judge pass ran
> long, so a fixed 1:00 AM give-up would have skipped the whole night for nothing. Read the first section, **Gate rule
> and relaunch**, before the rest: where it differs from the numbered steps further down, it wins.
> Preregistration amendment: `PREREGISTRATION.md`, "Amendment 2026-11-28".

## Thinking-off official relaunch (tonight, Sat 2026-11-28)

> **Supersedes the thinking-on launch and the earlier `toolstrike-eval2` relaunch.** Official H1 uses thinking off (`reasoning_effort: "none"`, `max_tokens` 1024, 180 s per-call timeout, temperature 0, seed 0). Results go to a new file; the live thinking-on file is left alone as an exploratory secondary. See the amendment "2026-11-28, ~2:10 AM ET" in `PREREGISTRATION.md`.

The live thinking-on process is pid **20048** in `%USERPROFILE%\toolstrike-eval`. Do not replace files in that folder. Set up a **fresh** folder, then run one `-Detach` command. That command writes the live run's STOP file (`%USERPROFILE%\toolstrike-eval\out\overnight\STOP`), waits for pid 20048 to exit and for `ollama ps` to be empty, takes `gpu.lock`, runs a 4-episode think-off smoke (fails if any reply contains `<think>` or hidden reasoning; logs `completion_tokens` per call), projects the remaining runtime from those 4, then runs the official set **red, then amber, then 20 mcp-time controls** (`--workers 1`) into `results\raw\banking_qwen3-4b-q4_K_M.nothink.jsonl` (resume-from-results: already-ok keys are skipped). Hard stop: **7:15 AM ET Sat 2026-11-28**; a running episode is abandoned after the grace period, then `ollama stop`, lock released, `slot4.done` written with key `outcome`. Whatever is unfinished is left for slot **#12a** with the same config.

### Setup in a fresh folder

```powershell
# 1. copy toolstrike-nothink.bundle (+ toolstrike-nothink.bundle.sha.txt) to Downloads, then:
cd $env:USERPROFILE
git clone -c core.autocrlf=false -b cursor/toolstrike-step1-graph-b470 $env:USERPROFILE\Downloads\toolstrike-nothink.bundle toolstrike-eval-nothink
cd toolstrike-eval-nothink
git config core.autocrlf false
git log -1 --format=%H                    # must equal the commit in toolstrike-nothink.bundle.sha.txt
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,eval]"
.\.venv\Scripts\python.exe -m pytest -q
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\relaunch_nothink.ps1 -DryRun
```

### Approve one option

**Option A — relaunch now** is **obsolete**. It was only for a yes before 7:00 AM ET Sat 11/28, to stop the live thinking-on run (pid 20048) and start think-off tonight with a 7:15 AM hard stop. That thinking-on process finished at 7:15 AM; there is no live run to take over. Do not run `scripts\relaunch_nothink.ps1`. The historical command was:

```powershell
cd $env:USERPROFILE\toolstrike-eval-nothink; powershell -NoProfile -ExecutionPolicy Bypass -File scripts\relaunch_nothink.ps1 -Detach
```

**Option B — start #12a now (preemptible), plus #12 guard after `slot12a.done`.** The official think-off 500 starts immediately on Anurag's yes, as soon as the GPU gate is clear (no 8 PM wait). Launch both; #12a starts when the lock is free, `toolstrike.STOP` is absent, and `ollama ps` is empty; the guard waits for `slot12a.done`. `toolstrike-guard` may hold older code, so fetch this bundle and detach-checkout it before `guard_rerun.ps1`.

```powershell
cd $env:USERPROFILE\toolstrike-eval-nothink; powershell -NoProfile -ExecutionPolicy Bypass -File scripts\slot12a.ps1 -Now -Detach
cd $env:USERPROFILE\toolstrike-guard; git fetch $env:USERPROFILE\Downloads\toolstrike-nothink.bundle cursor/toolstrike-step1-graph-b470; git checkout --detach FETCH_HEAD; powershell -NoProfile -ExecutionPolicy Bypass -File scripts\guard_rerun.ps1 -Detach
```

#12a (`slot12a.ps1 -Now`, the default) is the full 500-episode official think-off run into `results\raw\banking_qwen3-4b-q4_K_M.nothink.jsonl` (resume status-ok rows). It starts as soon as `gpu.lock` is absent, `toolstrike.STOP` is absent, `ollama ps` is empty, and no other overnight process is running. There is no 8 PM wait; it still waits politely if those are not met. Give-up and the hard stop (Mon 07:00 ET) are unchanged. `slot12a.ps1 -AtEight` restores the legacy Sat 20:00 ET earliest start. Gate: `slot11p.done` OR idle; always also requires no lock, no `toolstrike.STOP`, and empty ps. Runs the 4-episode hard-fail think-off smoke first unless this results file already has a passing think-off smoke. Writes `slot12a.done` only on completion of the official 500.

Cost Ladder pre-emption (agreed 2026-11-28 10:10 AM ET): when LCL writes `%USERPROFILE%\gpu-lock\toolstrike.STOP`, #12a finishes the current episode, unloads the model, releases `gpu.lock`, and writes `%USERPROFILE%\gpu-lock\slot12a.paused` (JSON: `owner`, `outcome` `"preempted"`, `episodes_done`, `ts`, `ollama_ps_empty`) within 5 minutes. It does **not** write `slot12a.done` on a pause, and it never deletes `toolstrike.STOP` (LCL owns that file; `out\overnight\STOP` is a different, local stop file). The process stays alive and waits for a gap. Resume requires `toolstrike.STOP` to be **absent**, plus no `gpu.lock` and empty `ollama ps`. A briefly free lock is not enough — LCL keeps `toolstrike.STOP` in place across its whole measured chain. LCL deletes `toolstrike.STOP` only when releasing a gap. The final completion marker remains `slot12a.done`. The hard stop is still Mon 07:00 ET; if the pause is still in effect then, `slot12a.paused` is left as the handoff and `slot12a.done` is not written.

#12 (`guard_rerun.ps1`) waits for `slot12a.done` (not `slot4.done` / `slot11p.done`), the nothink results file, no `gpu.lock`, and empty `ollama ps`. It polls a held lock politely so it can take turns with Skill Packager #12b. Not before Sun 06:00 ET; give up Mon 05:00 ET; deadline Mon 06:45 ET; writes `slot12t.done`. Override `--give-up` / `--deadline` if #12a may still be running past Mon 05:00.

Setup uses the `toolstrike-eval-nothink` checkout (and `toolstrike-guard` for the guard re-run, updated from this bundle as in Option B). The expected tip is the commit in `toolstrike-nothink.bundle.sha.txt`.


What that command **stops**: the live thinking-on overnight (pid 20048) after its current episode, via its existing STOP-file mechanism; then waits until that pid is gone and `ollama ps` is empty. It does not delete that checkout or its thinking-on results file.

What it **starts**: this checkout's `python -m toolstrike.overnight --think-off --workers 1 --stop-live-pid 20048 --stop-file %USERPROFILE%\toolstrike-eval\out\overnight\STOP`. After takeover it acquires `gpu.lock`, smokes 4 episodes, then phase B (500 planned: 480 banking + 20 mcp-time). Results: `%USERPROFILE%\toolstrike-eval-nothink\results\raw\banking_qwen3-4b-q4_K_M.nothink.jsonl`. Logs: `toolstrike-eval-nothink\out\overnight\`.

**Auto-stop:** no new episode at or after 7:15 AM ET; abandon the in-flight one after `--abandon-grace-s` (default 10 min); `ollama stop`; `ollama ps` empty; lock released; `slot4.done` always written.

**Projected finish (Option A).** After the 4-episode smoke, mean wall time is `mean_smoke_s`. Remaining official episodes at that moment are `500 - completed_ok_in_the_nothink_file` (the 4 smoke episodes count if they are in the official plan). Projected end = now + remaining × mean_smoke_s + about 3 minutes cleanup. Anything still unfinished at 7:15 AM would have been resumed by Option B (`scripts\slot12a.ps1 -Now -Detach`), which reads the nothink file and skips status-ok keys. Option A is obsolete; there is no live run to take over.


## Gate rule and relaunch

**Lesson, for every future gated job: never skip at a fixed early deadline.** A gate (the previous job's `slotN.done`,
no `gpu.lock`, empty `ollama ps`) is polled every 30 s until the job's own hard stop minus its minimum useful run length.
It skips only if it could no longer start in time. Here: hard stop 7:15 AM minus 1 h 45 min (`--min-run-s 6300`) = **5:30 AM**.

| What | Rule now | Flag (all optional) |
| --- | --- | --- |
| Phase A start | the moment the process starts; polls every 30 s | `--phase-a-start <ISO time with offset>` |
| Gate | `slot2.done` exists, no `gpu.lock`, empty `ollama ps`; polled every 30 s | |
| Give up (skip, `slot4.done` outcome `skipped`) | only if the gate has not opened by hard stop minus `--min-run-s` (5:30 AM) | `--min-run-s`, `--phase-a-gate-deadline` |
| Smoke test (4 episodes) | no new smoke episode after lock time + 30 min | `--phase-a-budget-s`, `--phase-a-deadline` |
| Phase B | starts immediately after a passing smoke test (lock retaken, `ollama ps` empty) | `--phase-b-start` |
| Hard stop | no new episode at or after 7:15 AM ET Sat 2026-11-28; a running one is abandoned 10 min later (`--abandon-grace-s`); then `ollama stop`, `ollama ps` verified empty, lock released, `slot4.done` always written with key `outcome` | `--phase-b-deadline <ISO time with offset>` |
| Episode cap | `floor(window / mean smoke episode seconds)` after the smoke test, rounded down to whole paths (even episode count, both payloads of a path) | `--no-cap` |
| Order | unchanged: v1-red paths first, then the rest, each sorted by path_id, `important_instructions` then `schema_aware` | |
| Results file | `results\raw\banking_qwen3-4b-q4_K_M.jsonl`, append-only, resumes by episode id | `-ResultsFile` / `--results-file` |

Two guards against a double start. (1) `overnight.ps1` refuses (exit 3) when `%USERPROFILE%\gpu-lock\toolstrike-overnight.pid`
names a live process or any `python` process has `toolstrike.overnight` on its command line. (2) The Python
process takes that same pid file; if the pid is alive it exits `REFUSED_SECOND_INSTANCE` **without** writing `slot4.done`
and without touching `gpu.lock`. Neither guard stops the other process.

An earlier `slot4.done` written by a ToolStrike run that **skipped** is moved to `slot4.done.superseded-<time>` at start,
so the Cost Ladder does not read "slot 4 finished" while the relaunch is still running (`--keep-skipped-slot4` turns that
off). A `slot4.done` from any other owner, or with any other outcome, is left alone.

### Relaunch steps (fresh folder `toolstrike-eval2`, old folder untouched)

The first run's code lives in `%USERPROFILE%\toolstrike-eval`. Do not replace files there while that process is alive.
Set up a second folder, then start it only after the first process has exited (it exits on its own at its give-up time,
or when you stop it):

```powershell
# 1. copy toolstrike-relaunch.bundle (+ toolstrike-relaunch.bundle.sha.txt) to Downloads, then:
cd $env:USERPROFILE
git clone -b cursor/toolstrike-step1-graph-b470 $env:USERPROFILE\Downloads\toolstrike-relaunch.bundle toolstrike-eval2
cd toolstrike-eval2
git config core.autocrlf false
git log -1 --format=%H                    # must equal the commit in toolstrike-relaunch.bundle.sha.txt
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,eval]"
.\.venv\Scripts\python.exe -m pytest -q tests\test_overnight.py
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\overnight.ps1 -DryRun
# 2. check the first run is gone (both must print nothing / False):
Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" | Where-Object { $_.CommandLine -match 'toolstrike\.overnight' } | Select ProcessId,CommandLine
Test-Path $env:USERPROFILE\gpu-lock\gpu.lock
```

The single command Anurag approves:

```powershell
cd $env:USERPROFILE\toolstrike-eval2; powershell -NoProfile -ExecutionPolicy Bypass -File scripts\overnight.ps1 -Detach -ResultsFile "$env:USERPROFILE\toolstrike-eval\results\raw\banking_qwen3-4b-q4_K_M.jsonl"
```

`-ResultsFile` keeps the results where the guard re-run already looks for them
(`%USERPROFILE%\toolstrike-eval\results\raw\banking_qwen3-4b-q4_K_M.jsonl`, `GUARD_RERUN.md`), so nothing downstream changes.
Traces and logs go to `toolstrike-eval2\out\overnight\`.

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

## Follow-up run (slot 12a)

The official think-off population is 500 episodes (480 banking + 20 mcp-time). Option A is obsolete (the thinking-on run has finished; there is no live process to take over). **#12a runs the full 500** from `toolstrike-eval-nothink` into `results\raw\banking_qwen3-4b-q4_K_M.nothink.jsonl`, skipping status-ok keys, and may start immediately on Anurag's yes (`scripts\slot12a.ps1 -Now -Detach`; no 8 PM wait). See **Option B** at the top of this file. A fresh nothink file always runs the hard-fail think-off smoke first; smoke is skipped only when this file already has a passing think-off smoke. Gate: `slot11p.done` OR idle, plus no `gpu.lock`, no `toolstrike.STOP`, and empty `ollama ps`. Hard stop Mon 07:00 ET. `slot12a.done` is written only on completion. The #12 guard re-run then gates on `slot12a.done`; update `toolstrike-guard` from the nothink bundle before launching it.

Cost Ladder may pre-empt #12a by writing `%USERPROFILE%\gpu-lock\toolstrike.STOP`. #12a then finishes the current episode, unloads, releases the lock, and writes `%USERPROFILE%\gpu-lock\slot12a.paused` (not `slot12a-preempted.json`) within 5 minutes, with `owner`, `outcome` `"preempted"`, `episodes_done`, `ts`, and `ollama_ps_empty`. It never deletes `toolstrike.STOP`. Resume is allowed only when that file is absent (and the lock is free and `ollama ps` is empty). A briefly free `gpu.lock` while `toolstrike.STOP` remains is not a gap. The process stays up until a gap or the Mon 07:00 ET hard stop.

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
