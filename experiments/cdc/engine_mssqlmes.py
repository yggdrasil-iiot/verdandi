"""cdc_matrix adapter for the SQL Server MES source (experiments/vslice/mes_env_mssql.py on verdandi-cdc-mssql),
captured by src/intake-pg's verdandi.intake.SqlServerMain into the retained sink database verdandivs_mssql. One node,
primary. CDC keeps no per-reader state on the server (reset and cleanup do nothing); the gap is change rows the CDC
cleanup job removed past the collector's position (stall_until_lost). The verifier is verdandi-cdc verify mssqlmes.
"""
import sys
from pathlib import Path
from urllib.parse import quote

PORT, PW = 58130, 'Verdandi-cdc-only1'  # local test fixture (experiments/cdc/engine_mssql.py)


def _dsn(user):
    return f'sqlserver://{user}:{quote(PW)}@127.0.0.1:{PORT}?database=verdandimes&encrypt=disable'


class MSSQLMES:
    name, nodes, sink_db = 'mssqlmes', {'primary': PORT}, 'verdandivs_mssql'
    collector_class, intake_config = 'verdandi.intake.SqlServerMain', 'mes-mssql.properties'
    cut_spec = 'mes-cut-mssql.json'  # experiments/vslice: the sink's table names are schema.table
    writer_dsn = verify_dsn = _dsn('sa')
    # The collector's capture instances (default names dbo_<table>, experiments/vslice/mes_env_mssql.py TABLES):
    # the controller's capture metrics count only their low-water marks (src/capture_metrics_mssql.go).
    capture_instances = ('dbo_lot', 'dbo_inspection', 'dbo_defect', 'dbo_mes_audit')
    containers = ('verdandi-cdc-mssql',)  # no source_containers: vslice._mysql() keys on it

    def capture_cmd(self, node, slot, sink):
        # The collector's least-privilege account (experiments/vslice/mes_env_mssql.py). The collector takes its TLS
        # mode from the configuration (ssl_mode), not from the DSN.
        return ['capture-mssqlmes', f'sqlserver://verdandi_capture:{quote(PW)}@127.0.0.1:{PORT}?database=verdandimes', sink, slot, '0']

    def reset(self, node, slot):
        pass

    cleanup = reset

    def lag(self, node, slot):
        return None

    def monitor_dsn(self, node):
        return _dsn('verdandi_monitor')

    def stall_until_lost(self, node, slot, lags):
        # The CDC cleanup up to the current maximum LSN, now (mes_env_mssql.cleanup_now): the change rows past the
        # stopped collector's position are removed whatever it has read. A collector stopped on a quiet source has
        # read up to that maximum, so a cleanup to it removes nothing it lacks and its restart rightly finds no gap
        # (observed 2026-11-16, docs/CORE-CHECK-MSSQL-20261116.md). So a 3 s writer run first adds changes past the
        # stopped collector's position, and the cleanup waits until the capture job has recorded them.
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'vslice'))
        import subprocess, time
        import mes_env_mssql as env
        q = "SET NOCOUNT ON; SELECT CONVERT(varchar(22), sys.fn_cdc_get_max_lsn(), 1)"
        before = env.sql(q, db=env.DB)
        w = subprocess.run([str(env.BIN), 'writer', self.name, self.writer_dsn, '3', '50', '5', '11'], capture_output=True, text=True)
        if w.returncode:
            raise RuntimeError(f'writer before the cleanup: {w.stderr[-500:]}')
        t = time.time()
        while env.sql(q, db=env.DB) == before and time.time() - t < 60:
            time.sleep(1)
        after = env.sql(q, db=env.DB)
        return {'retention_status': 'cdc_cleanup_to_max_lsn', 'max_lsn_at_stop': before, 'max_lsn_after_writer': after,
                'writer': w.stdout.strip().splitlines()[-1] if w.stdout.strip() else '', 'min_lsn': env.cleanup_now()}


ENGINE = MSSQLMES
