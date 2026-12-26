"""Cross-check the column lineage golden cases against sqlglot's DuckDB lineage (a second, independent reading).

For every case that column_lineage.go analyses, the input columns each output column is computed from, together with
those of its own conditions (an aggregate's FILTER, a CASE's WHEN), must be the same set sqlglot finds: sqlglot lists
both as sources of the column. Dataset-wide indirect lineage and subtypes are not compared: sqlglot does not report them.
Run with sqlglot==30.23.0 (requirements.txt); exit status 1 on any disagreement not listed in KNOWN.
"""
import json, sys
from pathlib import Path
import sqlglot
from sqlglot import exp
from sqlglot.lineage import lineage

CASES = Path(__file__).resolve().parent.parent / 'src/testdata/duckdb-plans/cases.json'
doc = json.loads(CASES.read_text(encoding='utf-8'))
schema = {v['Name']: {c.split()[0]: c.split()[1] for c in v['Columns']} for v in doc['views']}

def sources(column, sql):
    found = set()
    for node in lineage(column, sql, schema=schema, dialect='duckdb').walk():
        if not node.downstream and isinstance(node.source, exp.Table):
            found.add(node.source.name + '.' + node.name.split('.')[-1])
    return found

# Where the engine's bound plan is more precise than sqlglot. An inner JOIN ... USING key is read from the left
# side (both sides hold the same value); sqlglot lists both. Each entry must still be exactly what sqlglot says.
KNOWN = {('join_using', 'lot_id'): {'insp.lot_id', 'lot.lot_id'}}

failed = checked = known_seen = 0
for case in doc['cases']:
    if case.get('error'):
        continue
    for column, want in case['columns'].items():
        want = set(want) | set(case.get('columnIndirect', {}).get(column, {}))
        checked += 1
        got = sources(column, case['sql'])
        known = KNOWN.get((case['name'], column))
        if known is not None and got == known:
            print(f"KNOWN  {case['name']}.{column}: sqlglot {sorted(got)}, golden {sorted(want)}")
            known_seen += 1
            continue
        if got != set(want):
            failed += 1
            print(f"DIFFER {case['name']}.{column}: sqlglot {sorted(got)}, golden {sorted(want)}")
print(f'sqlglot {sqlglot.__version__}: {checked - failed - known_seen}/{checked} output columns agree, {known_seen} known difference(s), {failed} disagreement(s)')
sys.exit(1 if failed else 0)
