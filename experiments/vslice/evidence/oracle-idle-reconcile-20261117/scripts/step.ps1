# Rehearsal driver: runs one launcher command of the unpacked kit from C:\ (not the kit folder) for the configuration
# in <Engine>\pilot.json, and appends the output to <Engine>\procedure.log.
# The launcher's output goes to a file, not a pipe: the components started by Start-Process inherit the launcher's
# standard handles, so a pipe would stay open (and its reader would wait) until they stop.
param([Parameter(Mandatory = $true)][string]$Engine, [Parameter(Mandatory = $true)][string]$Command)
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$kit = Get-ChildItem -LiteralPath $here -Directory -Filter 'verdandi-*-windows-amd64' | Select-Object -First 1
$dir = Join-Path $here $Engine
$log = Join-Path $dir 'procedure.log'
$tmp = Join-Path $dir "step-$Command.out"
$tmpErr = Join-Path $dir "step-$Command.err"
$t = [Diagnostics.Stopwatch]::StartNew()
Add-Content -LiteralPath $log -Value "## $((Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')) verdandi.ps1 $Command" -Encoding UTF8
$argv = "-NoProfile -ExecutionPolicy Bypass -File `"$(Join-Path $kit.FullName 'verdandi.ps1')`" $Command -Config `"$(Join-Path $dir 'pilot.json')`""
$p = Start-Process -FilePath powershell.exe -ArgumentList $argv -WorkingDirectory 'C:\' -NoNewWindow -PassThru `
    -RedirectStandardOutput $tmp -RedirectStandardError $tmpErr
$null = $p.Handle  # keeps the handle, so ExitCode is readable after the exit
$p.WaitForExit()   # the process itself; Start-Process -Wait would also wait for its descendants
$out = @(Get-Content -LiteralPath $tmp) + @(Get-Content -LiteralPath $tmpErr)
Add-Content -LiteralPath $log -Value $out -Encoding UTF8
Add-Content -LiteralPath $log -Value "## exit $($p.ExitCode) after $([Math]::Round($t.Elapsed.TotalSeconds, 1)) s" -Encoding UTF8
$out
"exit $($p.ExitCode)"
