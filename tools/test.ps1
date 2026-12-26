$ErrorActionPreference = 'Stop'
$projectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
foreach ($module in @('src','src\pgengine')) {
    & go -C (Join-Path $projectRoot $module) test ./...
    if ($LASTEXITCODE -ne 0) { throw "Tests failed: $module" }
}
