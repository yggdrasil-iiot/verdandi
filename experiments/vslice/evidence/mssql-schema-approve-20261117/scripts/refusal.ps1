# Rehearsal 7: on a copy of the SQL Server kit's catalog, schema-approve with one table fewer (the approved columns change)
# and with a DSN of another database; both must be refused (exit 2) and leave the copy at version 1.
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$kit = (Get-ChildItem -LiteralPath $here -Directory -Filter 'verdandi-*-windows-amd64' | Select-Object -First 1).FullName
$obs = Join-Path $here 'observations'; [IO.Directory]::CreateDirectory($obs) | Out-Null
$out = Join-Path $obs 'r7-refusal.txt'
$tmp = Join-Path $here 'refusal'; [IO.Directory]::CreateDirectory($tmp) | Out-Null
$cat = Join-Path $tmp 'catalog-copy.sqlite'
Copy-Item -LiteralPath (Join-Path $here 'sqlserver\state\catalog.sqlite') -Destination $cat -Force
$dsn = (Get-Content -LiteralPath (Join-Path $here 'sqlserver\secrets.json') -Raw | ConvertFrom-Json).approve_dsn
$f1 = Join-Path $tmp 'a.dsn'; $f2 = Join-Path $tmp 'b.dsn'
[IO.File]::WriteAllText($f1, $dsn)
[IO.File]::WriteAllText($f2, $dsn.Replace('database=verdandimes', 'database=verdandicdc'))
try {
    $ErrorActionPreference = 'Continue'  # the panic text on stderr is the observation
    foreach ($case in @(@('one table fewer', $f1, 'dbo.lot,dbo.inspection'), @('another database', $f2, 'dbo.lot,dbo.inspection,dbo.defect'))) {
        Add-Content -LiteralPath $out -Value "## $($case[0]): schema-approve <copy> @<dsn file> - pilot $($case[2])" -Encoding UTF8
        $o = & (Join-Path $kit 'bin\verdandi-fanout.exe') schema-approve $cat "@$($case[1])" '-' 'pilot' $case[2] 2>&1
        $code = $LASTEXITCODE
        Add-Content -LiteralPath $out -Value (@($o | Select-Object -First 2 | ForEach-Object { "$_" }) + "exit $code") -Encoding UTF8
    }
} finally { Remove-Item -LiteralPath $f1, $f2 -Force }
$v = & python -c "import sqlite3,sys; print(sqlite3.connect(sys.argv[1]).execute('select max(version) from schema_approvals').fetchone()[0])" $cat
Add-Content -LiteralPath $out -Value "versions in the copy afterwards: max(version) = $v" -Encoding UTF8
Get-Content -LiteralPath $out
