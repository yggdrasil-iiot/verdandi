#!/bin/sh
# Calibration stability under the measurement lock, no harness running (docs/HOST-CALIBRATION-20261115.md):
#   idle-01..13  python preflight.py --host, one every 60 s (a 12-minute window, about one Oracle R2+R3 run)
#   load-01..03  the same while 18 busy processes (one per logical processor) run: does the record see contention?
#   rest-01..03  after the busy processes stopped
A=D:/Eidos-Reference-Archive/working/runtime/vslice
cd "$(dirname "$0")/../../.." || exit 1   # experiments/vslice
until mkdir D:/vs/measure.lock 2>/dev/null; do sleep 20; done
echo "quirky-ellis host-calibration series $(date -u +%FT%TZ)" > D:/vs/measure.lock/owner
R=$A/hostcal-series-1; mkdir -p $R
( while true; do echo "T $(date +%s)"; docker stats --no-stream --format '{{.Name}} {{.CPUPerc}}'; sleep 5; done ) > $R/dstats.txt 2>&1 &
DP=$!
for i in 01 02 03 04 05 06 07 08 09 10 11 12 13; do
  python preflight.py --host idle-$i > $R/idle-$i.json 2> $R/idle-$i.err
  [ $i = 13 ] || sleep 60
done
HOG='import time
t = time.time() + 120
while time.time() < t: pass'
HOGS=
for n in $(seq 18); do python -c "$HOG" & HOGS="$HOGS $!"; done
sleep 3
for i in 01 02 03; do python preflight.py --host load-$i > $R/load-$i.json 2> $R/load-$i.err; done
wait $HOGS   # each busy process ends by itself after 120 s
sleep 30
for i in 01 02 03; do python preflight.py --host rest-$i > $R/rest-$i.json 2> $R/rest-$i.err; done
kill $DP 2>/dev/null
rm D:/vs/measure.lock/owner
rmdir D:/vs/measure.lock
echo SERIES-DONE
