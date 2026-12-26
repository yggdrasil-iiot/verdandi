# Rehearsal 10 (ledger I-34, MySQL Connector/J supplied by the site): the commands run, in this order, from the
# rehearsal folder that holds step.ps1, the unpacked kit and mysql\, pg\ (pilot.json, secrets.json).
# The marker row was inserted and deleted with docker exec on the lab MySQL (see README.md for the order).
$k = Join-Path (Get-ChildItem -Directory -Filter 'verdandi-*-windows-amd64' | Select-Object -First 1).FullName 'collector'
$m2 = "$env:USERPROFILE\.m2\repository\com\mysql\mysql-connector-j"

'### case A: no driver'
.\step.ps1 -Engine mysql -Command check
'### case B: two copies'
Copy-Item "$m2\26.10.0\mysql-connector-j-26.10.0.jar" "$k\drivers\"
Copy-Item "$m2\9.1.0\mysql-connector-j-9.1.0.jar" "$k\lib\"
.\step.ps1 -Engine mysql -Command check
'### case C: other version only'
Remove-Item "$k\drivers\mysql-connector-j-26.10.0.jar"
Move-Item "$k\lib\mysql-connector-j-9.1.0.jar" "$k\drivers\"
.\step.ps1 -Engine mysql -Command check
'### case D: built version'
Remove-Item "$k\drivers\mysql-connector-j-9.1.0.jar"
Copy-Item "$m2\26.10.0\mysql-connector-j-26.10.0.jar" "$k\drivers\"
.\step.ps1 -Engine mysql -Command check
'### pg check (no driver needed)'
.\step.ps1 -Engine pg -Command check

# Run: secrets file closed to the current user, then approve, start, status and the collector's class path.
& icacls.exe (Resolve-Path 'mysql\secrets.json') /inheritance:r /grant:r "*$([Security.Principal.WindowsIdentity]::GetCurrent().User.Value):F" | Out-Null
.\step.ps1 -Engine mysql -Command approve
.\step.ps1 -Engine mysql -Command start
.\step.ps1 -Engine mysql -Command status
Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'java.exe' -and $_.CommandLine -like '*verdandi-intake-pg.jar*' } |
    ForEach-Object { if ($_.CommandLine -match '-cp "?([^"]+)"?') { 'cp: ' + $Matches[1] } }
# (marker row insert, sink query into mysql\sink-marker.txt)
.\step.ps1 -Engine mysql -Command stop

# After the first external review: the PostgreSQL check again, with no MySQL driver anywhere in the kit.
Remove-Item "$k\drivers\mysql-connector-j-26.10.0.jar"
'### pg check, drivers folder without a jar'
Get-ChildItem "$k\drivers", "$k\lib" -Filter 'mysql-connector-j-*.jar' | ForEach-Object FullName
.\step.ps1 -Engine pg -Command check
