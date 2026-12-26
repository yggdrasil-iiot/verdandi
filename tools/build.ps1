param([string]$DependencyDirectory = $env:VERDANDI_DEPS_DIR)
$ErrorActionPreference = 'Stop'
$projectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$archiveRoot = $env:VERDANDI_ARCHIVE_DIR
if (-not $archiveRoot) { $archiveRoot = (Get-Content -LiteralPath (Join-Path $projectRoot 'config\archive-location.json') -Raw | ConvertFrom-Json).default_root }
$outDir = Join-Path $archiveRoot 'working\runtime\control'
[IO.Directory]::CreateDirectory($outDir) | Out-Null
& go -C (Join-Path $projectRoot 'src') build -o (Join-Path $outDir 'verdandi-fanout.exe') .
if ($LASTEXITCODE -ne 0) { throw 'Go controller build failed' }
& go -C (Join-Path $projectRoot 'src\pgengine') build -o (Join-Path $outDir 'verdandi-bg.exe') .
if ($LASTEXITCODE -ne 0) { throw 'Go background worker build failed' }
Copy-Item -LiteralPath (Join-Path $projectRoot 'config\frozen-limits.json') -Destination $outDir
$deps = Get-Content -LiteralPath (Join-Path $projectRoot 'config\native-dependencies.json') -Raw | ConvertFrom-Json
foreach ($prop in $deps.PSObject.Properties) {
    $entry = $prop.Value
    $candidate = if ($DependencyDirectory) { Join-Path $DependencyDirectory $prop.Name } else { Join-Path $archiveRoot $entry.archived_path }
    if (-not (Test-Path -LiteralPath $candidate)) { throw "Supply native dependencies using -DependencyDirectory: $($prop.Name)" }
    if ((Get-FileHash -LiteralPath $candidate -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.sha256) { throw "Dependency hash mismatch: $candidate" }
    Copy-Item -LiteralPath $candidate -Destination (Join-Path $outDir $prop.Name)
}
Write-Output "Build ready: $outDir"
