# ToolStrike overnight run for the Legion laptop (Windows 11, native Windows Python, no WSL).
# Same launch style as the Skill Packager's run_job2_campaign.ps1: the repo's own .venv, loopback Ollama only,
# paid-API keys removed from the environment, OLLAMA_HOST never set or changed.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\overnight.ps1            # the real run
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\overnight.ps1 -DryRun    # mock model, no GPU
#   ... -Detach                                                                           # hidden window, like job 2
#
# Anything else is passed through to `python -m toolstrike.overnight` (for example --no-cap).
# The Python process waits for %USERPROFILE%\gpu-lock\slot2.done, an absent gpu.lock, and an empty
# `ollama ps` from 12:30 AM, and writes slot4.done on the way out. See scripts\OVERNIGHT.md.
# Stop it: Ctrl-C in this window, or create the file out\overnight\STOP.
param(
  [switch]$DryRun,
  [switch]$Detach,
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
# Do not set or change OLLAMA_HOST. The script itself refuses anything but 127.0.0.1:11434.

$argList = @("-m", "toolstrike.overnight")
if ($DryRun) { $argList += "--dry-run" }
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
