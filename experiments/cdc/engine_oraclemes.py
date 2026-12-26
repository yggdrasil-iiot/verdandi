"""cdc_matrix adapter for the Oracle MES source (experiments/vslice/mes_env_oracle.py on verdandi-prot-oracle), captured
by src/intake-pg's verdandi.intake.OracleMain into the retained sink database verdandivs_oracle. One node, source.
LogMiner keeps no server-side subscriber state (reset and cleanup do nothing); the gap is archived redo removed by RMAN
past the collector's restart SCN (m2_oracle_collector.py). The verifier is verdandi-cdc verify oraclemes.
"""
import subprocess, sys
from pathlib import Path
from urllib.parse import quote

PORT, PW = 58240, 'verdandi-prot-only'  # local test fixture (experiments/protect/protect_env.py)
TLS_PORT = 58241  # TCPS through the relay of mes_env_oracle.py tls; the collector connects with verify_identity
CAPTURE = 'C##VERDANDI_CAPTURE'


class ORACLEMES:
    name, nodes, sink_db = 'oraclemes', {'source': PORT}, 'verdandivs_oracle'
    collector_class, intake_config = 'verdandi.intake.OracleMain', 'mes-oracle.properties'
    cut_spec = 'mes-cut-oracle.json'  # experiments/vslice: the sink's table names are SCHEMA.TABLE
    writer_dsn = verify_dsn = f'oracle://verdandimes:{quote(PW)}@127.0.0.1:{PORT}/FREEPDB1'
    containers = ('verdandi-prot-oracle',)
    stop_args = ('-t', '120')  # docker stop: time for the instance's own shutdown before SIGKILL
    source_containers = {'source': 'verdandi-prot-oracle'}

    def capture_cmd(self, node, slot, sink):
        # The collector's least-privilege common user (mes_env_oracle.py) in the CDB root FREE, tables in FREEPDB1.
        # TCPS to localhost, the name in the listener's certificate (CN=localhost).
        user = quote(CAPTURE.lower(), safe='')
        return ['capture-oraclemes', f'oracle://{user}:{quote(PW)}@localhost:{TLS_PORT}/FREE?pdb=FREEPDB1', sink, slot, '0']

    def reset(self, node, slot):
        pass

    cleanup = reset

    def lag(self, node, slot):
        return None

    def monitor_dsn(self, node):
        # The controller's capture metrics account (mes_env_oracle.py, src/capture_metrics_oracle.go), plain listener.
        return f'oracle://verdandi_monitor:{quote(PW)}@127.0.0.1:{PORT}/FREEPDB1'

    def stall_until_lost(self, node, slot, lags):
        # LogMiner keeps nothing for an absent reader: the online groups switched past the stopped collector's restart
        # SCN and the archived redo deleted with RMAN is the gap (as the redo step of m2_oracle_collector.py).
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'vslice'))
        import mes_env_oracle as env

        def q(text):
            return env.sysdba(env.Q + text + '\nEXIT\n')
        groups = int(q('SELECT COUNT(*) FROM v$log;').split()[-1])
        q('ALTER SYSTEM ARCHIVE LOG CURRENT;\n' * (groups + 1))
        r = subprocess.run(['docker', 'exec', '-i', env.NAME, 'rman', 'target', '/'], capture_output=True, text=True,
                           input='DELETE NOPROMPT ARCHIVELOG ALL;\nEXIT;\n', timeout=600)
        if r.returncode or 'RMAN-' in r.stdout:
            raise RuntimeError(f'rman: {r.stdout[-2000:]} {r.stderr[-500:]}')
        return {'retention_status': 'archived_redo_deleted', 'online_groups': groups,
                'oldest_online_scn': q('SELECT MIN(first_change#) FROM v$log;').split()[-1]}


ENGINE = ORACLEMES
