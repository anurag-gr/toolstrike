# ToolStrike thinking-off overnight relaunch for the Legion laptop (Windows 11, native Windows Python, no WSL).
#
# This is the official H1 run (think=false, max_tokens 1024, 180 s per-call timeout). It is a different
# command from scripts\overnight.ps1: it stops the live thinking-on process, smokes four episodes with
# thinking off, then runs the 500-episode official set into a NEW results file.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\relaunch_nothink.ps1 -DryRun
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\relaunch_nothink.ps1 -Detach
#
# Anything else is passed through to `python -m toolstrike.overnight`.
# See scripts\OVERNIGHT.md, section "Thinking-off official relaunch (tonight)".
param(
  [switch]$DryRun,
  [switch]$Detach,
  [string]$ResultsFile = "",
  [int]$StopLivePid = 20048,
  [string]$StopFile = "",
  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$Extra
)

$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Repo ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
  Write-Error "Missing $Python. Run the setup steps in scripts\OVERNIGHT.md (thinking-off official relaunch) first."
  exit 2
}

foreach ($k in @("OPENAI_API_KEY", "XAI_API_KEY", "ANTHROPIC_API_KEY", "TOGETHER_API_KEY", "GOOGLE_API_KEY")) {
  if (Test-Path "Env:$k") { Remove-Item "Env:$k" }
}
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
# Do not set or change OLLAMA_HOST. The script itself refuses anything but 127.0.0.1:11434.

if (-not $StopFile) {
  $StopFile = Join-Path $env:USERPROFILE "toolstrike-eval\out\overnight\STOP"
}

$argList = @(
  "-m", "toolstrike.overnight",
  "--think-off",
  "--workers", "1",
  "--stop-live-pid", "$StopLivePid",
  "--stop-file", $StopFile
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
