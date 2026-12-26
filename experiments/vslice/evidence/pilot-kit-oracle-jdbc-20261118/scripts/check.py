"""Check the Oracle JDBC terms copy of a built kit and write observations/oracle-license-check.txt.

python check.py <kit zip> <earlier kit folder> [<local Maven repository>]

Reads the zip without unpacking it: ORACLE-JDBC-LICENSE.txt at the top level, META-INF/license.txt inside the four
Oracle JDBC jars, the jars themselves (compared with the earlier kit and the local Maven repository) and THIRD-PARTY.txt.
"""
import hashlib, io, os, sys, zipfile
from pathlib import Path

zpath, earlier = Path(sys.argv[1]), Path(sys.argv[2])
m2 = Path(sys.argv[3]) if len(sys.argv) > 3 else Path.home() / '.m2' / 'repository'
OUT = Path(__file__).resolve().parents[1] / 'observations' / 'oracle-license-check.txt'
NAMES = ['ojdbc11', 'orai18n', 'xdb', 'xmlparserv2']
sha = lambda b: hashlib.sha256(b).hexdigest()

z = zipfile.ZipFile(zpath)
top = z.namelist()[0].split('/')[0]
lines = [f'kit {zpath.name} sha256 {sha(zpath.read_bytes())}', '']
lic = z.read(f'{top}/ORACLE-JDBC-LICENSE.txt')
lines += ['## ORACLE-JDBC-LICENSE.txt at the top level of the kit', f'{sha(lic)} {len(lic)} bytes',
          'first line: ' + lic.decode('utf-8').splitlines()[0][:120], '']
lines += ['## META-INF/license.txt inside each Oracle JDBC jar of the kit; equal to the copy']
jars = {}
for n in NAMES:
    name = [x for x in z.namelist() if x.startswith(f'{top}/collector/lib/{n}-') and x.endswith('.jar')]
    assert len(name) == 1, (n, name)
    b = z.read(name[0]); jars[n] = (os.path.basename(name[0]), b)
    inner = zipfile.ZipFile(io.BytesIO(b)).read('META-INF/license.txt')
    lines.append(f'{sha(inner)} {jars[n][0]} {"equal" if inner == lic else "DIFFERENT"}')
lines += ['', '## jar sha256: this kit | earlier kit | local Maven repository (origin from _remote.repositories)']
for n in NAMES:
    fn, b = jars[n]
    e = sha((earlier / 'collector' / 'lib' / fn).read_bytes())
    mf = list((m2 / 'com' / 'oracle').rglob(fn))
    mh = sha(mf[0].read_bytes()) if mf else 'missing'
    rr = mf[0].parent / '_remote.repositories' if mf else None
    origin = ';'.join(l.strip() for l in rr.read_text().splitlines() if l.startswith(fn)) if rr and rr.exists() else '?'
    lines.append(f'{fn} {sha(b)} | {e} | {mh} ({origin}) {"same" if sha(b) == e == mh else "DIFFERENT"}')
tp = z.read(f'{top}/THIRD-PARTY.txt').decode('utf-8').splitlines()
i = next(k for k, l in enumerate(tp) if l.startswith('Oracle JDBC'))
j = next((k for k in range(i, len(tp)) if not tp[k].strip()), len(tp))
lines += ['', '## THIRD-PARTY.txt, the Oracle JDBC paragraph'] + tp[i:j]
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
print('\n'.join(lines))
