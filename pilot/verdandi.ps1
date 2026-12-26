<#
.SYNOPSIS
  Pilot launcher: start, check and stop the Verdandi controller, supervised collector and reconciler from one
  configuration file. Attended operation on one Windows host; not a Windows service.

.EXAMPLE
  .\verdandi.ps1 check   -Config D:\pilot\pilot.json
  .\verdandi.ps1 approve -Config D:\pilot\pilot.json
  .\verdandi.ps1 start   -Config D:\pilot\pilot.json
  .\verdandi.ps1 status  -Config D:\pilot\pilot.json
  .\verdandi.ps1 stop    -Config D:\pilot\pilot.json
#>
param(
    [Parameter(Mandatory = $true, Position = 0)][ValidateSet('check', 'approve', 'start', 'status', 'stop')][string]$Command,
    [Parameter(Mandatory = $true)][string]$Config
)
$ErrorActionPreference = 'Stop'
$Kit = $PSScriptRoot
# Set from controller.listen by Set-ControlAddress (VERDANDI_CONTROL_LISTEN of verdandi-fanout control-only).
$ControlUrl = $null
$Ports = @()

# Lab main classes and the reconciler's node role per engine (experiments/cdc/engine_*mes.py, v2_inventory_withdraw*.py).
$Engines = @{
    postgresql = @{ main = 'verdandi.intake.Main'; dsns = 2; role = 'primary' }
    mysql      = @{ main = 'verdandi.intake.MySqlMain'; dsns = 1; role = 'source' }
    sqlserver  = @{ main = 'verdandi.intake.SqlServerMain'; dsns = 1; role = 'primary' }
    oracle     = @{ main = 'verdandi.intake.OracleMain'; dsns = 1; role = 'source' }
}

# Set by start: the state paths and the in-memory list of what this start launched (added before pids.json is
# written, so a failed write does not hide a process from the rollback).
$script:Rollback = $null
function Fail([string]$msg) {
    Write-Host "FAIL  $msg" -ForegroundColor Red
    if ($script:Rollback) {
        $rb = $script:Rollback; $script:Rollback = $null
        Write-Host 'start failed: stopping the components this start launched'
        if (-not (Stop-Owned $rb.p @($rb.recs))) { Write-Host 'FAIL  some components did not stop; see status' -ForegroundColor Red }
    }
    Exit-StateLock
    exit 1
}
function Ok([string]$msg) { Write-Host "ok    $msg" }

function Get-Setting($obj, [string]$name, $default) {
    if ($obj -and ($obj.PSObject.Properties.Name -contains $name) -and $null -ne $obj.$name) { return $obj.$name }
    return $default
}

function Resolve-KitPath([string]$p) {
    if ([IO.Path]::IsPathRooted($p)) { return $p }
    return [IO.Path]::GetFullPath((Join-Path $Kit $p))
}

# Windows command-line quoting (CommandLineToArgvW rules); PowerShell 5.1 Start-Process joins arguments unquoted.
function Join-Args([string[]]$list) {
    $out = foreach ($a in $list) {
        if ($a -ne '' -and $a -notmatch '[\s"]') { $a; continue }
        $s = '"'; $bs = 0
        foreach ($ch in $a.ToCharArray()) {
            if ($ch -eq '\') { $bs++; continue }
            if ($ch -eq '"') { $s += ('\' * (2 * $bs + 1)) + '"' } else { $s += ('\' * $bs) + $ch }
            $bs = 0
        }
        $s + ('\' * (2 * $bs)) + '"'
    }
    return ($out -join ' ')
}

function Read-Config([bool]$full = $true) {
    if (-not (Test-Path -LiteralPath $Config)) { Fail "config not found: $Config" }
    $c = Get-Content -LiteralPath $Config -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $c.state_dir -or -not [IO.Path]::IsPathRooted($c.state_dir)) { Fail 'state_dir must be an absolute path' }
    # One spelling of the state folder (no .., one separator) for the component arguments and Get-Strays alike.
    $c.state_dir = [IO.Path]::GetFullPath($c.state_dir.Replace('/', '\'))
    if ($c.state_dir.Length -gt 3) { $c.state_dir = $c.state_dir.TrimEnd('\') }  # not the root of a drive (C:\)
    if (-not $full) { return @{ c = $c } }  # stop and status: the state folder is enough
    if (-not $Engines.ContainsKey($c.engine)) { Fail "engine must be one of: $($Engines.Keys -join ', ')" }
    if (-not $c.secrets_file -or -not [IO.Path]::IsPathRooted($c.secrets_file)) { Fail 'secrets_file must be an absolute path' }
    if (-not (Test-Path -LiteralPath $c.secrets_file)) { Fail "secrets_file not found: $($c.secrets_file)" }
    $s = Get-Content -LiteralPath $c.secrets_file -Raw -Encoding UTF8 | ConvertFrom-Json
    $e = $Engines[$c.engine]
    foreach ($k in 'approve_dsn', 'monitor_dsn', 'reconcile_dsn', 'sink_dsn') {
        if (-not (Get-Setting $s $k $null)) { Fail "secrets_file: $k missing" }
    }
    if (@($s.capture_dsns).Count -ne $e.dsns) { Fail "secrets_file: capture_dsns needs $($e.dsns) entr$(if ($e.dsns -eq 1) {'y'} else {'ies'}) for $($c.engine)" }
    if (-not $c.slot -or $c.slot -notmatch '^[a-z_][a-z0-9_]{0,62}$') { Fail 'slot: lower-case letters, digits and _ (a PostgreSQL slot name)' }
    if (@($c.tables).Count -lt 1) { Fail 'tables: at least one schema.table' }
    return @{ c = $c; s = $s; e = $e }
}

# controller.listen: a loopback host:port (default 127.0.0.1:58102); a second kit on the same host needs its own.
function Set-ControlAddress($c) {
    $listen = [string](Get-Setting (Get-Setting $c 'controller' $null) 'listen' '127.0.0.1:58102')
    $ip = $null
    if ($listen -notmatch '^(127\.\d{1,3}\.\d{1,3}\.\d{1,3}|\[::1\]):(\d{1,5})$' -or [int]$Matches[2] -lt 1 -or [int]$Matches[2] -gt 65535 -or
        -not [Net.IPAddress]::TryParse($Matches[1].Trim('[', ']'), [ref]$ip) -or -not [Net.IPAddress]::IsLoopback($ip)) {
        Fail "controller.listen must be a loopback address and port such as 127.0.0.1:58102: $listen"
    }
    $script:ControlUrl = "http://$listen"
    $script:Ports = @([int]$Matches[2])
    return $listen
}

function Paths($c) {
    $st = $c.state_dir
    return @{
        state = $st; run = (Join-Path $st 'run'); logs = (Join-Path $st 'logs'); control = (Join-Path $st 'control')
        secrets = (Join-Path $st 'secrets'); secretsApprove = (Join-Path $st 'secrets-approve')
        catalog = (Join-Path $st 'catalog.sqlite'); dbz = (Join-Path $st 'dbz-state'); pids = (Join-Path $st 'run\pids.json')
        intake = (Join-Path $st 'run\intake.properties')
        fanout = (Join-Path $Kit 'bin\verdandi-fanout.exe'); cdc = (Join-Path $Kit 'bin\verdandi-cdc.exe')
        base = (Resolve-KitPath $c.collector_config)
        cp = (Join-Path $Kit 'collector\verdandi-intake-pg.jar') + ';' + (Join-Path $Kit 'collector\lib\*') + ';' +
            (Join-Path $Kit 'collector\drivers\*')
    }
}

# Only the variables named here reach the components: test and fault hooks in the operator's shell
# (VERDANDI_CDC_FAULT, VERDANDI_ALLOW_UNBUDGETED and the like) are removed first.
function Set-ComponentEnv([hashtable]$vars) {
    Get-ChildItem Env: | Where-Object { $_.Name -like 'VERDANDI_*' -or $_.Name -in 'GOMAXPROCS', 'GOMEMLIMIT' } |
        ForEach-Object { Remove-Item -LiteralPath "Env:$($_.Name)" }
    foreach ($k in $vars.Keys) { Set-Item -LiteralPath "Env:$k" -Value ([string]$vars[$k]) }
}

function Start-Component([string]$name, [string]$exe, [string[]]$argv, [hashtable]$vars, $p) {
    Set-ComponentEnv $vars
    $out = Join-Path $p.logs "$name.out.log"; $err = Join-Path $p.logs "$name.err.log"
    $proc = Start-Process -FilePath $exe -ArgumentList (Join-Args $argv) -WorkingDirectory $p.run -WindowStyle Hidden `
        -RedirectStandardOutput $out -RedirectStandardError $err -PassThru
    Set-ComponentEnv @{}
    return @{ name = $name; pid = $proc.Id; started = $proc.StartTime.ToString('o'); out = $out; err = $err }
}

# DSN files (ledger I-30): the components get "@<file>" references instead of DSNs, so no password is on a command
# line or in an environment variable. The folder is made new for each start (approve has its own), closed to every
# account but the current user before anything is written, and removed after the components have stopped.
function New-SecretDir([string]$dir) {
    if (Test-Path -LiteralPath $dir) { Remove-Item -LiteralPath $dir -Recurse -Force }
    [IO.Directory]::CreateDirectory($dir) | Out-Null
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $ErrorActionPreference = 'Continue'  # icacls reports on stdout and stderr; its exit code decides
    $o = (& icacls.exe $dir /inheritance:r /grant:r "*${sid}:(OI)(CI)F" 2>&1 | ForEach-Object { "$_" }) -join ' '
    $code = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($code -ne 0) { Fail "icacls on $dir exited ${code}: $o" }
    $acl = Get-Acl -LiteralPath $dir
    $other = @($acl.Access | Where-Object { $_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value -ne $sid })
    if (-not $acl.AreAccessRulesProtected -or $other.Count) { Fail "$dir is open to other accounts after icacls" }
}

function Write-Secret([string]$dir, [string]$name, [string]$value) {
    $f = Join-Path $dir $name
    [IO.File]::WriteAllText($f, $value, (New-Object Text.UTF8Encoding $false))
    return "@$f"
}

# approve, start and stop of one state folder run one at a time: the lock file is open without sharing until this
# process ends (also when it is killed). The handle is not inheritable, so the components do not keep it.
# The lock is released when the command ends, also when the launcher runs again in the same PowerShell session.
function Exit-StateLock {
    if ($script:StateLock) { $script:StateLock.Dispose(); $script:StateLock = $null }
}

function Enter-StateLock($p) {
    [IO.Directory]::CreateDirectory($p.run) | Out-Null
    try { $script:StateLock = [IO.File]::Open((Join-Path $p.run 'launcher.lock'), 'OpenOrCreate', 'ReadWrite', 'None') }
    catch { Fail "another approve, start or stop is running on $($p.state)" }
}

# Processes of this kit whose command line names a path inside this state folder but whose PID is not among $known:
# what a start left when the launcher itself died between starting a component and writing pids.json. Only this
# kit's programs (bin\verdandi-*.exe of this kit, java with this kit's collector jar) count, and only a path of the
# state folder followed by a separator, so D:\pilot\state does not match D:\pilot\state2.
function Get-Strays($p, [int[]]$known) {
    $norm = { param([string]$x) [IO.Path]::GetFullPath($x.Replace('/', '\')).TrimEnd('\') }
    $st = (& $norm $p.state) + '\'
    $bin = (& $norm (Join-Path $Kit 'bin')) + '\'
    $jar = & $norm (Join-Path $Kit 'collector\verdandi-intake-pg.jar')
    return @(Get-CimInstance Win32_Process | Where-Object {
            $cl = if ($_.CommandLine) { $_.CommandLine.Replace('/', '\') } else { '' }
            $ours = ($_.Name -in 'verdandi-fanout.exe', 'verdandi-cdc.exe' -and $_.ExecutablePath -and
                $_.ExecutablePath.StartsWith($bin, [StringComparison]::OrdinalIgnoreCase)) -or
                ($_.Name -eq 'java.exe' -and $cl.IndexOf($jar, [StringComparison]::OrdinalIgnoreCase) -ge 0)
            $ours -and $cl.IndexOf($st, [StringComparison]::OrdinalIgnoreCase) -ge 0 -and $known -notcontains [int]$_.ProcessId })
}

function Remove-SecretDir([string]$dir) {
    if (Test-Path -LiteralPath $dir) { Remove-Item -LiteralPath $dir -Recurse -Force }
}

# Accounts other than the current user, SYSTEM and Administrators that may read the secrets file.
function Get-WideReaders([string]$file) {
    $keep = @([Security.Principal.WindowsIdentity]::GetCurrent().User.Value, 'S-1-5-18', 'S-1-5-32-544')
    $read = [Security.AccessControl.FileSystemRights]::ReadData
    return @((Get-Acl -LiteralPath $file).Access | Where-Object {
            $_.AccessControlType -eq 'Allow' -and ($_.FileSystemRights -band $read) } | ForEach-Object {
            $id = $_.IdentityReference
            try { $sid = $id.Translate([Security.Principal.SecurityIdentifier]).Value } catch { $sid = "$id" }
            if ($keep -notcontains $sid) { "$id" } } | Select-Object -Unique)
}

function Get-Owned($rec) {
    # The PID with the recorded start time: a PID reused by another program is not touched.
    $p = Get-Process -Id $rec.pid -ErrorAction SilentlyContinue
    if ($p -and $p.StartTime.ToString('o') -eq $rec.started) { return $p }
    return $null
}

function Read-Pids($p) {
    if (-not (Test-Path -LiteralPath $p.pids)) { return @() }
    # PowerShell 5.1 ConvertFrom-Json passes a JSON array down the pipeline as one object; ForEach-Object unrolls it.
    return @(Get-Content -LiteralPath $p.pids -Raw | ConvertFrom-Json | ForEach-Object { $_ })
}

function Wait-Log([string]$file, [string]$text, [int]$seconds, $rec) {
    $t = [Diagnostics.Stopwatch]::StartNew()
    while ($t.Elapsed.TotalSeconds -lt $seconds) {
        if ((Test-Path -LiteralPath $file) -and (Select-String -LiteralPath $file -SimpleMatch $text -Quiet)) { return $true }
        if (-not (Get-Owned $rec)) { return $false }
        Start-Sleep -Milliseconds 500
    }
    return $false
}

function Get-Status {
    try { return Invoke-RestMethod -Uri "$ControlUrl/status" -TimeoutSec 3 } catch { return $null }
}

# MySQL Connector/J is not in the kit (ledger I-34): the site puts it in collector\drivers. One copy on the class
# path; a file other than the one the collector was built with (collector\site-drivers.json) is a warning.
function Test-SiteDriver {
    $want = (Get-Content -LiteralPath (Join-Path $Kit 'collector\site-drivers.json') -Raw -Encoding UTF8 | ConvertFrom-Json).mysql
    $dir = Join-Path $Kit 'collector\drivers'
    $found = @(foreach ($d in $dir, (Join-Path $Kit 'collector\lib')) {
            if (Test-Path -LiteralPath $d) { Get-ChildItem -LiteralPath $d -Filter 'mysql-connector-j-*.jar' -File }
        })
    if ($found.Count -eq 0) { Fail "MySQL Connector/J not found: put $($want.file) ($($want.artifact)) in $dir" }
    if ($found.Count -gt 1) { Fail "more than one MySQL Connector/J on the class path: $(($found | ForEach-Object { $_.FullName }) -join ', ')" }
    $h = (Get-FileHash -LiteralPath $found[0].FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($h -eq $want.sha256) { Ok "MySQL Connector/J $($found[0].Name) (SHA-256 matches $($want.artifact))"; return }
    Write-Host "WARN  MySQL Connector/J $($found[0].Name) differs from $($want.file) the collector was built with (SHA-256 $h); not tried with this kit" -ForegroundColor Yellow
}

function Invoke-Check($cfg) {
    $c = $cfg.c; $p = Paths $c
    foreach ($f in $p.fanout, $p.cdc, (Join-Path $Kit 'bin\frozen-limits.json'), (Join-Path $Kit 'bin\sqlite3.dll'),
        (Join-Path $Kit 'collector\verdandi-intake-pg.jar'), (Join-Path $Kit 'collector\site-drivers.json'),
        (Join-Path $Kit 'LICENSE.txt'), $p.base) {
        if (-not (Test-Path -LiteralPath $f)) { Fail "missing: $f" }
    }
    Ok 'kit files present'
    if ($c.engine -eq 'mysql') { Test-SiteDriver }
    if (-not (Test-Path -LiteralPath $c.java)) { Fail "java not found: $($c.java)" }
    $ErrorActionPreference = 'Continue'  # java -version writes to stderr
    $v = (& $c.java -version 2>&1 | ForEach-Object { "$_" } | Select-Object -First 1)
    $ErrorActionPreference = 'Stop'
    if ($v -notmatch 'version "(\d+)') { Fail "cannot read the java version: $v" }
    if ([int]$Matches[1] -lt 21) { Fail "Java 21 or later needed: $v" }
    Ok "java $($Matches[1]) at $($c.java)"
    $listen = @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $Ports -contains $_.LocalPort })
    $owned = @(Read-Pids $p | Where-Object { $_.name -eq 'controller' -and (Get-Owned $_) } | ForEach-Object { [int]$_.pid })
    foreach ($l in $listen) {
        if ($owned -notcontains [int]$l.OwningProcess) { Fail "port $($l.LocalPort) is in use by PID $($l.OwningProcess)" }
    }
    Ok "port $($Ports -join ', ')$(if ($listen.Count) {' (held by this kit''s controller)'} else {' free'})"
    $wide = @(Get-WideReaders $c.secrets_file)
    if ($wide.Count) {
        Write-Host "WARN  secrets_file can be read by $($wide -join ', '); limit it to the operator, e.g. icacls <file> /inheritance:r /grant:r <user>:F" -ForegroundColor Yellow
    } else { Ok 'secrets_file readable by the current user, SYSTEM and Administrators only' }
    $text = Get-Content -LiteralPath $p.base -Raw -Encoding UTF8
    $m = [regex]::Match($text, '(?m)^\s*tables\s*[=:]\s*(.*)$')
    if (-not $m.Success) { Fail "collector_config has no tables line: $($p.base)" }
    $base = @($m.Groups[1].Value.Trim() -split '\s*,\s*') | Sort-Object
    $want = @($c.tables) | Sort-Object
    if (($base -join ',') -ne ($want -join ',')) { Fail "tables in $($p.base) ($($base -join ',')) differ from the configuration ($($want -join ','))" }
    Ok "collector_config tables match ($($want.Count))"
    if ($text -match '(?m)^\s*ssl_truststore\s*[=:]\s*(\S.*)$') {
        $ts = $Matches[1].Trim()
        if (-not [IO.Path]::IsPathRooted($ts)) { Fail 'collector_config: ssl_truststore must be an absolute path (the copy is written under state_dir)' }
        if (-not (Test-Path -LiteralPath $ts)) { Fail "collector_config: ssl_truststore not found: $ts" }
    }
    Ok "state_dir $($c.state_dir)"
}

function Invoke-Approve($cfg) {
    $c = $cfg.c; $s = $cfg.s; $p = Paths $c
    [IO.Directory]::CreateDirectory($p.state) | Out-Null
    $pub = Get-Setting $c 'publication' '-'
    $approver = Get-Setting $c 'approver' 'pilot'
    Set-ComponentEnv @{}
    New-SecretDir $p.secretsApprove
    try {
        $ref = Write-Secret $p.secretsApprove 'approve.dsn' $s.approve_dsn
        & $p.fanout schema-approve $p.catalog $ref $pub $approver (@($c.tables) -join ',')
        $code = $LASTEXITCODE
    } finally { Remove-SecretDir $p.secretsApprove }
    if ($code -ne 0) { Fail "schema-approve exited $code" }
    Ok "approval recorded in $($p.catalog)"
}

function Invoke-Start($cfg) {
    try { Invoke-StartSteps $cfg }
    catch { Fail "start: $($_.Exception.Message)" }
}

function Invoke-StartSteps($cfg) {
    $c = $cfg.c; $s = $cfg.s; $e = $cfg.e; $p = Paths $c
    Invoke-Check $cfg
    if (@(Read-Pids $p | Where-Object { Get-Owned $_ }).Count) { Fail 'already running; stop first' }
    $strays = @(Get-Strays $p @())
    if ($strays.Count) { Fail "processes of an earlier start still run without a record (PID $(($strays | ForEach-Object { $_.ProcessId }) -join ', ')); run stop first" }
    if (-not (Test-Path -LiteralPath $p.catalog)) { Fail "no approval yet ($($p.catalog)): run approve first" }
    foreach ($d in $p.run, $p.logs, $p.control, $p.dbz) { [IO.Directory]::CreateDirectory($d) | Out-Null }
    # Earlier logs move to logs\<time>; the newest log_keep sets stay.
    $old = @(Get-ChildItem -LiteralPath $p.logs -File)
    if ($old.Count) {
        $dest = Join-Path $p.logs (Get-Date -Format 'yyyyMMdd-HHmmss')
        [IO.Directory]::CreateDirectory($dest) | Out-Null
        $old | Move-Item -Destination $dest
    }
    Get-ChildItem -LiteralPath $p.logs -Directory | Sort-Object Name -Descending |
        Select-Object -Skip ([int](Get-Setting $c 'log_keep' 5)) | Remove-Item -Recurse -Force
    $recs = New-Object System.Collections.ArrayList
    $script:Rollback = @{ p = $p; recs = $recs }
    New-SecretDir $p.secrets
    $ref = @{
        sink = (Write-Secret $p.secrets 'sink.dsn' $s.sink_dsn); monitor = (Write-Secret $p.secrets 'monitor.dsn' $s.monitor_dsn)
        reconcile = (Write-Secret $p.secrets 'reconcile.dsn' $s.reconcile_dsn)
        capture = @(for ($i = 0; $i -lt @($s.capture_dsns).Count; $i++) { Write-Secret $p.secrets "capture-$i.dsn" @($s.capture_dsns)[$i] })
    }

    $ctl = Get-Setting $c 'controller' $null
    $cenv = @{
        VERDANDI_SOURCE_BUDGET = (Get-Setting $c 'source_budget_rows_per_s' 20000)
        VERDANDI_WORKER_LIMIT  = (Get-Setting $ctl 'worker_limit' 3)
        GOMAXPROCS             = (Get-Setting $ctl 'gomaxprocs' 2)
        GOMEMLIMIT             = (Get-Setting $ctl 'gomemlimit' '128MiB')
        VERDANDI_CAPTURE_SLOT  = $c.slot; VERDANDI_CAPTURE_SINK = $ref.sink; VERDANDI_CAPTURE_SOURCE = $ref.monitor
        VERDANDI_CONTROL_LISTEN = $cfg.listen
    }
    $inst = @(Get-Setting $c 'sqlserver_capture_instances' @())
    if ($c.engine -eq 'sqlserver') {
        if (-not $inst.Count) { Fail 'sqlserver_capture_instances: the capture instances of the collector' }
        $cenv.VERDANDI_CAPTURE_INSTANCES = ($inst -join ',')
    }
    $r = Start-Component 'controller' $p.fanout @('control-only', $p.control) $cenv $p
    [void]$recs.Add($r); ConvertTo-Json @($recs) | Set-Content -LiteralPath $p.pids -Encoding UTF8
    if (-not (Wait-Log $r.out 'controller_ready' 45 $r)) { Fail "controller not ready; see $($r.out) and $($r.err)" }
    Ok "controller PID $($r.pid)"

    $col = Get-Setting $c 'collector' $null
    $jopts = @(Get-Setting $col 'java_options' @('-Xmx256m'))
    $argv = @('collector-supervise', [string](Get-Setting $col 'job_mib' 768), $p.catalog, $p.base, $p.intake,
        [string](Get-Setting $col 'poll_s' 5), $c.java) + $jopts + @('-cp', $p.cp, $e.main) + @($ref.capture) +
        @($ref.sink, $c.slot, '0')
    $r = Start-Component 'collector' $p.fanout $argv @{
        VERDANDI_DBZ_STATE = $p.dbz; VERDANDI_INTAKE_CONFIG = $p.intake; VERDANDI_CONTROL_URL = $ControlUrl
    } $p
    [void]$recs.Add($r); ConvertTo-Json @($recs) | Set-Content -LiteralPath $p.pids -Encoding UTF8
    $wait = [int](Get-Setting $col 'start_wait_s' 900)
    if (-not (Wait-Log $r.out 'capture_started' $wait $r)) {
        $why = if (Get-Owned $r) { "did not report capture_started in $wait s" } else { 'stopped before capture_started' }
        Fail "collector $why; see $($r.out) and $($r.err)"
    }
    Ok "collector PID $($r.pid) (capture_started)"

    $rc = Get-Setting $c 'reconcile' $null
    if (Get-Setting $rc 'enabled' $true) {
        $r = Start-Component 'reconciler' $p.cdc @('reconcile', $ref.reconcile, $ref.sink, $c.slot,
            [string](Get-Setting $rc 'node_role' $e.role)) @{
            VERDANDI_RECONCILE_CHUNK = (Get-Setting $rc 'chunk_rows' 5000); VERDANDI_RECONCILE_GAP_MS = (Get-Setting $rc 'gap_ms' 200)
            VERDANDI_CONTROL_URL     = $ControlUrl
        } $p
        [void]$recs.Add($r); ConvertTo-Json @($recs) | Set-Content -LiteralPath $p.pids -Encoding UTF8
        Start-Sleep -Seconds 3
        if (-not (Get-Owned $r)) { Fail "reconciler exited; see $($r.err)" }
        Ok "reconciler PID $($r.pid)"
    }
    $script:Rollback = $null
    Ok "started; logs in $($p.logs)"
}

function Invoke-Status($cfg) {
    $p = Paths $cfg.c
    foreach ($r in Read-Pids $p) {
        $alive = [bool](Get-Owned $r)
        Write-Host ("{0,-11} PID {1,-7} {2}" -f $r.name, $r.pid, $(if ($alive) { 'running' } else { 'not running' }))
    }
    $st = Get-Status
    if ($st) { Write-Host ("controller  mode={0} capture={1} streaming={2}" -f $st.mode, ($st.capture | ConvertTo-Json -Compress -Depth 3), ($st.streaming | ConvertTo-Json -Compress -Depth 3)) }
    else { Write-Host 'controller  /status not answering' }
    foreach ($n in 'collector', 'reconciler') {
        $f = Join-Path $p.logs "$n.out.log"
        if (Test-Path -LiteralPath $f) {
            $last = Get-Content -LiteralPath $f -Tail 200 | Where-Object { $_ -like '{*' } | Select-Object -Last 1
            if ($last) { Write-Host "$n last event: $($last.Substring(0, [Math]::Min(240, $last.Length)))" }
        }
    }
}

# Reverse of the start order: reconciler, collector (supervisor and its JVM), controller. The record of a process
# that is still running afterwards stays in pids.json; returns $false then.
function Stop-Owned($p, $records = $null) {
    if ($null -ne $records) { $recs = @($records) }
    else {
        try { $recs = @(Read-Pids $p) }
        catch { Write-Host "FAIL  cannot read $($p.pids): $($_.Exception.Message)" -ForegroundColor Red; return $false }
    }
    $left = @()
    foreach ($n in 'reconciler', 'collector', 'controller') {
        foreach ($r in $recs | Where-Object { $_.name -eq $n }) {
            # Each process on its own: an error with one (access denied, a race with its exit) keeps its record
            # and the loop goes on to the next, so the controller is still stopped.
            try {
                $proc = Get-Owned $r
                if (-not $proc) { continue }
                # A native error from taskkill must not end the loop: WaitForExit decides.
                $ErrorActionPreference = 'Continue'
                try { & taskkill.exe /PID $r.pid /T /F 2>&1 | Out-Null } catch { }
                $ErrorActionPreference = 'Stop'
                if (-not $proc.WaitForExit(15000)) { Write-Host "FAIL  $n PID $($r.pid) still running" -ForegroundColor Red; $left += $r; continue }
                Ok "$n PID $($r.pid) stopped"
            } catch {
                $ErrorActionPreference = 'Stop'
                Write-Host "FAIL  $n PID $($r.pid): $($_.Exception.Message)" -ForegroundColor Red
                $left += $r
            }
        }
    }
    # A process of this state folder without a record (the launcher died before writing it) is stopped as well.
    foreach ($x in Get-Strays $p @($left | ForEach-Object { [int]$_.pid })) {
        $ErrorActionPreference = 'Continue'
        try { & taskkill.exe /PID $x.ProcessId /T /F 2>&1 | Out-Null } catch { }
        $ErrorActionPreference = 'Stop'
        Write-Host "ok    unrecorded $($x.Name) PID $($x.ProcessId) stopped"
    }
    Start-Sleep -Milliseconds 500
    $still = @(Get-Strays $p @($left | ForEach-Object { [int]$_.pid }))
    foreach ($x in $still) { Write-Host "FAIL  unrecorded $($x.Name) PID $($x.ProcessId) still running" -ForegroundColor Red }
    # The DSN files stay while a component may still read them (the supervisor restarts the collector).
    if ($left.Count) { ConvertTo-Json @($left) | Set-Content -LiteralPath $p.pids -Encoding UTF8; return $false }
    if (Test-Path -LiteralPath $p.pids) { Remove-Item -LiteralPath $p.pids }
    if ($still.Count) { return $false }
    Remove-SecretDir $p.secrets
    return $true
}

function Invoke-Stop($cfg) {
    if (-not (Stop-Owned (Paths $cfg.c))) { Exit-StateLock; exit 1 }
}

$cfg = Read-Config ($Command -notin 'stop', 'status')
$cfg.listen = Set-ControlAddress $cfg.c
if ($Command -in 'approve', 'start', 'stop') { Enter-StateLock (Paths $cfg.c) }
try {
    switch ($Command) {
        'check' { Invoke-Check $cfg }
        'approve' { Invoke-Approve $cfg }
        'start' { Invoke-Start $cfg }
        'status' { Invoke-Status $cfg }
        'stop' { Invoke-Stop $cfg }
    }
} finally { Exit-StateLock }
