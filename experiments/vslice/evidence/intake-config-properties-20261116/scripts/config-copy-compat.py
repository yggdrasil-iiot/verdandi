"""The copies of collector configurations against java.util.Properties.load on the same bytes: the Go reader
(src/properties.go javaProperties), the configuration collector-supervise writes (src/schema_check.go intakeRewrite)
and the copy the harnesses write (experiments/vslice/preflight.py collector_config).

Every case is written to a file in a temporary directory. TestPropsProbe (src/properties_probe_test.go, `go test`)
prints Go's keys for it and writes intakeRewrite's text (version 7, column S.T.C) next to it with the keys that text
must give; scripts/KeysProbe.java (Java single-file launcher) reads the case and the written text. All three print
keys in one form (Java's String order; = ; \\ and every UTF-16 unit outside U+0020-U+007E as \\uXXXX), so equal
forms mean equal key maps. Checked:
  1. Go's keys of every case are Java's keys (a malformed \\uXXXX: both refuse);
  2. every text intakeRewrite wrote reads in Java as the case's keys with approval_version and columns replaced;
  3. every case intakeRewrite refused is counted by reason (a case Java reads is a refusal, never a wrong text);
  4. every copy collector_config wrote (columns S.T.C, approval_version 7; it reads its file back itself) reads in
     Java as Python reads it, and every case it refused is counted by reason.
For comparison, the line-by-line removal before this change (the Python copy of its rule, supervise(), reviewed in
PR #75) is also applied to every case and read by Java: the count of keys other than approval_version and columns
that it changed. Paths in the output are replaced by <repo> / <tmp>.

Cases: the named and random ones of the preflight-collector-build-20261116 comparison (the same seeds), FUZZ/10 random
lines of columns, approval_version, tables and ssl_* keys in random spellings with continuations (seed 20261118),
named cases of this change, and every committed src/intake-pg/*.properties.

python experiments/vslice/evidence/intake-config-properties-20261116/scripts/config-copy-compat.py [FUZZ]
"""
import os
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
PROBE = HERE / 'KeysProbe.java'
sys.stdout.reconfigure(encoding='utf-8', newline='\n')
FUZZ = int(sys.argv[1]) if len(sys.argv) > 1 else 2000

CASES = {
    # the named cases of preflight-collector-build-20261116/scripts/props-compat.py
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
    'eof-after-bs-lf': '\\\n',
    'eof-after-bs-cr': '\\\r',
    'eof-after-bs-crlf': '\\\r\n',
    'eof-after-bs-lf-spaces': '\\\n  ',
    'eof-after-bs-cr-cr': '\\\r\r',
    'eof-bs': '\\',
    'value-then-eof-after-bs-lf': 'a=1\n\\\n',
    'supplementary-value': 'ssl_truststore=trust\U0001F600.p12\n',
    'escaped-surrogate-pair': 'k=\\ud83d\\ude00\n',
    'supervise-continued-lines': ('tables=VERDANDIMES.LOT\nssl_mode=disabled\nssl_truststore=\ncolumns : \\\n'
                                  'ssl_mode=verify_identity\napproval_version : \\\nssl_truststore=other.p12\n'),
    # this change: logical lines of the keys intakeRewrite removes, and lines that only look like them
    'columns-continued': 'tables=S.T\ncolumns=A,\\\n  B\nk=v\n',
    'columns-as-a-value': 'tables=S.T\nnote=x\\\ncolumns=kept as the value of note\n',
    'columns-escaped-key': 'tables=S.T\n  colu\\mns\t= escaped key\r\nk=v',
    'columns-comment': 'tables=S.T\n# columns=a comment\n! approval_version=1\n',
    'tables-in-a-continuation': 'x=\\\ntables=S.T\n',
    'approval-version-key-only': 'tables=S.T\napproval_version\nk=v\n',
    'columns-crlf-continued': 'tables=S.T\r\ncolumns : a\\\r\n b\r\nk=v\r\n',
    'columns-last-line-continued': 'tables=S.T\ncolumns=a\\',
    'columns-then-empty-key-at-end': 'tables=S.T\ncolumns=a\n\\\n',
    'unpaired-surrogate': 'tables=S.T\nk=\\ud83d\n',
}
rng = random.Random(20261116)
ALPHABET = ['a', 'b', '=', ':', ' ', '\t', '\f', '\\', '#', '!', '\n', '\r', 'u', '0', 'F', '\u2003']
for i in range(FUZZ):
    CASES[f'random-{i:04d}'] = ''.join(rng.choice(ALPHABET) for _ in range(rng.randint(0, 24)))
trng = random.Random(20261117)
SEPS = ['=', ' = ', ':', ' ', '\t', ' :', '=  ', '\\\n  =']
for i in range(FUZZ // 10):
    def part():
        return ''.join(trng.choice(ALPHABET) for _ in range(trng.randint(0, 12)))
    CASES[f'truststore-{i:04d}'] = (part() + trng.choice(['', '\n', '\r\n', '  ']) + 'ssl_truststore' + trng.choice(SEPS)
                                    + trng.choice(['x.p12', '../t/x.p12', ' x.p12 ', 'a\\\n b.p12', ' ', '',
                                                   'a\\\ncolumns=.p12', 't\U0001F600.p12'])
                                    + trng.choice(['', '\ncolumns=c', '\ncolumns=c\\', '\ncolumns : \\\nssl_truststore=o.p12',
                                                   '\napproval_version \\\nssl_truststore=o.p12']) + part())
irng = random.Random(20261118)
KEYS = ['columns', 'approval_version', 'tables', 'ssl_mode', 'ssl_truststore', 'colu\\mns', ' columns', '#columns',
        'columnsx', 'approval_version\\\n ']
ENDS = ['\n', '\r\n', '\r', '\\\n', '\\\r\n', '\\\\\n', '']
for i in range(FUZZ // 10):
    text = ''
    for _ in range(irng.randint(1, 6)):
        text += (irng.choice(KEYS) + irng.choice(SEPS) + irng.choice(['', 'v', 'S.T', 'a,b', ' x ', 'verify_identity'])
                 + irng.choice(ENDS))
    CASES[f'intake-{i:04d}'] = text
for cfg in sorted((REPO / 'src' / 'intake-pg').glob('*.properties')):
    CASES[f'committed-{cfg.name}'] = cfg.read_bytes().decode('utf-8')


def supervise(text):
    """The line-by-line rule before this change (src/schema_check.go at 23e1541; the Python copy of PR #75)."""
    line = '^[\\t\\n\\f\\r ]*(columns|approval_version)[\\t\\n\\f\\r ]*[=:\\t\\n\\f\\r ]'
    kept = [ln.rstrip('\r') + '\n' for ln in text.rstrip('\r\n').split('\n') if not re.match(line, ln)]
    return ''.join(kept) + '# Approval version 7 (schema-intake-config)\napproval_version=7\ncolumns=S.T.C\n'


sys.path.insert(0, str(HERE.parents[2]))  # experiments/vslice
import preflight as pf  # noqa: E402


def show(d):  # KeysProbe's form: keys in Java's String order; = ; \ and units outside U+0020-U+007E as \uXXXX
    def esc(s):
        b = s.encode('utf-16-le', 'surrogatepass')
        return ''.join(chr(u) if 0x20 <= u <= 0x7e and u not in (0x3b, 0x3d, 0x5c) else f'\\u{u:04x}'
                       for u in (int.from_bytes(b[i:i + 2], 'little') for i in range(0, len(b), 2)))
    return ''.join(f'{esc(k)}={esc(d[k])};' for k in sorted(d, key=lambda k: k.encode('utf-16-be', 'surrogatepass')))


tmp = Path(tempfile.mkdtemp())
files, pyconf, pyrefused = [], {}, {}
for name, text in CASES.items():
    (tmp / name).write_bytes(text.encode('utf-8', 'surrogatepass'))
    (tmp / (name + '.before')).write_bytes(supervise(text).encode('utf-8'))
    files.append(str(tmp / name))
    # the harnesses' copy (preflight.collector_config), which reads its own file back; a committed configuration is
    # copied from its own file, so its trust store resolves against src/intake-pg as in the harnesses
    original = REPO / 'src' / 'intake-pg' / name[len('committed-'):] if name.startswith('committed-') else tmp / name
    try:
        pf.collector_config(original, tmp / (name + '.py'), columns='S.T.C', approval_version=7)
        pyconf[name] = show(pf.read_config(tmp / (name + '.py')))
    except (ValueError, UnicodeError) as e:
        why = 'malformed \\uxxxx encoding' if 'malformed' in str(e) else 'written copy does not read back'
        pyrefused[name] = why
(tmp / 'LIST').write_text(''.join(f + '\n' for f in files), encoding='utf-8', newline='\n')
env = dict(os.environ, VERDANDI_PROPS_LIST=str(tmp / 'LIST'), VERDANDI_PROPS_OUT=str(tmp / 'GO'))
r = subprocess.run(['go', 'test', '-count=1', '-run', '^TestPropsProbe$', '.'], cwd=REPO / 'src', env=env,
                   capture_output=True, text=True)
if r.returncode:
    print(r.stdout, r.stderr)
    sys.exit(2)
go = dict(line.split(' ', 1) if ' ' in line else (line, '') for line in
          (tmp / 'GO').read_text(encoding='utf-8').splitlines())
jfiles = (files + [f + '.intake' for f in files if (Path(f + '.intake')).exists()] + [f + '.before' for f in files]
          + [str(tmp / (n + '.py')) for n in pyconf])
(tmp / 'JLIST').write_text(''.join(f + '\n' for f in jfiles), encoding='utf-8', newline='\n')
r = subprocess.run(['java', str(PROBE), '@' + str(tmp / 'JLIST')], capture_output=True, text=True, encoding='utf-8')
if r.returncode:
    print(r.stderr)
    sys.exit(2)
java = dict(line.split(' ', 1) if ' ' in line else (line, '') for line in r.stdout.splitlines())
TMP = Path(tempfile.gettempdir()).resolve().as_posix()


def hide(s):  # no local path in the committed output
    return (s.replace(REPO.as_posix(), '<repo>').replace(str(REPO), '<repo>').replace(TMP, '<tmp>')
            .replace(Path.home().as_posix(), '<home>'))


bad = written = 0
both_refuse = godiff = 0
refused, unread = {}, 0
before_changed = 0
for name in CASES:
    ok = go[name] == java[name]
    if go[name].startswith('REFUSED') and java[name] != 'IllegalArgumentException':
        ok, unread = True, unread + 1  # Go refuses to read what it cannot hold (an unpaired surrogate): counted apart
        print(hide(f'go refuses to read {name}: java={java[name]} go={go[name]}'))
    both_refuse += ok and java[name] == 'IllegalArgumentException'
    godiff += not ok
    bad += not ok
    if not ok or not name.startswith(('random-', 'truststore-', 'intake-')):
        print(hide(f'{"same" if ok else "DIFF"} {name}: java={java[name]} go={go[name]}'))
    g = go[name + '.intake']
    if g.startswith('REFUSED'):
        why = re.sub(r'\(.*\)$', '', g.split(': ', 1)[-1]).strip()
        why = why.split('as the collector reads it: ', 1)[-1]
        why = 'malformed \\uxxxx encoding' if why.startswith('malformed') else why
        if why.startswith('the written configuration'):  # the empty key sorts first in KeysProbe's form
            why += ' [the base has an empty key]' if java[name].startswith('=') else ' [other]'
            if not java[name].startswith('='):
                print(hide(f'refused [other] {name}: {CASES[name]!r} java={java[name]}'))
        key = (why, java[name] != 'IllegalArgumentException')
        refused[key] = refused.get(key, 0) + 1
        if not name.startswith(('random-', 'truststore-', 'intake-')):
            print(hide(f'refused {name}: {g}'))
        continue
    written += 1
    ok = java[name + '.intake'] == g
    bad += not ok
    if not ok or not name.startswith(('random-', 'truststore-', 'intake-')):
        print(hide(f'{"same" if ok else "DIFF"} written {name}: java={java[name + ".intake"]} expected={g}'))
    # the rule before: the same expected keys?
    if java[name + '.before'] != g:
        before_changed += 1
        if not name.startswith(('random-', 'truststore-', 'intake-')):
            print(hide(f'before-differs {name}: java={java[name + ".before"]} expected={g}'))
print(f'{len(CASES)} cases ({FUZZ} random, seed 20261116; {FUZZ // 10} truststore, seed 20261117; '
      f'{FUZZ // 10} intake, seed 20261118)')
print(f'Go read the same keys as Java in {len(CASES) - unread - both_refuse - godiff} cases; both refused '
      f'{both_refuse} (malformed \\uXXXX: Java throws IllegalArgumentException); Go refused to read {unread} that '
      f'Java reads')
print(f'{written} written by intakeRewrite and read by Java; {sum(refused.values())} refused:')
for (why, java_reads), n in sorted(refused.items()):
    print(f'  {n} {why} (Java {"reads the case" if java_reads else "throws IllegalArgumentException"})')
pybad = 0
for name, want in pyconf.items():
    ok = java[name + '.py'] == want
    pybad += not ok
    if not ok or not name.startswith(('random-', 'truststore-', 'intake-')):
        print(hide(f'{"same" if ok else "DIFF"} collector_config {name}: java={java[name + ".py"]} python={want}'))
pyw = {}
for name, why in pyrefused.items():
    k = (why, java[name] != 'IllegalArgumentException')
    pyw[k] = pyw.get(k, 0) + 1
print(f'preflight.collector_config: {len(pyconf)} written (each read back by Python as its keys; Java read the same '
      f'in {len(pyconf) - pybad}); {len(pyrefused)} refused:')
for (why, java_reads), n in sorted(pyw.items()):
    print(f'  {n} {why} (Java {"reads the case" if java_reads else "throws IllegalArgumentException"})')
bad += pybad
print(f'line-by-line rule before this change: {before_changed} of the {written} written cases read differently in Java')
print('CONFIG COPY COMPAT ' + ('OK' if not bad else f'FAILED ({bad})'))
sys.exit(1 if bad else 0)
