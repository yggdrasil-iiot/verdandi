#!/bin/sh
# Repeated, interleaved loaded / quiet runs of run-attr.sh, to split PR #70's extra other-process points into the
# response of host processes to the load and the between-run variation of the host background
# (docs/HOST-RUN-ATTRIBUTION-QUIET-20261115.md §6). Order: run 3 loaded (one busy process), 4 quiet, 5 loaded, 6 quiet;
# each run takes and releases the measurement lock itself. The agent session that started this waited without tool
# calls or output from the start until the end of the last run (observations/interleaved.log).
# Usage: run-interleaved.sh
D="$(dirname "$0")"
for nh in "3 1" "4 0" "5 1" "6 0"; do
  set -- $nh
  echo "run $1 H=$2 begin $(date -u +%FT%TZ)"
  sh "$D/run-attr.sh" $1 $2
  rc=$?
  echo "run $1 H=$2 done $(date -u +%FT%TZ) rc=$rc"
done
echo INTERLEAVED-DONE
