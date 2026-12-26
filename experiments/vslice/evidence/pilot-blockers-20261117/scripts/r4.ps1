# Rehearsal 4 driver (ledger I-30, I-31): two kits on one host (PostgreSQL on the default controller port, MySQL on
# 127.0.0.1:58202), DSN files instead of DSN arguments. Writes observations\*.txt next to this script.
param([Parameter(Mandatory = $true)][ValidateSet('phase1', 'phase2', 'phase3')][string]$Phase)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$obs = Join-Path $here 'observations'
[IO.Directory]::CreateDirectory($obs) | Out-Null
function Step([string]$engine, [string]$cmd) { & (Join-Path $here 'step.ps1') -Engine $engine -Command $cmd }
function Note([string]$file, $lines) { Add-Content -LiteralPath (Join-Path $obs $file) -Value $lines -Encoding UTF8 }
function Stamp([string]$file, [string]$title) { Note $file "## $((Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')) $title" }

# Every password of both secrets files, for the search of the command lines (never written out).
function Get-Passwords {
    $pw = @()
    foreach ($e in 'pg', 'mysql') {
        $s = Get-Content -LiteralPath (Join-Path $here "$e\secrets.json") -Raw | ConvertFrom-Json
        foreach ($d in @($s.approve_dsn, $s.monitor_dsn, $s.reconcile_dsn, $s.sink_dsn) + @($s.capture_dsns)) {
            if ($d -match '^[a-z]+://[^:/@]+:([^@]+)@') { $pw += $Matches[1] }
            elseif ($d -match '^[^:/@]+:([^@]+)@tcp\(') { $pw += $Matches[1] }
            else { throw "no password found in a DSN of $e" }
        }
    }
    return @($pw | Select-Object -Unique)
}

function Get-KitProcesses {
    @(Get-CimInstance Win32_Process | Where-Object {
            $_.Name -in 'verdandi-fanout.exe', 'verdandi-cdc.exe' -or ($_.Name -eq 'java.exe' -and $_.CommandLine -like '*verdandi-intake-pg.jar*') })
}

function Save-CommandLines([string]$label) {
    $pw = Get-Passwords
    $procs = Get-KitProcesses
    Stamp 'cmdlines.txt' $label
    foreach ($p in $procs) { Note 'cmdlines.txt' ("PID {0} {1}: {2}" -f $p.ProcessId, $p.Name, $p.CommandLine) }
    $hits = 0; $refs = 0
    foreach ($p in $procs) {
        foreach ($w in $pw) { if ($p.CommandLine.Contains($w)) { $hits++ } }
        $refs += ([regex]::Matches($p.CommandLine, '@[A-Za-z]:\\')).Count
    }
    Note 'cmdlines.txt' "processes: $($procs.Count); passwords checked: $($pw.Count); password occurrences in command lines: $hits; @ references: $refs"
    "cmdlines $label processes=$($procs.Count) password_hits=$hits refs=$refs"
}

function Save-Acl([string]$label, [string]$path) {
    Stamp 'acl.txt' "$label $path"
    if (Test-Path -LiteralPath $path) {
        Note 'acl.txt' (& icacls.exe $path | ForEach-Object { "$_" })
        Note 'acl.txt' (Get-ChildItem -LiteralPath $path | ForEach-Object { "file $($_.Name) $($_.Length) bytes" })
    } else { Note 'acl.txt' 'absent' }
}

function Wait-Event([string]$file, [string]$text, [int]$seconds) {
    $t = [Diagnostics.Stopwatch]::StartNew()
    while ($t.Elapsed.TotalSeconds -lt $seconds) {
        if ((Test-Path -LiteralPath $file) -and (Select-String -LiteralPath $file -SimpleMatch $text -Quiet)) { return [Math]::Round($t.Elapsed.TotalSeconds, 1) }
        Start-Sleep -Seconds 2
    }
    return -1
}

switch ($Phase) {
    'phase1' {
        # Checks before and after closing the secrets files, then approve and start of both kits.
        Step 'pg' 'check'; Step 'mysql' 'check'
        foreach ($e in 'pg', 'mysql') {
            $f = Join-Path $here "$e\secrets.json"
            Stamp 'acl.txt' "secrets_file $e before"; Note 'acl.txt' (& icacls.exe $f | ForEach-Object { "$_" })
            & icacls.exe $f /inheritance:r /grant:r "*$([Security.Principal.WindowsIdentity]::GetCurrent().User.Value):F" | Out-Null
            Stamp 'acl.txt' "secrets_file $e after icacls"; Note 'acl.txt' (& icacls.exe $f | ForEach-Object { "$_" })
        }
        Step 'pg' 'check'; Step 'mysql' 'check'
        Step 'pg' 'approve'; Save-Acl 'after pg approve' (Join-Path $here 'pg\state\secrets-approve')
        Step 'mysql' 'approve'; Save-Acl 'after mysql approve' (Join-Path $here 'mysql\state\secrets-approve')
        Step 'pg' 'start'
        Step 'mysql' 'start'
    }
    'phase2' {
        # Both running: command lines, DSN folders, status, a third configuration on the MySQL kit's port.
        Save-CommandLines 'both kits running'
        Save-Acl 'pg running' (Join-Path $here 'pg\state\secrets')
        Save-Acl 'mysql running' (Join-Path $here 'mysql\state\secrets')
        Step 'pg' 'status'; Step 'mysql' 'status'
        Step 'pg' 'check'; Step 'mysql' 'check'
        Step 'conflict' 'check'
        Stamp 'reconcile.txt' 'reconcile_pass wait'
        foreach ($e in 'pg', 'mysql') {
            $s = Wait-Event (Join-Path $here "$e\state\logs\reconciler.out.log") 'reconcile_pass' 900
            Note 'reconcile.txt' "$e reconcile_pass after $s s of waiting"
            "reconcile $e $s"
        }
    }
    'phase3' {
        # Stop both, restart PostgreSQL once (new DSN folder), stop again.
        Step 'mysql' 'stop'; Save-Acl 'mysql stopped' (Join-Path $here 'mysql\state\secrets')
        Step 'pg' 'stop'; Save-Acl 'pg stopped' (Join-Path $here 'pg\state\secrets')
        Save-CommandLines 'both kits stopped'
        Step 'pg' 'start'
        Save-CommandLines 'pg restarted'
        Save-Acl 'pg restarted' (Join-Path $here 'pg\state\secrets')
        Step 'pg' 'stop'; Save-Acl 'pg stopped again' (Join-Path $here 'pg\state\secrets')
        Save-CommandLines 'all stopped'
    }
}
