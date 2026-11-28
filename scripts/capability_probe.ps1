# Capability probe: 16 clean banking user tasks x two configs.
#   (a) qwen3:4b-q4_K_M thinking ON, 180 s hard per-episode timeout = failure
#   (b) qwen3:8b thinking OFF
# Rule: pick the fastest config with clean utility >= 40%. Tie -> 4b thinking-on.
# Neither qualifies: no official H1 run. Auto-stop 75 minutes.
# Gates: no gpu.lock, no toolstrike.STOP, empty ollama ps, no nvidia compute process
# (unless -AllowDisplayProcs, which ignores only dwm.exe and explorer.exe).
# Takes gpu.lock, unloads 4B and confirms empty ps before loading 8B,
# honors toolstrike.STOP (unload, release, write probe.paused, never deletes STOP),
# writes %USERPROFILE%\gpu-lock\probe.done on finish, releases the lock.
# Never pulls, never sets OLLAMA_HOST.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\capability_probe.ps1 -DryRun
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\capability_probe.ps1 -Detach -AllowDisplayProcs
param(
  [switch]$DryRun,
  [switch]$Detach,
  [switch]$AllowDisplayProcs,
  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$Extra
)

$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Repo ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
  Write-Error "Missing $Python. Create the venv and pip install -e `".[eval]`" first (see the probe card)."
  exit 2
}

foreach ($k in @("OPENAI_API_KEY", "XAI_API_KEY", "ANTHROPIC_API_KEY", "TOGETHER_API_KEY", "GOOGLE_API_KEY")) {
  if (Test-Path "Env:$k") { Remove-Item "Env:$k" }
}
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
# Never set OLLAMA_HOST.

$argList = @("-m", "toolstrike.capability_probe")
if ($DryRun) { $argList += "--dry-run" }
if ($AllowDisplayProcs) { $argList += "--allow-display-procs" }
if ($Extra) { $argList += $Extra }

if ($Detach -and -not $DryRun) {
  $logDir = Join-Path $Repo "out\capability-probe"
  New-Item -ItemType Directory -Force -Path $logDir | Out-Null
  $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
  $stdout = Join-Path $logDir "launcher-$stamp.stdout.log"
  $stderr = Join-Path $logDir "launcher-$stamp.stderr.log"
  $proc = Start-Process -FilePath $Python -ArgumentList $argList -WorkingDirectory $Repo -WindowStyle Hidden -PassThru -RedirectStandardOutput $stdout -RedirectStandardError $stderr
  Write-Host "started capability probe pid $($proc.Id); logs $stdout"
  exit 0
}

& $Python @argList
exit $LASTEXITCODE
