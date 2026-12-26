"""Rehearsal 9 (ledger I-39): after the kit stopped, row counts of the approved tables at the idle Oracle source and
live rows of the sink (state_rows), and the reconciler's findings table. Read-only.
  python equality.py <repo>"""
import subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]) / 'experiments' / 'vslice'))
import mes_env_oracle as orc  # noqa: E402

def sink(q):
    return subprocess.run(['docker', 'exec', 'verdandi-cdc-sink', 'psql', '-U', 'postgres', '-d', 'verdandipilot9_oracle',
                           '-tAc', q], capture_output=True, text=True, check=True).stdout.strip()

out = ['# idle Oracle source vs sink verdandipilot9_oracle after rehearsal 9 (kit 9d30a11)', 'table|source|sink live rows']
for t in ('LOT', 'INSPECTION', 'DEFECT'):
    out.append(f"VERDANDIMES.{t}|{orc.count(t)}|{sink(f"SELECT count(*) FROM state_rows WHERE tbl = 'VERDANDIMES.{t}' AND NOT deleted")}")
out.append('sink_reconcile findings: ' + sink('SELECT count(*) FROM sink_reconcile'))
out.append('sink_reconcile_tables rows (DIVERGED/EQUAL marks): ' + sink('SELECT count(*) FROM sink_reconcile_tables'))
Path(__file__).with_name('observations').joinpath('r9-equality.txt').write_text('\n'.join(out) + '\n', encoding='utf-8')
print('\n'.join(out))
