"""Prepare independent replay manifests and immutable input files from local archives."""
import argparse, hashlib, json, os, shutil
from pathlib import Path
from layout import ROOT, ARCHIVE, archived

def prepare():
    prepared = []
    captures = [
        ('Eidos-Admission-20261019', 'pg-raw'),
        ('Eidos-Control-20261019', 'raw-60000'),
    ]
    for lab, subdir in captures:
        source = ARCHIVE / 'labs' / lab / subdir / 'capture.json'
        if not source.exists():
            raise FileNotFoundError(f'Local archive required: {source}')
        data = json.loads(source.read_text(encoding='utf-8-sig'))
        dest = ROOT / 'artifacts/replay' / lab / subdir
        dest.mkdir(parents=True, exist_ok=True)
        def rewrite(value):
            if isinstance(value, dict):
                if 'Path' in value and 'SHA' in value:
                    original = archived(value['Path'])
                    target = dest / original.name
                    if not target.exists():
                        # Copy: a replay consumer must never mutate the preserved archive.
                        shutil.copy2(original, target)
                    digest = hashlib.file_digest(target.open('rb'), 'sha256').hexdigest()
                    if digest.lower() != value['SHA'].lower():
                        raise ValueError(f'Input SHA mismatch: {target}')
                    value['Path'] = str(target)
                    prepared.append(str(target))
                for child in value.values():
                    rewrite(child)
            elif isinstance(value, list):
                for child in value: rewrite(child)
        rewrite(data)
        (dest / 'capture.json').write_text(json.dumps(data, indent=2), encoding='utf-8')
    causal = ROOT / 'artifacts/replay/Eidos-Causal-20261019'
    causal.mkdir(parents=True, exist_ok=True)
    oracle = ARCHIVE / 'labs/Eidos-Causal-20261019/trusted-output-oracle.json'
    if oracle.exists(): shutil.copy2(oracle, causal / oracle.name)
    else: (causal / 'trusted-output-oracle.json').write_text('{}', encoding='utf-8')
    print(json.dumps({'verified_inputs': prepared}, indent=2))
if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--from-archive', action='store_true', required=True)
    parser.parse_args()
    prepare()
