"""E5 (STANDBY-OPTION §8): on a SQL Server 2022 readable secondary, does sys.fn_cdc_get_max_lsn() report the
secondary's own (replicated) CDC end point, and does it stop advancing while data movement to that
secondary is suspended? Can the secondary read changes with the CDC functions?

Unregistered observation on the sec8 read-scale AG (experiments/sec8/mssql_ag.py). With --tf1448 the
global trace flag 1448 is on for the run (test container only) and is turned off at the end.
"""
import json, sys, time

sys.path.insert(0, 'experiments/sec8')
import mssql_ag as ag  # noqa: E402


def q(node, text):
    return ag.sql(node, 'SET NOCOUNT ON; ' + text, db='sec8')


def maxlsn(node):
    return q(node, "SELECT CONVERT(varchar(30), sys.fn_cdc_get_max_lsn(), 1)")


def wait_until(pred, timeout=120, step=1):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(step)
    return False


def main():
    tf1448 = '--tf1448' in sys.argv  # variant: let the primary's log reader skip the async secondary
    if tf1448:
        ag.sql('ag1', 'DBCC TRACEON(1448, -1)')
    out = {'experiment': 'E5' + ('-tf1448' if tf1448 else ''), 'started_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
           'version': ag.sql('ag1', 'SELECT @@VERSION').splitlines()[0]}
    if q('ag1', "SELECT is_cdc_enabled FROM sys.databases WHERE name = 'sec8'") != '1':
        q('ag1', "CREATE TABLE dbo.e (id int PRIMARY KEY, v int NOT NULL); EXEC sys.sp_cdc_enable_db;")
        q('ag1', "EXEC sys.sp_cdc_enable_table @source_schema = N'dbo', @source_name = N'e', "
                 "@role_name = NULL, @supports_net_changes = 0;")
    out['jobs_primary'] = q('ag1', "SELECT job_type, pollinginterval FROM msdb.dbo.cdc_jobs")
    n0 = int(q('ag1', 'SELECT COUNT(*) FROM dbo.e'))
    q('ag1', f'INSERT INTO dbo.e VALUES ({n0 + 1}, 1), ({n0 + 2}, 2)')
    p1 = maxlsn('ag1')
    wait_until(lambda: maxlsn('ag1') != p1)
    p1 = maxlsn('ag1')
    out['synced_after_capture'] = wait_until(lambda: maxlsn('ag2') == p1)
    out['max_lsn_synced'] = {'ag1': p1, 'ag2': maxlsn('ag2')}
    out['secondary_reads_changes'] = q('ag2', "DECLARE @f binary(10) = sys.fn_cdc_get_min_lsn('dbo_e'), "
                                             "@t binary(10) = sys.fn_cdc_get_max_lsn(); "
                                             "SELECT COUNT(*) FROM cdc.fn_cdc_get_all_changes_dbo_e(@f, @t, N'all')")
    # Suspend data movement on the secondary, change the primary, watch both end points.
    # (Run 1, results/e5-run1.json, showed the primary's capture itself stop while the secondary was
    # suspended; this run measures that stop and the order of recovery after resume.)
    ag.sql('ag2', 'ALTER DATABASE sec8 SET HADR SUSPEND')
    t_s = time.time()
    q('ag1', f'INSERT INTO dbo.e VALUES ({n0 + 3}, 3)')
    advanced = wait_until(lambda: maxlsn('ag1') != p1, timeout=90)
    out['while_suspended'] = {'held_s': round(time.time() - t_s, 1), 'primary_advanced': advanced,
                              'ag1': maxlsn('ag1'), 'ag2': maxlsn('ag2'),
                              'ag2_rows': q('ag2', 'SELECT COUNT(*) FROM dbo.e'),
                              'ag2_state': q('ag2', "SELECT synchronization_state_desc, is_suspended FROM "
                                                     "sys.dm_hadr_database_replica_states WHERE is_local = 1"),
                              'trace_flag_1448': q('ag1', "DBCC TRACESTATUS(1448) WITH NO_INFOMSGS")}
    ag.sql('ag2', 'ALTER DATABASE sec8 SET HADR RESUME')
    t_r = time.time()
    primary_moved = wait_until(lambda: maxlsn('ag1') != p1, timeout=120, step=0.5)
    out['primary_advanced_after_resume_s'] = round(time.time() - t_r, 1) if primary_moved else None
    p2 = maxlsn('ag1')
    synced = wait_until(lambda: maxlsn('ag2') == p2, timeout=120, step=0.5)
    out['secondary_reached_primary_end_point_s'] = round(time.time() - t_r, 1) if synced else None
    out['after_resume'] = {'ag1': p2, 'ag2': maxlsn('ag2'), 'ag2_rows': q('ag2', 'SELECT COUNT(*) FROM dbo.e')}
    out['primary_capture_stopped_while_suspended'] = not advanced and primary_moved
    if tf1448:
        out['secondary_kept_own_end_point'] = advanced and out['while_suspended']['ag2'] == p1
        ag.sql('ag1', 'DBCC TRACEOFF(1448, -1)')
    print(json.dumps(out, indent=2))


if __name__ == '__main__':
    main()
