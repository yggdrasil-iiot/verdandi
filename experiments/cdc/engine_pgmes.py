"""cdc_matrix adapter for the vertical slice source: the MES database verdandimes on the CDC containers
(experiments/vslice/mes_env.py), captured by src/intake-pg (--collector intake) into the retained sink
database verdandivs. Positions, faults, the ACK invariant and replication slot loss are as for pg; the writer
and verifier are the MES ones (verdandi-cdc writer|verify pgmes).
"""
from cdc_matrix import PG, PW


class PGMES(PG):
    name, sink_db = 'pgmes', 'verdandivs'
    writer_dsn = verify_dsn = f'postgres://postgres:{PW}@127.0.0.1:58110/verdandimes'
    containers = ('verdandi-cdc-standby', 'verdandi-cdc-primary')  # stop order: standby, then primary

    def capture_cmd(self, node, slot, sink):
        port = self.nodes[node]
        # The collector's least-privilege account (experiments/vslice/mes_env.py) for both its connections.
        return ['capture-pg', f'postgres://verdandi_capture:{PW}@127.0.0.1:{port}/verdandimes?replication=database',
                f'postgres://verdandi_capture:{PW}@127.0.0.1:{port}/verdandimes', sink, slot, '0']


ENGINE = PGMES
