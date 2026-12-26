// preflight_prepared runs one server-side prepared statement on MySQL, so its processlist command is 'Execute'
// (binary protocol), for the negative check of preflight.py (experiments/vslice/preflight_check.sh).
// Usage: preflight_prepared <dsn> <seconds> [tag]   e.g. root:pw@tcp(127.0.0.1:58120)/ 120 pfcheck-1
// A tag is appended as a comment, so the check can find and end only its own session.
// The statement carries MAX_EXECUTION_TIME a little over <seconds>, so the server ends it even if this client dies.
package main

import (
	"database/sql"
	"fmt"
	"os"
	"strconv"

	_ "github.com/go-sql-driver/mysql"
)

func main() {
	if len(os.Args) != 3 && len(os.Args) != 4 {
		fmt.Fprintln(os.Stderr, "usage: preflight_prepared <dsn> <seconds> [tag]")
		os.Exit(2)
	}
	s, err := strconv.Atoi(os.Args[2])
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(2)
	}
	db, err := sql.Open("mysql", os.Args[1]) // interpolateParams is off by default: a query with an argument is prepared
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	var r int
	q := fmt.Sprintf("SELECT /*+ MAX_EXECUTION_TIME(%d) */ SLEEP(?)", (s+10)*1000)
	if len(os.Args) == 4 {
		q += " /* " + os.Args[3] + " */"
	}
	if err := db.QueryRow(q, s).Scan(&r); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	fmt.Println("sleep returned", r)
}
