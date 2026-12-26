"""Case F (after the second external review): regenerating the data file with another DuckDB pin must stop before writing.

Usage: python components_case.py <unpacked-kit> <sources-dir> <inventory.tsv> <repo>
Runs scripts/components.py against a temporary repository folder that holds only config/native-dependencies.json
with another DuckDB version; prints the exit code, the message and whether components.json was written there.
"""
import json, os, shutil, subprocess, sys, tempfile

kit, src, tsv, repo = sys.argv[1:5]
t = tempfile.mkdtemp()
os.makedirs(os.path.join(t, 'config'))
pins = json.load(open(os.path.join(repo, 'config', 'native-dependencies.json'), encoding='utf-8'))
pins['duckdb.exe']['version'] = 'v9.9.9'
json.dump(pins, open(os.path.join(t, 'config', 'native-dependencies.json'), 'w', encoding='utf-8'))
r = subprocess.run([sys.executable, '-I', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'components.py'), kit, src, tsv, t],
                   capture_output=True, text=True)
print(f'### F regenerate with another DuckDB pin: exit {r.returncode}')
print((r.stdout + r.stderr).strip())
print('components.json written:', os.path.exists(os.path.join(t, 'pilot', 'third-party', 'components.json')))
shutil.rmtree(t)
