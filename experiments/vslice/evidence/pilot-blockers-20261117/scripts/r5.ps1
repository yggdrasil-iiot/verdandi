# Rehearsal 5 driver (second external review fixes of PR #88): the state-folder lock, unrecorded processes and the
# controller.listen check. pg and pgx are two configuration folders of the same state folder (separate procedure logs).
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$obs = Join-Path $here 'observations'
[IO.Directory]::CreateDirectory($obs) | Out-Null
function Step([string]$engine, [string]$cmd) { & (Join-Path $here 'step.ps1') -Engine $engine -Command $cmd }
function Note($lines) { Add-Content -LiteralPath (Join-Path $obs 'r5.txt') -Value $lines -Encoding UTF8; $lines }
function Stamp([string]$title) { Note "## $((Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')) $title" }
function Kit-Processes {
    @(Get-CimInstance Win32_Process | Where-Object {
            $_.Name -in 'verdandi-fanout.exe', 'verdandi-cdc.exe' -or ($_.Name -eq 'java.exe' -and $_.CommandLine -like '*verdandi-intake-pg.jar*') })
}

New-Item -ItemType Directory -Force -Path (Join-Path $here 'pgx') | Out-Null
Copy-Item -LiteralPath (Join-Path $here 'pg\pilot.json') -Destination (Join-Path $here 'pgx\pilot.json') -Force

Step 'badaddr' 'check'
Step 'pg' 'check'
Step 'pg' 'approve'

Stamp 'start in the background, then stop and approve of the same state folder while it runs'
$bg = Start-Process -FilePath powershell.exe -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$(Join-Path $here 'step.ps1')`" -Engine pg -Command start" `
    -WorkingDirectory 'C:\' -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $obs 'bg-start.out') -RedirectStandardError (Join-Path $obs 'bg-start.err')
$null = $bg.Handle
Start-Sleep -Seconds 5
Step 'pgx' 'stop'
Step 'pgx' 'approve'
$bg.WaitForExit()
Note "background start exit $($bg.ExitCode)"

Stamp 'running: kit processes'
Kit-Processes | ForEach-Object { Note ("PID {0} {1}" -f $_.ProcessId, $_.Name) }
Stamp 'pids.json removed (a launcher that died before writing it)'
Remove-Item -LiteralPath (Join-Path $here 'pg\state\run\pids.json')
Step 'pg' 'start'
Stamp 'stop with no record'
Step 'pg' 'stop'
Note "kit processes after stop: $((Kit-Processes).Count)"
Note "state_dir\secrets after stop: $(if (Test-Path -LiteralPath (Join-Path $here 'pg\state\secrets')) {'present'} else {'absent'})"
