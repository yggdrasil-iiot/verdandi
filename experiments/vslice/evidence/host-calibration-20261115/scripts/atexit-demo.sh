#!/bin/sh
# A harness-like script that passes require() (checks skipped, one calibration rep) and then fails in its set-up:
# the exit hook registered by require() writes host_after, marked at_exit. Then a script that passes require() a str
# with forward slashes and calls after() with a Path (as the harnesses do) and ends normally: one host_after, not
# marked at_exit (the case of oracle-hostcal-prE2-5/-6 before out_key()). Output: observations/atexit-demo.txt
cd "$(dirname "$0")/../../.." || exit 1   # experiments/vslice
D=$(mktemp -d)
{
  echo "### $(date -u +%FT%TZ) VERDANDI_PREFLIGHT=off VERDANDI_CALIBRATION_REPS=1"
  VERDANDI_PREFLIGHT=off VERDANDI_CALIBRATION_REPS=1 python -c "
import sys; sys.path.insert(0, '.'); import preflight
preflight.require(sys.argv[1])
raise RuntimeError('set-up failed')" "$D" > "$D.log" 2>&1
  echo "exit=$?"
  tail -1 "$D.log"
  python -c "
import json, sys; d = json.load(open(sys.argv[1] + '/preflight.json', encoding='utf-8'))
print('skipped:', d.get('skipped')); print('host_before:', d['host_before']['label'])
print('host_after:', d['host_after']['label'], 'at_exit:', d['host_after'].get('at_exit'), 'errors:', d['host_after']['errors'])" "$D"
  rm -rf "$D"; D=$(mktemp -d)
  echo "### $(date -u +%FT%TZ) require(str) then after(Path), normal end"
  VERDANDI_PREFLIGHT=off VERDANDI_CALIBRATION_REPS=1 python -c "
import sys; from pathlib import Path; sys.path.insert(0, '.'); import preflight
preflight.require(sys.argv[1])
preflight.after(Path(sys.argv[1]))" "$(cygpath -m "$D")" > "$D.log" 2>&1
  echo "exit=$?"
  python -c "
import json, sys; d = json.load(open(sys.argv[1] + '/preflight.json', encoding='utf-8'))
print('host_after:', d['host_after']['label'], 'at_exit:', d['host_after'].get('at_exit'))" "$D"
} > evidence/host-calibration-20261115/observations/atexit-demo.txt
rm -rf "$D" "$D.log"
