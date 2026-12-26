"""Cases G and H for scripts/components.py: the two hand-reviewed jars are guarded (gaps of PR #96).

Usage: python components_case.py <kit-dir> <sources-dir> <inventory.tsv> <repo> <work-dir>
G: the kit without zstd-jni-1.5.0-2.jar; H: the inventory lists another jar as offering MPL-1.1.
Each case runs components.py against a scratch repo (only config/native-dependencies.json copied) in <work-dir>
and prints its exit code, its message and whether components.json was written. Reads the kit; writes only in <work-dir>.
"""
import os, shutil, subprocess, sys

kit, src, tsv, repo, work = sys.argv[1:6]
here = os.path.dirname(os.path.abspath(__file__))


def run(name, kitdir, inv):
    r = os.path.join(work, name, 'repo')
    os.makedirs(os.path.join(r, 'config'))
    shutil.copy(os.path.join(repo, 'config', 'native-dependencies.json'), os.path.join(r, 'config'))
    p = subprocess.run([sys.executable, os.path.join(here, 'components.py'), kitdir, src, inv, r], capture_output=True, text=True)
    written = os.path.exists(os.path.join(r, 'pilot', 'third-party', 'components.json'))
    print(f'case {name}: exit {p.returncode}; message: {p.stderr.strip().splitlines()[-1] if p.stderr.strip() else "-"}; '
          f'components.json written: {written}')


os.makedirs(work)
g = os.path.join(work, 'G', 'kit')
shutil.copytree(os.path.join(kit, 'collector', 'lib'), os.path.join(g, 'collector', 'lib'))
shutil.copytree(os.path.join(kit, 'bin'), os.path.join(g, 'bin'))
os.remove(os.path.join(g, 'collector', 'lib', 'zstd-jni-1.5.0-2.jar'))
run('G', g, tsv)
lines = open(tsv, encoding='utf-8').read().splitlines()
out = []
for l in lines:
    f = l.split('\t')
    if f[0] == 'jar' and os.path.basename(f[1]) == 'zstd-jni-1.5.0-2.jar':
        f[3] = 'BSD-2-Clause / MPL-1.1'
        l = '\t'.join(f)
    out.append(l)
h = os.path.join(work, 'H-inventory.tsv')
open(h, 'w', encoding='utf-8', newline='\n').write('\n'.join(out) + '\n')
run('H', kit, h)
