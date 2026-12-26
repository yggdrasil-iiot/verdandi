"""Rehearsal 7 (ledger I-38): pilot.json, secrets.json and collector configuration for a SQL Server kit and an Oracle
kit on the lab sources, and one empty sink database each. Passwords come from the lab fixture modules and the
rehearsal 4 secrets file; nothing is printed but the paths written.
  python setup.py <repo>
"""
import json, shutil, subprocess, sys
from pathlib import Path

here = Path(__file__).resolve().parent
repo = Path(sys.argv[1])
sys.path.insert(0, str(repo / 'experiments' / 'vslice'))
import mes_env_mssql as ms  # noqa: E402
import mes_env_oracle as orc  # noqa: E402

kit = next(here.glob('verdandi-*-windows-amd64'))
sink_base = json.loads((Path(r'<rehearsal4>\pg\secrets.json')).read_text(encoding='utf-8-sig'))['sink_dsn']
sink_base = sink_base.rsplit('/', 1)[0]
java = 'C:/Program Files/Java/jdk-25.0.2/bin/java.exe'

for db in ('verdandipilot7_mssql', 'verdandipilot7_oracle'):
    r = subprocess.run(['docker', 'exec', 'verdandi-cdc-sink', 'psql', '-U', 'postgres', '-tAc',
                        f"SELECT 1 FROM pg_database WHERE datname = '{db}'"], capture_output=True, text=True)
    if r.stdout.strip() != '1':
        subprocess.run(['docker', 'exec', 'verdandi-cdc-sink', 'psql', '-U', 'postgres', '-c', f'CREATE DATABASE {db}'],
                       check=True, capture_output=True)
    print('sink database', db)


def write(engine, cfg, secrets, props):
    d = here / engine
    d.mkdir(exist_ok=True)
    (d / 'collector.properties').write_text(props, encoding='utf-8')
    cfg = {'engine': engine, 'state_dir': (d / 'state').as_posix(), 'secrets_file': (d / 'secrets.json').as_posix(),
           'java': java, 'collector_config': (d / 'collector.properties').as_posix(), **cfg}
    (d / 'pilot.json').write_text(json.dumps(cfg, indent=2) + '\n', encoding='utf-8')
    (d / 'secrets.json').write_text(json.dumps(secrets, indent=2) + '\n', encoding='utf-8')
    print('wrote', d)


m = f'127.0.0.1:{ms.PORT}'
q = f'?database={ms.DB}&encrypt=disable'
props = (kit / 'config' / 'intake-sqlserver.example.properties').read_text(encoding='utf-8')
props = props.replace('ssl_mode=verify_identity', '# lab container without a certificate (src/intake-pg/mes-mssql.properties)\nssl_mode=disabled')
write('sqlserver', {
    'slot': 'verdandi_pilot_mssql', 'approver': 'pilot',
    'tables': ['dbo.lot', 'dbo.inspection', 'dbo.defect'],
    'sqlserver_capture_instances': ['dbo_lot', 'dbo_inspection', 'dbo_defect', 'dbo_mes_audit'],
    'source_budget_rows_per_s': 20000,
    'reconcile': {'enabled': True, 'chunk_rows': 5000, 'gap_ms': 200},
    'log_keep': 5, 'controller': {'listen': '127.0.0.1:58102'},
}, {
    'approve_dsn': f'sqlserver://verdandi_capture:{ms.PW}@{m}{q}',
    'capture_dsns': [f'sqlserver://verdandi_capture:{ms.PW}@{m}{q}'],
    'monitor_dsn': f'sqlserver://verdandi_monitor:{ms.PW}@{m}{q}',
    'reconcile_dsn': f'sqlserver://verdandi_reconcile:{ms.PW}@{m}{q}',
    'sink_dsn': f'{sink_base}/verdandipilot7_mssql',
}, props)

ts = here / 'oracle' / 'oracle-truststore.p12'
ts.parent.mkdir(exist_ok=True)
shutil.copyfile(repo / 'experiments' / 'vslice' / 'tls' / 'oracle-truststore.p12', ts)
props = (kit / 'config' / 'intake-oracle.example.properties').read_text(encoding='utf-8')
props = props.replace('ssl_truststore=C:/verdandi-pilot/oracle-truststore.p12', 'ssl_truststore=oracle-truststore.p12')
props = props.replace('__TRUSTSTORE_PASSWORD__', orc.PW)
cap = orc.CAPTURE.lower().replace('#', '%23')
write('oracle', {
    'slot': 'verdandi_pilot_oracle', 'approver': 'pilot',
    'tables': ['VERDANDIMES.LOT', 'VERDANDIMES.INSPECTION', 'VERDANDIMES.DEFECT'],
    'source_budget_rows_per_s': 20000,
    'reconcile': {'enabled': True, 'chunk_rows': 5000, 'gap_ms': 200},
    'log_keep': 5, 'controller': {'listen': '127.0.0.1:58202'},
}, {
    'approve_dsn': f'oracle://{cap}:{orc.PW}@127.0.0.1:{orc.PORT}/{orc.PDB}',
    'capture_dsns': [f'oracle://{cap}:{orc.PW}@127.0.0.1:{orc.TLS_PORT}/FREE?pdb={orc.PDB}'],
    'monitor_dsn': f'oracle://verdandi_monitor:{orc.PW}@127.0.0.1:{orc.PORT}/{orc.PDB}',
    'reconcile_dsn': f'oracle://verdandi_reconcile:{orc.PW}@127.0.0.1:{orc.PORT}/{orc.PDB}',
    'sink_dsn': f'{sink_base}/verdandipilot7_oracle',
}, props)
