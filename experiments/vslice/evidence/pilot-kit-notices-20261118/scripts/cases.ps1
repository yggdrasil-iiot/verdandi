# Rehearsal 11 (ledger I-34, option 6.4: third-party notices; the Linux-only Netty epoll jars left out): the commands
# run, in this order, from the work folder that holds step.ps1, the unpacked kit and pg\ (pilot.json, secrets.json for
# the lab PostgreSQL, sink database verdandipilotnotices_pg, slot verdandi_notices).
# The marker row was inserted, read from the sink and deleted with docker exec (see README.md).
param([ValidateSet('before', 'after')][string]$Part)
if ($Part -eq 'before') {
    & icacls.exe (Resolve-Path 'pg\secrets.json') /inheritance:r /grant:r "*$([Security.Principal.WindowsIdentity]::GetCurrent().User.Value):F" | Out-Null
    .\step.ps1 -Engine pg -Command check
    .\step.ps1 -Engine pg -Command approve
    .\step.ps1 -Engine pg -Command start
    .\step.ps1 -Engine pg -Command status
}
else {
    .\step.ps1 -Engine pg -Command status
    .\step.ps1 -Engine pg -Command stop
}
