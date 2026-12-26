"""Normalize the bundle (LF, local paths replaced by <repo> and <home>) and write MANIFEST.json.

python experiments/protect/evidence/protect-oracle-restart-scn-20261115/scripts/bundle.py
"""
import getpass, hashlib, json, re, socket
from pathlib import Path

B = Path(__file__).resolve().parents[1]
REPO = B.parents[3]
HOME = Path.home()


def scrub(t):
    for p in (str(REPO), str(REPO).replace('\\', '\\\\'), REPO.as_posix()):
        t = t.replace(p, '<repo>')
    for p in (str(HOME), str(HOME).replace('\\', '\\\\'), HOME.as_posix()):
        t = re.sub(re.escape(p), '<home>', t, flags=re.I)
    t = re.sub(r'S-1-5-21-[0-9-]+', '<sid>', t)
    t = re.sub(re.escape(socket.gethostname()), '<host>', t, flags=re.I)
    t = re.sub(r'<host>/' + re.escape(getpass.getuser()) + r'\b', '<host>/<user>', t, flags=re.I)
    return t.replace('\r\n', '\n')


files = []
for f in sorted(B.rglob('*')):
    if not f.is_file() or f.name == 'MANIFEST.json':
        continue
    rel = f.relative_to(B).as_posix()
    if rel.startswith('observations/'):
        f.write_bytes(scrub(f.read_bytes().decode('utf-8', errors='replace')).encode('utf-8'))
    data = f.read_bytes()
    files.append({'path': rel, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
(B / 'MANIFEST.json').write_text(json.dumps({
    'bundle': B.relative_to(REPO).as_posix(),
    'line_endings': 'LF',
    'paths': 'local user paths in observations/ replaced by <repo>, <home>; host, user and SID by <host>/<user>, <sid>',
    'files': files}, indent=1) + '\n', encoding='utf-8', newline='\n')
print(f'{len(files)} files')
