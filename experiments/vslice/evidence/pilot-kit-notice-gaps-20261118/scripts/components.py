"""Write pilot/third-party/components.json and pilot/third-party/texts/ (ledger I-34, option 6.4; gaps of PR #96 filled).

Usage: python components.py <kit-dir> <sources-dir> <inventory.tsv> <repo>
  kit-dir      an unpacked kit (collector/lib, bin)
  sources-dir  Maven Central -sources.jar files of the jars that embed no license file, duckdb-v1.5.6-LICENSE,
               zstd-jni-v1.5.0-2-LICENSE and javassist-rel_3_30_2_ga-License.html (files of those projects at those tags)
  inventory.tsv  license identifiers per jar from experiments/vslice/evidence/pilot-kit-third-party-20261117
Copyright lines come from license-like files inside each jar, otherwise from the file headers of its -sources.jar
(the three most frequent distinct lines). Reads only; writes the two outputs under <repo>/pilot/third-party.
"""
import collections, glob, json, os, re, subprocess, sys, zipfile

kit, srcdir, tsv, repo = sys.argv[1:5]
out = os.path.join(repo, 'pilot', 'third-party')
os.makedirs(os.path.join(out, 'texts'), exist_ok=True)
LIC = re.compile(r'(licen[cs]e|notice|copying|about\.html)', re.I)
CP = re.compile(r'(Copyright\b[^\r\n]*)', re.I)
DROP = re.compile(r'^(netty-transport-native-epoll-.*-linux-.*|mysql-connector-j-.*)\.jar$')  # not shipped (tools/package.ps1)

# Projects whose copyright line is not in their jar or -sources.jar: taken from the LICENSE of the project at the tag.
PROJECT_LICENSE = {'zstd-jni-1.5.0-2.jar': ('zstd-jni-v1.5.0-2-LICENSE', 'https://github.com/luben/zstd-jni/blob/v1.5.0-2/LICENSE')}
# The one MPL-1.1 option reviewed by hand: the License.html of javassist at its release tag (MPL-1.1 text and the
# three-license terms). Another jar or version offering MPL-1.1 stops this script.
MPL_TEXT = {'javassist-3.30.2-GA.jar': 'Javassist-License.html'}


def norm(s):
    return re.sub(r'\s+', ' ', re.sub(r'\s*\*+/?\s*$', '', s)).strip().rstrip('"').rstrip('.').strip()

def lines_of(blobs):
    c = collections.Counter()
    for b in blobs:
        for m in CP.finditer(b.decode('utf-8', 'replace')):
            t = norm(m.group(1))
            if 10 < len(t) < 160 and re.search(r'[0-9]{4}|[A-Z][a-z]+ (Authors|Inc|Project|Foundation|Corporation|Ltd)', t) \
                    and not re.search(r'<|\{|\}|\$|%|copyright (notice|holder|owner|license|law|statement)|copyrights? (in|to|of)\b', t, re.I):
                c[t] += 1
    return [t for t, _ in c.most_common(3)]

rows = {}
for l in open(tsv, encoding='utf-8').read().splitlines()[1:]:
    f = l.split('\t')
    if f[0] == 'jar':
        rows[os.path.basename(f[1])] = (f[2], f[3])

def texts_for(expr):
    toks = [t.strip() for t in re.split(r'\s*/\s*|\s+OR\s+', expr)]
    ids = []
    for t in toks:
        if t == 'GPL-2.0-with-classpath-exception':
            t = 'EPL-2.0+GPL-2.0-with-classpath-exception' if 'EPL-2.0' in toks else 'CDDL-1.1+GPL-2.0-with-classpath-exception'
        ids.append({'EPL-2.0': 'EPL-2.0+GPL-2.0-with-classpath-exception', 'CDDL-1.1': 'CDDL-1.1+GPL-2.0-with-classpath-exception',
                    'Oracle-FUTC': None, 'MIT-0': None, 'MPL-1.1': None, 'CC0-1.0': None, 'LicenseRef-W3C-Document-19990405': None,
                    'BSD-3-Clause (EDL-1.0)': None}.get(t, t))
    return sorted({i for i in ids if i})

jars = {}
for j in sorted(glob.glob(os.path.join(kit, 'collector', 'lib', '*.jar'))):
    name = os.path.basename(j)
    if DROP.match(name):
        continue
    if name not in rows:
        sys.exit(f'{name} is not in the inventory')
    coord, expr = rows[name]
    z = zipfile.ZipFile(j)
    emb = [n for n in z.namelist() if LIC.search(n.split('/')[-1]) and not n.endswith(('/', '.class'))]
    g, a, v = coord.split(':')[:3]
    if name.startswith(a + '-') and name[len(a) + 1:-4] != v and name[len(a) + 1:-4].startswith(v):
        v = name[len(a) + 1:-4]; coord = f'{g}:{a}:{v}'  # e.g. mssql-jdbc 12.4.2.jre8
    src = os.path.join(srcdir, f'{a}-{v}-sources.jar')
    rec = {'coordinate': coord, 'license': expr, 'copyright': [],
           'source': f'https://repo1.maven.org/maven2/{g.replace(".", "/")}/{a}/{v}/{a}-{v}-sources.jar',
           'texts': texts_for(expr)}
    if emb:
        pass  # its own license and notice files are copied unchanged by tools/third_party.py
    elif os.path.exists(src):
        s = zipfile.ZipFile(src)
        rec['copyright'] = lines_of(s.read(n)[:3000] for n in s.namelist() if n.endswith('.java'))
        if not rec['copyright']:
            rec['note'] = 'No copyright line in the file headers of its -sources.jar' + (
                '; the copyright notice of its project is not included.' if re.match(r'(BSD|MIT)', expr) else '.')
    else:
        rec['note'] = 'No -sources.jar is published for this artifact (an empty placeholder jar).'
    if expr == 'Oracle-FUTC':
        rec['note'] = 'Terms: ORACLE-JDBC-LICENSE.txt.'
    if expr == 'MIT-0':
        rec['note'] = 'MIT-0 requires no copyright or license notice.'
    if name in PROJECT_LICENSE:
        f, url = PROJECT_LICENSE[name]
        rec['copyright'] = lines_of([open(os.path.join(srcdir, f), 'rb').read()])
        rec['note'] = (f'Copyright line from the LICENSE of its project ({url}). Its Windows amd64 native library defines the Zstandard '
                       'functions itself (the Zstandard library is compiled in); the copyright notice of the Zstandard project is not included.')
    if 'MPL-1.1' in expr:
        if name not in MPL_TEXT:
            sys.exit(f'{name} offers MPL-1.1; review its MPL-1.1 text by hand')
        rec['texts'] = sorted(rec['texts'] + [MPL_TEXT[name]])
        rec['note'] = ('Offered under any one of MPL-1.1, LGPL-2.1 or Apache-2.0; licenses/Javassist-License.html is the License.html '
                       'of its project at tag rel_3_30_2_ga (https://github.com/jboss-javassist/javassist/blob/rel_3_30_2_ga/License.html): '
                       'the MPL-1.1 text and the three-license terms.')
    jars[name] = rec
for n in list(PROJECT_LICENSE) + list(MPL_TEXT):
    if n not in jars:
        sys.exit(f'{n} is no longer in the kit; review PROJECT_LICENSE and MPL_TEXT by hand')
gm = subprocess.run(['go', 'env', 'GOMODCACHE'], capture_output=True, text=True).stdout.strip()
outm = subprocess.run(['go', 'version', '-m', os.path.join(kit, 'bin', 'verdandi-cdc.exe'), os.path.join(kit, 'bin', 'verdandi-fanout.exe')],
                      capture_output=True, text=True).stdout
go_lic = {}
for l in open(tsv, encoding='utf-8').read().splitlines()[1:]:
    f = l.split('\t')
    if f[0] == 'go':
        go_lic[f[2]] = f[3]
mods = {}
for l in outm.splitlines():
    p = l.split()
    if len(p) >= 3 and p[0] == 'dep':
        key = f'{p[1]}@{p[2]}'
        if key not in go_lic:
            sys.exit(f'{key} is not in the inventory')
        mods[key] = {'license': go_lic[key].replace('BSD (see text)', 'BSD-style (see its LICENSE)'),
                     'source': f'https://proxy.golang.org/{p[1]}/@v/{p[2]}.zip'}

# Reviewed by hand for these exact files (license text, copyright line, source). A different pin in
# config/native-dependencies.json stops this script, so the table and DuckDB-MIT.txt are reviewed again before the
# data file can change; tools/third_party.py in turn stops the build when the pins differ from the data file.
native = {
    'duckdb.exe': {'component': 'DuckDB v1.5.6', 'license': 'MIT', 'copyright': ['Copyright 2018-2025 Stichting DuckDB Foundation'],
                   'source': 'https://github.com/duckdb/duckdb/tree/v1.5.6', 'texts': ['DuckDB-MIT'],
                   'pinned': {'version': 'v1.5.6 (Variegata) 069cc9f9b5',
                              'sha256': '2c6a856516a9efb863482a9146242eba5ad919029a082ff773f4770ae0a7816b'}},
    'sqlite3.dll': {'component': 'SQLite 3.53.1', 'license': 'Public domain', 'copyright': [],
                    'source': 'https://sqlite.org/copyright.html', 'texts': [], 'note': 'SQLite is in the public domain; no notice is required.',
                    'pinned': {'version': '3.53.1', 'sha256': 'b70b696ed2e198dc338e903df2b7569c4bb732e746af36d74d68687b06ccce68'}},
}
pins = json.load(open(os.path.join(repo, 'config', 'native-dependencies.json'), encoding='utf-8'))
if set(pins) != set(native):
    sys.exit(f'native files changed: {sorted(pins)} pinned, {sorted(native)} reviewed; review the notice table by hand')
for n, rec in native.items():
    if rec['pinned'] != {'version': pins[n]['version'], 'sha256': pins[n]['sha256']}:
        sys.exit(f'{n}: config/native-dependencies.json pins {pins[n]["version"]} {pins[n]["sha256"]}, the notice table was '
                 f'reviewed for {rec["pinned"]["version"]} {rec["pinned"]["sha256"]}; review its license, copyright and source by hand')
data = {'about': 'Data for tools/third_party.py (ledger I-34, option 6.4). Regenerate with experiments/vslice/evidence/'
                 'pilot-kit-notice-gaps-20261118/scripts/components.py when pom.xml, go.mod or config/native-dependencies.json change.',
        'jars': jars, 'go_modules': mods,
        'go_toolchain': {'component': 'Go standard library and runtime', 'license': 'BSD-3-Clause', 'files': ['LICENSE', 'PATENTS']},
        'native': native}
open(os.path.join(out, 'components.json'), 'w', encoding='utf-8', newline='\n').write(json.dumps(data, indent=1, ensure_ascii=False) + '\n')

# Standard texts, taken verbatim (or the license body under the copyright line) from files on this machine.
lib = os.path.join(kit, 'collector', 'lib')
zr = lambda jar, n: zipfile.ZipFile(os.path.join(lib, jar)).read(n)
rb = lambda p: open(p, 'rb').read()
def body_after(text, marker):
    i = text.index(marker); return text[i:]
pg = zr('postgresql-42.7.13.jar', 'META-INF/LICENSE').decode('utf-8')
bsd2 = body_after(pg, 'Redistribution and use')
texts = {
    'Apache-2.0': zr('caffeine-3.2.4.jar', 'META-INF/LICENSE'),
    'EPL-2.0+GPL-2.0-with-classpath-exception': zr('jersey-client-3.1.10.jar', 'META-INF/LICENSE.md'),
    'CDDL-1.1+GPL-2.0-with-classpath-exception': zr('jaxb-api-2.3.1.jar', 'META-INF/LICENSE.txt'),
    'CDDL-1.0': zr('activation-1.1.1.jar', 'META-INF/LICENSE.txt'),
    'LGPL-2.1': rb(os.path.join(os.environ['ProgramFiles'], 'Git', 'mingw64', 'share', 'licenses', 'xz', 'COPYING.LGPLv2.1')),
    'BSD-3-Clause': body_after(rb(os.path.join(gm, 'github.com', 'cloudflare', 'circl@v1.3.7', 'ecc', 'p384', 'LICENSE')).decode('utf-8'), 'Redistribution and use'),
    'BSD-2-Clause': bsd2[:bsd2.index('Additional License files')].rstrip() + '\n',
    'MIT': body_after(rb(os.path.join(gm, 'github.com', 'jackc', 'pgio@v1.0.0', 'LICENSE')).decode('utf-8'), 'Permission is hereby granted'),
    'DuckDB-MIT': rb(os.path.join(srcdir, 'duckdb-v1.5.6-LICENSE')),
    'Javassist-License.html': rb(os.path.join(srcdir, 'javassist-rel_3_30_2_ga-License.html')),
}
for k, t in texts.items():
    open(os.path.join(out, 'texts', k if k.endswith('.html') else k + '.txt'), 'wb').write(t if isinstance(t, bytes) else t.encode('utf-8'))
used = sorted({t for c in list(jars.values()) + list(native.values()) for t in c['texts']})
missing = [t for t in used if t not in texts]
print(len(jars), 'jars,', len(mods), 'go modules; texts', sorted(texts), 'missing', missing)
print('jars without copyright line:', [n for n, c in jars.items() if not c['copyright']])
