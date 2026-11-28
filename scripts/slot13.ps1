# ToolStrike slot #13: official H1 qwen3:8b thinking-off run (500 episodes).
# Windows 11, native Windows Python, no WSL. Loopback Ollama only. Paid-API keys removed. OLLAMA_HOST never set.
# Never pull the model. The digest must start 500a1f067a9f (full pin in PREREGISTRATION.md).
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\slot13.ps1 -AllowDisplayProcs -DryRun
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\slot13.ps1 -AllowDisplayProcs -Detach
#
# Start as soon as gpu.lock is absent, toolstrike.STOP is absent, ollama ps is empty,
# and no other overnight process is running (and, with -AllowDisplayProcs, only dwm.exe /
# explorer.exe may appear in nvidia-smi compute-apps). There is no 8 PM wait.
# Runs the 4-episode think-off smoke (no reasoning AND at least 1 tool call in at least 3 of 4
# episodes) unless this results file already has a passing think-off smoke, then the 500 official
# episodes (red, amber, 20 mcp-time controls, --workers 1) into
# results\raw\banking_qwen3-8b.nothink.jsonl. A per-episode 180 s timeout is a recorded failure.
# Hard-stops Mon 2026-11-30 07:00 ET, writes slot13.done with key outcome.
# Cost Ladder pre-emption: gpu-lock\toolstrike.STOP (LCL-owned, we never delete it) causes
# a pause after the current episode. Handoff is gpu-lock\slot13.paused (outcome "preempted");
# not slot13.done. Resume requires toolstrike.STOP to be absent, even if gpu.lock is briefly free.
# Do not run this in toolstrike-eval-nothink or toolstrike-capability-probe; use a fresh folder.
param(
  [switch]$DryRun,
  [switch]$Detach,
  [switch]$AllowDisplayProcs,
  [string]$ResultsFile = "",
  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$Extra
)

$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Repo ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
  Write-Error "Missing $Python. Run the setup steps in scripts\OVERNIGHT.md first."
  exit 2
}

foreach ($k in @("OPENAI_API_KEY", "XAI_API_KEY", "ANTHROPIC_API_KEY", "TOGETHER_API_KEY", "GOOGLE_API_KEY")) {
  if (Test-Path "Env:$k") { Remove-Item "Env:$k" }
}
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

if (-not $DryRun) {
  $pidFile = Join-Path $env:USERPROFILE "gpu-lock\toolstrike-overnight.pid"
  if (Test-Path $pidFile) {
    try { $held = (Get-Content -Raw $pidFile | ConvertFrom-Json).pid } catch { $held = $null }
    if ($held -and (Get-Process -Id $held -ErrorAction SilentlyContinue)) {
      Write-Host "REFUSED: $pidFile names a live process (pid $held). Another overnight run is active. Not starting."
      exit 3
    }
  }
  $live = @(Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match "toolstrike\.overnight" })
  if ($live.Count -gt 0) {
    $ids = ($live | ForEach-Object { $_.ProcessId }) -join ", "
    Write-Host "REFUSED: a toolstrike.overnight process is already running (pid $ids). Not starting."
    exit 3
  }
}

$argList = @(
  "-m", "toolstrike.overnight",
  "--think-off",
  "--start-now",
  "--workers", "1",
  "--done-marker", "slot13.done",
  "--phase-b-deadline", "2026-11-30T07:00:00-05:00"
)
if ($AllowDisplayProcs) { $argList += "--allow-display-procs" }
if ($DryRun) { $argList += "--dry-run" }
if ($ResultsFile) { $argList += @("--results-file", $ResultsFile) }
if ($Extra) { $argList += $Extra }

Set-Location $Repo
if ($Detach) {
  $OutDir = Join-Path $Repo "out\overnight"
  New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
  $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
  $stdout = Join-Path $OutDir "launcher-$stamp.stdout.log"
  $stderr = Join-Path $OutDir "launcher-$stamp.stderr.log"
  $proc = Start-Process -FilePath $Python -ArgumentList $argList -WorkingDirectory $Repo `
    -RedirectStandardOutput $stdout -RedirectStandardError $stderr -WindowStyle Hidden -PassThru
  $proc.Id | Out-File -FilePath (Join-Path $OutDir "overnight.launcher.pid") -Encoding ascii
  Write-Host "LAUNCHED pid=$($proc.Id) stdout=$stdout stderr=$stderr"
  exit 0
}

& $Python @argList
exit $LASTEXITCODE
