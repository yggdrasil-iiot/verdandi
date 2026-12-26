#!/bin/sh
# One Oracle R2+R3 run with the harness's own run-wide host sampler (preflight.py -> hostrun.py), and next to it the
# external 5 s host.csv of PR #68's run-repeat.sh (same counters), to check the harness numbers against a host.csv
# analysis. The external typeperf is stopped by its own Windows PID (not by image name, which would also hit other
# typeperf processes), found by its output path in its command line. Usage: run-oracle.sh [N]
# (run directory oracle-hostrun-prE2-N, default 1)
# Run 1 ran an earlier copy that took the PID from /proc/$!/winpid: that was not typeperf's PID, taskkill missed, and the
# external typeperf ran on until 06:17:19 UTC, when it was stopped by hand by its PID (observations/run-1.log). host.csv
# in the bundle is cut at the run end (bundle.py), so the analysed window is unaffected.
A=D:/Eidos-Reference-Archive/working/runtime/vslice
N=${1:-1}
R=$A/oracle-hostrun-prE2-$N
cd "$(dirname "$0")/../../.." || exit 1   # experiments/vslice
until mkdir D:/vs/measure.lock 2>/dev/null; do sleep 20; done
echo "serene-zhukovsky host-run-sampler oracle $N $(date -u +%FT%TZ)" > D:/vs/measure.lock/owner
mkdir -p $R
sha256sum D:/vs/obin/prE2/verdandi-cdc.exe > $R/bin.sha
typeperf "\Processor(_Total)\% Processor Time" "\Processor Information(_Total)\% Processor Performance" "\Memory\Available MBytes" "\PhysicalDisk(_Total)\Avg. Disk sec/Transfer" -si 5 -o "$(cygpath -w $R/host.csv)" -y > /dev/null 2>&1 &
sleep 2
TP=$(powershell -NoProfile -Command "(Get-CimInstance Win32_Process -Filter \"Name='typeperf.exe'\" | Where-Object { \$_.CommandLine -like '*oracle-hostrun-prE2-$N\\host.csv*' }).ProcessId" | tr -d '\r')
echo "start $N $(date -u +%FT%TZ) typeperf=$TP"
python v1_reconcile_oracle.py $R D:/vs/obin/prE2 --steps R2,R3 > $R/run.log 2>&1
echo "exit=$?" > $R/exit.txt
[ -n "$TP" ] && taskkill //F //PID $TP > /dev/null 2>&1
echo "end $N $(date -u +%FT%TZ) $(cat $R/exit.txt)"
rm D:/vs/measure.lock/owner
rmdir D:/vs/measure.lock
