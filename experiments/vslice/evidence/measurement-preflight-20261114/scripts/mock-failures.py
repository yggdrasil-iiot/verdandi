"""Failure paths of preflight.py that a live run cannot easily produce, with subprocess replaced by stubs:
docker unavailable, docker stats failing, fewer CPU samples than asked, a two-line statement in pg_stat_activity output,
a query error, and for the Oracle harness an FRA limit of 0, unreadable or unnumbered consumer positions and a stopped
consumer sink. Each case must end with passed=false and a problem, never a pass or an exception.

python experiments/vslice/evidence/measurement-preflight-20261114/scripts/mock-failures.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))  # experiments/vslice
import preflight as p  # noqa: E402

sys.stdout.reconfigure(newline='\n')  # LF output when redirected on Windows (MANIFEST.json hashes the committed bytes)
p.mysql_pw = lambda: 'x'
p.time.sleep = lambda s: None


def stub(table):
    def run(cmd, text=None, timeout=120):
        key = ' '.join(cmd[:3])
        for k, v in table.items():
            if key.startswith(k):
                return v(cmd) if callable(v) else v
        return 0, '', ''
    return run


PS = (0, 'verdandi-cdc-sink\n', '')
STATS = (0, 'verdandi-cdc-sink 1.0%\n', '')
cases = {
    'docker ps fails': {'docker ps': (1, '', 'Cannot connect to the Docker daemon')},
    'no verdandi container': {'docker ps': (0, 'other\n', '')},
    'docker stats fails': {'docker ps': PS, 'docker stats': (1, '', 'error during connect')},
    'fewer CPU samples': {'docker ps': PS, 'docker stats': (0, '', '')},
    'two-line statement row': {'docker ps': PS, 'docker stats': STATS,
                               'docker exec verdandi-cdc-sink': (0, '101|postgres|postgres|90|SELECT\npg_sleep(120)\n', '')},
    'pg query error': {'docker ps': PS, 'docker stats': STATS, 'docker exec verdandi-cdc-sink': (2, '', 'ERROR: boom')},
    'all fine': {'docker ps': PS, 'docker stats': STATS},
}
bad = 0
for name, table in cases.items():
    p.run = stub(table)
    try:
        r = p.preflight()
        line = f'{name}: passed={r["passed"]} problems={r["problems"]}'
        bad += (r['passed'] != (name == 'all fine'))
    except Exception as e:  # noqa: BLE001
        line = f'{name}: EXCEPTION {type(e).__name__}: {e}'
        bad += 1
    print(line)

# Oracle harness (oracle=True), with sysdba() and the consumer positions stubbed: an FRA limit of 0 and a failing
# consumer-position query must be problems; a kept position below the current SCN must bound the cleanup.
ORA_PS = (0, 'verdandi-prot-oracle\n', '')
ORA_STATS = (0, 'verdandi-prot-oracle 1.0%\n', '')
calls = []


def sysdba_stub(limit):
    def f(text, timeout=600):
        if 'v$recovery_file_dest' in text:
            return [f'{limit}|100|0|3']
        if 'current_scn' in text:
            return ['5000']
        if 'v$transaction' in text:
            return []
        if 'v$archived_log' in text:
            calls.append(text)
            return ['0']
        return []
    return f


ora = {
    'oracle FRA limit 0': (sysdba_stub(0), lambda: {'positions': [], 'absent': []}),
    'oracle consumer positions fail': (sysdba_stub(8192), lambda: (_ for _ in ()).throw(RuntimeError('sink down'))),
    'oracle kept position bounds cleanup': (sysdba_stub(8192), lambda: {'positions': [{'scn': 1234}], 'absent': []}),
}
REAL_CURSORS = p.oracle_cursors


def sinks(prot_state, resume):
    """verdandi-cdc-sink holds slot s (commit SCN 2000, restart SCN resume); verdandi-prot-sink is in prot_state."""
    def run(cmd, text=None, timeout=120):
        if cmd[:2] == ['docker', 'ps']:
            return ORA_PS
        if cmd[:2] == ['docker', 'stats']:
            return ORA_STATS
        if cmd[:2] == ['docker', 'inspect']:
            if cmd[-1] == 'verdandi-prot-sink':
                return {'absent': (1, '', 'Error: No such object: verdandi-prot-sink'),
                        'stopped': (0, 'false\n', '')}[prot_state]
            return 0, 'true\n', ''
        if cmd[:3] == ['docker', 'exec', 'verdandi-cdc-sink'] and 'pg_database' in cmd[-1]:
            return 0, '1\n', ''
        if cmd[:3] == ['docker', 'exec', 'verdandi-cdc-sink'] and 'sink_cursor' in cmd[-1]:
            return 0, f's|2000|{resume}\n', ''
        return 0, '', ''
    return run


# The real oracle_cursors() with stubbed sinks: the restart SCN below the commit SCN must bound the cleanup; a stopped
# protect sink or a restart value that is not a number must refuse it.
ora_sinks = {
    'oracle restart SCN below commit SCN': ('absent', '1500', 1500),
    'oracle protect sink stopped': ('stopped', '1500', None),
    'oracle restart SCN not a number': ('absent', 'abc', None),
}
for name, (sd, cur) in ora.items():
    p.run, p.sysdba, p.oracle_cursors, calls[:] = stub({'docker ps': ORA_PS, 'docker stats': ORA_STATS}), sd, cur, []
    want_pass = name == 'oracle kept position bounds cleanup'
    try:
        r = p.preflight(oracle=True)
        c = r.get('oracle_fra', {}).get('cleanup')
        line = f'{name}: passed={r["passed"]} problems={r["problems"]} cleanup={c}'
        bad += r['passed'] != want_pass or (want_pass and not (isinstance(c, dict) and c['bound_scn'] == 1234
                                                                and 'next_change# < 1234' in calls[0]))
    except Exception as e:  # noqa: BLE001
        line = f'{name}: EXCEPTION {type(e).__name__}: {e}'
        bad += 1
    print(line)
for name, (prot, resume, want) in ora_sinks.items():
    p.run, p.sysdba, p.oracle_cursors, calls[:] = sinks(prot, resume), sysdba_stub(8192), REAL_CURSORS, []
    try:
        r = p.preflight(oracle=True)
        c = r.get('oracle_fra', {}).get('cleanup')
        line = f'{name}: passed={r["passed"]} problems={r["problems"]} cleanup={c}'
        if want is None:
            bad += r['passed'] or isinstance(c, dict) or bool(calls)
        else:
            bad += not (r['passed'] and isinstance(c, dict) and c['bound_scn'] == want and f'next_change# < {want}' in calls[0])
    except Exception as e:  # noqa: BLE001
        line = f'{name}: EXCEPTION {type(e).__name__}: {e}'
        bad += 1
    print(line)
print('MOCK CHECK ' + ('OK' if not bad else f'FAILED ({bad})'))
sys.exit(1 if bad else 0)
