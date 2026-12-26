"""Recount from the saved full2 records, without a new run (external review 1 of PR #80).

1. logout_cached (the logout half of a pooled connection reset) was counted as a statement by
   MSSQLSourceLog.summary and statement_inventory. Here it is moved out of statements and kinds['other'] into
   pooled_logouts, per login, for the inventory and for the recovery part's source_log windows.
2. The reconciler's row count was taken before the writer. The count it read is the verify count after the
   writer's catch-up (catch_up.source_rows); the floor at the budget follows.

python recount.py <runs-dir> [--write-inventory <results/core-check-inventory-mssql.md>]
Prints the recounted figures as JSON; with --write-inventory, rewrites that file from the recounted inventory.
"""
import argparse
import json
import sys
from pathlib import Path

SHAPE = 'logout_cached: '


def fix_inventory(stmts):
    out = {}
    for user, e in stmts.items():
        e = dict(e)
        n = e.get('shapes', {}).get(SHAPE, {}).get('count', 0)
        if n:
            e['statements'] -= n
            k = e['shapes'][SHAPE]['kind']
            e['kinds'] = {kk: (v - n if kk == k else v) for kk, v in e['kinds'].items()}
            e['kinds'] = {kk: v for kk, v in e['kinds'].items() if v}
            e['shapes'] = {s: v for s, v in e['shapes'].items() if s != SHAPE}
        e['pooled_logouts'] = e.get('pooled_logouts', 0) + n
        out[user] = e
    return out


def fix_window(log):
    """A source_log entry of the recovery part: examples show logout_cached; it pairs one to one with
    pooled_resets in the saved windows (each go-mssqldb reset fires login_cached and logout_cached)."""
    out = {}
    for k, e in log.items():
        e = dict(e)
        if any(x.startswith('logout_cached') for x in e.get('examples', [])):
            e['pooled_logouts'] = e['pooled_resets']
            e['statements'] -= e['pooled_resets']
        out[k] = e
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('runs')
    ap.add_argument('--write-inventory')
    a = ap.parse_args()
    runs = Path(a.runs)
    inv = json.loads((runs / 'mssql-cc-full2/inventory/result.json').read_text(encoding='utf-8'))
    rec = json.loads((runs / 'mssql-cc-full2/recovery/details.json').read_text(encoding='utf-8'))
    stmts = fix_inventory(inv['inventory']['statements'])
    rows = inv['catch_up']['source_rows']
    report = {
        'inventory': {u: {k: e[k] for k in ('statements', 'pooled_resets', 'pooled_logouts', 'kinds')} for u, e in stmts.items()},
        'recovery_kills_monitor': fix_window(rec['kills']['source_log']).get('-|verdandi_monitor|-'),
        'recovery_windows_monitor': {i: fix_window(w['source_log']).get('-|verdandi_monitor|-', {}).get('statements')
                                     for i, w in (rec['windows'].items() if isinstance(rec['windows'], dict)
                                                  else enumerate(rec['windows'])) if 'source_log' in w},
        'reconciler': {'rows_saved': inv['reconciler']['rows'], 'rows': rows, 'budget': inv['budget'],
                       'min_pass_s_at_budget': round(rows / inv['budget'], 1), 'pass_s': inv['reconciler']['pass_s']},
    }
    print(json.dumps(report, indent=1, ensure_ascii=False))
    if a.write_inventory:
        sys.path.insert(0, str(Path(__file__).resolve().parents[3]))  # experiments/vslice
        import v2_inventory_withdraw_mssql as w
        inv['inventory']['statements'] = stmts
        md = w.inventory_md(inv)
        Path(a.write_inventory).write_text(md, encoding='utf-8', newline='\n')


if __name__ == '__main__':
    main()
