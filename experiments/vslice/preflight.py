"""Measurement preflight: refuse to start a measurement while the host already carries a leftover load.

On 2026-11-14 a cut SELECT without a server-side limit kept running on the MySQL source for about 6 hours and slowed every
later reconciler run on the host, MySQL and Oracle alike (MySQL R3 545.6-567.6 s against 411.9-421.9 s after the KILL;
docs/RECONCILE-SLOWDOWN-CAUSE-20261114.md).
It was found only after the runs. The preflight looks before a run:

- statements running longer than VERDANDI_PREFLIGHT_STMT_S (default 60 s) on every Verdandi database container that is up
  (PostgreSQL primary, standby and sink, MySQL source and replica, SQL Server, Oracle), the check's own session excluded;
- each Verdandi container's CPU (docker stats, VERDANDI_PREFLIGHT_SAMPLES samples), over VERDANDI_PREFLIGHT_CPU_PCT
  (default 50) in every sample;
- for an Oracle harness only (oracle=True): archived redo is deleted with RMAN first, but only when everything above
  passed and no other user session is connected to the Oracle instance, and only archived logs older than
  VERDANDI_ARCHIVE_KEEP_MIN (default 60) minutes that end before every kept consumer position of the instance
  (ORACLE_CURSORS: sink_cursor on each consumer's own sink, stopped consumers too, at the smaller of the restart SCN
  in resume and the commit SCN in src_pos; a position that cannot be checked refuses the cleanup) and before the
  oldest open transaction (V$TRANSACTION); then FRA use over
  VERDANDI_PREFLIGHT_FRA_PCT (default 50) of the limit fails. Other harnesses leave the Oracle archive alone.

A check that cannot be made (docker unavailable, a query error, a timeout, fewer CPU samples than asked) is a problem too:
a missing measurement never passes. The check's own queries carry a server-side limit where the engine has one
(PostgreSQL statement_timeout, MySQL MAX_EXECUTION_TIME); statement text is flattened to one line before parsing.

The result goes to <out>/preflight.json and into the summary; a failure stops the harness (exit 78). The harnesses call
require() right after parsing their arguments, before their set-up (Slice, reset) and before any process of the run.
VERDANDI_PREFLIGHT=off skips the checks (recorded as skipped), for diagnosing the preflight itself.

Host state, recorded and never judged (docs/HOST-CALIBRATION-20261115.md): after the checks, host_before in
preflight.json holds the Windows power scheme (powercfg /getactivescheme), the power-mode overlay (powrprof), AC or
battery (GetSystemPowerStatus), VERDANDI_HOST_SAMPLES (default 5) one-second samples of
\\Processor Information(_Total)\\% Processor Performance and % Processor Time (typeperf), and a fixed-work in-memory
CPU calibration: two single-threaded kernels (a pure-Python integer loop and SHA-256 over a 1 MiB buffer), each run
VERDANDI_CALIBRATION_REPS (default 5) times, with wall time (perf_counter) and process CPU time (process_time) per rep
and the logical processors it started and ended on. The harnesses call after() once their processes have stopped:
the same record as host_after in preflight.json and in the summary; a passed require() also registers an exit
hook that writes host_after (marked at_exit) when the harness ends without reaching its own call. A part that cannot be read is recorded under
errors; none of it is a problem and none of it fails the preflight, also when the checks are skipped.

Run-wide host load (hostrun.py, docs/HOST-RUN-SAMPLER-20261115.md): a passed preflight called with sample=True (the
harnesses' require()) starts a 5-second typeperf sampler of % Processor Time, % Processor Performance and the summed
% Processor Time of processes not belonging to the run (names not kept) after host_before; after() stops it before
host_after and writes host_run (n / mean / median / p90 per series, start / end, samples, errors and the provisional,
Oracle-only quiet flag) into preflight.json; host_run(out) gives the short form for the summary. The sampler never fails
the preflight or the run.

Collector build (collector=(main class, configuration), the harnesses' require(); docs/PREFLIGHT-COLLECTOR-BUILD-20261116.md):
src/intake-pg/target is not in git and the TLS trust store is not either, so a new worktree has neither until
`mvn package` runs and experiments/vslice/tls/oracle-truststore.p12 is placed (PR #67: oracle-hostcal-prE2-1 ended on
ClassNotFoundException after the RMAN cleanup had run, -3 on an unreadable trust store). Before the Oracle block, so a
problem here also skips the archive cleanup, the preflight checks that every src/main/java/**/X.java has its
target/classes/**/X.class not older than the source, the main class among them, that target/lib holds the
<artifactId>-<version>.jar of every compile/runtime dependency declared in pom.xml, and, when the configuration names
ssl_truststore (resolved against the configuration file's directory, as OracleMain does), that the file can be read. The record (class tree
sha256, as observations/collector-build.txt of calibrated-r3-repeat-20261115, and the trust store's sha256) goes to
preflight.json and the summary.

python preflight.py [--out DIR] [--oracle [--no-cleanup]] [--collector MAIN CONFIG]   # the same checks by hand
python preflight.py --host LABEL                                                       # only the host record (no checks), printed
"""
import argparse
import ast
import atexit
import csv
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import statistics
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import hostrun

STMT_S = int(os.environ.get('VERDANDI_PREFLIGHT_STMT_S', '60'))
CPU_PCT = float(os.environ.get('VERDANDI_PREFLIGHT_CPU_PCT', '50'))
SAMPLES = int(os.environ.get('VERDANDI_PREFLIGHT_SAMPLES', '3'))
FRA_PCT = float(os.environ.get('VERDANDI_PREFLIGHT_FRA_PCT', '50'))
KEEP_MIN = int(os.environ.get('VERDANDI_ARCHIVE_KEEP_MIN', '60'))
CAL_REPS = None  # VERDANDI_CALIBRATION_REPS, read when a host record is made (host_int)
HOST_SAMPLES = None  # VERDANDI_HOST_SAMPLES, likewise
LIMIT_MS = 20000  # server-side limit of the check's own queries
EXIT = 78

PG = ('verdandi-cdc-primary', 'verdandi-cdc-standby', 'verdandi-cdc-sink')
MYSQL = ('verdandi-cdc-mysql', 'verdandi-cdc-mysql-replica')
MSSQL = 'verdandi-cdc-mssql'
ORACLE = 'verdandi-prot-oracle'
FIELDS = ('id', 'user', 'db', 'seconds', 'text')
INTAKE = Path(__file__).resolve().parents[2] / 'src' / 'intake-pg'  # cdc_matrix.INTAKE, without importing it (const())
BUILD_HINT = 'run `mvn package` in src/intake-pg'


def run(cmd, text=None, timeout=120):
    r = subprocess.run(cmd, input=text, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout)
    return r.returncode, r.stdout, r.stderr


def rows(out, sep, fields=FIELDS):
    """One row per line, exactly len(fields) fields (the queries flatten statement text to one line)."""
    got = [r.split(sep, len(fields) - 1) for r in out.splitlines() if r.strip()]
    bad = [r for r in got if len(r) != len(fields)]
    if bad:
        raise RuntimeError(f'unparsable row: {sep.join(bad[0])[:200]}')
    return [dict(zip(fields, r)) for r in got]


def up():
    rc, out, err = run(['docker', 'ps', '--format', '{{.Names}}'])
    if rc:
        raise RuntimeError(f'docker ps failed: {(err or out).strip()[-300:]}')
    return {n for n in out.split() if n.startswith('verdandi-')}


def pg_long(c):
    rc, out, err = run(['docker', 'exec', c, 'psql', '-U', 'postgres', '-d', 'postgres', '-v', 'ON_ERROR_STOP=1', '-qtAF', '|',
                        '-c', f"SET statement_timeout = {LIMIT_MS}",
                        '-c', "SELECT pid, usename, datname, extract(epoch FROM now() - query_start)::int, "
                              "left(regexp_replace(query, '[[:space:]|]+', ' ', 'g'), 160) "
                              "FROM pg_stat_activity WHERE backend_type = 'client backend' AND state = 'active' "
                              f"AND pid <> pg_backend_pid() AND now() - query_start > interval '{STMT_S} seconds' "
                              "ORDER BY 4 DESC"])
    if rc:
        raise RuntimeError((err or out).strip()[-300:])
    return rows(out, '|')


def mysql_long(c):
    pw = mysql_pw()
    # 'Execute' is a prepared statement run over the binary protocol; 'Query' covers text statements.
    rc, out, err = run(['docker', 'exec', '-i', c, 'mysql', '-h127.0.0.1', '-uroot', f'-p{pw}', '-N', '-B', '--raw'],
                       text=f"SELECT /*+ MAX_EXECUTION_TIME({LIMIT_MS}) */ id, user, coalesce(db, ''), time, "
                            "left(regexp_replace(coalesce(info, ''), '[[:space:]]+', ' '), 160) "
                            "FROM information_schema.PROCESSLIST WHERE command IN ('Query', 'Execute') "
                            f"AND id <> CONNECTION_ID() AND user NOT IN ('event_scheduler', 'system user') AND time > {STMT_S} "
                            "ORDER BY time DESC")
    if rc:
        raise RuntimeError((err or out).strip()[-300:])
    return rows(out, '\t')


def mssql_long():
    SQLCMD = ['/opt/mssql-tools18/bin/sqlcmd', '-C', '-S', 'localhost', '-U', 'sa', '-P',  # as mes_env_mssql.SQLCMD
              const(Path(__file__).resolve().parent / 'mes_env_mssql.py', 'SA_PW'), '-h', '-1', '-W', '-b']
    # SQL Server has no server-side statement limit; this is a DMV read, bounded by the client timeout of run().
    q = ("SET NOCOUNT ON; SELECT CONCAT(r.session_id, '|', s.login_name, '|', DB_NAME(r.database_id), '|', "
         "r.total_elapsed_time / 1000, '|', LEFT(REPLACE(REPLACE(REPLACE(REPLACE(t.text, CHAR(13), ' '), CHAR(10), ' '), "
         "CHAR(9), ' '), '|', ' '), 160)) FROM sys.dm_exec_requests r "
         "JOIN sys.dm_exec_sessions s ON s.session_id = r.session_id CROSS APPLY sys.dm_exec_sql_text(r.sql_handle) t "
         f"WHERE s.is_user_process = 1 AND r.session_id <> @@SPID AND r.total_elapsed_time > {STMT_S * 1000} "
         "AND s.program_name NOT LIKE 'SQLAgent%' ORDER BY r.total_elapsed_time DESC")
    rc, out, err = run(['docker', 'exec', MSSQL, *SQLCMD, '-Q', q])
    if rc:
        raise RuntimeError((err or out).strip()[-300:])
    return rows(out, '|')


def sysdba(text, timeout=600):
    rc, out, err = run(['docker', 'exec', '-i', ORACLE, 'sqlplus', '-s', '/', 'as', 'sysdba'],
                       'SET HEADING OFF FEEDBACK OFF PAGESIZE 0 LINESIZE 2000 TRIMSPOOL ON TRIMOUT ON\n' + text + '\nEXIT\n', timeout)
    if rc or re.search(r'^(ORA|SP2)-\d+', out, re.M):
        raise RuntimeError(f'{ORACLE}: {(out + err).strip()[-500:]}')
    return [x.strip() for x in out.splitlines() if x.strip()]


def oracle_long():
    # Oracle has no per-statement server limit for a plain SELECT; this is a V$ read, bounded by the client timeout.
    r = sysdba("SELECT s.sid || '|' || s.username || '|' || s.program || '|' || s.last_call_et || '|' || "
               "SUBSTR(REPLACE(REPLACE(REPLACE(q.sql_text, CHR(10), ' '), CHR(13), ' '), '|', ' '), 1, 160) "
               "FROM v$session s LEFT JOIN v$sql q ON q.sql_id = s.sql_id AND q.child_number = 0 "
               "WHERE s.type = 'USER' AND s.status = 'ACTIVE' AND s.username IS NOT NULL "
               f"AND s.sid <> SYS_CONTEXT('USERENV', 'SID') AND s.last_call_et > {STMT_S} ORDER BY s.last_call_et DESC;")
    return rows('\n'.join(r), '|', ('id', 'user', 'program', 'seconds', 'text'))


def oracle_others():
    """Other user sessions on the instance (anything that might still read the archive)."""
    r = sysdba("SELECT s.sid || '|' || s.username || '|' || s.program FROM v$session s WHERE s.type = 'USER' "
               "AND s.username IS NOT NULL AND s.sid <> SYS_CONTEXT('USERENV', 'SID');")
    return rows('\n'.join(r), '|', ('id', 'user', 'program'))


def fra():
    r = sysdba("SELECT ROUND(space_limit / 1048576, 1) || '|' || ROUND(space_used / 1048576, 1) || '|' || "
               "ROUND(space_reclaimable / 1048576, 1) || '|' || number_of_files FROM v$recovery_file_dest;")
    lim, used, recl, files = r[0].split('|')
    got = {'limit_mb': float(lim), 'used_mb': float(used), 'reclaimable_mb': float(recl), 'files': int(files)}
    if got['limit_mb'] <= 0:
        raise RuntimeError(f'FRA limit is {got["limit_mb"]} MB (no recovery area?)')
    return got


# Every consumer position kept for verdandi-prot-oracle, as (sink container, sink database, slot or None for every slot):
# the vslice Oracle collector (experiments/cdc/engine_oraclemes.py, sink_db verdandivs_oracle on verdandi-cdc-sink) and
# the protect harness (experiments/protect/protect_env.py SLOT 'prot' in verdandisink on its own sink verdandi-prot-sink,
# SINK_DSN). verdandisink_oracle belongs to the other instance verdandi-cdc-oracle (engine_oracle.py).
ORACLE_CURSORS = (('verdandi-cdc-sink', 'verdandivs_oracle', None), ('verdandi-prot-sink', 'verdandisink', 'prot'))


def oracle_cursors():
    """The SCN each kept consumer needs, whether or not the consumer runs: the smaller of the connector's restart SCN
    (sink_cursor.resume, written by OracleMain; '' before the first restart point) and the commit SCN in the first 8
    bytes of sink_cursor.src_pos. Only a sink container that does not exist, a database it does not have, or a database
    without sink_cursor (dropped by Slice.reset, not yet created by a collector) keeps no position (recorded as absent). A sink that exists but cannot be read (stopped, query error) or a restart value
    that is not a number raises: the position cannot be checked, so the cleanup is refused."""
    out, absent = [], []
    for box, db, slot in ORACLE_CURSORS:
        rc, state, err = run(['docker', 'inspect', '-f', '{{.State.Running}}', box])
        if rc and re.search(r'no such (object|container)', err + state, re.I):
            absent.append(f'{box}: no container')
            continue
        if rc or state.strip() != 'true':
            raise RuntimeError(f'{box}: position not checkable (running={state.strip() or "?"}) '
                               f'{(err or "").strip()[-200:]}'.strip())
        rc, have, err = run(['docker', 'exec', box, 'psql', '-U', 'postgres', '-d', 'postgres', '-qtAc',
                             f"SELECT 1 FROM pg_database WHERE datname = '{db}'"])
        if rc:
            raise RuntimeError(f'{box}: ' + (err or have).strip()[-300:])
        if not have.strip():
            absent.append(f'{box}/{db}: no database')
            continue
        # Slice.reset drops sink_cursor and the collector creates it again at its start (CREATE TABLE IF NOT EXISTS,
        # src/intake-pg Main.java): no table means no collector wrote a position since the last reset.
        rc, tbl, err = run(['docker', 'exec', box, 'psql', '-U', 'postgres', '-d', db, '-qtAc',
                            "SELECT to_regclass('public.sink_cursor') IS NOT NULL"])
        if rc or tbl.strip() not in ('t', 'f'):
            raise RuntimeError(f'{box}/{db}: ' + (err or tbl).strip()[-300:])
        if tbl.strip() == 'f':
            absent.append(f'{box}/{db}: no sink_cursor table')
            continue
        where = f" WHERE slot = '{slot}'" if slot else ''
        rc, got, err = run(['docker', 'exec', box, 'psql', '-U', 'postgres', '-d', db, '-v', 'ON_ERROR_STOP=1',
                            '-qtAF', '|', '-c', f'SET statement_timeout = {LIMIT_MS}', '-c',
                            "SELECT slot, ('x' || substr(encode(src_pos, 'hex'), 1, 16))::bit(64)::bigint, resume "
                            "FROM sink_cursor" + where + ' ORDER BY 2'])
        if rc:
            raise RuntimeError(f'{box}/{db}: ' + (err or got).strip()[-300:])
        found = rows(got, '|', ('slot', 'commit_scn', 'resume'))
        if slot and not found:
            absent.append(f'{box}/{db}: no slot {slot}')
        for x in found:
            r = x['resume'].strip()
            if r and not r.isdigit():
                raise RuntimeError(f'{box}/{db} slot {x["slot"]}: restart SCN {r[:40]!r} is not a number')
            if not x['commit_scn'].strip().isdigit():
                raise RuntimeError(f'{box}/{db} slot {x["slot"]}: commit SCN {x["commit_scn"][:40]!r} is not a number')
            scn = min(int(x['commit_scn']), int(r)) if r else int(x['commit_scn'])
            out.append({'container': box, 'db': db, 'slot': x['slot'], 'commit_scn': int(x['commit_scn']),
                        'restart_scn': int(r) if r else None, 'scn': scn})
    return {'positions': out, 'absent': absent}


def archive_cleanup(cursors):
    """RMAN deletes archived redo older than KEEP_MIN minutes that ends before every kept consumer position (cursors,
    stopped consumers included, each at the smaller of its restart and commit SCN) and before the oldest open transaction: protect_oracle.py archive_cleanup()'s bound,
    taken over every consumer of the instance instead of one slot."""
    bound = int(sysdba('SELECT current_scn FROM v$database;')[0])
    for c in cursors['positions']:
        bound = min(bound, c['scn'])
    oldest = sysdba('SELECT MIN(start_scn) FROM v$transaction;')
    if oldest and oldest[0].isdigit():
        bound = min(bound, int(oldest[0]))
    seq = int(sysdba(f"SELECT NVL(MAX(sequence#), 0) FROM v$archived_log WHERE deleted = 'NO' AND name IS NOT NULL "
                     f"AND next_change# < {bound} AND completion_time < SYSDATE - {KEEP_MIN} / 1440;")[0])
    deleted = 0
    if seq > 0:
        rc, out, err = run(['docker', 'exec', '-i', ORACLE, 'rman', 'target', '/'],
                           f'DELETE NOPROMPT ARCHIVELOG SEQUENCE BETWEEN 1 AND {seq} THREAD 1;\nEXIT;\n', 1800)
        m = re.search(r'Deleted (\d+) objects', out)
        if rc and not re.search(r'no object matched|specification does not match', out, re.I):
            raise RuntimeError(f'rman: {(out + err).strip()[-500:]}')
        deleted = int(m.group(1)) if m else 0
    return {'bound_scn': bound, 'through_sequence': seq, 'deleted': deleted}


def tree_sha256(root):
    """sha256 over the listing `find . -type f | sort | xargs sha256sum` prints in root under Git Bash ('<sha256> *./<path>'
    lines, sorted by path), the hash observations/collector-build.txt of calibrated-r3-repeat-20261115 recorded, and the
    file count."""
    files = sorted((f'./{f.relative_to(root).as_posix()}', f) for f in Path(root).rglob('*') if f.is_file())
    lines = ''.join(f'{hashlib.sha256(f.read_bytes()).hexdigest()} *{rel}\n' for rel, f in files)
    return hashlib.sha256(lines.encode()).hexdigest(), len(files)


def pom_jars(pom):
    """<artifactId>-<version>.jar of every dependency of pom.xml that is on the runtime classpath (scope compile, runtime
    or none), ${property} references in artifactId, version and scope resolved from <properties> (nested references
    too). A reference left unresolved, or a dependency without a version (a managed version), raises: the jar name
    cannot be known, so the check cannot be made. Classifiers and types other than jar are not supported (raise)."""
    ns = {'m': 'http://maven.apache.org/POM/4.0.0'}
    root = ET.parse(pom).getroot()
    pe = root.find('m:properties', ns)
    props = {e.tag.split('}')[-1]: (e.text or '').strip() for e in (list(pe) if pe is not None else [])}

    def value(d, tag, default=''):
        v = (d.findtext(f'm:{tag}', default, ns) or default).strip()
        for _ in range(10):
            v2 = re.sub(r'\$\{([^}]+)\}', lambda m: props.get(m.group(1), m.group(0)), v)
            if v2 == v:
                break
            v = v2
        if '${' in v:
            raise RuntimeError(f'pom.xml: unresolved property in {tag} {v!r}')
        return v

    out = []
    for d in root.findall('m:dependencies/m:dependency', ns):
        if value(d, 'scope', 'compile') not in ('compile', 'runtime'):
            continue
        art, ver = value(d, 'artifactId'), value(d, 'version')
        if not ver:
            raise RuntimeError(f'pom.xml: {art} has no version (managed versions are not supported)')
        if value(d, 'classifier') or value(d, 'type', 'jar') != 'jar':
            raise RuntimeError(f'pom.xml: {art} has a classifier or a type other than jar (not supported)')
        out.append(f'{art}-{ver}.jar')
    return out


def jtrim(s):
    """String.trim of Java: removes characters up to U+0020 at both ends (str.strip would also remove U+2003 and others)."""
    return s.strip(''.join(chr(c) for c in range(0x21)))


def java_properties(text):
    """The key-value pairs java.util.Properties.load reads from text (the collector loads its configuration so, Main.java):
    comment lines (# or ! first), continuation lines (an odd number of trailing backslashes), key ends at the first
    unescaped '=', ':' or whitespace, escapes (\\t \\n \\r \\f \\uXXXX, \\ before any other character), the last value of a key
    wins. Lines end only at CR, LF or CRLF (str.splitlines would also split at a form feed and others); a malformed
    \\uXXXX raises ValueError as Properties.load raises IllegalArgumentException (a check failure, never a pass). A text
    that ends right after a continuation (a trailing odd backslash, or one followed only by LF or a lone CR, not CRLF)
    gives the logical line read so far even when it is empty (an empty key), as Properties.load does (Java 25 observed,
    evidence scripts/props-compat.py)."""
    return {key: value for _, _, key, value in java_entries(text)}


def java_entries(text):
    """The logical lines of text as java_properties reads them, in order: (start, end, key, value), text[start:end]
    being the physical lines the logical line spans (line ends included); src/properties.go javaProperties is the
    same reader in Go."""
    lines, cur, start = [], None, 0
    parts = re.split(r'(\r\n|\r|\n)', text)  # pieces at even indexes, the terminator after each at the odd ones
    pos = 0
    for n in range(0, len(parts), 2):
        raw = parts[n]
        at, pos = pos, pos + len(raw) + (len(parts[n + 1]) if n + 1 < len(parts) else 0)
        if n == len(parts) - 1 and raw == '' and n > 0 and cur == '':
            if parts[n - 1] != '\r\n':  # the text ended right after a continuation line end
                lines.append((start, len(text), cur))
            cur = None
            break
        line = raw.lstrip(' \t\f')
        if not cur and (not line or line[0] in '#!'):  # also after a continuation that added nothing (Properties.load)
            cur = None
            continue
        trail = len(line) - len(line.rstrip('\\'))
        cont = trail % 2 == 1
        if cont:
            line = line[:-1]
        if cur is None:
            cur, start = line, at
        else:
            cur += line
        if not cont:
            lines.append((start, pos, cur))
            cur = None
    if cur is not None:
        lines.append((start, len(text), cur))
    esc = {'t': '\t', 'n': '\n', 'r': '\r', 'f': '\f'}

    def unescape(x):
        out, i = [], 0
        while i < len(x):
            c = x[i]
            if c == '\\' and i + 1 < len(x):
                n = x[i + 1]
                if n == 'u':
                    if not re.fullmatch(r'[0-9a-fA-F]{4}', x[i + 2:i + 6]):
                        raise ValueError(f'configuration: malformed \\uxxxx encoding {x[i:i + 6]!r}')
                    out.append(chr(int(x[i + 2:i + 6], 16)))
                    i += 6
                    continue
                out.append(esc.get(n, n))
                i += 2
                continue
            out.append(c)
            i += 1
        # Java strings are UTF-16: an escaped surrogate pair (😀) is one character, as Python reads it here
        return ''.join(out).encode('utf-16-le', 'surrogatepass').decode('utf-16-le', 'surrogatepass')

    entries = []
    for s, e, line in lines:
        i = 0
        while i < len(line):
            c = line[i]
            if c == '\\':
                i += 2
                continue
            if c in '=: \t\f':
                break
            i += 1
        key, rest = line[:i], line[i:].lstrip(' \t\f')
        if rest[:1] in ('=', ':'):
            rest = rest[1:].lstrip(' \t\f')
        entries.append((s, e, unescape(key), unescape(rest)))
    return entries


def read_config(path):
    """The collector's configuration file as Main reads it (Files.newBufferedReader + Properties.load): strict UTF-8,
    line ends kept (read_text would turn CRLF into LF, which changes the end-of-text rule of java_properties)."""
    return java_properties(Path(path).read_bytes().decode('utf-8'))


def rebase_truststore(text, original):
    """The text of a collector configuration copied away from the file original (a harness reads original, edits it
    and writes the copy into its out-dir), with the trust store original names kept: OracleMain and SqlServerMain
    resolve ssl_truststore against the directory of the file they read, so the effective value of original (read as
    the collector reads it, read_config, before any edit of the harness; trimmed like String.trim) is resolved against
    original's directory as they would and appended as the last ssl_truststore line, which Properties.load lets win
    over any earlier spelling in text. The empty line before it ends a continuation text may end with; when text ended
    in an empty continued line (which gives the empty key at the end of the text), the empty key is written again with
    its value, so every other key reads as in text. Values are written in ASCII (\\uXXXX outside U+0020-U+007E, a
    character above U+FFFF as its UTF-16 surrogate pair as Java reads it, backslash and a leading space escaped), so the
    file's encoding does not matter. The line is written also when original names no trust store (an empty value): a
    later edit of the copy that removes lines (collector-supervise's intakeConfig removes columns and approval_version
    lines, continued ones included) could otherwise bring out an ssl_truststore line text hides in a continuation
    (external review of PR #75, round 7)."""
    props = java_properties(text)
    path = original_truststore(original)
    out = text + '\n\n# trust store of the original configuration, as an absolute path (preflight.rebase_truststore)\n' \
        f'ssl_truststore={jescape(path)}\n'
    if '' in props and java_properties(out).get('') != props['']:
        out += f'={jescape(props[""])}\n'
    return out


def original_truststore(original):
    """The trust store original names (its effective ssl_truststore, trimmed like String.trim), resolved against
    original's directory as OracleMain and SqlServerMain resolve it, as a POSIX path; '' when it names none."""
    value = jtrim(read_config(original).get('ssl_truststore', ''))
    return Path(os.path.normpath(Path(original).absolute().parent / value)).as_posix() if value else ''


def jescape(v):
    """v as a properties value in ASCII: \\uXXXX outside U+0020-U+007E (a character above U+FFFF as its UTF-16
    surrogate pair, as Java holds it), backslash and a leading space escaped."""
    units = v.encode('utf-16-le', 'surrogatepass')
    out = []
    for i in range(0, len(units), 2):
        u = int.from_bytes(units[i:i + 2], 'little')
        out.append('\\\\' if u == 0x5c else '\\ ' if u == 0x20 and i == 0 else chr(u) if 0x20 <= u <= 0x7e
                   else f'\\u{u:04x}')
    return ''.join(out)


def collector_config(original, out, **values):
    """Writes out, the copy of the collector configuration original a harness hands to the collector or to
    collector-supervise, and returns out. original is read as the collector reads it (read_config: strict UTF-8, line
    ends kept); every logical line whose key is one of values is removed with its continuation lines (java_entries: a
    removal one physical line at a time could bring out the line it continued into as a key of its own); the trust
    store of original is kept (rebase_truststore); key=value is appended for every value that is not None (None only
    removes the key); the text is written as bytes (write_text would turn a kept CRLF into CR CR LF on Windows). The
    written file is read again and must give original's keys with ssl_truststore resolved against original's
    directory and only the keys of values changed; otherwise ValueError, before any collector starts.
    src/schema_check.go intakeRewrite does the same for collector-supervise."""
    text = Path(original).read_bytes().decode('utf-8')
    entries = java_entries(text)
    kept, at = [], 0
    for s, e, key, _ in entries:
        if key in values:
            kept.append(text[at:s])
            at = e
    kept.append(text[at:])
    copy = rebase_truststore(''.join(kept), original)
    for k, v in values.items():
        if v is not None:
            assert re.fullmatch(r'[A-Za-z0-9_]+', k), k
            copy += f'{k}={jescape(str(v))}\n'
    Path(out).write_bytes(copy.encode('utf-8'))
    want = java_properties(text)
    for k in values:
        want.pop(k, None)
    want['ssl_truststore'] = original_truststore(original)
    want.update({k: str(v) for k, v in values.items() if v is not None})
    got = read_config(out)
    if got != want:
        raise ValueError(f'collector configuration {out}: does not read as {original} with {sorted(values)} replaced: '
                         f'{sorted(set(got.items()) ^ set(want.items()))[:6]}')
    return Path(out)


def collector_build(main_class, config, intake=None):
    """The collector a harness starts (java -cp target/classes;target/lib/* main_class, configuration config): returns
    the record and its problems. A missing or older class file, a missing declared jar or an unreadable trust store is a
    problem; so is anything that cannot be read (a missing measurement never passes)."""
    intake = Path(intake or INTAKE)
    t, problems = intake / 'target', []
    rec = {'main_class': main_class, 'config': str(config)}
    src = intake / 'src' / 'main' / 'java'
    classes = t / 'classes'
    missing, older = [], []
    sources = [j for j in sorted(src.rglob('*.java')) if j.name not in ('package-info.java', 'module-info.java')]
    for j in sources:
        c = classes / j.relative_to(src).with_suffix('.class')
        if not c.is_file():
            missing.append(c.relative_to(classes).as_posix())
        elif c.stat().st_mtime < j.stat().st_mtime:
            older.append(c.relative_to(classes).as_posix())
    rec['sources'] = len(sources)
    # Every class file the last compile created (inner and nested classes included), as maven-compiler-plugin lists them
    created = t / 'maven-status' / 'maven-compiler-plugin' / 'compile' / 'default-compile' / 'createdFiles.lst'
    if created.is_file():
        listed = [x.strip().replace('\\', '/') for x in created.read_text(encoding='utf-8').splitlines() if x.strip()]
        rec['created_files'] = len(listed)
        missing += [x for x in listed if not (classes / x).is_file() and x not in missing]
    elif classes.is_dir():
        problems.append(f'no maven-status createdFiles.lst (not built by maven?); {BUILD_HINT}')
    main = classes / (main_class.replace('.', '/') + '.class')
    if not rec['sources']:
        problems.append(f'no Java source under src/main/java; {BUILD_HINT}')
    if not main.is_file() and main.relative_to(classes).as_posix() not in missing:
        missing.append(main.relative_to(classes).as_posix())
    if missing:
        problems.append(f'not built: {len(missing)} class file(s) missing ({", ".join(missing[:4])}); {BUILD_HINT}')
    if older:
        problems.append(f'stale build: {len(older)} class file(s) older than the source ({", ".join(older[:4])}); {BUILD_HINT}')
    if classes.is_dir():
        rec['classes_tree_sha256'], rec['classes_files'] = tree_sha256(classes)
    jars = pom_jars(intake / 'pom.xml')
    lib = t / 'lib'
    have = {f.name for f in lib.glob('*.jar')} if lib.is_dir() else set()
    rec['lib_files'], rec['declared_jars'] = len(have), len(jars)
    absent = [j for j in jars if j not in have]
    if absent:
        problems.append(f'target/lib lacks {len(absent)} declared jar(s) ({", ".join(absent[:4])}); {BUILD_HINT}')
    cfg = Path(intake / config).absolute()
    props = read_config(cfg)
    value = jtrim(props.get('ssl_truststore', ''))  # OracleMain: cfg.getProperty("ssl_truststore", "").trim()
    if value:
        # OracleMain: Path.of(VERDANDI_INTAKE_CONFIG).toAbsolutePath().getParent().resolve(ts).normalize()
        ts = Path(os.path.normpath(cfg.parent / value))
        try:
            rec['truststore'] = Path(os.path.relpath(ts, intake.parents[1])).as_posix()
        except ValueError:  # another drive: no relative form
            rec['truststore'] = ts.as_posix()
        try:
            rec['truststore_sha256'] = hashlib.sha256(ts.read_bytes()).hexdigest()
        except OSError as e:
            problems.append(f'ssl_truststore {rec["truststore"]} not readable ({type(e).__name__}); place it before the run '
                            '(not in git: docs/HOST-CALIBRATION-20261115.md)')
    return rec, problems


def cpu(names):
    seen = {n: [] for n in names}
    errors = []
    for i in range(SAMPLES):
        rc, out, err = run(['docker', 'stats', '--no-stream', '--format', '{{.Name}} {{.CPUPerc}}', *sorted(names)], timeout=60)
        if rc:
            errors.append((err or out).strip()[-200:])
        for line in out.splitlines():
            m = re.match(r'(\S+) ([\d.]+)%', line)
            if m and m.group(1) in seen:
                seen[m.group(1)].append(float(m.group(2)))
        if i + 1 < SAMPLES:
            time.sleep(2)
    return seen, errors


# Host state: recorded, never judged ------------------------------------------------------------------------------------
CAL_VERSION = 1
CAL_BUF = bytes(range(256)) * 4096  # 1 MiB, the same bytes every run


def cal_py(n):
    """Pure-Python integer work: interpreter dispatch and small-int arithmetic, no allocation that grows."""
    x = 0
    for i in range(n):
        x = (x * 1103515245 + 12345 + i) & 0xFFFFFFFF
    return str(x)


def cal_sha(n):
    """SHA-256 over the same 1 MiB buffer n times, each round chained to the previous digest (native code, in memory)."""
    h = b''
    for _ in range(n):
        m = hashlib.sha256(CAL_BUF)
        m.update(h)
        h = m.digest()
    return h.hex()[:16]


# name: (function, work units, expected check value); a different check value means different work, not a slower host
CAL_KERNELS = {'py_lcg': (cal_py, 4_000_000, '2611398272'), 'sha256_1mib': (cal_sha, 1000, '55b86f60846f1615')}


def host_int(name, default, errors):
    """A positive integer setting of the host record, read when the record is made: a bad value is an error line
    and the default, never an exception (the host record never fails the preflight)."""
    raw = os.environ.get(name, str(default))
    try:
        v = int(raw)
        if v < 1:
            raise ValueError('not positive')
        return v
    except ValueError:
        errors.append(f'{name}={raw[:40]!r} is not a positive integer: {default} used')
        return default


def lp_now():
    """The logical processor the calling thread is on (Windows), else None."""
    try:
        import ctypes
        return int(ctypes.windll.kernel32.GetCurrentProcessorNumber())
    except Exception:  # noqa: BLE001
        return None


def lp_classes():
    """Logical processor -> efficiency class (GetSystemCpuSetInformation; a higher class is a faster core)."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.windll.kernel32
    n = wintypes.ULONG(0)
    k.GetSystemCpuSetInformation(None, 0, ctypes.byref(n), None, 0)
    buf = (ctypes.c_ubyte * n.value)()
    if not k.GetSystemCpuSetInformation(buf, n, ctypes.byref(n), None, 0):
        raise OSError(f'GetSystemCpuSetInformation failed ({ctypes.GetLastError()})')
    raw, o, out = bytes(buf), 0, {}
    while o + 19 <= len(raw):
        size = int.from_bytes(raw[o:o + 4], 'little')
        if size <= 0:
            break
        if int.from_bytes(raw[o + 4:o + 8], 'little') == 0:  # CpuSetInformation
            out[raw[o + 14]] = raw[o + 18]  # LogicalProcessorIndex, EfficiencyClass
        o += size
    return out


def calibration(reps=None):
    """Fixed work, timed: per kernel and rep the wall time, the process CPU time and the logical processors at the
    start and the end. Single-threaded and in memory, so it measures how fast this host runs one thread now."""
    reps = CAL_REPS or host_int('VERDANDI_CALIBRATION_REPS', 5, []) if reps is None else reps
    out = {'version': CAL_VERSION, 'reps': reps, 'python': sys.version.split()[0], 'utc_start': time.time_ns(), 'kernels': {}}
    for name, (fn, work, expect) in CAL_KERNELS.items():
        runs, checks = [], set()
        for _ in range(reps):
            lp0 = lp_now()
            w0, c0 = time.perf_counter_ns(), time.process_time_ns()
            checks.add(fn(work))
            c1, w1 = time.process_time_ns(), time.perf_counter_ns()
            runs.append({'wall_ms': round((w1 - w0) / 1e6, 2), 'cpu_ms': round((c1 - c0) / 1e6, 2), 'lp': [lp0, lp_now()]})
        wall = [r['wall_ms'] for r in runs]
        cpu_ms = [r['cpu_ms'] for r in runs]
        out['kernels'][name] = {
            'work': work, 'check': sorted(checks), 'check_ok': checks == {expect},
            'runs': runs, 'wall_ms_median': statistics.median(wall), 'wall_ms_min': min(wall), 'wall_ms_max': max(wall),
            'cpu_ms_median': statistics.median(cpu_ms), 'cpu_ms_total': round(sum(cpu_ms), 2),
            'wall_ms_total': round(sum(wall), 2),
            'cpu_per_wall': round(sum(cpu_ms) / sum(wall), 4) if sum(wall) else None,
            'spread_pct': round(100 * (max(wall) - min(wall)) / statistics.median(wall), 2) if reps else None}
    out['utc_end'] = time.time_ns()
    return out


def power_state():
    """Power scheme (powercfg), power-mode overlay (powrprof) and AC/battery (GetSystemPowerStatus)."""
    import ctypes
    import uuid
    from ctypes import wintypes
    got, errors = {}, []
    try:
        r = subprocess.run(['powercfg', '/getactivescheme'], capture_output=True, timeout=30)
        text = r.stdout.decode('oem', errors='replace').strip()  # the console code page (Korean Windows: cp949)
        m = re.search(r'([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\s*\((.*)\)', text, re.I)
        got['scheme'] = {'guid': m.group(1).lower() if m else None, 'name': m.group(2) if m else None, 'raw': text,
                         'exit': r.returncode}
        if r.returncode or not m:
            errors.append(f'powercfg: exit {r.returncode}: {text[-200:] or r.stderr.decode("oem", errors="replace")[-200:]}')
    except Exception as e:  # noqa: BLE001
        errors.append(f'powercfg: {type(e).__name__}: {e}')

    class GUID(ctypes.Structure):
        _fields_ = [('b', ctypes.c_ubyte * 16)]
    try:
        p = ctypes.WinDLL('powrprof')
        ov = {}
        for key, fn in (('effective', 'PowerGetEffectiveOverlayScheme'), ('actual', 'PowerGetActualOverlayScheme')):
            g = GUID()
            rc = getattr(p, fn)(ctypes.byref(g))
            ov[key] = str(uuid.UUID(bytes_le=bytes(g.b))) if rc == 0 else f'error {rc}'
        got['overlay'] = ov
    except Exception as e:  # noqa: BLE001
        errors.append(f'overlay: {type(e).__name__}: {e}')

    class SPS(ctypes.Structure):
        _fields_ = [('ac', ctypes.c_ubyte), ('flag', ctypes.c_ubyte), ('pct', ctypes.c_ubyte), ('saver', ctypes.c_ubyte),
                    ('life', wintypes.DWORD), ('full', wintypes.DWORD)]
    try:
        s = SPS()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
            raise OSError('GetSystemPowerStatus failed')
        got['ac_line'] = {0: 'battery', 1: 'ac'}.get(s.ac, 'unknown')
        got['battery_pct'] = None if s.pct == 255 else s.pct
        got['battery_flag'] = s.flag
        got['battery_saver'] = bool(s.saver & 1)
    except Exception as e:  # noqa: BLE001
        errors.append(f'power status: {type(e).__name__}: {e}')
    return got, errors


COUNTERS = (('processor_performance_pct', r'\Processor Information(_Total)\% Processor Performance'),
            ('processor_time_pct', r'\Processor Information(_Total)\% Processor Time'))


def perf_counters(samples=None):
    """samples one-second samples of the two counters (typeperf). The host name in typeperf's header is not kept."""
    samples = HOST_SAMPLES or host_int('VERDANDI_HOST_SAMPLES', 5, []) if samples is None else samples
    r = subprocess.run(['typeperf', *[c for _, c in COUNTERS], '-si', '1', '-sc', str(samples)], capture_output=True,
                       timeout=samples * 5 + 30)
    text = r.stdout.decode('oem', errors='replace')
    rows_ = [x for x in csv.reader(io.StringIO(text)) if len(x) == len(COUNTERS) + 1]
    data = []
    for x in rows_[1:]:  # rows_[0] is the header
        v = {'time': x[0]}
        for (key, _), cell in zip(COUNTERS, x[1:]):
            try:
                v[key] = round(float(cell), 3)
            except ValueError:
                v[key] = None
        data.append(v)
    out = {'counters': [c for _, c in COUNTERS], 'interval_s': 1, 'samples': data}
    for key, _ in COUNTERS:
        vals = [d[key] for d in data if d.get(key) is not None]
        out[key + '_median'] = statistics.median(vals) if vals else None
    if r.returncode or len(data) < samples:
        raise RuntimeError(f'typeperf exit {r.returncode}, {len(data)} of {samples} samples: '
                           f'{(text + r.stderr.decode("oem", errors="replace")).strip()[-200:]}', out)
    return out


def host_state(label):
    """Power state, counters, then the calibration (in that order, so the counters see the host before the
    calibration loads it). Never raises: what cannot be read goes to errors."""
    h = {'label': label, 'utc': time.time_ns(), 'errors': []}
    h['settings'] = {'calibration_reps': CAL_REPS or host_int('VERDANDI_CALIBRATION_REPS', 5, h['errors']),
                     'samples': HOST_SAMPLES or host_int('VERDANDI_HOST_SAMPLES', 5, h['errors'])}
    if sys.platform != 'win32':
        h['errors'].append(f'not recorded on {sys.platform}: power and counters are read with Windows tools')
    else:
        try:
            h['power'], errs = power_state()
            h['errors'] += errs
        except Exception as e:  # noqa: BLE001
            h['errors'].append(f'power: {type(e).__name__}: {e}')
        try:
            h['counters'] = perf_counters(h['settings']['samples'])
        except Exception as e:  # noqa: BLE001
            if isinstance(e, RuntimeError) and len(e.args) > 1:
                h['counters'] = e.args[1]
            h['errors'].append(f'counters: {type(e).__name__}: {str(e.args[0] if e.args else e)[-300:]}')
        try:
            h['lp_efficiency_class'] = lp_classes()
        except Exception as e:  # noqa: BLE001
            h['errors'].append(f'cpu sets: {type(e).__name__}: {e}')
    try:
        h['calibration'] = calibration(h['settings']['calibration_reps'])
    except Exception as e:  # noqa: BLE001
        h['errors'].append(f'calibration: {type(e).__name__}: {e}')
    return h


def host_summary(h):
    """The part of a host record that goes into a harness summary."""
    if not isinstance(h, dict):
        return None
    p, c = h.get('power') or {}, h.get('counters') or {}
    out = {'utc': h.get('utc'), 'scheme': (p.get('scheme') or {}).get('guid'), 'overlay': (p.get('overlay') or {}).get('effective'),
           'ac_line': p.get('ac_line'), 'processor_performance_pct_median': c.get('processor_performance_pct_median'),
           'processor_time_pct_median': c.get('processor_time_pct_median'), 'errors': h.get('errors', [])}
    if h.get('at_exit'):
        out['at_exit'] = True
    for name, k in ((h.get('calibration') or {}).get('kernels') or {}).items():
        out[name] = {'wall_ms_median': k['wall_ms_median'], 'cpu_ms_median': k['cpu_ms_median'],
                     'cpu_per_wall': k['cpu_per_wall'], 'spread_pct': k['spread_pct'], 'check_ok': k['check_ok']}
    return out


AFTER_DONE = set()  # output directories whose host_after is written (out_key)
SAMPLERS = {}  # out_key -> hostrun.Sampler started by preflight(sample=True)
HOST_RUN = {}  # out_key -> host_run record written by after()


def out_key(out):
    """One key per output directory however it is spelled: require() gets the harness argument (a str, often with
    forward slashes), after() the Slice's Path."""
    try:
        return os.path.normcase(str(Path(out).resolve()))
    except Exception:  # noqa: BLE001
        return str(out)


def after(out, at_exit=False):
    """The host record right after a run (the harness calls it once its processes have stopped): host_after in
    <out>/preflight.json and the summary part returned. Never raises and never fails the run."""
    key = out_key(out)
    AFTER_DONE.add(key)
    run = None
    sampler = SAMPLERS.pop(key, None)
    if sampler is not None:  # stopped first: the host_after calibration below would load the host
        try:
            run = sampler.stop()
        except Exception as e:  # noqa: BLE001
            run = {'errors': [f'stop: {type(e).__name__}: {e}']}
        HOST_RUN[key] = run
    try:
        h = host_state('after')
    except Exception as e:  # noqa: BLE001
        h = {'label': 'after', 'utc': time.time_ns(), 'errors': [f'{type(e).__name__}: {e}']}
    if at_exit:
        h['at_exit'] = True  # written by the exit hook: the harness did not reach its own after() call
    try:
        f = Path(out) / 'preflight.json'
        res = json.loads(f.read_text(encoding='utf-8')) if f.exists() else {'type': 'preflight', 'missing_before': True}
        res['host_after'] = h
        if run is not None:
            res['host_run'] = run
        f.write_text(json.dumps(res, indent=1, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
    except Exception as e:  # noqa: BLE001
        h['errors'].append(f'preflight.json: {type(e).__name__}: {e}')
    return host_summary(h)


def host_run(out):
    """The short host_run of a run whose after() was called (None when no sampler ran for it)."""
    return hostrun.short(HOST_RUN.get(out_key(out)))


def check(res, name, fn, *args):
    """Run one check; a check that cannot be made is a problem, never a pass."""
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001  (docker, a query, a timeout: all mean "not measured")
        res['problems'].append(f'{name}: check failed: {type(e).__name__}: {str(e)[-300:]}')
        return {'error': f'{type(e).__name__}: {str(e)[-300:]}'}


def preflight(out=None, oracle=False, cleanup=True, sample=False, collector=None):
    res = {'type': 'preflight', 'utc': time.time_ns(), 'limits': {'statement_s': STMT_S, 'cpu_pct': CPU_PCT, 'samples': SAMPLES,
                                                                   'fra_pct': FRA_PCT, 'archive_keep_min': KEEP_MIN},
           'problems': []}
    if os.environ.get('VERDANDI_PREFLIGHT', '').lower() == 'off':
        res['skipped'] = 'VERDANDI_PREFLIGHT=off'
    else:
        names = check(res, 'docker', up)
        names = names if isinstance(names, set) else set()
        res['containers'] = sorted(names)
        if not names and not res['problems']:
            res['problems'].append('docker: no verdandi-* container is up')
        long = {}
        for c in PG:
            if c in names:
                long[c] = check(res, c, pg_long, c)
        for c in MYSQL:
            if c in names:
                long[c] = check(res, c, mysql_long, c)
        if MSSQL in names:
            long[MSSQL] = check(res, MSSQL, mssql_long)
        if ORACLE in names:
            long[ORACLE] = check(res, ORACLE, oracle_long)
        res['long_statements'] = long
        for c, found in long.items():
            for r in found if isinstance(found, list) else []:
                res['problems'].append(f'{c}: statement {r["id"]} ({r["user"]}) running {r["seconds"]} s: {r["text"][:100]}')
        if names:
            got = check(res, 'docker stats', cpu, names)
            busy, errors = got if isinstance(got, tuple) else ({}, [])
            res['container_cpu_pct'] = busy
            res['problems'] += [f'docker stats failed: {e}' for e in errors]
            for c, v in busy.items():
                if len(v) < SAMPLES:
                    res['problems'].append(f'{c}: {len(v)} of {SAMPLES} CPU samples')
                elif min(v) > CPU_PCT:
                    res['problems'].append(f'{c}: CPU over {CPU_PCT:g} % in every sample ({", ".join(f"{x:g}" for x in v)})')
        if collector:  # before the Oracle block: a collector that cannot start also skips the archive cleanup
            got = check(res, 'collector', collector_build, *collector)
            if isinstance(got, tuple):
                res['collector_build'], found = got
                res['problems'] += [f'collector: {x}' for x in found]
            else:
                res['collector_build'] = got
        if oracle:
            if ORACLE not in names:
                res['problems'].append(f'{ORACLE}: not up (Oracle harness)')
            else:
                o = res['oracle_fra'] = {'before': check(res, f'{ORACLE} FRA', fra)}
                others = check(res, f'{ORACLE} sessions', oracle_others)
                o['other_sessions'] = others
                cursors = o['consumer_positions'] = check(res, f'{ORACLE} consumer positions', oracle_cursors)
                if not cleanup:
                    o['cleanup'] = 'not asked (--no-cleanup)'
                elif res['problems']:
                    o['cleanup'] = 'skipped: other checks failed'
                elif others:
                    o['cleanup'] = f'skipped: {len(others)} other user session(s) connected'
                else:
                    o['cleanup'] = check(res, f'{ORACLE} RMAN', archive_cleanup, cursors)
                after = o['after'] = check(res, f'{ORACLE} FRA', fra) if isinstance(o.get('cleanup'), dict) else o['before']
                if isinstance(after, dict) and 'limit_mb' in after:
                    pct = 100 * after['used_mb'] / after['limit_mb']
                    if pct > FRA_PCT:
                        res['problems'].append(f'{ORACLE}: FRA {after["used_mb"]} of {after["limit_mb"]} MB ({pct:.0f} %)')
    res['host_before'] = host_state('before')  # recorded only: never a problem
    res['passed'] = not res['problems']
    if sample and out and res['passed']:  # the run-wide host sampler, stopped by after(); never a problem
        try:
            s = SAMPLERS[out_key(out)] = hostrun.Sampler(oracle=oracle).start()
            res['host_run'] = s.started()
        except Exception as e:  # noqa: BLE001
            res['host_run'] = {'errors': [f'{type(e).__name__}: {e}']}
    if out:
        try:
            Path(out).mkdir(parents=True, exist_ok=True)
            (Path(out) / 'preflight.json').write_text(json.dumps(res, indent=1, ensure_ascii=False) + '\n',
                                                      encoding='utf-8', newline='\n')
        except Exception:
            s = SAMPLERS.pop(out_key(out), None)
            if s is not None:  # no after() will come for it: end typeperf and remove its file now
                s.close()
            raise
    return res


def after_at_exit(out):
    """The safety net of a harness that did not reach its own after() call (a set-up error, a clean-up step in its
    finally block that raised): host_after at interpreter exit, marked as such."""
    if out_key(out) not in AFTER_DONE:
        after(out, at_exit=True)


def require(out, oracle=False, collector=None):
    """Run the preflight for a harness: on a problem print it and exit EXIT. Called before the harness set-up. A
    passed preflight also registers after_at_exit(out), so host_after is written however the harness ends (not on a
    kill or os._exit). collector: (main class, configuration under src/intake-pg) of the collector the harness starts."""
    res = preflight(out, oracle=oracle, sample=True, collector=collector)
    if not res['passed']:
        print('PREFLIGHT_FAILED (the run was not started):', file=sys.stderr)
        for p in res['problems']:
            print('  ' + p, file=sys.stderr)
        sys.exit(EXIT)
    atexit.register(after_at_exit, out)
    return res


def summary(res):
    """The part of a preflight result that goes into a harness summary (the full one is <out>/preflight.json)."""
    out = {'passed': res['passed'], 'problems': res['problems']}
    if 'skipped' in res:
        out['skipped'] = res['skipped']
    if 'oracle_fra' in res:
        out['oracle_fra'] = res['oracle_fra']
    if 'collector_build' in res:
        out['collector_build'] = res['collector_build']
    out['host_before'] = host_summary(res.get('host_before'))
    if 'host_run' in res:
        out['host_run'] = res['host_run']  # the start record; the harness replaces it with host_run(out) after the run
    return out


def const(path, name):
    """A literal module constant read from the source without importing it: the harnesses call the preflight before they
    set VERDANDI_CDC_BIN, and cdc_matrix and mes_env_mssql read that variable at import (an import here would fix
    their BIN to the default for the whole run)."""
    for node in ast.parse(Path(path).read_text(encoding='utf-8')).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise RuntimeError(f'{name} not found in {path}')


def mysql_pw():
    return const(Path(__file__).resolve().parent.parent / 'cdc' / 'cdc_matrix.py', 'PW')


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--out')
    ap.add_argument('--oracle', action='store_true', help='also clean the Oracle archive and check the FRA (Oracle harness)')
    ap.add_argument('--no-cleanup', action='store_true', help='with --oracle: do not delete archived redo, only report the FRA')
    ap.add_argument('--collector', nargs=2, metavar=('MAIN', 'CONFIG'),
                    help='also check the collector build and trust store (e.g. verdandi.intake.OracleMain mes-oracle.properties)')
    ap.add_argument('--host', metavar='LABEL', help='only record the host state (power, counters, calibration) and print it')
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding='utf-8')  # redirected stdout is the ANSI code page otherwise (cp949 here)
    if a.host:
        print(json.dumps(host_state(a.host), indent=1, ensure_ascii=False))
        sys.exit(0)
    r = preflight(a.out, oracle=a.oracle, cleanup=not a.no_cleanup, collector=a.collector)
    print(json.dumps(r, indent=1, ensure_ascii=False))
    sys.exit(0 if r['passed'] else EXIT)
