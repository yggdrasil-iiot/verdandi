// Command verdandi-cdc verifies log-based capture from PostgreSQL, MySQL, SQL Server and Oracle.
//
// Contract: transport is at-least-once; correctness comes from the source position.
// Each source transaction is applied to the sink in one sink transaction together
// with its key and the new cursor. The source is acknowledged (or the cursor
// advanced) only after that sink commit, so a crash anywhere re-delivers instead of
// losing, and the transaction key plus position-guarded upserts make re-delivery a no-op.
package main

import (
	"os"
	"strconv"
)

func main() {
	// A DSN argument may be an "@<path>" reference (dsnRef); no argument of this program starts with @ otherwise.
	for i := 2; i < len(os.Args); i++ {
		os.Args[i] = mustDSN(os.Args[i])
	}
	n := func(s string) int { v, e := strconv.Atoi(s); must(e); return v }
	switch os.Args[1] {
	case "capture-pg": // capture-pg <replication-dsn> <source-dsn> <sink-dsn> <slot> <seconds|0>
		capturePG(os.Args[2], os.Args[3], os.Args[4], os.Args[5], n(os.Args[6]))
	case "capture-mysql": // capture-mysql <host:port> <user> <password> <sql-dsn> <sink-dsn> <slot> <server-id> <seconds|0>
		captureMySQL(os.Args[2], os.Args[3], os.Args[4], os.Args[5], os.Args[6], os.Args[7], n(os.Args[8]), n(os.Args[9]))
	case "capture-mssql": // capture-mssql <sql-dsn> <sink-dsn> <slot> <seconds|0>
		captureMSSQL(os.Args[2], os.Args[3], os.Args[4], n(os.Args[5]))
	case "capture-oracle": // capture-oracle <cdb-dsn> <pdb-dsn> <sink-dsn> <slot> <seconds|0>
		captureOracle(os.Args[2], os.Args[3], os.Args[4], os.Args[5], n(os.Args[6]))
	case "writer": // writer <engine> <dsn> <seconds> <txn-per-second> <max-ops> <seed>
		r, e := strconv.ParseFloat(os.Args[5], 64)
		must(e)
		if isMESEngine(os.Args[2]) {
			mesWriter(os.Args[3], n(os.Args[4]), r, n(os.Args[6]), int64(n(os.Args[7])))
		} else {
			writer(os.Args[2], os.Args[3], n(os.Args[4]), r, n(os.Args[6]), int64(n(os.Args[7])))
		}
	case "mes-load": // mes-load <profile.json>   (representative scenario: MES load with latency)
		mesLoad(os.Args[2])
	case "mes-seed": // mes-seed <dsn> <lots> <seed>
		mesSeed(os.Args[2], n(os.Args[3]), int64(n(os.Args[4])))
	case "replay": // replay <trace.jsonl> <sink-dsn> <slot>   (C2s: sink load without a source)
		replay(os.Args[2], os.Args[3], os.Args[4])
	case "verify-cut": // verify-cut <manifest.json> <sink-dsn> [<source-dsn>]
		source := ""
		if len(os.Args) > 4 {
			source = os.Args[4]
		}
		verifyCut(os.Args[2], os.Args[3], source)
	case "reconcile": // reconcile <source-dsn> <sink-dsn> <slot> <primary|standby|source|replica> (MySQL: go-sql-driver DSN)
		reconcile(os.Args[2], os.Args[3], os.Args[4], os.Args[5])
	case "reconcile-source": // reconcile-source <source-dsn> <schema.table.column>[,...] <primary|standby|source|replica>
		reconcileSource(os.Args[2], os.Args[3], os.Args[4])
	case "reconcile-resync": // reconcile-resync <sink-dsn> <slot> <schema.table>[,...]
		reconcileResync(os.Args[2], os.Args[3], os.Args[4])
	case "verify": // verify <engine> <source-dsn> <sink-dsn> <slot>
		if isMESEngine(os.Args[2]) {
			verifyMES(os.Args[2], os.Args[3], os.Args[4], os.Args[5])
		} else {
			verify(os.Args[2], os.Args[3], os.Args[4], os.Args[5])
		}
	default:
		panic("unknown command " + os.Args[1])
	}
}

// isMESEngine: the MES sources of experiments/vslice (mes_env*.py), as opposed to the capture matrix's engines.
func isMESEngine(engine string) bool {
	return engine == "pgmes" || engine == "mysqlmes" || engine == "oraclemes" || engine == "mssqlmes"
}
