"""The approvals recorded in the two catalogs of the first v1_supervise_oracle.py run (before the S5/S6 fix): the Oracle
catalog (store/catalog.sqlite) and the MySQL one (mysql-catalog.sqlite). For each version: approver, engine and the
approved tables (from the approval JSON). The first run's result JSON was not kept; these catalogs are its direct record
of which approvals schema-approve accepted.

python experiments/vslice/evidence/harness-config-live-20261116/scripts/first-run-catalogs.py RUNS_DIR
"""
import json
import sqlite3
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8', newline='\n')
run = Path(sys.argv[1]) / 'v1_supervise_oracle'
for name in ('store/catalog.sqlite', 'mysql-catalog.sqlite'):
    c = sqlite3.connect(f'file:{(run / name).as_posix()}?mode=ro', uri=True)
    for version, approver, js in c.execute('SELECT version, approver, approval FROM schema_approvals ORDER BY version'):
        a = json.loads(js)
        tables = sorted(t['name'] for t in a['schema']['tables'])
        print(f"{name} version {version} approver {approver} engine {a.get('engine')} tables {','.join(tables)}")
    c.close()
