"""preflight.collector_build() of the four harnesses' collectors on real src/intake-pg trees, printed as one JSON line
per (label, harness). Absolute paths in messages are replaced by <repo> / <home>.

python experiments/vslice/evidence/preflight-collector-build-20261116/scripts/live-check.py LABEL [INTAKE_DIR]
(INTAKE_DIR defaults to this checkout's src/intake-pg)
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))  # experiments/vslice
import preflight as pf  # noqa: E402

sys.stdout.reconfigure(encoding='utf-8', newline='\n')
HARNESSES = {'v1_reconcile.py': ('verdandi.intake.Main', 'mes.properties'),
             'v1_reconcile_mysql.py': ('verdandi.intake.MySqlMain', 'mes-mysql.properties'),
             'v1_reconcile_mssql.py': ('verdandi.intake.SqlServerMain', 'mes-mssql.properties'),
             'v1_reconcile_oracle.py': ('verdandi.intake.OracleMain', 'mes-oracle.properties')}
label = sys.argv[1]
intake = Path(sys.argv[2]) if len(sys.argv) > 2 else pf.INTAKE


def scrub(s):
    for p, r in ((intake.resolve().parents[1], '<repo>'), (Path.home(), '<home>')):
        for form in {str(p), p.as_posix()}:
            s = s.replace(form, r)
    return re.sub(r'Users[\/][^\/"]+', 'Users/<user>', s)


for h, (main, config) in HARNESSES.items():
    try:
        rec, problems = pf.collector_build(main, config, intake)
        line = {'label': label, 'harness': h, 'record': rec, 'problems': problems}
    except Exception as e:  # noqa: BLE001  (preflight.check() makes this a problem)
        line = {'label': label, 'harness': h, 'error': f'{type(e).__name__}: {e}'}
    print(scrub(json.dumps(line, ensure_ascii=False)))
