"""Copy the outputs of rehearsal 11 into this folder with local paths and lab passwords replaced.

Run from the repository root: python experiments/vslice/evidence/pilot-kit-notices-20261118/scripts/collect.py <scratch>
<scratch> holds offline-scan.txt, check.txt, builder-cases.txt and package.log written during the work.
"""
import glob, json, os, re, sys, zipfile

REPO = os.getcwd()
E = os.path.join(REPO, 'experiments', 'vslice', 'evidence', 'pilot-kit-notices-20261118')
W = r'D:\vs\pilot notices'
Z = r'D:\vs\pilot kit dist\verdandi-0.1.0-pilot.6ffd767-windows-amd64.zip'
SRC = r'D:\vs\notice sources'
scratch = sys.argv[1]
SUBS = [(W, '<work>'), (r'D:\vs\pilot kit dist', '<dist>'), (SRC, '<sources>'), (r'D:\vs\pilot own license', '<prev-work>'),
        (r'D:\vs\pilot rehearsal 10', '<rehearsal10>'), (r'D:\vs\notice try', '<try>'), (REPO, '<repo>'), (os.path.expanduser('~'), '<home>')]


def red(t):
    for a, b in SUBS:
        for f in (a.replace('\\', '\\\\'), a, a.replace('\\', '/')):
            t = t.replace(f, b)
    return re.sub(r'(postgres(?:ql)?://[^:/@\s"]+:)[^@\s"]+@', r'\1<lab-fixture>@', t)


def put(rel, text):
    p = os.path.join(E, *rel.split('/'))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, 'w', encoding='utf-8', newline='\n').write(red(text.replace('\r\n', '\n').lstrip('\ufeff')))


rd = lambda p: open(p, encoding='utf-8-sig', errors='replace').read()
put('runs/pg/procedure.log', rd(os.path.join(W, 'pg', 'procedure.log')))
put('runs/pg/pilot.json', rd(os.path.join(W, 'pg', 'pilot.json')))
put('runs/pg/secrets.redacted.json', rd(os.path.join(W, 'pg', 'secrets.json')))
put('runs/pg/sink-marker.txt', rd(os.path.join(W, 'pg', 'sink-marker.txt')))
for f in sorted(glob.glob(os.path.join(W, 'pg', 'state', 'logs', '*.log'))):
    put('runs/pg/state/logs/' + os.path.basename(f), rd(f))
put('observations/fetch.tsv', rd(os.path.join(SRC, '_fetch.tsv')))
for n in ('offline-scan.txt', 'check.txt', 'builder-cases.txt', 'package.log'):
    put('observations/' + n, rd(os.path.join(scratch, n)))
z = zipfile.ZipFile(Z)
top = z.namelist()[0].split('/')[0]
put('observations/kit-THIRD-PARTY.txt', z.read(top + '/THIRD-PARTY.txt').decode('utf-8'))
put('observations/kit-MANIFEST.json', z.read(top + '/MANIFEST.json').decode('utf-8'))
lib = sorted(n.split('/')[-1] for n in z.namelist() if re.match(re.escape(top) + r'/collector/lib/[^/]+\.jar$', n))
put('observations/kit-collector-lib.txt', '\n'.join(lib) + '\n')
private = re.compile('|'.join([re.escape(os.path.basename(os.path.expanduser('~'))), 'DESK' + 'TOP-', 'verdandi-cdc-' + 'only']))
leak = [os.path.join(d, f) for d, _, fs in os.walk(E) for f in fs
        if private.search(open(os.path.join(d, f), encoding='utf-8', errors='replace').read())]
print('written; files with private strings:', leak)
