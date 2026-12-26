"""Rehearsal 8 (ledger I-35..I-37): a PostgreSQL kit and a SQL Server kit whose approve_dsn is the capture account,
on the lab sources after the account SQL of commit d248a89 (PostgreSQL: verdandi_ops.walsender_reply instead of
pg_read_all_stats; SQL Server: Agent status certificate without its private key). One empty sink database each.
Passwords come from rehearsal 4's and 7's secrets files; nothing is printed but the paths written.
  python setup.py
"""
import json, subprocess
from pathlib import Path

here = Path(__file__).resolve().parent
r4, r7 = Path(r'<rehearsal4>'), Path(r'<rehearsal7>')
kit = next(here.glob('verdandi-*-windows-amd64'))

for db in ('verdandipilot8_pg', 'verdandipilot8_mssql'):
    r = subprocess.run(['docker', 'exec', 'verdandi-cdc-sink', 'psql', '-U', 'postgres', '-tAc',
                        f"SELECT 1 FROM pg_database WHERE datname = '{db}'"], capture_output=True, text=True)
    if r.stdout.strip() != '1':
        subprocess.run(['docker', 'exec', 'verdandi-cdc-sink', 'psql', '-U', 'postgres', '-c', f'CREATE DATABASE {db}'],
                       check=True, capture_output=True)
    print('sink database', db)


def load(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))


def write(engine, cfg, secrets, props):
    d = here / engine
    d.mkdir(exist_ok=True)
    (d / 'collector.properties').write_text(props, encoding='utf-8')
    cfg.update(state_dir=(d / 'state').as_posix(), secrets_file=(d / 'secrets.json').as_posix(),
               collector_config=(d / 'collector.properties').as_posix())
    (d / 'pilot.json').write_text(json.dumps(cfg, indent=2) + '\n', encoding='utf-8')
    (d / 'secrets.json').write_text(json.dumps(secrets, indent=2) + '\n', encoding='utf-8')
    print('wrote', d)


cfg = load(r4 / 'pg' / 'pilot.json')
cfg.pop('collector_config', None)
sec = load(r4 / 'pg' / 'secrets.json')
sec['approve_dsn'] = sec['capture_dsns'][1]  # the capture account, plain connection (I-35)
sec['sink_dsn'] = sec['sink_dsn'].rsplit('/', 1)[0] + '/verdandipilot8_pg'
write('pg', cfg, sec, (kit / 'config' / 'intake-postgresql.example.properties').read_text(encoding='utf-8'))

cfg = load(r7 / 'sqlserver' / 'pilot.json')
cfg['slot'] = 'verdandi_pilot8_mssql'
cfg['controller'] = {'listen': '127.0.0.1:58202'}
sec = load(r7 / 'sqlserver' / 'secrets.json')
sec['sink_dsn'] = sec['sink_dsn'].rsplit('/', 1)[0] + '/verdandipilot8_mssql'
write('sqlserver', cfg, sec, (r7 / 'sqlserver' / 'collector.properties').read_text(encoding='utf-8'))
