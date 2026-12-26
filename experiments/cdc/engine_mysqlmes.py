"""cdc_matrix adapter for the MySQL MES source (experiments/vslice/mes_env_mysql.py), captured by src/intake-pg's
verdandi.intake.MySqlMain into the retained sink database verdandivs_mysql. Nodes, purge-as-gap and the absence of
server-side capture state are as for mysql; the verifier is verdandi-cdc verify mysqlmes.
"""
from engine_mysql import MySQL, PW


class MYSQLMES(MySQL):
    name, sink_db = 'mysqlmes', 'verdandivs_mysql'
    collector_class, intake_config = 'verdandi.intake.MySqlMain', 'mes-mysql.properties'
    cut_spec = 'mes-cut-mysql.json'  # experiments/vslice: the sink's table names are db.table
    writer_dsn = verify_dsn = f'root:{PW}@tcp(127.0.0.1:58120)/verdandimes'
    containers = ('verdandi-cdc-mysql-replica', 'verdandi-cdc-mysql')  # stop order: replica, then source
    source_containers = {'source': 'verdandi-cdc-mysql', 'replica': 'verdandi-cdc-mysql-replica'}

    def monitor_dsn(self, node):
        # The Governor's capture metrics account (mes_env_mysql.py): no privilege, so no default database either
        # (selecting one is refused, and the connection with it).
        return f'verdandi_monitor:{PW}@tcp(127.0.0.1:{self.nodes[node]})/'

    def capture_cmd(self, node, slot, sink):
        port = self.nodes[node]
        # The collector's least-privilege account (experiments/vslice/mes_env_mysql.py).
        return ['capture-mysqlmes', f'mysql://verdandi_capture:{PW}@127.0.0.1:{port}/verdandimes', sink, slot, '0']


ENGINE = MYSQLMES
