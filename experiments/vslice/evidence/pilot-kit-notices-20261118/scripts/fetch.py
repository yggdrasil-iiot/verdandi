"""Download Maven Central -sources.jar for kit jars that carry no license-like entry. Data only; never executed."""
import glob, hashlib, json, os, re, sys, urllib.request, zipfile
K = r'D:\vs\pilot own license\verdandi-0.1.0-pilot.2fe3643-windows-amd64'
OUT = r'D:\vs\notice sources'
os.makedirs(OUT, exist_ok=True)
pat = re.compile(r'(licen[cs]e|notice|copying|copyright|about\.html)', re.I)

def gav_of(z, base):
    for n in z.namelist():
        if n.startswith('META-INF/maven/') and n.endswith('pom.properties'):
            p = dict(l.split('=', 1) for l in z.read(n).decode('utf-8', 'replace').splitlines() if '=' in l and not l.startswith('#'))
            if base.startswith(p.get('artifactId', '\0') + '-' + p.get('version', '\0')):
                return p['groupId'], p['artifactId'], p['version'], base[len(p['artifactId']) + len(p['version']) + 2:] or None
    return None

inv = {os.path.basename(j['file'])[:-4]: j.get('gav') for j in json.load(open(sys.argv[1], encoding='utf-8'))['jars']}
log = []
for j in sorted(glob.glob(os.path.join(K, 'collector', 'lib', '*.jar'))):
    base = os.path.basename(j)[:-4]
    z = zipfile.ZipFile(j)
    if any(pat.search(n.split('/')[-1]) and not n.endswith(('.class', '/')) for n in z.namelist()):
        continue
    r = gav_of(z, base)
    if r:
        g, a, v, cls = r
    elif inv.get(base):
        g, a, v = inv[base].split(':')[:3]; cls = base[len(a) + len(v) + 2:] or None
    else:
        log.append(f'{base}\tNO-GAV'); continue
    url = f'https://repo1.maven.org/maven2/{g.replace(".", "/")}/{a}/{v}/{a}-{v}-sources.jar'
    dst = os.path.join(OUT, f'{a}-{v}-sources.jar')
    if not os.path.exists(dst):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'license-notice-fetch'})
            data = urllib.request.urlopen(req, timeout=60).read()
            open(dst, 'wb').write(data)
        except Exception as e:
            log.append(f'{base}\t{g}:{a}:{v}\tFAIL {e}'); continue
    log.append(f'{base}\t{g}:{a}:{v}\t{url}\t{os.path.getsize(dst)}\t{hashlib.sha256(open(dst, "rb").read()).hexdigest()}')
open(os.path.join(OUT, '_fetch.tsv'), 'w', encoding='utf-8', newline='\n').write('\n'.join(log) + '\n')
print(len(log), 'rows;', sum('FAIL' in l or 'NO-GAV' in l for l in log), 'failed')
print('\n'.join(l for l in log if 'FAIL' in l or 'NO-GAV' in l))
