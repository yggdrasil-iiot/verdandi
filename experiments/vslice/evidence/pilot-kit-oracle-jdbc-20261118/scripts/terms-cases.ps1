<#
  Exercise Get-OracleJdbcTerms of tools/package.ps1 (loaded from the file, not copied) on prepared lib folders made from
  the four Oracle JDBC jars of a built kit, and write observations/terms-cases.txt.

  .\terms-cases.ps1 -KitLib <kit>\collector\lib -Work <empty scratch folder>
#>
param([Parameter(Mandatory = $true)][string]$KitLib, [Parameter(Mandatory = $true)][string]$Work)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = [IO.Path]::GetFullPath((Join-Path $here '..\..\..\..\..'))
$ast = [Management.Automation.Language.Parser]::ParseFile((Join-Path $repo 'tools\package.ps1'), [ref]$null, [ref]$null)
$fn = $ast.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Get-OracleJdbcTerms' }, $true)
if (-not $fn) { throw 'Get-OracleJdbcTerms not found in tools/package.ps1' }
. ([ScriptBlock]::Create($fn.Extent.Text))
Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem

$names = 'ojdbc11', 'orai18n', 'xdb', 'xmlparserv2'
$src = @{}
foreach ($n in $names) { $src[$n] = @(Get-ChildItem -LiteralPath $KitLib -Filter "$n-*.jar")[0] }

function New-Case([string]$name, [string[]]$take) {
    $d = Join-Path $Work $name
    [IO.Directory]::CreateDirectory($d) | Out-Null
    foreach ($n in $take) { Copy-Item -LiteralPath $src[$n].FullName -Destination $d }
    return $d
}
# Rewrites META-INF/license.txt of a jar in place: $mode 'drop' removes it, 'flip' changes the case of its first byte.
function Edit-Terms([string]$jar, [string]$mode) {
    $za = [IO.Compression.ZipFile]::Open($jar, 'Update')
    try {
        $e = $za.GetEntry('META-INF/license.txt')
        $ms = New-Object IO.MemoryStream; $s = $e.Open(); try { $s.CopyTo($ms) } finally { $s.Dispose() }
        $b = $ms.ToArray(); $e.Delete()
        if ($mode -eq 'flip') {
            $b[0] = $b[0] -bxor 0x20
            $w = $za.CreateEntry('META-INF/license.txt').Open(); try { $w.Write($b, 0, $b.Length) } finally { $w.Dispose() }
        }
    } finally { $za.Dispose() }
}

$out = @()
function Run([string]$label, [string]$dir) {
    $files = (Get-ChildItem -LiteralPath $dir -Filter *.jar | Sort-Object Name | ForEach-Object Name) -join ', '
    try {
        $r = Get-OracleJdbcTerms $dir
        $h = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash([byte[]]$r.terms)).Replace('-', '').ToLowerInvariant()
        $script:out += "$label | $files | ok, terms sha256 $h"
    } catch { $script:out += "$label | $files | stopped: $($_.Exception.Message.Replace($Work, '<work>'))" }
}

Run 'A all four' (New-Case 'a' $names)
Run 'B xmlparserv2 missing' (New-Case 'b' @('ojdbc11', 'orai18n', 'xdb'))
$c = New-Case 'c' @('ojdbc11', 'orai18n', 'xdb')
Copy-Item -LiteralPath $src['ojdbc11'].FullName -Destination (Join-Path $c 'ojdbc11-23.0.0.0.0.jar')
Run 'C two ojdbc11, xmlparserv2 missing (four jars)' $c
$d = New-Case 'd' $names; Edit-Terms (Join-Path $d $src['xdb'].Name) 'drop'
Run 'D xdb without META-INF/license.txt' $d
$e = New-Case 'e' $names; Edit-Terms (Join-Path $e $src['orai18n'].Name) 'flip'
Run 'E orai18n terms differ in the case of one letter' $e

$obs = Join-Path $here '..\observations\terms-cases.txt'
[IO.File]::WriteAllText([IO.Path]::GetFullPath($obs), ($out -join "`n") + "`n")
$out
