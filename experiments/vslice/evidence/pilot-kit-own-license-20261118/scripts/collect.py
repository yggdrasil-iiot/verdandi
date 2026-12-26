import hashlib, os, shutil, zipfile
REPO = os.getcwd()
E = os.path.join(REPO, 'experiments', 'vslice', 'evidence', 'pilot-kit-own-license-20261118')
W = r'D:\vs\pilot own license'
Z = r'D:\vs\pilot kit dist\verdandi-0.1.0-pilot.2fe3643-windows-amd64.zip'
def red(t):
    for a, b in [(W, '<work>'), (r'D:\vs\pilot kit dist', '<dist>'), (r'D:\vs\pilot rehearsal 10', '<rehearsal10>')]:
        for f in (a.replace('\\', '\\\\'), a, a.replace('\\', '/')):
            t = t.replace(f, b)
    return t
def put(rel, text):
    p = os.path.join(E, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, 'w', encoding='utf-8', newline='\n').write(red(text.replace('\r\n', '\n').lstrip('\ufeff')))
rd = lambda p: open(p, encoding='utf-8-sig', errors='replace').read()
put('observations/package.log', rd(os.path.join(W, 'package.log')))
put('runs/pg/procedure.log', rd(os.path.join(W, 'pg', 'procedure.log')))
put('runs/pg/pilot.json', rd(os.path.join(W, 'pg', 'pilot.json')))
z = zipfile.ZipFile(Z); top = z.namelist()[0].split('/')[0]
put('observations/kit-MANIFEST.json', z.read(top + '/MANIFEST.json').decode('utf-8'))
lic = z.read(top + '/LICENSE.txt'); src = open(os.path.join(REPO, 'pilot', 'LICENSE-PILOT.txt'), 'rb').read()
h = lambda b: hashlib.sha256(b).hexdigest()
lines = [f'kit {os.path.basename(Z)} sha256 {h(open(Z, "rb").read())}, {len(z.namelist())} entries',
         f'LICENSE.txt in the kit: {h(lic)} {len(lic)} bytes',
         f'pilot/LICENSE-PILOT.txt in the repository: {h(src)} {len(src)} bytes',
         'equal' if lic == src else 'DIFFERENT',
         'top-level entries: ' + ', '.join(sorted({n[len(top) + 1:].split('/')[0] for n in z.namelist()}))]
put('observations/license-check.txt', '\n'.join(lines) + '\n')
print('\n'.join(lines))
