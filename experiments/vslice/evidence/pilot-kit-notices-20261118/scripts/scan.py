import glob, os, re, subprocess, zipfile, collections
K = r'D:\vs\pilot own license\verdandi-0.1.0-pilot.2fe3643-windows-amd64'
M2 = os.path.expanduser(r'~\.m2\repository')
GM = subprocess.run(['go', 'env', 'GOMODCACHE'], capture_output=True, text=True).stdout.strip()
pat = re.compile(r'(licen[cs]e|notice|copying|copyright|about\.html)', re.I)
jars = sorted(glob.glob(os.path.join(K, 'collector', 'lib', '*.jar')))
no_text, src_jar, cnt = [], 0, collections.Counter()
for j in jars:
    z = zipfile.ZipFile(j)
    hits = [n for n in z.namelist() if pat.search(n.split('/')[-1]) and not n.endswith('.class') and not n.endswith('/')]
    base = os.path.basename(j)[:-4]
    s = glob.glob(os.path.join(M2, '**', base + '-sources.jar'), recursive=True)
    src_jar += bool(s)
    if not hits:
        no_text.append(base)
print('jars', len(jars), 'without any license-like entry (deep):', len(no_text), 'sources jars in m2:', src_jar)
print(' ', ', '.join(no_text[:200]))
out = subprocess.run(['go', 'version', '-m', os.path.join(K, 'bin', 'verdandi-cdc.exe'), os.path.join(K, 'bin', 'verdandi-fanout.exe')], capture_output=True, text=True).stdout
mods = sorted({tuple(l.split()[1:3]) for l in out.splitlines() if l.strip().startswith('dep')})
miss = []
def esc(p): return re.sub(r'[A-Z]', lambda m: '!' + m.group(0).lower(), p)
for m, v in mods:
    d = os.path.join(GM, esc(m) + '@' + v)
    f = glob.glob(os.path.join(d, 'LICENSE*')) + glob.glob(os.path.join(d, 'COPYING*'))
    if not f: miss.append(f'{m}@{v} dir={os.path.isdir(d)}')
print('go deps', len(mods), 'without license file in cache:', miss)
