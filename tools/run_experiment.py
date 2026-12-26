"""Relocate frozen harness copies into ignored runtime storage; originals stay unchanged."""
import argparse, datetime, hashlib, json, os, subprocess, sys
from pathlib import Path
from layout import ROOT, ARCHIVE, MAPPING

def materialize():
    runtime = ARCHIVE / 'working/runtime/control'
    runtime.mkdir(parents=True, exist_ok=True)
    replacements = {r'D:\Eidos-Control-20261019\src': runtime.as_posix()}
    for old, relative in MAPPING.items():
        dest = ARCHIVE / relative
        if old.startswith('D:'):
            dest = ARCHIVE / 'working/replay' / old.replace('\\', '/').split('/')[-1]
            dest.mkdir(parents=True, exist_ok=True)
        replacements[old] = dest.as_posix()
    for lab, subdir in [('Eidos-Admission-20261019', 'pg-raw'), ('Eidos-Control-20261019', 'raw-60000')]:
        source = ROOT / 'artifacts/replay' / lab / subdir
        dest = ARCHIVE / 'working/replay' / lab / subdir
        dest.mkdir(parents=True, exist_ok=True)
        for item in source.glob('*'):
            if item.is_file() and not (dest / item.name).exists():
                import shutil
                shutil.copy2(item, dest / item.name)
        # The copied manifest must refer to the working input copies on D:.
        # Verify existing targets too: a prior partial run must never supply stale bytes.
        capture = json.loads((source / 'capture.json').read_text(encoding='utf-8'))
        for entry in capture.values():
            original = source / Path(entry['Path']).name
            target = dest / original.name
            with target.open('rb') as stream:
                actual = hashlib.file_digest(stream, 'sha256').hexdigest()
            if actual != entry['SHA']:
                with original.open('rb') as stream:
                    expected = hashlib.file_digest(stream, 'sha256').hexdigest()
                if expected != entry['SHA']:
                    raise ValueError(f'Minimal input hash mismatch: {original}')
                import shutil
                shutil.copy2(original, target)
                with target.open('rb') as stream:
                    if hashlib.file_digest(stream, 'sha256').hexdigest() != entry['SHA']:
                        raise ValueError(f'Working input hash mismatch: {target}')
            entry['Path'] = str(target)
        (dest / 'capture.json').write_text(json.dumps(capture, indent=2), encoding='utf-8')
    oracle_source = ROOT / 'artifacts/replay/Eidos-Causal-20261019/trusted-output-oracle.json'
    oracle_dest = ARCHIVE / 'working/replay/Eidos-Causal-20261019/trusted-output-oracle.json'
    if oracle_source.exists():
        import shutil
        oracle_dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(oracle_source, oracle_dest)
    for source in (ROOT / 'experiments/control').glob('*.py'):
        code = source.read_text(encoding='utf-8-sig')
        for old, new in sorted(replacements.items(), key=lambda item: -len(item[0])):
            for spelling in (old.replace('\\', '\\\\'), old, old.replace('\\', '/')):
                code = code.replace(spelling, new)
        (runtime / source.name).write_text(code, encoding='utf-8')
    return runtime

if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('experiment', choices=['functional_guard', 'automatic_recovery', 'controller_recovery', 'combo_recovery', 'ramp_final', 'baseline_aa'])
    p.add_argument('profile', nargs='?', default='final-low')
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--run-heavy', action='store_true')
    args = p.parse_args()
    runtime = materialize()
    command = [sys.executable, str(runtime / (args.experiment + '.py'))]
    if args.experiment == 'ramp_final': command.append(args.profile)
    if args.experiment in ('ramp_final', 'baseline_aa') and not args.run_heavy and not args.dry_run:
        p.error('Operational load benchmark requires --run-heavy and prepared Docker sources; see docs/REPRODUCING.md')
    print(json.dumps({'command': command, 'cwd': str(runtime)}, ensure_ascii=False))
    if not args.dry_run:
        env = dict(os.environ, VERDANDI_RUN_TAG=datetime.datetime.now().strftime('%Y%m%d-%H%M%S'))
        sys.exit(subprocess.call(command, cwd=runtime, env=env))
