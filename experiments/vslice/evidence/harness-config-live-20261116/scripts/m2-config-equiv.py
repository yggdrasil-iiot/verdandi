"""The seven configurations m2_oracle_tls.py writes, by its config() before this change (the rule copied below: the
physical lines of mes-oracle.properties starting with ssl_ dropped, key=value lines appended) and by its config() now
(preflight.collector_config), read by java.util.Properties.load (scripts/KeysProbe.java of the
intake-config-properties-20261116 bundle). For each case it prints both key maps and whether they are equal; where
they differ, only in the keys printed. The cases and their values are those of m2_oracle_tls.py main(); no collector or
container is started. Paths in the output are replaced by <repo> / <tmp>.

python experiments/vslice/evidence/harness-config-live-20261116/scripts/m2-config-equiv.py
"""
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
VS = HERE.parents[2]
REPO = VS.parents[1]
PROBE = VS / 'evidence' / 'intake-config-properties-20261116' / 'scripts' / 'KeysProbe.java'
sys.path.insert(0, str(VS))
sys.stdout.reconfigure(encoding='utf-8', newline='\n')
import m2_oracle_tls as m2  # noqa: E402


def config_before(out, name, **kv):  # m2_oracle_tls.py config() at origin/main 1565947
    lines = [l for l in m2.BASE.splitlines() if not l.startswith('ssl_')]
    lines += [f'{k}={v}' for k, v in kv.items()]
    p = out / f'{name}.properties'
    p.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return p


tmp = Path(tempfile.mkdtemp())
(tmp / 'before').mkdir()
(tmp / 'now').mkdir()
ts = m2.env.TRUSTSTORE.as_posix()
other = (tmp / 'other-truststore.p12').as_posix()  # its path only: no file is read
trust = {'ssl_truststore': ts, 'ssl_truststore_password': m2.PW}
CASES = {'no_truststore': {}, 'plain_port': trust,
         'name_mismatch': {'ssl_mode': 'verify_identity', **trust},
         'other_ca': {'ssl_mode': 'verify_identity', 'ssl_truststore': other, 'ssl_truststore_password': m2.PW},
         'verify_ca': {'ssl_mode': 'verify_ca', **trust},
         'verify_identity': {'ssl_mode': 'verify_identity', **trust},
         'disabled': {'ssl_mode': 'disabled'}}
files = []
for name, kv in CASES.items():
    files += [str(config_before(tmp / 'before', name, **kv)), str(m2.config(tmp / 'now', name, **kv))]
(tmp / 'LIST').write_text(''.join(f + '\n' for f in files), encoding='utf-8', newline='\n')
r = subprocess.run(['java', str(PROBE), '@' + str(tmp / 'LIST')], capture_output=True, text=True, encoding='utf-8')
if r.returncode:
    print(r.stderr)
    sys.exit(2)
lines = r.stdout.splitlines()
TMP = Path(tempfile.gettempdir()).resolve().as_posix()


def hide(s):
    return s.replace(REPO.as_posix(), '<repo>').replace(TMP, '<tmp>').replace(Path.home().as_posix(), '<home>')


def keys(line):  # KeysProbe's form: k=v; with = ; \ escaped inside keys and values
    return dict(kv.split('=', 1) for kv in line.split(' ', 1)[1].split(';') if kv)


diff_only_empty_truststore = True
for i, name in enumerate(CASES):
    b, n = keys(lines[2 * i]), keys(lines[2 * i + 1])
    d = sorted(k for k in set(b) | set(n) if b.get(k) != n.get(k))
    print(hide(f'{name}: before {lines[2 * i].split(" ", 1)[1]}'))
    print(hide(f'{name}: now    {lines[2 * i + 1].split(" ", 1)[1]}'))
    print(f'{name}: {"same keys" if not d else "differs in " + ", ".join(f"{k} (before {b.get(k)!r}, now {n.get(k)!r})" for k in d)}')
    # the one difference allowed: no ssl_truststore before, an empty one now (OracleMain reads both as "": trimmed
    # getProperty("ssl_truststore", ""))
    diff_only_empty_truststore &= d in ([], ['ssl_truststore']) and (not d or (b.get('ssl_truststore') is None
                                                                               and n['ssl_truststore'] == ''))
print('M2 CONFIG EQUIV ' + ('OK' if diff_only_empty_truststore else 'FAILED'))
sys.exit(0 if diff_only_empty_truststore else 1)
