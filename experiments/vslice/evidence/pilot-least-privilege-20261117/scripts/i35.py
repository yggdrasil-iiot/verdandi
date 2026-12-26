"""Ledger I-35: schema-approve as the capture account on PostgreSQL and MySQL (rehearsal 4's sources), on new catalogs,
compared with rehearsal 4's approvals made with an administrator account: the approved tables' metadata
(columns, types, PK, replica identity, OID) must be equal; the reach counts may differ and are reported.
Writes observations/i35-approve.txt. DSN files are written next to the catalogs and removed afterwards.
  python i35.py <verdandi-fanout.exe>
"""
import json, sqlite3, subprocess, sys
from pathlib import Path

here = Path(__file__).resolve().parent
fanout = sys.argv[1]
r4 = Path(r'<rehearsal4>')
out = [f'# ledger I-35: schema-approve as the capture account vs rehearsal 4 approvals (administrator account)']


def approval(cat):
    c = sqlite3.connect(cat)
    v, a, fp = c.execute('SELECT version, approval, fingerprint FROM schema_approvals ORDER BY version DESC LIMIT 1').fetchone()
    return v, json.loads(a), fp


for engine, cap_index in (('pg', 1), ('mysql', 0)):
    sec = json.loads((r4 / engine / 'secrets.json').read_text(encoding='utf-8-sig'))
    cfg = json.loads((r4 / engine / 'pilot.json').read_text(encoding='utf-8-sig'))
    cap = sec['capture_dsns'][cap_index]
    if engine == 'mysql':  # the collector's mysql:// form; schema-approve takes go-sql-driver user:password@tcp(host:port)/db
        rest = cap.split('://', 1)[1]
        cred, hostdb = rest.rsplit('@', 1)
        host, db = hostdb.split('/', 1)
        cap = f'{cred}@tcp({host})/{db}'
    d = here / 'i35' / engine
    d.mkdir(parents=True, exist_ok=True)
    cat = d / 'catalog.sqlite'
    cat.unlink(missing_ok=True)
    f = d / 'capture.dsn'
    f.write_text(cap, encoding='utf-8')
    try:
        r = subprocess.run([fanout, 'schema-approve', str(cat), '@' + str(f), cfg.get('publication', '-'), 'pilot', ','.join(cfg['tables'])],
                           capture_output=True, text=True)
    finally:
        f.unlink()
    user = cap.split('://', 1)[-1].split(':', 1)[0]
    out.append(f'## {engine}: schema-approve <new catalog> @<capture dsn file: user {user}> {cfg.get("publication", "-")} pilot {",".join(cfg["tables"])}')
    out += [r.stdout.strip(), r.stderr.strip()[:600], f'exit {r.returncode}']
    if r.returncode:
        continue
    _, a_cap, fp_cap = approval(cat)
    _, a_adm, fp_adm = approval(r4 / engine / 'state' / 'catalog.sqlite')
    t_cap = {t['name']: t for t in a_cap['schema']['tables']}
    t_adm = {t['name']: t for t in a_adm['schema']['tables']}
    same = t_cap == t_adm
    out.append(f'approved-table metadata equal to rehearsal 4 (administrator): {same}')
    if not same:
        for n in sorted(set(t_cap) | set(t_adm)):
            if t_cap.get(n) != t_adm.get(n):
                out.append(f'  differs: {n}: capture={json.dumps(t_cap.get(n))[:400]} admin={json.dumps(t_adm.get(n))[:400]}')
    for k in ('unapproved_published', 'unapproved_readable'):
        out.append(f'{k}: capture={a_cap["schema"].get(k)} admin={a_adm["schema"].get(k)}')
    out.append(f'fingerprint: capture={fp_cap} admin={fp_adm}')
(here / 'observations').mkdir(exist_ok=True)
(here / 'observations' / 'i35-approve.txt').write_text('\n'.join(out) + '\n', encoding='utf-8')
print('\n'.join(out))
