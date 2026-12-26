package main

import (
	"bufio"
	"context"
	"fmt"
	"github.com/jackc/pgx/v5"
	"io"
	"os"
	"path/filepath"
	"time"
)

func pgseed(root, afile string) {
	must(os.MkdirAll(root, 0755))
	loadSQLite()
	db := newDB(filepath.Join(root, "catalog.sqlite"), false)
	defer db.close()
	db.exec("PRAGMA journal_mode=WAL")
	db.exec("CREATE TABLE captured(name TEXT PRIMARY KEY,path TEXT,sha TEXT,n INTEGER,bytes INTEGER,cursor INTEGER)")
	objs := map[string]Obj{}
	for i, name := range []string{"A", "B", "C"} {
		target := filepath.Join(root, name+".csv")
		f, e := os.Create(target + ".part")
		must(e)
		n := int64(600000)
		if i == 0 {
			in, e := os.Open(afile)
			must(e)
			_, e = io.Copy(f, in)
			must(e)
			in.Close()
		} else {
			cfg, e := pgx.ParseConfig(fmt.Sprintf("host=127.0.0.1 port=%d dbname=verdandibench user=postgres password=verdandi-bench-only sslmode=disable", 58079+i))
			must(e)
			cfg.RuntimeParams["application_name"] = "eidos-admission-seed"
			cfg.RuntimeParams["log_statement"] = "all"
			ctx, cancel := context.WithTimeout(context.Background(), 120*time.Second)
			c, e := pgx.ConnectConfig(ctx, cfg)
			must(e)
			_, e = c.Exec(ctx, "CREATE TABLE IF NOT EXISTS verdandi_fanout_records(id bigint PRIMARY KEY,v bigint NOT NULL,pad text NOT NULL)")
			must(e)
			var count int64
			must(c.QueryRow(ctx, "SELECT count(*) FROM verdandi_fanout_records").Scan(&count))
			if count == 0 {
				_, e = c.Exec(ctx, fmt.Sprintf("INSERT INTO verdandi_fanout_records SELECT i,(i%%10000)+%d,repeat(lpad(i::text,12,'0'),8) FROM generate_series(1,600000) i", i))
				must(e)
			}
			w := bufio.NewWriterSize(f, 256*1024)
			for pos := int64(0); pos < n; {
				rows, e := c.Query(ctx, "SELECT id,v,pad FROM verdandi_fanout_records WHERE id>$1 ORDER BY id LIMIT 20000", pos)
				must(e)
				for rows.Next() {
					var id, v int64
					var pad string
					must(rows.Scan(&id, &v, &pad))
					_, e = fmt.Fprintf(w, "%d,%d,%s\n", id, v, pad)
					must(e)
					pos = id
				}
				must(rows.Err())
				rows.Close()
			}
			must(w.Flush())
			c.Close(ctx)
			cancel()
		}
		must(f.Sync())
		must(f.Close())
		must(os.Rename(target+".part", target))
		sha, size := digest(target)
		objs[name] = Obj{target, sha, size, n}
		db.exec("BEGIN IMMEDIATE")
		db.exec("INSERT INTO captured VALUES(?,?,?,?,?,?)", name, target, sha, n, size, n)
		db.exec("COMMIT")
		event("seeded", map[string]any{"name": name, "object": objs[name]})
	}
	js(filepath.Join(root, "capture.json"), objs)
	event("done", map[string]any{"pgseed": true})
}
