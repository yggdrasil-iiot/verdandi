"""Copy rehearsal 10 outputs into this evidence folder with local paths and lab passwords replaced.

python collect.py <repository root>
"""
import hashlib, json, os, re, socket, sys

REPO = sys.argv[1]
R10 = r'D:\vs\pilot rehearsal 10'
KIT = 'verdandi-0.1.0-pilot.6ce0fb6-windows-amd64'
DST = os.path.join(REPO, 'experiments', 'vslice', 'evidence', 'pilot-kit-mysql-driver-20261117')
HOME = os.path.expanduser('~')

def redact(t):
    for a, b in [(R10, '<rehearsal10>'), (r'D:\vs\pilot kit dist', '<dist>'), (r'D:\vs\pilot rehearsal 4', '<rehearsal4>'),
                 (HOME, '<home>'), (REPO, '<repo>')]:
        # JSON logs escape the backslash; then the plain Windows form; then the forward-slash form.
        for form in (a.replace('\\', '\\\\'), a, a.replace('\\', '/')):
            t = t.replace(form, b)
    t = t.replace(os.environ.get('USERNAME', '<user>'), '<user>').replace(socket.gethostname(), '<host>')
    return t

def put(rel, text):
    p = os.path.join(DST, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    text = text.replace('\r\n', '\n').lstrip('\ufeff')
    with open(p, 'w', encoding='utf-8', newline='\n') as f:
        f.write(redact(text))

def read(p):
    with open(p, encoding='utf-8-sig', errors='replace') as f:
        return f.read()

for e in ('mysql', 'pg'):
    put(f'runs/{e}/procedure.log', read(os.path.join(R10, e, 'procedure.log')))
    put(f'runs/{e}/pilot.json', read(os.path.join(R10, e, 'pilot.json')))
    s = json.loads(read(os.path.join(R10, e, 'secrets.json')))
    def mask(d):
        d = re.sub(r'^([a-z]+://[^:/@]+):[^@]+@', r'\1:<lab-fixture>@', d)
        return re.sub(r'^([^:/@]+):[^@]+@tcp\(', r'\1:<lab-fixture>@tcp(', d)
    s = {k: ([mask(x) for x in v] if isinstance(v, list) else mask(v)) for k, v in s.items()}
    put(f'runs/{e}/secrets.redacted.json', json.dumps(s, indent=2) + '\n')
put('runs/mysql/sink-marker.txt', read(os.path.join(R10, 'mysql', 'sink-marker.txt')))
for f in os.listdir(os.path.join(R10, 'mysql', 'state', 'logs')):
    p = os.path.join(R10, 'mysql', 'state', 'logs', f)
    if os.path.isfile(p):
        put(f'runs/mysql/state/logs/{f}', read(p))
put('observations/package.log', read(os.path.join(R10, 'package.log')))
k = os.path.join(R10, KIT)
put('observations/kit-MANIFEST.json', read(os.path.join(k, 'MANIFEST.json')))
put('observations/kit-THIRD-PARTY.txt', read(os.path.join(k, 'THIRD-PARTY.txt')))
put('observations/kit-site-drivers.json', read(os.path.join(k, 'collector', 'site-drivers.json')))
put('observations/kit-drivers-README.txt', read(os.path.join(k, 'collector', 'drivers', 'README.txt')))

m2 = os.path.join(HOME, '.m2', 'repository', 'com', 'mysql', 'mysql-connector-j')
lines = []
for v in ('26.10.0', '9.1.0'):
    jar = os.path.join(m2, v, f'mysql-connector-j-{v}.jar')
    b = open(jar, 'rb').read()
    lines.append(f'{os.path.basename(jar)} sha256 {hashlib.sha256(b).hexdigest()} sha1 {hashlib.sha1(b).hexdigest()}')
    sha1f = jar + '.sha1'
    if os.path.exists(sha1f):
        lines.append(f'  .sha1 file from the repository: {open(sha1f).read().strip()[:40]}')
    rr = os.path.join(m2, v, '_remote.repositories')
    if os.path.exists(rr):
        lines.append('  _remote.repositories: ' + '; '.join(l.strip() for l in open(rr) if l.strip() and not l.startswith('#')))
put('observations/driver-files.txt', '\n'.join(lines) + '\n')
print('done', DST)
