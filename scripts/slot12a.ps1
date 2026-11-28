# ToolStrike slot #12a: full 500-episode official think-off run (fallback if tonight's relaunch is not approved).
# Windows 11, native Windows Python, no WSL. Loopback Ollama only. Paid-API keys removed. OLLAMA_HOST never set.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\slot12a.ps1 -DryRun
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\slot12a.ps1 -Detach
#
# Waits until Sat 2026-11-28 20:00 ET, then starts when slot11p.done exists OR the GPU is idle
# (no gpu.lock and empty ollama ps); always also requires no gpu.lock and empty ollama ps.
# Runs the 4-episode think-off smoke unless this results file already has a passing think-off smoke,
# then the 500 official episodes (red, amber, 20 mcp-time controls, --workers 1), resumes status-ok
# rows in results\raw\banking_qwen3-4b-q4_K_M.nothink.jsonl, hard-stops Mon 2026-11-30 07:00 ET,
# writes slot12a.done with key outcome. See scripts\OVERNIGHT.md.
# Cost Ladder pre-emption: gpu-lock\toolstrike.STOP (LCL-owned, we never delete it) causes
# a pause after the current episode. Handoff is gpu-lock\slot12a.paused (outcome "preempted");
# not slot12a-preempted.json, and not slot12a.done. Resume requires toolstrike.STOP to be
# absent, even if gpu.lock is briefly free. The process stays alive until a gap or Mon 07:00 ET.
param(
  [switch]$DryRun,
  [switch]$Detach,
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
  "--follow-up",
  "--workers", "1",
  "--gate-marker", "slot11p.done",
  "--done-marker", "slot12a.done",
  "--phase-a-start", "2026-11-28T20:00:00-05:00",
  "--phase-b-deadline", "2026-11-30T07:00:00-05:00"
)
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

