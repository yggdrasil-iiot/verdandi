# Rehearsal 7, after the second review of PR #89: schema-approve built from the branch with the nvarchar(max) capture
# identity, on a new catalog, as the capture account; its fingerprint is compared with the kit's version 1.
param([Parameter(Mandatory = $true)][string]$Fanout)
$ErrorActionPreference = 'Continue'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$out = Join-Path $here 'observations\r7-recheck.txt'
$tmp = Join-Path $here 'recheck'; [IO.Directory]::CreateDirectory($tmp) | Out-Null
$cat = Join-Path $tmp 'catalog.sqlite'
if (Test-Path -LiteralPath $cat) { Remove-Item -LiteralPath $cat }
$f = Join-Path $tmp 'a.dsn'
[IO.File]::WriteAllText($f, (Get-Content -LiteralPath (Join-Path $here 'sqlserver\secrets.json') -Raw | ConvertFrom-Json).approve_dsn)
try {
    $o = & $Fanout schema-approve $cat "@$f" '-' 'pilot' 'dbo.lot,dbo.inspection,dbo.defect' 2>&1
    $code = $LASTEXITCODE
} finally { Remove-Item -LiteralPath $f -Force }
$kitFp = & python -c "import sqlite3,sys; print(sqlite3.connect(sys.argv[1]).execute('select fingerprint from schema_approvals where version=1').fetchone()[0])" (Join-Path $here 'sqlserver\state\catalog.sqlite')
Set-Content -LiteralPath $out -Encoding UTF8 -Value (@("## schema-approve <new catalog> @<capture dsn file> - pilot dbo.lot,dbo.inspection,dbo.defect") + @($o | ForEach-Object { "$_" }) + "exit $code" + "kit version 1 fingerprint: $kitFp")
Get-Content -LiteralPath $out
