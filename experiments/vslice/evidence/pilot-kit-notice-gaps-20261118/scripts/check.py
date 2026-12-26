"""Check the notices in a built kit zip (ledger I-34, option 6.4). Usage: python check.py <kit.zip> <repo>

Prints one line per check and ends with 'ALL OK' or 'FAILED'. Reads only.
"""
import hashlib, json, re, sys, zipfile

zpath, repo = sys.argv[1:3]
z = zipfile.ZipFile(zpath)
top = z.namelist()[0].split('/')[0]
names = {n[len(top) + 1:] for n in z.namelist()}
tp = z.read(top + '/THIRD-PARTY.txt').decode('utf-8')
ok = True


def say(cond, msg):
    global ok
    ok &= bool(cond)
    print(('ok    ' if cond else 'FAIL  ') + msg)


comp = json.load(open(f'{repo}/pilot/third-party/components.json', encoding='utf-8'))
jars = sorted(n.split('/')[-1] for n in names if re.match(r'collector/lib/[^/]+\.jar$', n))
say(len(jars) == 166, f'{len(jars)} jars in collector/lib')
say(not [j for j in jars if re.match(r'netty-transport-native-epoll-.*-linux-', j)], 'no Linux-only netty-transport-native-epoll jar')
say(not [j for j in jars if j.startswith('mysql-connector-j-')], 'no MySQL Connector/J')
heads = re.findall(r'^(\S+\.jar) \(', tp, re.M)
say(sorted(heads) == jars, f'THIRD-PARTY.txt has one entry per jar ({len(heads)})')
mods = re.findall(r'^(\S+@v\S+)$', tp, re.M)
say(sorted(mods) == sorted(comp['go_modules']), f'THIRD-PARTY.txt has one entry per Go module ({len(mods)})')
say('duckdb.exe: DuckDB v1.5.6' in tp and 'sqlite3.dll: SQLite 3.53.1' in tp, 'entries for duckdb.exe and sqlite3.dll')
refs = sorted({r.strip() for l in re.findall(r'^  texts: (.*)$', tp, re.M) for r in l.split(',')})
missing = [r for r in refs if r not in names]
say(not missing, f'{len(refs)} texts referenced, all in the kit' + (f'; missing {missing[:5]}' if missing else ''))
lic = sorted(n for n in names if n.startswith('licenses/'))
unref = [n for n in lic if n not in refs]
say(not unref, f'{len(lic)} files under licenses/, all referenced' + (f'; unreferenced {unref[:5]}' if unref else ''))
diff = []
for n in lic:
    if n.count('/') == 1:
        src = open(f'{repo}/pilot/third-party/texts/{n.split("/")[1]}', 'rb').read()
        if z.read(f'{top}/{n}') != src:
            diff.append(n)
say(not diff, 'licenses/* texts equal to pilot/third-party/texts/' + (f'; differ {diff}' if diff else ''))
emb_bad = []
for n in lic:
    if n.startswith('licenses/jars/'):
        jar, inner = n[len('licenses/jars/'):].split('/', 1)
        if z.open(f'{top}/collector/lib/{jar}.jar') and zipfile.ZipFile(z.open(f'{top}/collector/lib/{jar}.jar')).read(inner) != z.read(f'{top}/{n}'):
            emb_bad.append(n)
say(not emb_bad, 'licenses/jars/ files equal to the entries inside their jars')
zs = re.search(r'^zstd-jni-1\.5\.0-2\.jar \(.*?(?:\n\n|\Z)', tp, re.M | re.S)
say(zs and 'Copyright (c) 2015-present, Luben Karavelov' in zs.group(0), 'zstd-jni entry has the copyright line of its project')
jv = re.search(r'^javassist-3\.30\.2-GA\.jar \(.*?(?:\n\n|\Z)', tp, re.M | re.S)
say(jv and 'licenses/Javassist-License.html' in jv.group(0) and 'licenses/Javassist-License.html' in names
    and b'MOZILLA PUBLIC LICENSE' in z.read(top + '/licenses/Javassist-License.html'), 'javassist entry refers to the MPL-1.1 text in the kit')
m = json.loads(z.read(top + '/MANIFEST.json'))
listed = {f['path'] for f in m['files']}
say(listed == names - {'MANIFEST.json'}, f'MANIFEST.json lists every other file ({len(listed)})')
say(all(hashlib.sha256(z.read(f'{top}/{f["path"]}')).hexdigest() == f['sha256'] for f in m['files']), 'MANIFEST.json hashes match')
print('kit', zpath.replace('\\', '/').split('/')[-1], 'sha256', hashlib.sha256(open(zpath, 'rb').read()).hexdigest())
print('ALL OK' if ok else 'FAILED')
sys.exit(0 if ok else 1)
