# Rehearsal 6 driver (second external review of PR #88): a state_dir written with "..", the search for unrecorded
# processes after pids.json is lost, and two launcher commands in one PowerShell session.
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$obs = Join-Path $here 'observations'
[IO.Directory]::CreateDirectory($obs) | Out-Null
$kit = (Get-ChildItem -LiteralPath $here -Directory -Filter 'verdandi-*-windows-amd64' | Select-Object -First 1).FullName
$cfg = Join-Path $here 'pg\pilot.json'
function Step([string]$cmd) { & (Join-Path $here 'step.ps1') -Engine 'pg' -Command $cmd }
function Note($lines) { Add-Content -LiteralPath (Join-Path $obs 'r6-steps.txt') -Value $lines -Encoding UTF8; $lines }
function Stamp([string]$title) { Note "## $((Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')) $title" }
function Kit-Processes {
    @(Get-CimInstance Win32_Process | Where-Object {
            $_.Name -in 'verdandi-fanout.exe', 'verdandi-cdc.exe' -or ($_.Name -eq 'java.exe' -and $_.CommandLine -like '*verdandi-intake-pg.jar*') })
}

Step 'check'
Step 'approve'
Step 'start'
Stamp 'running: command lines of the kit processes (state folder as the components got it)'
Kit-Processes | ForEach-Object { Note ("PID {0} {1}: {2}" -f $_.ProcessId, $_.Name, $_.CommandLine) }
Note "state folder written as x\..\pg\state in a command line: $(@(Kit-Processes | Where-Object { $_.CommandLine -like '*\x\..*' -or $_.CommandLine -like '*/x/..*' }).Count)"
Stamp 'pids.json removed'
Remove-Item -LiteralPath (Join-Path $here 'pg\state\run\pids.json')
Step 'stop'
Note "kit processes after stop: $((Kit-Processes).Count)"
Note "state_dir\secrets after stop: $(if (Test-Path -LiteralPath (Join-Path $here 'pg\state\secrets')) {'present'} else {'absent'})"

Stamp 'two stop commands in one PowerShell session'
& (Join-Path $kit 'verdandi.ps1') stop -Config $cfg *>&1 | ForEach-Object { Note "first: $_" }
Note "first stop exit $LASTEXITCODE"
& (Join-Path $kit 'verdandi.ps1') stop -Config $cfg *>&1 | ForEach-Object { Note "second: $_" }
Note "second stop exit $LASTEXITCODE"
