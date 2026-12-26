"""preflight.java_properties() against java.util.Properties.load on the same bytes: each case is written to a file in a
temporary directory, read by scripts/PropsProbe.java (java single-file launcher) and by preflight.read_config() (the file
read of collector_build, then java_properties(); a preflight.py without it: java_properties() on the text), and both
results are printed in the same form (keys sorted, characters outside printable ASCII as \\uXXXX, a malformed escape as
IllegalArgumentException / ValueError), the named cases and FUZZ (default 2000) random ones of a fixed seed. Exit 1 on
any difference.

With a preflight.py that has rebase_truststore (the copy a harness writes into its out-dir), FUZZ/10 more random
cases of ssl_truststore lines (seed 20261117) and the committed mes-oracle.properties and mes-mssql.properties are
added, and every case is also rebased and the copy read by Java: it must give the original keys, with ssl_truststore
resolved against the original's directory (src/intake-pg for the committed ones, whose trust store file must also be
readable); the copy is first edited as the harnesses edit it (columns= lines removed). The copy collector-supervise
writes from each rebased copy (src/schema_check.go intakeConfig, as supervise() here) is read by Java as well and must
name the same trust store (external review, round 7). Paths in the output are replaced by <repo> / <tmp>.

With --preflight FILE the java_properties() of another preflight.py is compared (for example one taken from an earlier
commit with `git show`); it is imported from FILE's own directory, so hostrun.py must be next to it.

python experiments/vslice/evidence/preflight-collector-build-20261116/scripts/props-compat.py [FUZZ] [--preflight FILE]
"""
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.stdout.reconfigure(encoding='utf-8', newline='\n')
args = sys.argv[1:]
if '--preflight' in args:
    i = args.index('--preflight')
    src = Path(args[i + 1]).resolve()
    del args[i:i + 2]
    sys.path.insert(0, str(src.parent))
    spec = importlib.util.spec_from_file_location('preflight', src)
    pf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pf)
else:
    sys.path.insert(0, str(HERE.parents[2]))  # experiments/vslice
    import preflight as pf  # noqa: E402
sys.argv[1:] = args
CASES = {
    'plain': 'a=1\nb : 2\nc 3\n',
    'last-wins': 'ssl_truststore=x.p12\nssl_truststore=y.p12\n',
    'comments': '# c\n! c\n  # c\nk=v\n',
    'continuation-odd': 'k=a\\\n   b\n',
    'continuation-even': 'k=a\\\\\nb=2\n',
    'continuation-comment-looking': 'k=a\\\n# not a comment\n',
    'empty-continuation-then-comment': '\\\n# ignored \\\nssl_truststore=missing.p12\n',
    'whitespace-continuation-then-comment': '   \\\n  # c\nssl_truststore=m.p12\n',
    'whitespace-only-lines': '   \n\t\nk=v\n',
    'trailing-backslash-eof': 'k=v\\',
    'form-feed-not-line-end': 'ssl_truststore=missing.p12\fssl_truststore=\n',
    'cr-and-crlf': 'a=1\rb=2\r\nc=3\n',
    'escapes': 'k\\ ey=v\\u0041\\t\\x\n',
    'malformed-u': 'other=\\uZZZZ\n',
    'short-u': 'other=\\u12\n',
    'em-space-value': 'ssl_truststore=\u2003\n',
    'key-only': 'ssl_truststore\n',
    'separator-only': 'ssl_truststore=\n',
    # an empty logical line at the end of the text after a continuation (found by the random cases)
    'eof-after-bs-lf': '\\\n',
    'eof-after-bs-cr': '\\\r',
    'eof-after-bs-crlf': '\\\r\n',
    'eof-after-bs-lf-spaces': '\\\n  ',
    'eof-after-bs-cr-cr': '\\\r\r',
    'eof-bs': '\\',
    'value-then-eof-after-bs-lf': 'a=1\n\\\n',
    # a character above U+FFFF, as such and as an escaped UTF-16 surrogate pair (external review of PR #75, round 6)
    'supplementary-value': 'ssl_truststore=trust\U0001F600.p12\n',
    'escaped-surrogate-pair': 'k=\\ud83d\\ude00\n',
    # lines collector-supervise's intakeConfig removes hide an ssl_truststore line (external review of PR #75, round 7)
    'supervise-continued-lines': ('tables=VERDANDIMES.LOT\nssl_mode=disabled\nssl_truststore=\ncolumns : \\\n'
                                  'ssl_mode=verify_identity\napproval_version : \\\nssl_truststore=other.p12\n'),
}
# Random cases over the characters that matter to Properties.load (fixed seed, so the run is repeatable)
import random  # noqa: E402
rng = random.Random(20261116)
ALPHABET = ['a', 'b', '=', ':', ' ', '\t', '\f', '\\', '#', '!', '\n', '\r', 'u', '0', 'F', '\u2003']
FUZZ = int(sys.argv[1]) if len(sys.argv) > 1 else 2000
for i in range(FUZZ):
    CASES[f'random-{i:04d}'] = ''.join(rng.choice(ALPHABET) for _ in range(rng.randint(0, 24)))
REBASE = hasattr(pf, 'rebase_truststore')
if REBASE:
    # ssl_truststore lines in random spellings and surroundings (own seed, so the cases above stay as they were), and the
    # committed Oracle and SQL Server configurations: each is also rebased (preflight.rebase_truststore, as the harnesses
    # copy a configuration into their out-dir) and the copy read by Java must give the original keys with the trust
    # store of the original resolved against the original's directory; the copy is first edited as the harnesses edit
    # it (their columns= lines removed), so a value continued onto such a line is covered (external review, round 6)
    trng = random.Random(20261117)
    SEPS = ['=', ' = ', ':', ' ', '\t', ' :', '=  ', '\\\n  =']
    for i in range(FUZZ // 10):
        def part():
            return ''.join(trng.choice(ALPHABET) for _ in range(trng.randint(0, 12)))
        CASES[f'truststore-{i:04d}'] = (part() + trng.choice(['', '\n', '\r\n', '  ']) + 'ssl_truststore' + trng.choice(SEPS)
                                        + trng.choice(['x.p12', '../t/x.p12', ' x.p12 ', 'a\\\n b.p12', ' ', '',
                                                     'a\\\ncolumns=.p12', 't\U0001F600.p12'])
                                        + trng.choice(['', '\ncolumns=c', '\ncolumns=c\\', '\ncolumns : \\\nssl_truststore=o.p12',
                                                       '\napproval_version \\\nssl_truststore=o.p12']) + part())
    INTAKE = HERE.parents[4] / 'src' / 'intake-pg'
    for cfg in ('mes-oracle.properties', 'mes-mssql.properties'):
        CASES[f'committed-{cfg}'] = (INTAKE / cfg).read_bytes().decode('utf-8')


def show(d):
    out = []
    for k in sorted(d):
        def esc(s):  # in UTF-16 units, as PropsProbe prints Java's strings
            b = s.encode('utf-16-le', 'surrogatepass')
            return ''.join(chr(u) if 0x20 <= u <= 0x7e else f'\\u{u:04x}'
                           for u in (int.from_bytes(b[i:i + 2], 'little') for i in range(0, len(b), 2)))
        out.append(f'{esc(k)}={esc(d[k])};')
    return ''.join(out)


def supervise(text):
    """src/schema_check.go intakeConfig on a copy: every line matching columnsLine removed (Go's \\s is [\\t\\n\\f\\r ]),
    each kept line's trailing CRs dropped, the approved version and columns appended."""
    line = '^[\\t\\n\\f\\r ]*(columns|approval_version)[\\t\\n\\f\\r ]*[=:\\t\\n\\f\\r ]'  # columnsLine
    kept = [ln.rstrip('\r') + '\n' for ln in text.rstrip('\r\n').split('\n') if not re.match(line, ln)]
    return ''.join(kept) + '# Approval version 1 (schema-intake-config)\napproval_version=1\ncolumns=VERDANDIMES.LOT.ID\n'


tmp = Path(tempfile.mkdtemp())
files, expect, readable, trust = [], {}, {}, {}
for name, text in CASES.items():
    p = tmp / name
    p.write_bytes(text.encode('utf-8'))
    files.append(str(p))
    if not REBASE:
        continue
    try:
        original = INTAKE / name[len('committed-'):] if name.startswith('committed-') else p
        edited = re.sub(r'(?m)^columns=.*\n?', '', text)  # as the harnesses edit the copy
        v = pf.jtrim(pf.read_config(original).get('ssl_truststore', ''))
        d = pf.java_properties(edited)
        rebased = pf.rebase_truststore(edited, original)
    except ValueError:  # a malformed escape: the harness stops before the collector starts
        continue
    # the trust store of the original, or none (an empty value: the copy must not name one the original does not name)
    d['ssl_truststore'] = Path(os.path.normpath(original.absolute().parent / v)).as_posix() if v else ''
    if v and name.startswith('committed-'):
        readable[name] = Path(d['ssl_truststore']).is_file()
    expect[name] = show(d)
    (tmp / (name + '.rebased')).write_bytes(rebased.encode('utf-8'))
    files.append(str(tmp / (name + '.rebased')))
    # ... and the copy collector-supervise writes from it (intakeConfig) must still name that trust store
    supervised = supervise(rebased)
    trust[name] = d['ssl_truststore']
    (tmp / (name + '.supervised')).write_bytes(supervised.encode('utf-8'))
    files.append(str(tmp / (name + '.supervised')))
(tmp / 'LIST').write_text(''.join(f + chr(10) for f in files), encoding='utf-8')
r = subprocess.run(['java', str(HERE / 'PropsProbe.java'), '@' + str(tmp / 'LIST')], capture_output=True, text=True,
                   encoding='utf-8')
if r.returncode:
    print(r.stderr)
    sys.exit(2)
java = dict(line.split(' ', 1) if ' ' in line else (line, '') for line in r.stdout.splitlines())
bad = 0
for name, text in CASES.items():
    try:  # through the file, as collector_build reads it (read_config; older preflight.py: java_properties on the text)
        py = show(pf.read_config(tmp / name) if hasattr(pf, 'read_config') else pf.java_properties(text))
    except ValueError:  # also UnicodeDecodeError (no case here is not UTF-8)
        py = 'IllegalArgumentException'
    ok = py == java[name]
    bad += not ok
    if not ok or not name.startswith(('random-', 'truststore-')):
        print(f'{"same" if ok else "DIFF"} {name}: java={java[name]} python={py}')
print(f'{len(CASES)} cases ({FUZZ} random, seed 20261116' + (f'; {FUZZ // 10} truststore, seed 20261117)' if REBASE else ')'))
print('PROPS COMPAT ' + ('OK' if not bad else f'FAILED ({bad})'))
rbad = sum(not v for v in readable.values())
REPO, TMP = HERE.parents[4].as_posix(), Path(tempfile.gettempdir()).resolve().as_posix()


def hide(line):  # no local path in the committed output
    return line.replace(REPO, '<repo>').replace(TMP, '<tmp>')


for name, want in expect.items():
    got = java[name + '.rebased']
    ok = got == want
    rbad += not ok
    if not ok or name.startswith('committed-'):
        print(hide(f'{"same" if ok else "DIFF"} rebased {name}: java={got} expected={want}'
                   + (f' (trust store file readable: {readable[name]})' if name in readable else '')))
sbad = 0
for name, want in trust.items():
    got = java[name + '.supervised']
    try:
        py = pf.java_properties(supervise((tmp / (name + '.rebased')).read_bytes().decode('utf-8')))
        ok = got == show(py) and py.get('ssl_truststore') == want
    except ValueError:  # a malformed escape brought into a value: the collector does not start (no trust store read)
        ok = got == 'IllegalArgumentException'
        print(f'{"same" if ok else "DIFF"} supervised {name}: malformed escape, java={got}')
    sbad += not ok
    if not ok or name.startswith('committed-') or name == 'supervise-continued-lines':
        print(hide(f'{"same" if ok else "DIFF"} supervised {name}: java={got} trust store expected={want!r}'))
rbad += sbad
if REBASE:
    print(f'{len(trust)} intakeConfig copies of them read by Java ({sbad} not naming the checked trust store; '
          f'{sum(bool(re.search(r"(?m)^[ ]*(columns|approval_version)[ ]*[ :]", CASES[n])) for n in trust)} with a '
          f'columns or approval_version line spelled with a space or colon)')
    print(f'{len(expect)} rebased copies read by Java ({sum(bool(v) for v in trust.values())} with a trust store; '
          f'{sum("columns=" in CASES[n] for n in expect)} with a columns= line the harness edit removes, '
          f'{sum(chr(0x1F600) in CASES[n] for n in expect)} with a character above U+FFFF)')
    print('REBASE COMPAT ' + ('OK' if not rbad else f'FAILED ({rbad})'))
sys.exit(1 if bad or rbad else 0)
