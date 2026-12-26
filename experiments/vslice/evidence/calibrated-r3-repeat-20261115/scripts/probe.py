"""Fixed-work probes on the side the host calibration does not see (docs/HOST-CALIBRATION-20261115.md §8):
  vm_sha256      sha256 over 256 MiB of zeros inside the sink container (the Docker VM's CPU), wall ms by the container clock
  oracle_cpu     a fixed PL/SQL loop in the Oracle source PDB (CPU inside the database), elapsed ms from DBMS_UTILITY
  oracle_scan    full scans of the R3 tables (COUNT(*) with a FULL hint) in the PDB, elapsed ms per table
Each probe REPS times; prints one JSON record. SET SERVEROUTPUT comes after the container switch (before it, the
PDB session printed nothing: oracle-calrep-diag-prE2-1). Run it under the measurement lock, before / after a harness run.

python probe.py LABEL [REPS]
"""
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))  # experiments/vslice
import mes_env_oracle as env  # noqa: E402

LABEL = sys.argv[1]
REPS = int(sys.argv[2]) if len(sys.argv) > 2 else 3
TABLES = ('lot', 'inspection', 'defect', 'mes_audit')
VM = ("a=$(date +%s%N); head -c 268435456 /dev/zero | sha256sum >/dev/null; b=$(date +%s%N); echo $(( (b-a)/1000000 ))")
PLSQL = '''SET FEEDBACK OFF
ALTER SESSION SET CONTAINER = {pdb};
SET SERVEROUTPUT ON
DECLARE t0 PLS_INTEGER; x NUMBER := 0;
BEGIN t0 := DBMS_UTILITY.GET_TIME;
  FOR i IN 1..5000000 LOOP x := MOD(x * 31 + i, 1000003); END LOOP;
  DBMS_OUTPUT.PUT_LINE('MS ' || (DBMS_UTILITY.GET_TIME - t0) * 10 || ' X ' || x); END;
/
'''
SCAN = '''SET FEEDBACK OFF
ALTER SESSION SET CONTAINER = {pdb};
SET SERVEROUTPUT ON
DECLARE t0 PLS_INTEGER; n NUMBER;
BEGIN
{body}
END;
/
'''
ONE = ("  t0 := DBMS_UTILITY.GET_TIME; SELECT /*+ FULL(t) */ COUNT(*) INTO n FROM {schema}.{t} t;\n"
       "  DBMS_OUTPUT.PUT_LINE('T {t} ' || (DBMS_UTILITY.GET_TIME - t0) * 10 || ' N ' || n);")


def med(v):
    return {'runs': v, 'median': statistics.median(v), 'min': min(v), 'max': max(v)} if v else None


rec = {'label': LABEL, 'utc': time.time_ns(), 'reps': REPS, 'errors': []}
vm = []
for _ in range(REPS):
    r = subprocess.run(['docker', 'exec', 'verdandi-cdc-sink', 'sh', '-c', VM], capture_output=True, text=True, timeout=120)
    try:
        vm.append(int(r.stdout.strip()))
    except ValueError:
        rec['errors'].append(f'vm_sha256: {r.stdout[-200:]} {r.stderr[-200:]}')
rec['vm_sha256_ms'] = med(vm)
cpu, scans = [], {t: [] for t in TABLES}
for _ in range(REPS):
    out = env.sysdba(PLSQL.format(pdb=env.PDB), check=False)
    try:
        cpu.append(int(out.split('MS ')[1].split()[0]))
    except (IndexError, ValueError):
        rec['errors'].append(f'oracle_cpu: {out[-200:]}')
    body = '\n'.join(ONE.format(schema=env.SCHEMA, t=t) for t in TABLES)
    out = env.sysdba(SCAN.format(pdb=env.PDB, body=body), check=False)
    for t in TABLES:
        try:
            scans[t].append(int(out.split(f'T {t} ')[1].split()[0]))
        except (IndexError, ValueError):
            rec['errors'].append(f'oracle_scan {t}: {out[-200:]}')
rec['oracle_cpu_ms'] = med(cpu)
rec['oracle_scan_ms'] = {t: med(v) for t, v in scans.items()}
print(json.dumps(rec))
