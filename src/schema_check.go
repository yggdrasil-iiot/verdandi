package main

import (
	"bytes"
	"context"
	"database/sql"
	"encoding/json"
	"fmt"
	"maps"
	"os"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"sync/atomic"
	"time"

	"verdandifanout/internal/control"

	"github.com/jackc/pgx/v5"
)

// Schema list and drift check (docs/SOURCE-CHANGE-VISUALIZATION-DESIGN-20261028.md §4, V1). With
// VERDANDI_SCHEMA_CATALOG set (the catalog.sqlite of the cut root), every VERDANDI_SCHEMA_EVERY-th capture sample
// (default 60, once a minute) runs one more catalog statement on the monitoring connection, tagged
// schemaCheckTag, and one key query on the sink connection. The catalog writes run in their own goroutine, so
// a cut holding the catalog cannot delay the capture samples. Drift fences the tables it names in the catalog;
// cut refuses new copies of a fenced table until schema-approve records a new approval version.
//
// On Oracle and MySQL the catalog statements are those of schema-approve (schema_observe_engines.go), run as the
// monitoring account without the reach count; that account sees the approved tables' dictionary rows through a
// per-table REFERENCES grant. A table it cannot see reads as table_missing and is fenced, also when none is visible:
// the statements cannot tell a dropped table from a grant not given, so the check fails closed and says which to look
// at (notVisibleDetail).

const schemaCheckTag = "/* verdandi:schema-check */"

var plainIdent = regexp.MustCompile(`^[A-Za-z0-9_]+$`)

const schemaCatalogDDL = `CREATE TABLE IF NOT EXISTS schema_approvals(version INTEGER PRIMARY KEY,approver TEXT NOT NULL,approved_utc INTEGER NOT NULL,approval TEXT NOT NULL,fingerprint TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS schema_observations(seq INTEGER PRIMARY KEY AUTOINCREMENT,utc INTEGER NOT NULL,approval_version INTEGER NOT NULL,wal_head TEXT NOT NULL,fingerprint TEXT NOT NULL,drift TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS schema_fences(tbl TEXT PRIMARY KEY,approval_version INTEGER NOT NULL,utc INTEGER NOT NULL,drift TEXT NOT NULL)`

func schemaCatalog(path string) *DB {
	loadSQLite()
	db := newDB(path, false)
	db.exec("PRAGMA journal_mode=WAL")
	createSchemaTables(db)
	return db
}

func createSchemaTables(db *DB) {
	for _, s := range strings.Split(schemaCatalogDDL, ";\n") {
		db.exec(s)
	}
}

// latestApproval is the newest approval version, or nil when none is recorded.
func latestApproval(db *DB) *control.Approval {
	rows := db.textRows("SELECT approval FROM schema_approvals ORDER BY version DESC LIMIT 1", 1)
	if len(rows) == 0 {
		return nil
	}
	var a control.Approval
	must(json.Unmarshal([]byte(rows[0][0]), &a))
	return &a
}

// observeSchema reads the approved tables' fields and the number of other published tables, in one statement.
// Unapproved table names stay in the source: the statement returns only a count for them.
func observeSchema(ctx context.Context, conn *pgx.Conn, names []string, publication string) (control.SourceSchema, string, error) {
	var head, doc string
	e := conn.QueryRow(ctx, schemaCheckTag+`
SELECT (CASE WHEN pg_is_in_recovery() THEN pg_last_wal_replay_lsn() ELSE pg_current_wal_lsn() END)::text,
  json_build_object(
    'tables', coalesce((SELECT json_agg(json_build_object(
        'name', n.nspname || '.' || c.relname,
        'oid', c.oid::bigint,
        'replica_identity', c.relreplident::text,
        'columns', coalesce((SELECT json_agg(json_build_object('name', a.attname, 'pos', a.attnum,
            'type', format_type(a.atttypid, a.atttypmod), 'not_null', a.attnotnull) ORDER BY a.attnum)
          FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped), '[]'::json),
        'pk', coalesce((SELECT json_agg(a.attname ORDER BY array_position(k.conkey, a.attnum))
          FROM pg_constraint k JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = ANY(k.conkey)
          WHERE k.conrelid = c.oid AND k.contype = 'p'), '[]'::json),
        'published', (SELECT to_json(p.attnames) FROM pg_publication_tables p
          WHERE p.pubname = $2 AND p.schemaname = n.nspname AND p.tablename = c.relname))
      ORDER BY n.nspname || '.' || c.relname)
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE c.relkind IN ('r', 'p') AND n.nspname || '.' || c.relname = ANY($1)), '[]'::json),
    'unapproved_published', (SELECT count(*) FROM pg_publication_tables p
      WHERE p.pubname = $2 AND NOT (p.schemaname || '.' || p.tablename = ANY($1))))::text`, names, publication).Scan(&head, &doc)
	var s control.SourceSchema
	if e == nil {
		e = json.Unmarshal([]byte(doc), &s)
	}
	return s, head, e
}

// sinkKeys lists, per table, the JSON keys of the rows retained after seq, and the newest seq. Rows are compared
// with approval version only once the sink carries it (sink_approval, written by the collector), and only from the
// point it was applied: until then they have the previous version's columns, and the seq stays where it is. A sink
// without sink_approval, or a slot without a row in it (a collector run with columns=*), is compared throughout.
func sinkKeys(ctx context.Context, conn *pgx.Conn, slot string, names []string, version int, after int64) (map[string][]string, int64, error) {
	keys := map[string][]string{}
	var tracked bool
	if e := conn.QueryRow(ctx, `SELECT to_regclass('sink_approval') IS NOT NULL`).Scan(&tracked); e != nil {
		return nil, after, e
	}
	if tracked {
		var applied int
		var appliedSeq int64
		e := conn.QueryRow(ctx, `SELECT version, applied_seq FROM sink_approval WHERE slot = $1`, slot).Scan(&applied, &appliedSeq)
		if e != nil && e != pgx.ErrNoRows {
			return nil, after, e
		}
		var compare bool
		if compare, after = sinkCompareFrom(e == nil, applied, appliedSeq, version, after); !compare {
			return keys, after, nil
		}
	}
	var last int64
	if e := conn.QueryRow(ctx, `SELECT coalesce(max(seq), 0) FROM raw_changes`).Scan(&last); e != nil {
		return nil, after, e
	}
	if after < 0 || last <= after {
		return keys, last, nil
	}
	rows, e := conn.Query(ctx, `SELECT tbl, array_agg(DISTINCT k ORDER BY k) FROM
		(SELECT tbl, jsonb_object_keys(row) k FROM raw_changes WHERE seq > $1 AND seq <= $2 AND row IS NOT NULL AND tbl = ANY($3)) x
		GROUP BY tbl`, after, last, names)
	if e != nil {
		return nil, after, e
	}
	defer rows.Close()
	for rows.Next() {
		var t string
		var k []string
		if e = rows.Scan(&t, &k); e != nil {
			return nil, after, e
		}
		keys[t] = k
	}
	return keys, last, rows.Err()
}

// sinkCompareFrom says whether the sink rows after seq are compared with approval version, and from which seq,
// given the sink_approval row (recorded: a row exists).
func sinkCompareFrom(recorded bool, applied int, appliedSeq int64, version int, after int64) (bool, int64) {
	switch {
	case !recorded:
		return true, after
	case applied != version:
		return false, after
	case after >= 0 && after < appliedSeq:
		return true, appliedSeq
	}
	return true, after
}

// schemaObserver reads the approved tables on the source over the capture loop's monitoring connection; on an
// error it has already dropped that connection, so the next sample opens a new one.
type schemaObserver func(ctx context.Context, a *control.Approval) (control.SourceSchema, string, error)

// notVisibleDetail is the table_missing detail on Oracle and MySQL, where the monitoring account sees an approved
// table only through its REFERENCES grant.
const notVisibleDetail = "not visible to the monitoring account: dropped, or its REFERENCES grant not given"

// schemaObservation is what the capture loop hands to the catalog goroutine.
type schemaObservation struct {
	at       time.Time
	version  int
	names    []string
	schema   control.SourceSchema
	head     string
	sinkKeys map[string][]string
	sinkLast int64 // the newest sink seq read; consumed only once record has compared sinkKeys
	err      string
}

type schemaChecker struct {
	catalog  string
	slot     string // the collector's slot, the key of its sink_approval row
	engine   string // of the monitoring connection's DSN; an approval for another engine is not compared
	every    int
	unseen   bool // the last recorded check saw none of the approved tables (loop goroutine only)
	approval atomic.Pointer[control.Approval]
	obs      chan schemaObservation
	sinkSeq  atomic.Int64 // sink rows up to here are compared; -1 until the first check sets the starting point
}

// newSchemaChecker starts the check for the capture loop whose monitoring connection uses source, or returns nil
// without VERDANDI_SCHEMA_CATALOG. Only the engine of source is compared with the approval's: the monitored node may
// be a standby or replica of the approved one.
func newSchemaChecker(c *control.Controller, source string) *schemaChecker {
	path := os.Getenv("VERDANDI_SCHEMA_CATALOG")
	if path == "" {
		return nil
	}
	engine, _, e := sourceIdentity(source)
	if e != nil {
		panic(fmt.Errorf("VERDANDI_CAPTURE_SOURCE: %w", e))
	}
	every := 60
	if v := os.Getenv("VERDANDI_SCHEMA_EVERY"); v != "" {
		n, e := strconv.Atoi(v)
		if e != nil || n < 1 {
			panic(fmt.Errorf("VERDANDI_SCHEMA_EVERY: %q", v))
		}
		every = n
	}
	s := &schemaChecker{catalog: path, slot: os.Getenv("VERDANDI_CAPTURE_SLOT"), engine: engine, every: every,
		obs: make(chan schemaObservation, 1)}
	s.sinkSeq.Store(-1)
	s.reload()
	go s.loop(c)
	event("schema_check_started", map[string]any{"catalog": path, "every": every, "engine": engine})
	return s
}

func (s *schemaChecker) reload() (e error) {
	defer func() {
		if r := recover(); r != nil {
			e = fmt.Errorf("catalog: %v", r)
		}
	}()
	db := schemaCatalog(s.catalog)
	defer db.close()
	s.approval.Store(latestApproval(db))
	return nil
}

// sample runs on the capture loop's tick n with its connections: the catalog statements on the source (observe),
// then the sink keys. It never waits for the catalog goroutine; an observation it cannot hand over is dropped, and
// its sink rows are read again by the next check.
func (s *schemaChecker) sample(n int, observe schemaObserver, sink *monitor) {
	if s == nil || n%s.every != 0 {
		return
	}
	a := s.approval.Load()
	o := schemaObservation{at: time.Now()}
	switch {
	case a == nil:
		o.err = "no approval recorded"
	case a.EngineName() != s.engine:
		o.err = fmt.Sprintf("approval version %d is for %s, the monitoring connection for %s", a.Version, a.EngineName(), s.engine)
	default:
		o.version, o.names = a.Version, a.Names()
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		var e error
		if o.schema, o.head, e = observe(ctx, a); e != nil {
			o.err = "source: " + e.Error()
		}
		// One deadline for both statements, so a check delays the next capture sample by at most 2 s.
		if conn, e := sink.get(ctx); e != nil {
			o.err = strings.TrimPrefix(o.err+"; sink: "+e.Error(), "; ")
			sink.fail()
		} else if keys, last, e := sinkKeys(ctx, conn, s.slot, a.Names(), a.Version, s.sinkSeq.Load()); e != nil {
			o.err = strings.TrimPrefix(o.err+"; sink: "+e.Error(), "; ")
			sink.fail()
		} else {
			o.sinkKeys, o.sinkLast = keys, last
		}
	}
	select {
	case s.obs <- o:
	default:
	}
}

func (s *schemaChecker) loop(c *control.Controller) {
	var sinkDrift []control.Drift // sticky until a new approval version
	sinkVersion := 0
	for o := range s.obs {
		r := s.record(o, &sinkDrift, &sinkVersion)
		c.UpdateSchema(r)
		if r.Error != "" {
			event("schema_check_error", map[string]any{"error": r.Error})
		} else if unseen := len(o.names) > 0 && len(o.schema.Tables) == 0; unseen != s.unseen {
			s.unseen = unseen
			if unseen {
				event("schema_check_none_visible", map[string]any{"engine": s.engine, "tables": o.names, "fenced": r.Fenced,
					"detail": notVisibleDetail})
			}
		}
	}
}

// record compares one observation with the approval, writes the observation and the fences, and reloads the
// approval. An observation made under an older approval version is compared only when it read the same tables.
func (s *schemaChecker) record(o schemaObservation, sinkDrift *[]control.Drift, sinkVersion *int) (r control.SchemaCheck) {
	r = control.SchemaCheck{At: o.at, ApprovalVersion: o.version, WALHead: o.head, Error: o.err}
	defer func() {
		if p := recover(); p != nil {
			r.Error = fmt.Sprintf("catalog: %v", p)
		}
	}()
	db := schemaCatalog(s.catalog)
	defer db.close()
	a := latestApproval(db)
	s.approval.Store(a)
	if r.Error != "" {
		return r
	}
	if a == nil || a.Version != o.version && !slices.Equal(a.Names(), o.names) {
		r.Error = "approval changed during the check"
		return r
	}
	r.ApprovalVersion = a.Version // a newer version over the same tables compares as is
	if *sinkVersion != a.Version {
		*sinkDrift, *sinkVersion = nil, a.Version
	}
	// Sink keys were read for the version the sample ran under (sinkKeys): rows of an older version are compared with
	// that version only, so after a new approval they wait, with the seq kept, until the sink carries it.
	if o.version == a.Version {
		for _, d := range control.SinkKeyDrift(a.Schema, o.sinkKeys) {
			if !containsDrift(*sinkDrift, d) {
				*sinkDrift = append(*sinkDrift, d)
			}
		}
		s.sinkSeq.Store(o.sinkLast) // the drift is held in sinkDrift from here, even if the catalog write fails
	}
	r.Drift = append(sourceDrift(a, o.schema), *sinkDrift...)
	r.Fingerprint = o.schema.Fingerprint()
	drift, _ := json.Marshal(r.Drift)
	db.exec("BEGIN IMMEDIATE")
	db.exec("INSERT INTO schema_observations(utc,approval_version,wal_head,fingerprint,drift) VALUES(?,?,?,?,?)",
		o.at.UnixNano(), a.Version, o.head, r.Fingerprint, string(drift))
	for _, t := range control.FencedTables(r.Drift) {
		var mine []control.Drift
		for _, d := range r.Drift {
			if d.Table == t {
				mine = append(mine, d)
			}
		}
		b, _ := json.Marshal(mine)
		db.exec("INSERT OR IGNORE INTO schema_fences VALUES(?,?,?,?)", t, a.Version, o.at.UnixNano(), string(b))
	}
	db.exec("COMMIT")
	for _, row := range db.textRows("SELECT tbl FROM schema_fences ORDER BY tbl", 1) {
		r.Fenced = append(r.Fenced, row[0])
	}
	return r
}

// sourceDrift compares the source observation with approval a; on Oracle and MySQL a missing table says what to check.
func sourceDrift(a *control.Approval, observed control.SourceSchema) []control.Drift {
	d := control.CompareSchema(a.Schema, observed)
	if a.EngineName() != "postgres" {
		for i := range d {
			if d[i].Kind == "table_missing" {
				d[i].Detail = notVisibleDetail
			}
		}
	}
	return d
}

func containsDrift(ds []control.Drift, d control.Drift) bool {
	for _, x := range ds {
		if x == d {
			return true
		}
	}
	return false
}

// schemaApprove records a new approval version: the given tables as observed now on the source, and the
// number of other tables in the publication (PostgreSQL) or readable by the account (Oracle, MySQL: publication
// "-", see schema_observe_engines.go; SQL Server, schema_observe_mssql.go). The DSN selects the engine: oracle:// is
// Oracle, sqlserver:// SQL Server, user:password@tcp(...)/db MySQL, anything else PostgreSQL. It lifts every fence, since the new version is what later checks compare with.
// An approval whose columns differ from the previous version's is refused for an engine whose collector cannot
// read the changed tables again yet (collectorAppliesColumnChange), and so is one for another engine or source than
// the previous version's: the collector would refuse to start on it, and collector-supervise would stop.
//
//	schema-approve <catalog.sqlite> <source-dsn> <publication|-> <approver> <schema.table,...>
func schemaApprove(catalog, dsn, publication, approver, tables string) {
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	engine, source, e := sourceIdentity(dsn)
	must(e)
	names := strings.Split(tables, ",")
	var s control.SourceSchema
	var head string
	switch engine {
	case "postgres":
		cfg, e := pgx.ParseConfig(dsn)
		must(e)
		cfg.RuntimeParams["application_name"] = "verdandi-schema-approve"
		conn, e := pgx.ConnectConfig(ctx, cfg)
		must(e)
		s, head, e = observeSchema(ctx, conn, names, publication)
		conn.Close(ctx)
		must(e)
	default:
		if publication != "-" {
			panic(fmt.Sprintf("schema-approve: %s has no publication; pass - instead of %q", engine, publication))
		}
		publication = ""
		db, e := sql.Open(engine, dsn)
		must(e)
		db.SetMaxOpenConns(1) // one session of the capture account (its session limit is small)
		switch engine {
		case "oracle":
			s, head, e = observeSchemaOracle(ctx, db, names, true)
		case "sqlserver":
			s, head, e = observeSchemaMSSQL(ctx, db, names, true)
		default:
			s, head, e = observeSchemaMySQL(ctx, db, names, true)
		}
		db.Close()
		must(e)
	}
	if len(s.Tables) != len(names) {
		panic(fmt.Sprintf("schema-approve: %d of %d tables found", len(s.Tables), len(names)))
	}
	db := schemaCatalog(catalog)
	defer db.close()
	db.exec("BEGIN IMMEDIATE")
	a := control.Approval{Version: int(db.scalar("SELECT coalesce(max(version),0)+1 FROM schema_approvals")), Approver: approver,
		ApprovedUTC: time.Now().UnixNano(), Publication: publication, Engine: engine, Source: source, Schema: s}
	if prev := latestApproval(db); prev != nil {
		if e := approvalFollows(*prev, a); e != nil {
			db.exec("ROLLBACK")
			panic(e.Error())
		}
	}
	b, _ := json.Marshal(a)
	db.exec("INSERT INTO schema_approvals VALUES(?,?,?,?,?)", a.Version, approver, a.ApprovedUTC, string(b), s.Fingerprint())
	lifted := db.scalar("SELECT count(*) FROM schema_fences")
	db.exec("DELETE FROM schema_fences")
	db.exec("COMMIT")
	ev := map[string]any{"version": a.Version, "approver": approver, "engine": engine, "source": source, "head": head,
		"fingerprint": s.Fingerprint(), "tables": a.Names(), "fences_lifted": lifted}
	if engine == "postgres" {
		ev["wal_head"], ev["unapproved_published"] = head, s.UnapprovedPublished
	} else {
		ev["unapproved_readable"] = *s.UnapprovedReadable
	}
	event("schema_approved", ev)
}

// approvalFollows says whether next may follow prev in one catalog: the same engine and source (an approval
// recorded without them counts as PostgreSQL, any source), and changed columns only where the collector applies them.
func approvalFollows(prev, next control.Approval) error {
	if prev.EngineName() != next.EngineName() || prev.Source != "" && prev.Source != next.Source {
		return fmt.Errorf("schema-approve: version %d was approved on %s %s, not %s %s: use another catalog",
			prev.Version, prev.EngineName(), prev.Source, next.EngineName(), next.Source)
	}
	if changed := approvalColumnsChanged(prev, next); len(changed) > 0 && !collectorAppliesColumnChange[next.EngineName()] {
		return fmt.Errorf("schema-approve: the approved columns of %s differ from version %d; the %s collector does not "+
			"read changed tables again yet, so it would refuse to start", strings.Join(changed, ","), prev.Version, next.EngineName())
	}
	return nil
}

// pgxParse is host:port/database of a PostgreSQL DSN.
func pgxParse(dsn string) (string, error) {
	c, e := pgx.ParseConfig(dsn)
	if e != nil {
		return "", e
	}
	return fmt.Sprintf("%s:%d/%s", c.Host, c.Port, c.Database), nil
}

// schemaIntakeConfig writes the collector configuration for the latest approval: the base properties plus
// columns, the approved columns as schema.table.column, which the collector turns into Debezium's
// column.include.list (docs/SOURCE-CHANGE-VISUALIZATION-DESIGN-20261028.md §5.4, §10). A column added to the source
// after the approval stays out of the sink, in the initial sync as in the stream, until a new approval version and
// a collector restart with the written file.
func schemaIntakeConfig(catalog, base, out string) {
	db := schemaCatalog(catalog)
	a := latestApproval(db)
	db.close()
	if a == nil {
		panic("schema-intake-config: no approval recorded")
	}
	raw, e := os.ReadFile(base)
	must(e)
	b, n, e := intakeConfig(raw, a)
	must(e)
	must(os.WriteFile(out+".tmp", b, 0644))
	must(os.Rename(out+".tmp", out))
	event("schema_intake_config", map[string]any{"version": a.Version, "columns": n, "out": out})
}

// tablesMatch: the collector captures the tables of the base's tables property (getProperty("tables"), split at
// \s*,\s* as Main does) and keeps the approved columns of them, so the two lists must be the same set. An approved
// table missing from tables would never be captured (the collector would record the approval without its rows), and a
// captured table without approved columns has no columns to keep. props is the base as the collector reads it
// (javaProperties), so a tables line hidden in a continuation or a comment is not counted, and the last one wins.
func tablesMatch(props map[string]string, approved []string) error {
	v, ok := props["tables"]
	if !ok {
		return fmt.Errorf("schema-intake-config: the base configuration has no tables property")
	}
	listed := javaSplitComma(v)
	slices.Sort(listed)
	want := slices.Clone(approved)
	slices.Sort(want)
	if !slices.Equal(slices.Compact(listed), want) {
		return fmt.Errorf("schema-intake-config: tables %s in the base configuration differ from the approved tables %s",
			strings.Join(listed, ","), strings.Join(want, ","))
	}
	return nil
}

// intakeConfig is base without its columns and approval_version properties plus the approved columns and their
// version. The names go into a properties line and a Debezium regex, so any name that is not a plain identifier
// refuses the whole configuration.
func intakeConfig(base []byte, a *control.Approval) ([]byte, int, error) {
	var cols []string
	for _, t := range a.Schema.Tables {
		for _, c := range t.Columns {
			parts := append(strings.SplitN(t.Name, ".", 2), c.Name)
			if len(parts) != 3 {
				return nil, 0, fmt.Errorf("schema-intake-config: table %q is not schema.table", t.Name)
			}
			for _, part := range parts {
				if !plainIdent.MatchString(part) {
					return nil, 0, fmt.Errorf("schema-intake-config: %q in %s.%s is not a plain identifier", part, t.Name, c.Name)
				}
			}
			cols = append(cols, t.Name+"."+c.Name)
		}
	}
	if len(cols) == 0 {
		return nil, 0, fmt.Errorf("schema-intake-config: approval version %d lists no columns", a.Version)
	}
	props, _, e := javaProperties(base)
	if e != nil {
		return nil, 0, fmt.Errorf("schema-intake-config: the base configuration cannot be read as the collector reads it: %v", e)
	}
	if e := tablesMatch(props, a.Names()); e != nil {
		return nil, 0, e
	}
	b, e := intakeRewrite(base, a.Version, cols)
	if e != nil {
		return nil, 0, e
	}
	return b, len(cols), nil
}

// intakeRewrite removes from base every logical line (its continuation lines included) whose key, as
// Properties.load reads it, is columns or approval_version, keeps every other byte as it is, and appends the approved
// version and columns after an empty line (which ends a continuation base may end with). The written text is read
// again and must give the keys of base with only those two replaced; otherwise (a text whose removal would change how
// another line reads, such as an empty key at the very end) the configuration is refused, never written.
func intakeRewrite(base []byte, version int, cols []string) ([]byte, error) {
	props, lines, e := javaProperties(base)
	if e != nil {
		return nil, fmt.Errorf("schema-intake-config: the base configuration cannot be read as the collector reads it: %v", e)
	}
	var b bytes.Buffer
	at := 0
	for _, l := range lines {
		if l.key == "columns" || l.key == "approval_version" {
			b.Write(base[at:l.start])
			at = l.end
		}
	}
	b.Write(base[at:])
	// The last line ends here (after a lone CR the LF makes it a CRLF, not an empty line), so the next one is empty.
	if n := b.Len(); n > 0 && b.Bytes()[n-1] != '\n' {
		b.WriteByte('\n')
	}
	fmt.Fprintf(&b, "\n# Approval version %d (schema-intake-config)\napproval_version=%d\ncolumns=%s\n", version, version,
		strings.Join(cols, ","))
	got, _, e := javaProperties(b.Bytes())
	want := maps.Clone(props)
	want["approval_version"], want["columns"] = strconv.Itoa(version), strings.Join(cols, ",")
	// A base that ends right after an empty continued line gives the empty key with an empty value at the very end;
	// the appended lines end that line, so the empty key is written again (as preflight.rebase_truststore does).
	if v, ok := want[""]; ok && v == "" && e == nil {
		if g, has := got[""]; !has || g != "" {
			b.WriteString("=\n")
			got, _, e = javaProperties(b.Bytes())
		}
	}
	if e != nil || !maps.Equal(got, want) {
		return nil, fmt.Errorf("schema-intake-config: the written configuration would not read as the base with the approved columns (%v)", e)
	}
	return b.Bytes(), nil
}
