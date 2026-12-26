"""Write THIRD-PARTY.txt and licenses/ into a staged pilot kit (ledger I-34, option 6.4).

Usage: python tools/third_party.py <stage-dir>

Reads pilot/third-party/components.json (license, copyright lines and source location per component) and the license
texts in pilot/third-party/texts/. Copies, unchanged, the license and notice files each jar carries, the LICENSE/NOTICE
files of each Go module from the module cache, and the Go toolchain's LICENSE and PATENTS. Exits 1 without writing the
notice when the staged jars, Go modules or native files differ from components.json, or when a file is missing.
"""
import json, os, re, subprocess, sys, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, 'pilot', 'third-party')
LIC = re.compile(r'(licen[cs]e|notice|copying|about\.html)', re.I)


def tfile(t):  # a text id is a .txt file name without the extension, or a project's own file kept as it is (.html)
    return t if t.endswith('.html') else t + '.txt'


def fail(msg):
    sys.stderr.write('third_party.py: ' + msg + '\n')
    sys.exit(1)


def go(*args):
    r = subprocess.run(['go'] + list(args), capture_output=True, text=True)
    if r.returncode != 0:
        fail('go ' + ' '.join(args) + ' failed: ' + r.stderr.strip())
    return r.stdout


def escape(path):  # module cache path escaping (golang.org/x/mod/module.EscapePath)
    return re.sub(r'[A-Z]', lambda m: '!' + m.group(0).lower(), path)


def put(stage, rel, data):
    p = os.path.join(stage, *rel.split('/'))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'wb') as f:
        f.write(data)
    return rel


def same(kind, staged, listed):
    if set(staged) != set(listed):
        fail(f'{kind} differ from pilot/third-party/components.json: only staged {sorted(set(staged) - set(listed))}, '
             f'only listed {sorted(set(listed) - set(staged))}; regenerate components.json')


def main(stage):
    comp = json.load(open(os.path.join(DATA, 'components.json'), encoding='utf-8'))
    lib = os.path.join(stage, 'collector', 'lib')
    jars = sorted(f for f in os.listdir(lib) if f.endswith('.jar'))
    same('collector/lib jars', jars, comp['jars'])
    exes = [os.path.join(stage, 'bin', e) for e in ('verdandi-cdc.exe', 'verdandi-fanout.exe')]
    info = go('version', '-m', *exes).splitlines()
    repl = [l.strip() for l in info if l.split()[:1] == ['=>']]
    if repl:  # a replace directive ships other code than the module named on the dep line
        fail('Go module replacements are not covered by the notices: ' + '; '.join(repl))
    mods = sorted({f'{p[1]}@{p[2]}' for l in info for p in [l.split()] if len(p) >= 3 and p[0] == 'dep'})
    same('Go modules', mods, comp['go_modules'])
    native = json.load(open(os.path.join(ROOT, 'config', 'native-dependencies.json'), encoding='utf-8'))
    same('native files', native, comp['native'])
    for n, pin in native.items():
        if comp['native'][n].get('pinned') != {'version': pin['version'], 'sha256': pin['sha256']}:
            fail(f'{n}: config/native-dependencies.json pins version {pin["version"]} sha256 {pin["sha256"]}, '
                 f'components.json describes {comp["native"][n].get("pinned")}; update the notice data')

    texts = sorted({t for c in list(comp['jars'].values()) + list(comp['native'].values()) for t in c['texts']})
    for t in texts:
        put(stage, f'licenses/{tfile(t)}', open(os.path.join(DATA, 'texts', tfile(t)), 'rb').read())
    embedded = {}
    for j in jars:
        with zipfile.ZipFile(os.path.join(lib, j)) as z:
            names = [n for n in z.namelist() if LIC.search(n.split('/')[-1]) and not n.endswith(('/', '.class'))]
            embedded[j] = [put(stage, f'licenses/jars/{j[:-4]}/{n}', z.read(n)) for n in sorted(names)]
        if not embedded[j] and not comp['jars'][j]['texts'] and 'MIT-0' not in comp['jars'][j]['license'] \
                and 'FUTC' not in comp['jars'][j]['license']:
            fail(f'no license text for {j}')
    cache, goroot = go('env', 'GOMODCACHE').strip(), go('env', 'GOROOT').strip()
    gofiles = {}
    for m in mods:
        path, ver = m.rsplit('@', 1)
        d = os.path.join(cache, escape(path) + '@' + ver)
        files = sorted(f for f in os.listdir(d) if re.match(r'(LICEN[CS]E|COPYING|NOTICE)', f, re.I)) if os.path.isdir(d) else []
        if not files:
            fail(f'no LICENSE file for {m} in {cache}')
        gofiles[m] = [put(stage, f'licenses/go/{path}@{ver}/{f}', open(os.path.join(d, f), 'rb').read()) for f in files]
    tool = [put(stage, f'licenses/go/toolchain/{f}', open(os.path.join(goroot, f), 'rb').read()) for f in comp['go_toolchain']['files']]

    sd = json.load(open(os.path.join(stage, 'collector', 'site-drivers.json'), encoding='utf-8'))['mysql']
    oracle = sorted(j[:-4] for j, c in comp['jars'].items() if 'FUTC' in c['license'])
    out = ['Verdandi pilot kit - third-party components', '',
           'Each component below keeps its own license. For each one this file gives the license (SPDX identifiers; "/" lists',
           'every license its project declares, whether offered as alternatives or covering different parts), copyright lines,',
           'where its source code is published, and the license texts in licenses/. Copyright lines are the license and notice files',
           'the component itself carries (copied unchanged under licenses/jars/ or licenses/go/), otherwise at most three of',
           'the most frequent lines in the file headers of its published source code. Generated by tools/third_party.py from',
           'pilot/third-party/components.json.', '',
           f'Oracle JDBC ({", ".join(oracle)}): redistributed unmodified under the Oracle',
           'Free Distribution, Hosting, and Use Terms and Conditions, a copy of which is ORACLE-JDBC-LICENSE.txt;',
           'no fee is charged for them.', '',
           f'Not included: MySQL Connector/J ({sd["artifact"]}). A site that captures from MySQL obtains it',
           'and puts it in collector/drivers; collector/site-drivers.json names the file the collector was built with.', '']

    def entry(title, c, files):
        out.append(title)
        out.append(f'  license: {c["license"]}')
        for cp in c.get('copyright', []):
            out.append(f'  {cp}')
        if c.get('source'):
            out.append(f'  source: {c["source"]}')
        refs = [f'licenses/{tfile(t)}' for t in c.get('texts', [])] + files
        if refs:
            out.append('  texts: ' + ', '.join(refs))
        if c.get('note'):
            out.append(f'  note: {c["note"]}')
        out.append('')

    out += ['== bin/verdandi-cdc.exe, bin/verdandi-fanout.exe: Go modules compiled in', '']
    for m in mods:
        entry(m, comp['go_modules'][m], gofiles[m])
    entry(comp['go_toolchain']['component'] + ' (' + go('env', 'GOVERSION').strip() + ')',
          {'license': comp['go_toolchain']['license'], 'source': 'https://go.dev/dl/'}, tool)
    out += ['== bin: native files pinned in config/native-dependencies.json', '']
    for n in sorted(comp['native']):
        entry(f'{n}: {comp["native"][n]["component"]}', comp['native'][n], [])
    out += ['== collector/lib: Maven runtime dependencies of src/intake-pg/pom.xml', '']
    for j in jars:
        c = comp['jars'][j]
        entry(f'{j} ({c["coordinate"]})', c, embedded[j])
    put(stage, 'THIRD-PARTY.txt', ('\n'.join(out).rstrip('\n') + '\n').encode('utf-8'))
    n = sum(len(v) for v in embedded.values()) + sum(len(v) for v in gofiles.values()) + len(tool) + len(texts)
    print(f'THIRD-PARTY.txt: {len(jars)} jars, {len(mods)} Go modules, {len(comp["native"])} native files; licenses/: {n} files')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        fail('usage: python tools/third_party.py <stage-dir>')
    main(sys.argv[1])
