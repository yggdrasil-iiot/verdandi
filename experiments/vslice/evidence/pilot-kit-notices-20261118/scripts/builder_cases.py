"""Cases for tools/third_party.py on a copy of an unpacked kit. Usage: python builder_cases.py <unpacked-kit> <work> <repo>

A: the kit as built (expected exit 0); B: one jar added to collector/lib (expected exit 1);
C: one listed jar removed from collector/lib (expected exit 1). Each case starts from a fresh copy without
THIRD-PARTY.txt and licenses/. Prints the exit code and the tool's output for each case.
"""
import os, shutil, subprocess, sys

kit, work, repo = sys.argv[1:4]


def case(label, change):
    d = os.path.join(work, 'case')
    shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(kit, d)
    shutil.rmtree(os.path.join(d, 'licenses'), ignore_errors=True)
    os.remove(os.path.join(d, 'THIRD-PARTY.txt'))
    change(os.path.join(d, 'collector', 'lib'))
    r = subprocess.run([sys.executable, os.path.join(repo, 'tools', 'third_party.py'), d], capture_output=True, text=True)
    print(f'### {label}: exit {r.returncode}')
    print((r.stdout + r.stderr).strip().replace(d, '<case>'))
    print('THIRD-PARTY.txt written:', os.path.exists(os.path.join(d, 'THIRD-PARTY.txt')))
    shutil.rmtree(d)


case('A as built', lambda lib: None)
case('B extra jar', lambda lib: shutil.copy(os.path.join(lib, 'gson-2.8.9.jar'), os.path.join(lib, 'extra-1.0.jar')))
case('C listed jar missing', lambda lib: os.remove(os.path.join(lib, 'gson-2.8.9.jar')))


# After the first external review. D: config/native-dependencies.json pins another DuckDB version (expected exit 1);
# E: `go version -m` reports a replacement (=>) line (expected exit 1). Both run the generator in-process on a fresh copy,
# D with ROOT pointed at a temporary copy of config/ and pilot/third-party/, E with the go helper wrapped.
import json, runpy, tempfile


def inproc(label, patch):
    d = os.path.join(work, 'case')
    shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(kit, d)
    shutil.rmtree(os.path.join(d, 'licenses'), ignore_errors=True)
    os.remove(os.path.join(d, 'THIRD-PARTY.txt'))
    g = runpy.run_path(os.path.join(repo, 'tools', 'third_party.py'), run_name='third_party_case')
    patch(g)
    code = 0
    try:
        g['main'](d)
    except SystemExit as e:
        code = e.code
    print(f'### {label}: exit {code}')
    print('THIRD-PARTY.txt written:', os.path.exists(os.path.join(d, 'THIRD-PARTY.txt')))
    shutil.rmtree(d)


def other_pin(g):
    t = tempfile.mkdtemp()
    shutil.copytree(os.path.join(repo, 'pilot', 'third-party'), os.path.join(t, 'pilot', 'third-party'))
    os.makedirs(os.path.join(t, 'config'))
    pins = json.load(open(os.path.join(repo, 'config', 'native-dependencies.json'), encoding='utf-8'))
    pins['duckdb.exe']['version'] = 'v9.9.9'
    json.dump(pins, open(os.path.join(t, 'config', 'native-dependencies.json'), 'w', encoding='utf-8'))
    g['main'].__globals__['ROOT'] = t
    g['main'].__globals__['DATA'] = os.path.join(t, 'pilot', 'third-party')


def replaced(g):
    real = g['main'].__globals__['go']
    def go(*a):
        out = real(*a)
        return out + '\t=>\texample.com/fork\tv0.0.1\th1:x\n' if a[:2] == ('version', '-m') else out
    g['main'].__globals__['go'] = go


inproc('D other DuckDB pin', other_pin)
inproc('E Go module replacement', replaced)
