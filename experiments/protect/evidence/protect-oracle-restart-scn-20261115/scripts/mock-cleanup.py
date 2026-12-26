"""The RMAN bound of experiments/protect/protect_oracle.py archive_cleanup(), with docker replaced by stubs.

The sink answers with a stubbed sink_cursor row (commit SCN from src_pos, restart SCN from resume), Oracle with a current
SCN of 5000, an optional oldest open transaction and three archived logs whose next_change# is 1000, 1600 and 2100
(sequences 1, 2, 3); the sequence RMAN would delete through is the largest one below the bound, as the real query.
Each case is run on the current code and, for comparison, on the code before this change (git show BASE:path, the
cleanup that read src_pos only). The current code must keep every log at or above min(restart SCN, commit SCN) and
refuse (raise, no RMAN call) when the position cannot be checked.

python experiments/protect/evidence/protect-oracle-restart-scn-20261115/scripts/mock-cleanup.py
"""
import importlib.util, re, subprocess, sys, types
from pathlib import Path

REPO = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(REPO / 'experiments' / 'protect'))
sys.stdout.reconfigure(newline='\n')  # LF output when redirected on Windows (MANIFEST.json hashes the committed bytes)
BASE = '81fa1a7'  # main before this change (PR #64 merge)
LOGS = ((1, 1000), (2, 1600), (3, 2100))  # (sequence#, next_change#)
CURRENT = 5000


def load(name, source):
    spec = importlib.util.spec_from_loader(name, loader=None)
    m = importlib.util.module_from_spec(spec)
    exec(compile(source, f'<{name}>', 'exec'), m.__dict__)
    return m


new = load('protect_oracle_new', (REPO / 'experiments/protect/protect_oracle.py').read_text(encoding='utf-8'))
old = load('protect_oracle_old', subprocess.run(['git', '-C', str(REPO), 'show', f'{BASE}:experiments/protect/protect_oracle.py'],
                                                capture_output=True, text=True, encoding='utf-8', check=True).stdout)


def run_case(m, sink, txn):
    """sink: None (sink_cursor table absent), 'stopped', or (commit, resume) / 'no-row'."""
    calls = {'rman': [], 'events': []}

    def sh(*cmd, check=True):
        sql = cmd[-1]
        if sink == 'stopped':
            return types.SimpleNamespace(returncode=1, stdout='', stderr='Error response from daemon: container is not running')
        if 'to_regclass' in sql:
            return types.SimpleNamespace(returncode=0, stdout='f\n' if sink is None else 't\n', stderr='')
        if 'FROM sink_cursor' in sql:
            if sink is None:  # the old code queries the table without checking it exists
                return types.SimpleNamespace(returncode=1, stdout='', stderr='ERROR:  relation "sink_cursor" does not exist')
            if sink == 'no-row':
                return types.SimpleNamespace(returncode=0, stdout='-1\n' if 'coalesce' in sql else '', stderr='')
            commit, resume = sink
            return types.SimpleNamespace(returncode=0, stdout=f'{commit}\n' if 'coalesce' in sql else f'{commit}|{resume}\n',
                                         stderr='')
        return types.SimpleNamespace(returncode=0, stdout='', stderr='')

    def sysdba(text, check=True, timeout=1800):
        if 'current_scn' in text:
            return str(CURRENT)
        if 'v$transaction' in text:
            return '' if txn is None else str(txn)
        b = int(re.search(r'next_change# < (\d+)', text).group(1))
        return str(max([s for s, nxt in LOGS if nxt < b], default=0))

    def psql(node, sql, db='verdandicdc', check=True):  # the old code's sink read (protect_env.psql)
        r = sh('docker', 'exec', 'sink', 'psql', '-tAc', sql)
        if check and r.returncode:
            raise RuntimeError(f'{node}: {r.stderr.strip()}')
        return r.stdout.strip()

    m.pe.sh, m.pe.psql = sh, psql
    m.pe.event = lambda **kw: calls['events'].append(kw)
    m.sysdba = sysdba
    m.rman = lambda text: calls['rman'].append(text) or ''
    try:
        m.archive_cleanup()
    except RuntimeError as e:
        return {'refused': str(e), 'rman_calls': len(calls['rman'])}
    ev = calls['events'][-1]
    return {'bound_scn': ev['bound_scn'], 'through_seq': ev['deleted_through_seq'], 'rman_calls': len(calls['rman'])}


# name: (sink, open transaction, expected bound of the current code or 'refused')
cases = {
    'restart SCN below commit SCN': ((2000, '1500'), None, 1500),
    'empty resume (before the first restart point)': ((2000, ''), None, 2000),
    'restart SCN above commit SCN': ((2000, '3000'), None, 2000),
    'restart SCN below commit, older open transaction': ((2000, '1500'), 1200, 1200),
    'restart SCN not a number': ((2000, 'abc'), None, 'refused'),
    'sink stopped': ('stopped', None, 'refused'),
    'no sink_cursor table (after sink_reset)': (None, None, CURRENT),
    'no row for the slot': ('no-row', None, CURRENT),
}
bad = 0
for name, (sink, txn, want) in cases.items():
    got = run_case(new, sink, txn)
    try:
        was = run_case(old, sink, txn)
    except Exception as e:  # noqa: BLE001
        was = {'exception': f'{type(e).__name__}: {e}'}
    kept = 'refused' if 'refused' in got else got['bound_scn']
    ok = kept == want and (want != 'refused' or got['rman_calls'] == 0)
    # Every archived log the current code deletes ends below the kept position.
    if ok and want != 'refused':
        ok = all(nxt < kept for s, nxt in LOGS if s <= got['through_seq'])
    bad += not ok
    print(f'{name}: {"ok" if ok else "WRONG"} want={want} new={got} old={was}')
print('MOCK CHECK OK' if not bad else f'MOCK CHECK FAILED ({bad})')
sys.exit(1 if bad else 0)
