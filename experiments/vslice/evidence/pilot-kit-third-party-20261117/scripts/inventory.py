"""Inventory the third-party components of a built pilot kit and the license each one declares.

Usage: python inventory.py <kit-dir> <m2-repo> <gomodcache> <out.json>

Sources read (no network):
  jar  - META-INF/MANIFEST.MF Bundle-License, license/notice file names inside the jar, the embedded or local
         Maven pom <licenses> (following <parent> in the local repository until one declares licenses)
  go   - `go version -m` of each kit binary, then LICENSE*/COPYING* in the module cache (first lines kept)
"""
import json, os, re, subprocess, sys, zipfile, glob
import xml.etree.ElementTree as ET

kit, m2, gomod, out = sys.argv[1:5]
NS = '{http://maven.apache.org/POM/4.0.0}'


def pom_tree(text):
    try:
        return ET.fromstring(text)
    except ET.ParseError:
        return None


def ftext(el, path):
    x = el.find('/'.join(NS + p for p in path.split('/')))
    if x is None:
        x = el.find(path)
    return x.text.strip() if x is not None and x.text else None


def licenses_of(root):
    res = []
    lic = root.find(NS + 'licenses')
    if lic is None:
        lic = root.find('licenses')
    if lic is None:
        return res
    for l in list(lic):
        name = ftext(l, 'name')
        url = ftext(l, 'url')
        res.append({'name': name, 'url': url})
    return res


def m2_pom(g, a, v):
    p = os.path.join(m2, *g.split('.'), a, v, f'{a}-{v}.pom')
    return p if os.path.exists(p) else None


def resolve_licenses(root, chain):
    """Return (licenses, where) following parents in the local repository."""
    for _ in range(8):
        if root is None:
            return [], chain
        ls = licenses_of(root)
        if ls:
            return ls, chain
        par = root.find(NS + 'parent')
        if par is None:
            par = root.find('parent')
        if par is None:
            return [], chain
        g, a, v = ftext(par, 'groupId'), ftext(par, 'artifactId'), ftext(par, 'version')
        p = m2_pom(g, a, v) if g and a and v else None
        chain = chain + [f'{g}:{a}:{v}' + ('' if p else ' (not in local repo)')]
        if not p:
            return [], chain
        root = pom_tree(open(p, 'rb').read())
    return [], chain


def jar_entry(path):
    name = os.path.basename(path)
    rec = {'kind': 'jar', 'file': 'collector/lib/' + name, 'bytes': os.path.getsize(path)}
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        rec['license_files'] = sorted(n for n in names if re.search(r'(^|/)(LICENSE|LICENCE|NOTICE|COPYING|THIRD|about\.html)[^/]*$', n, re.I)
                                      and n.count('/') <= 3)[:20]
        mf = z.read('META-INF/MANIFEST.MF').decode('utf-8', 'replace') if 'META-INF/MANIFEST.MF' in names else ''
        mf = re.sub(r'\r?\n ', '', mf)
        hdr = {}
        for line in mf.splitlines():
            if ':' in line:
                k, v = line.split(':', 1)
                hdr[k.strip()] = v.strip()
        rec['bundle_license'] = hdr.get('Bundle-License')
        rec['vendor'] = hdr.get('Implementation-Vendor') or hdr.get('Bundle-Vendor')
        props = [n for n in names if n.startswith('META-INF/maven/') and n.endswith('/pom.properties')]
        gav = None
        for pp in props:
            d = dict(l.split('=', 1) for l in z.read(pp).decode('utf-8', 'replace').splitlines() if '=' in l and not l.startswith('#'))
            cand = (d.get('groupId'), d.get('artifactId'), d.get('version'))
            if cand[1] and name.startswith(cand[1]):
                gav = cand
                break
        embedded = None
        if gav:
            pe = f'META-INF/maven/{gav[0]}/{gav[1]}/pom.xml'
            if pe in names:
                embedded = z.read(pe)
    if not gav:  # find it in the local repository by file name
        hits = glob.glob(os.path.join(m2, '**', name), recursive=True)
        if hits:
            parts = os.path.relpath(hits[0], m2).split(os.sep)
            gav = ('.'.join(parts[:-3]), parts[-3], parts[-2])
    rec['gav'] = ':'.join(gav) if gav else None
    root = None
    src = None
    if gav and m2_pom(*gav):
        root = pom_tree(open(m2_pom(*gav), 'rb').read()); src = 'local-repo pom'
    elif embedded:
        root = pom_tree(embedded); src = 'embedded pom'
    ls, chain = resolve_licenses(root, [])
    rec['pom_licenses'] = ls
    rec['pom_source'] = src
    rec['pom_parent_chain'] = chain
    return rec


def go_modules():
    mods = {}
    for exe in ('verdandi-cdc.exe', 'verdandi-fanout.exe'):
        o = subprocess.run(['go', 'version', '-m', os.path.join(kit, 'bin', exe)], capture_output=True, text=True).stdout
        for line in o.splitlines():
            f = line.split()
            if len(f) >= 3 and f[0] == 'dep':
                mods.setdefault((f[1], f[2]), []).append(exe)
    res = []
    for (m, v), exes in sorted(mods.items()):
        esc = re.sub(r'[A-Z]', lambda c: '!' + c.group(0).lower(), m)
        d = os.path.join(gomod, *esc.split('/')) + '@' + v
        files = sorted(glob.glob(os.path.join(d, 'LICENSE*')) + glob.glob(os.path.join(d, 'COPYING*')) + glob.glob(os.path.join(d, 'NOTICE*')))
        if not files:  # nested module (e.g. tidb/pkg/parser): look upward inside the cache dir
            files = sorted(glob.glob(os.path.join(d, '..', 'LICENSE*')))
        heads = {}
        for p in files:
            t = open(p, 'rb').read().decode('utf-8', 'replace')
            heads[os.path.basename(p)] = [l.strip() for l in t.splitlines() if l.strip()][:4]
        res.append({'kind': 'go', 'module': m, 'version': v, 'in': exes, 'module_dir_found': os.path.isdir(d), 'license_heads': heads})
    return res


jars = [jar_entry(p) for p in sorted(glob.glob(os.path.join(kit, 'collector', 'lib', '*.jar')), key=lambda s: s.lower())]
json.dump({'kit': os.path.basename(kit.rstrip('/\\')), 'jars': jars, 'go': go_modules()}, open(out, 'w', encoding='utf-8', newline=chr(10)), indent=1, ensure_ascii=False)
print(len(jars), 'jars')
