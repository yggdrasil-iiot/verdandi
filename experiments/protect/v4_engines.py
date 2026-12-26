"""Engine profiles for the v4 fast design (plan v4 draft §4): the conditions of each engine, its source
containers, and the few source queries the runner needs beyond the protect_<engine>.py environments
(cdc_audit tokens and counts, the condition assertion, reset covariates).

Every query here is bounded by a timeout and returns None on failure or timeout, so a slow source is
an observation failure, never a hang.
"""
import importlib, subprocess

import protect_env as pe

ENGINES = {
    'mysql': {'module': 'protect_mysql', 'conditions': ['C0', 'C1', 'C2', 'C3'], 'base': 'C1', 'sources': ('source', 'replica')},
    'mssql': {'module': 'protect_mssql', 'conditions': ['C0', 'C1b', 'C2'], 'base': 'C1b', 'sources': ('primary',)},
    'oracle': {'module': 'protect_oracle', 'conditions': ['C0', 'C1b', 'C2'], 'base': 'C1b', 'sources': ('primary',)},
}
COLLECTOR_CONDS = ('C2', 'C3')


def env(engine):
    return importlib.import_module(ENGINES[engine]['module'])


def comparisons(engine):
    """Confirmatory comparisons as (A, B) pairs, read B - A: the logging step, then each collector step."""
    e = ENGINES[engine]
    base = e['base']
    return [('C0', base)] + [(base, c) for c in e['conditions'] if c in COLLECTOR_CONDS]


def source_names(engine):
    m = env(engine)
    return {n: m.NODES[n]['name'] for n in ENGINES[engine]['sources']}


def _run(cmd, text, timeout):
    try:
        r = subprocess.run(cmd, input=text, capture_output=True, text=True, timeout=max(1.0, timeout))
    except subprocess.TimeoutExpired:
        return None
    return r.stdout if r.returncode == 0 else None


def source_query(engine, text, timeout=60.0):
    """One query on the source node (the node the load writes to); stdout, or None."""
    m = env(engine)
    if engine == 'mysql':
        cmd = ['docker', 'exec', '-i', m.NODES['source']['name'], 'mysql', '-h127.0.0.1', '-uroot', f'-p{m.PW}', '-N', '-B']
        return _run(cmd, text, timeout)
    if engine == 'mssql':
        return _run(['docker', 'exec', '-i', m.NAME, *m.SQLCMD, '-d', 'verdandicdc'], 'SET NOCOUNT ON;\n' + text, timeout)
    out = _run(['docker', 'exec', '-i', m.NAME, 'sqlplus', '-s', '/', 'as', 'sysdba'],
               m.Q + 'ALTER SESSION SET CONTAINER = FREEPDB1;\n' + text, timeout)
    return None if out is None or 'ORA-' in out or 'SP2-' in out else out


AUDIT = {'mysql': 'verdandicdc.cdc_audit', 'mssql': 'dbo.cdc_audit', 'oracle': 'verdandi.cdc_audit'}
SRC = {'mysql': 'verdandicdc.cdc_src', 'mssql': 'dbo.cdc_src', 'oracle': 'verdandi.cdc_src'}


def audit_tokens(engine, timeout=60.0):
    """The source's cdc_audit token set, or None."""
    out = source_query(engine, f'SELECT token FROM {AUDIT[engine]};', timeout)
    return None if out is None else set(out.split())


def audit_count(engine, timeout=5.0):
    out = source_query(engine, f'SELECT COUNT(*) FROM {AUDIT[engine]};', timeout)
    try:
        return int(out.split()[-1])
    except (AttributeError, IndexError, ValueError):
        return None


def sink_count(timeout=5.0):
    """Tokens in the sink's sink_audit (0 before the collector has created the table), or None."""
    try:
        r = subprocess.run(['docker', 'exec', pe.NODES['sink']['name'], 'psql', '-U', 'postgres', '-d', 'verdandisink', '-tAc',
                            "SELECT CASE WHEN to_regclass('sink_audit') IS NULL THEN 0 ELSE (SELECT count(*) FROM sink_audit) END"],
                           capture_output=True, text=True, timeout=max(0.5, timeout))
    except subprocess.TimeoutExpired:
        return None
    try:
        return int(r.stdout.strip()) if r.returncode == 0 else None
    except ValueError:
        return None


def condition_state(engine):
    """What the condition assertion compares, read from the source."""
    m = env(engine)
    if engine == 'mysql':
        return {n: m.sql(n, 'SELECT @@binlog_row_metadata', check=False) for n in ('source', 'replica')}
    if engine == 'mssql':
        return {'cdc_enabled': m.cdc_enabled()}
    db, tables = m.supplemental()
    return {'db_minimal': db, 'tables_all_columns': tables}


def condition_ok(engine, cond, state):
    """The source is in the logging state of `cond` (C2/C3 need the base condition's logging)."""
    logging = 'C0' if cond == 'C0' else ENGINES[engine]['base']
    if engine == 'mysql':
        want = 'MINIMAL' if logging == 'C0' else 'FULL'
        return all(v == want for v in state.values())
    if engine == 'mssql':
        return state['cdc_enabled'] is (logging != 'C0')
    return (state['db_minimal'], state['tables_all_columns']) == (('NO', 0) if logging == 'C0' else ('YES', 2))


def reset_covariates(engine):
    out = source_query(engine, f'SELECT COUNT(*) FROM {SRC[engine]};', 120)
    try:
        return {'rows': int(out.split()[-1])}
    except (AttributeError, IndexError, ValueError):
        return {'rows': None}


def between_blocks(engine):
    """The reset before every block, the same in every condition. Oracle also runs its archive cleanup
    here (plan v2.1 §6: the same periodic cleanup in every condition), so archived redo cannot fill the
    Docker drive over a long run; its cadence is once per block [파일럿 후 확정]."""
    m = env(engine)
    if engine == 'oracle':
        m.archive_cleanup()
    m.between_blocks()


def enter(engine, cond, d, trace=False):
    """Put the source into `cond`'s logging state and, for C2/C3, start the collector (returns once
    streaming has started)."""
    m = env(engine)
    m.condition('C0' if cond == 'C0' else ENGINES[engine]['base'])
    if cond in COLLECTOR_CONDS:
        m.collector_start(cond, d, trace)


def force_resync(engine, d, cond='C2'):
    """C4: stop the collector (its log kept), delete the sink cursor, start a new collector, which
    takes the initial-sync path again. Same steps as protect_env.force_resync for PostgreSQL."""
    m = env(engine)
    pe.sh('docker', 'stop', '-t', '10', pe.COLLECTOR, check=False)
    pre = pe.sh('docker', 'logs', pe.COLLECTOR, check=False)
    with open(f'{pe.host_path(d)}/collector-pre-resync.log', 'w') as f:
        f.write(pre.stdout + pre.stderr)
    m.collector_stop()
    pe.psql('sink', f"DELETE FROM sink_cursor WHERE slot='{pe.SLOT}'", db='verdandisink', check=False)
    pe.event(action='force_resync_begin', engine=engine)
    m.collector_start(cond, d)
    pe.event(action='force_resync_streaming', engine=engine)
