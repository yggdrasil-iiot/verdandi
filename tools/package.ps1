<#
.SYNOPSIS
  Build the Windows/amd64 pilot kit: verdandi-<version>-windows-amd64.zip with the Go binaries, the collector and its
  libraries, the pinned native dependencies, the launcher, configuration templates, account SQL and documents.

.EXAMPLE
  .\tools\package.ps1 -DependencyDirectory D:\deps -OutDir D:\dist
#>
param(
    [Parameter(Mandatory = $true)][string]$DependencyDirectory,  # holds duckdb.exe and sqlite3.dll (config/native-dependencies.json)
    [Parameter(Mandatory = $true)][string]$OutDir,
    [string]$Version = '',
    [switch]$AllowDirty
)
$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
function Need([string]$tool) { if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "$tool not on PATH" } }
foreach ($t in 'git', 'go', 'mvn', 'java', 'python') { Need $t }

$commit = (& git -C $root rev-parse HEAD).Trim()
$dirty = [bool](& git -C $root status --porcelain)
if ($dirty -and -not $AllowDirty) { throw 'working tree has changes: commit them, or pass -AllowDirty for a local build' }
if (-not $Version) { $Version = '0.1.0-pilot.' + $commit.Substring(0, 7) + $(if ($dirty) { '-dirty' } else { '' }) }
$name = "verdandi-$Version-windows-amd64"
$OutDir = [IO.Path]::GetFullPath($OutDir)
$stage = Join-Path $OutDir $name
$zip = "$stage.zip"
if (Test-Path -LiteralPath $stage) { throw "already exists: $stage" }
if (Test-Path -LiteralPath $zip) { throw "already exists: $zip" }
foreach ($d in 'bin', 'collector', 'config', 'sql', 'docs') { [IO.Directory]::CreateDirectory((Join-Path $stage $d)) | Out-Null }

# The account SQL in the kit must be what tools/export_dba_sql.py writes from the lab definitions.
& python (Join-Path $root 'tools\export_dba_sql.py') --check
if ($LASTEXITCODE -ne 0) { throw 'pilot/sql is out of date: run python tools/export_dba_sql.py' }

$env:GOOS = 'windows'; $env:GOARCH = 'amd64'
& go -C (Join-Path $root 'src') build -trimpath -o (Join-Path $stage 'bin\verdandi-fanout.exe') .
if ($LASTEXITCODE -ne 0) { throw 'go build src failed' }
& go -C (Join-Path $root 'src\cdc') build -trimpath -o (Join-Path $stage 'bin\verdandi-cdc.exe') .
if ($LASTEXITCODE -ne 0) { throw 'go build src/cdc failed' }
Copy-Item -LiteralPath (Join-Path $root 'config\frozen-limits.json') -Destination (Join-Path $stage 'bin')

$deps = Get-Content -LiteralPath (Join-Path $root 'config\native-dependencies.json') -Raw | ConvertFrom-Json
foreach ($prop in $deps.PSObject.Properties) {
    $src = Join-Path $DependencyDirectory $prop.Name
    if (-not (Test-Path -LiteralPath $src)) { throw "missing native dependency: $src" }
    $h = (Get-FileHash -LiteralPath $src -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($h -ne $prop.Value.sha256) { throw "hash mismatch for $src ($h, pinned $($prop.Value.sha256))" }
    Copy-Item -LiteralPath $src -Destination (Join-Path $stage 'bin')
}

$intake = Join-Path $root 'src\intake-pg'
Push-Location -LiteralPath $intake
try { & mvn -o -q -DskipTests package; if ($LASTEXITCODE -ne 0) { throw 'mvn package failed (offline; run once online to fill the local repository)' } }
finally { Pop-Location }
$jar = @(Get-ChildItem -LiteralPath (Join-Path $intake 'target') -Filter 'verdandi-intake-pg-*.jar')
if ($jar.Count -ne 1) { throw 'expected one verdandi-intake-pg-*.jar in src/intake-pg/target' }
Copy-Item -LiteralPath $jar[0].FullName -Destination (Join-Path $stage 'collector\verdandi-intake-pg.jar')
Copy-Item -LiteralPath (Join-Path $intake 'target\lib') -Destination (Join-Path $stage 'collector\lib') -Recurse

# MySQL Connector/J (GPLv2 with the Universal FOSS Exception) is not shipped (ledger I-34, owner's decision): the site
# obtains it and puts it in collector\drivers, which the launcher adds to the collector's class path. The kit records
# the file name and SHA-256 of the version the collector was built with, for the launcher's check.
$mysqlJar = @(Get-ChildItem -LiteralPath (Join-Path $stage 'collector\lib') -Filter 'mysql-connector-j-*.jar')
if ($mysqlJar.Count -ne 1) { throw "expected one mysql-connector-j-*.jar among the collector dependencies, found $($mysqlJar.Count)" }
$siteDrivers = [ordered]@{
    mysql = [ordered]@{
        artifact = 'com.mysql:mysql-connector-j:' + ($mysqlJar[0].BaseName -replace '^mysql-connector-j-', '')
        file     = $mysqlJar[0].Name
        sha256   = (Get-FileHash -LiteralPath $mysqlJar[0].FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    }
}
Remove-Item -LiteralPath $mysqlJar[0].FullName
[IO.Directory]::CreateDirectory((Join-Path $stage 'collector\drivers')) | Out-Null
# The zip holds files only; this note keeps the folder in it.
[IO.File]::WriteAllText((Join-Path $stage 'collector\drivers\README.txt'), (@(
    "Drivers the site supplies. For a MySQL source put $($siteDrivers.mysql.file) ($($siteDrivers.mysql.artifact)) here;",
    'verdandi.ps1 check compares it with collector/site-drivers.json. See docs/PILOT-KIT-GUIDE.md.') -join "`n") + "`n")
[IO.File]::WriteAllText((Join-Path $stage 'collector\site-drivers.json'), ($siteDrivers | ConvertTo-Json -Depth 3) + "`n")

# The two Linux-only native transports of Netty are not shipped: the kit runs on Windows only (ledger I-34, option 6.4).
$epoll = @(Get-ChildItem -LiteralPath (Join-Path $stage 'collector\lib') -Filter 'netty-transport-native-epoll-*-linux-*.jar')
if ($epoll.Count -ne 2) { throw "expected two netty-transport-native-epoll-*-linux-*.jar among the collector dependencies, found $($epoll.Count)" }
$epoll | Remove-Item

Copy-Item -LiteralPath (Join-Path $root 'pilot\verdandi.ps1') -Destination $stage
# Verdandi's own terms for the kit (ledger I-34, owner's decision: pilot-only proprietary terms, a draft until a lawyer
# has reviewed them). LICENSE.txt in the kit stays the blank form, so it matches MANIFEST.json; the owner fills in the
# blanks in a separate copy that both parties sign.
Copy-Item -LiteralPath (Join-Path $root 'pilot\LICENSE-PILOT.txt') -Destination (Join-Path $stage 'LICENSE.txt')
Get-ChildItem -LiteralPath (Join-Path $root 'pilot\config') | Copy-Item -Destination (Join-Path $stage 'config')
Get-ChildItem -LiteralPath (Join-Path $root 'pilot\sql') | Copy-Item -Destination (Join-Path $stage 'sql') -Recurse
$docs = 'PILOT-KIT-GUIDE.md', 'PILOT-KIT-SETTINGS.md', 'PILOT-KIT-REHEARSAL-20261117.md', 'INTAKE-CONFIG-PROPERTIES-20261116.md', 'CORE-CLAIMS-MATRIX-20261117.md',
    'SOURCE-DBA-CHECKLIST-PG.md', 'SOURCE-DBA-CHECKLIST-MYSQL.md', 'SOURCE-DBA-CHECKLIST-MSSQL.md', 'SOURCE-DBA-CHECKLIST-ORACLE.md'
foreach ($d in $docs) { Copy-Item -LiteralPath (Join-Path $root "docs\$d") -Destination (Join-Path $stage 'docs') }

# Oracle JDBC (ledger I-34, owner's decision): shipped unmodified under the Oracle Free Distribution, Hosting, and Use
# Terms and Conditions (FUTC), which ask for a copy of the terms with every distribution. Each of the four artifacts must
# be there exactly once and carry the same META-INF/license.txt (compared byte for byte); the kit gets that text at the
# top level as ORACLE-JDBC-LICENSE.txt. Otherwise the build stops.
function Get-OracleJdbcTerms([string]$lib) {
    Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
    $jars = foreach ($a in 'ojdbc11', 'orai18n', 'xdb', 'xmlparserv2') {
        $m = @(Get-ChildItem -LiteralPath $lib -Filter *.jar | Where-Object { $_.Name -match ('^' + $a + '-\d[^\\/]*\.jar$') })
        if ($m.Count -ne 1) { throw "expected one $a-*.jar in $lib, found $($m.Count)" }
        $m[0]
    }
    $terms = $null
    foreach ($j in $jars) {
        $za = [IO.Compression.ZipFile]::OpenRead($j.FullName)
        try {
            $e = $za.GetEntry('META-INF/license.txt')
            if (-not $e) { throw "no META-INF/license.txt in $($j.Name)" }
            $ms = New-Object IO.MemoryStream
            $s = $e.Open(); try { $s.CopyTo($ms) } finally { $s.Dispose() }
            [byte[]]$bytes = $ms.ToArray()
        } finally { $za.Dispose() }
        if ($null -eq $terms) { $terms = $bytes }
        elseif (-not [Linq.Enumerable]::SequenceEqual($terms, $bytes)) { throw "META-INF/license.txt of $($j.Name) differs from $($jars[0].Name)" }
    }
    return @{ jars = @($jars); terms = $terms }
}
$oracle = Get-OracleJdbcTerms (Join-Path $stage 'collector\lib')
[IO.File]::WriteAllBytes((Join-Path $stage 'ORACLE-JDBC-LICENSE.txt'), $oracle.terms)

# Third-party notices (ledger I-34, option 6.4): THIRD-PARTY.txt gives each component's license, copyright lines and
# source location, and licenses/ holds the license texts and the notice files the components carry. The build stops when
# the staged jars, Go modules or native files differ from pilot/third-party/components.json.
& python (Join-Path $root 'tools\third_party.py') $stage
if ($LASTEXITCODE -ne 0) { throw 'tools/third_party.py failed (see its message)' }

function First([string]$text) { ($text -split "`r?`n" | Where-Object { $_.Trim() } | Select-Object -First 1).Trim() }
$tools = [ordered]@{
    go    = First (& go version | Out-String)
    java  = First (& cmd /c 'java -version 2>&1' | Out-String)
    maven = First (& cmd /c 'mvn -v 2>&1' | Out-String)
}
$files = Get-ChildItem -LiteralPath $stage -Recurse -File | Sort-Object FullName | ForEach-Object {
    [ordered]@{
        path   = $_.FullName.Substring($stage.Length + 1).Replace('\', '/')
        bytes  = $_.Length
        sha256 = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    }
}
$manifest = [ordered]@{
    name = $name; version = $Version; commit = $commit; dirty = $dirty; platform = 'windows/amd64'
    built_utc = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ'); tools = $tools
    prerequisites = 'Java 21 or later (java.exe path in pilot.json), PowerShell 5.1, a PostgreSQL sink database; ' +
        "for a MySQL source, $($siteDrivers.mysql.file) in collector/drivers"
    files = @($files)
}
[IO.File]::WriteAllText((Join-Path $stage 'MANIFEST.json'), ($manifest | ConvertTo-Json -Depth 5) + "`n")

# Entries with forward slashes under one top folder (Compress-Archive in PowerShell 5.1 writes backslashes).
Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
$fs = [IO.File]::Open($zip, 'CreateNew')
try {
    $za = New-Object IO.Compression.ZipArchive($fs, [IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($f in Get-ChildItem -LiteralPath $stage -Recurse -File) {
            $entry = $name + '/' + $f.FullName.Substring($stage.Length + 1).Replace('\', '/')
            [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($za, $f.FullName, $entry, 'Optimal')
        }
    } finally { $za.Dispose() }
} finally { $fs.Dispose() }
$zh = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
Write-Output "kit: $zip"
Write-Output "sha256: $zh"
Write-Output "files: $(@($files).Count)"
