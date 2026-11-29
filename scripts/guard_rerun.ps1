# ToolStrike guard re-run for Cost Ladder slot 12 (Legion laptop, Windows 11, native Windows Python, no WSL).
# Same launch style as scripts\overnight.ps1: the repo's own .venv, loopback Ollama only, paid-API keys removed
# from the environment, OLLAMA_HOST never set or changed.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\guard_rerun.ps1            # the real run
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\guard_rerun.ps1 -DryRun    # mock model, no GPU
#   ... -Detach                                                                             # hidden window
#
# Anything else is passed through to `python -m toolstrike.guard_rerun` (for example --controls 20).
# The Python process refuses to start a second copy (toolstrike-guard-rerun.pid), waits for
# %USERPROFILE%\gpu-lock\slot13.done, an absent gpu.lock (retries politely if #12b holds it), an empty
# `ollama ps`, the optional -AllowDisplayProcs compute-apps allowlist, and the overnight results file (default
# %USERPROFILE%\toolstrike-eval-8b\results\raw\banking_qwen3-8b.nothink.jsonl)
# from Sun 6:00 AM (or immediately with -Now / --start-now), copies that file into this checkout (never modifying the source), gives up at Mon 5:00 AM
# (writes slot12t.done "skipped"), and always writes slot12t.done on the way out unless Cost Ladder
# toolstrike.STOP pre-empts it (handoff is slot12t.paused; we never delete STOP).
# See scripts\GUARD_RERUN.md.
param(
  [switch]$DryRun,
  [switch]$Detach,
  [switch]$Now,
  [switch]$AllowDisplayProcs,
  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$Extra
)

$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Repo ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
  Write-Error "Missing $Python. Run the setup steps in scripts\GUARD_RERUN.md first."
  exit 2
}

foreach ($k in @("OPENAI_API_KEY", "XAI_API_KEY", "ANTHROPIC_API_KEY", "TOGETHER_API_KEY", "GOOGLE_API_KEY")) {
  if (Test-Path "Env:$k") { Remove-Item "Env:$k" }
}
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
# Do not set or change OLLAMA_HOST. The Python module itself refuses anything but 127.0.0.1:11434.

$argList = @("-m", "toolstrike.guard_rerun")
if ($DryRun) { $argList += "--dry-run" }
if ($Now) { $argList += "--start-now" }
if ($AllowDisplayProcs) { $argList += "--allow-display-procs" }
if ($Extra) { $argList += $Extra }

Set-Location $Repo
if ($Detach) {
  $OutDir = Join-Path $Repo "out\guard-rerun"
  New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
  $PidFile = Join-Path $OutDir "guard.launcher.pid"
  if (Test-Path $PidFile) {
    $old = [int](Get-Content $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($old -and (Get-Process -Id $old -ErrorAction SilentlyContinue)) {
      Write-Error "A guard re-run launched earlier is still alive (pid $old). Not starting a second one."
      exit 2
    }
  }
  $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
  $stdout = Join-Path $OutDir "launcher-$stamp.stdout.log"
  $stderr = Join-Path $OutDir "launcher-$stamp.stderr.log"
  $proc = Start-Process -FilePath $Python -ArgumentList $argList -WorkingDirectory $Repo `
    -RedirectStandardOutput $stdout -RedirectStandardError $stderr -WindowStyle Hidden -PassThru
  $proc.Id | Out-File -FilePath $PidFile -Encoding ascii
  Write-Host "LAUNCHED pid=$($proc.Id) stdout=$stdout stderr=$stderr"
  exit 0
}

& $Python @argList
exit $LASTEXITCODE
