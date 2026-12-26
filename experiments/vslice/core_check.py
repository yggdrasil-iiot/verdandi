"""Core-promise check bundle (docs/DIRECTION-CORE-CLAIMS-20261112.md §3, §5 step 3): one command runs the checks
of promises 1-7 on the MES source and writes one report.

  python core_check.py <out-dir> --bin-dir <dir with verdandi-fanout.exe, verdandi-cdc.exe, duckdb.exe, sqlite3.dll,
                       frozen-limits.json>
                       [--parts unit,budget,cut,recovery,inventory] [--summary <json>]
                       [--engine pgmes|mysqlmes|oraclemes|mssqlmes]

Parts (each in its own folder under out-dir, each with its own result.json):
  unit       go test of the source-read permit (controller) and the reconciler's gate and pacing
  budget     v2_source_budget.py: collector snapshot without budget refused, local and controller budget, lease wait
  cut        s2_cut.py: copies, the GAP refusal (open_gap) and copies left intact by a GAP and resync
  recovery   s5_recovery.py: kills, consumers 1/3/6 with the source statement log, offline refusals
  inventory  v2_inventory_withdraw.py: inventory, release on stop, withdrawal (last: it drops and restores accounts)
--engine mysqlmes runs the same parts on the MySQL MES source (mes_env_mysql.py up first; inventory is
v2_inventory_withdraw_mysql.py, and checks named for a PostgreSQL slot read their MySQL counterparts, ALIASES);
--engine oraclemes likewise on the Oracle MES source (mes_env_oracle.py up and tls first; inventory is
v2_inventory_withdraw_oracle.py, the slot's counterparts are the collector's sessions and its LogMiner session);
--engine mssqlmes on the SQL Server MES source (mes_env_mssql.py up first; inventory is v2_inventory_withdraw_mssql.py;
CDC keeps no reader state on the server, so the slot's counterparts are the collector's sessions and a run that left
the capture instances and CDC jobs unchanged, and the one replication connection's is a constant number of collector
sessions across 1, 3 and 6 consumers).
Start the CDC containers and run mes_env.py up first. Unregistered: no verdict on source latency (step 4).
Parts not in --parts whose result.json is already in out-dir are reported from it (marked reused), so one part
can be run again alone. Writes out-dir/core-check.json and core-check.md; --summary copies the JSON there too.
"""
import argparse, json, os, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[1] / 'src'
PARTS = ('unit', 'budget', 'cut', 'recovery', 'inventory')
SCRIPTS = {'budget': 'v2_source_budget.py', 'cut': 's2_cut.py', 'recovery': 's5_recovery.py',
           'inventory': 'v2_inventory_withdraw.py'}
# MySQL: the inventory part is its own script; checks of the promises named for PostgreSQL's slot are read from the
# MySQL part's binlog counterparts.
ENGINE_SCRIPTS = {'mysqlmes': {'inventory': 'v2_inventory_withdraw_mysql.py'},
                  'oraclemes': {'inventory': 'v2_inventory_withdraw_oracle.py'},
                  'mssqlmes': {'inventory': 'v2_inventory_withdraw_mssql.py'}}
ALIASES = {'mysqlmes': {'snapshot_granted_before_slot': 'snapshot_granted_before_stream',
                        'stop_collector_slot_inactive_30s': 'stop_collector_sessions_30s',
                        'inventory_one_slot_by_verdandi': 'inventory_one_dump_thread'},
           'oraclemes': {'snapshot_granted_before_slot': 'snapshot_granted_before_stream',
                         'stop_collector_slot_inactive_30s': 'stop_collector_sessions_30s',
                         'inventory_one_slot_by_verdandi': 'inventory_one_logminer_session'},
           'mssqlmes': {'snapshot_granted_before_slot': 'snapshot_granted_before_stream',
                        'stop_collector_slot_inactive_30s': 'stop_collector_sessions_30s',
                        'inventory_one_slot_by_verdandi': 'inventory_no_reader_state_by_verdandi',
                        'C1_one_replication_connection': 'C1_capture_sessions_constant'}}
# s2's live cuts every 15 s need the writer to outlast a cut and its check (about 30 s each over 1.25 M rows)
ARGS = {'cut': ['--writer-seconds', '150']}

# promise -> [(part, check name or callable on that part's result)]
PROMISES = {
    1: ('소비자는 원천에 추가 작업을 유발하지 않는다',
        [('recovery', 'C1_no_table_reads_by_verdandi'), ('recovery', 'C1_no_new_connections'),
         ('recovery', 'C1_one_replication_connection'), ('recovery', 'C1_same_sources_for_1_3_6'),
         ('recovery', 'C1_consumers_ok')]),
    2: ('모든 원천 읽기는 강제되는 예산 하에서 수행된다',
        [('budget', 'N_refused_without_slot'), ('budget', 'L_within_budget'), ('budget', 'C_controller_rate'),
         ('inventory', 'reconciler_granted_controller_budget'), ('inventory', 'reconciler_pass_within_budget'),
         ('unit', 'go_test')]),
    3: ('원천 읽기 허가는 연산 모드와 분리된 계약이다',
        [('budget', 'C_waited_for_lease'), ('inventory', 'snapshot_granted_before_slot'), ('unit', 'go_test')]),
    4: ('실패는 항상 가시적이다',
        [('cut', 'pass'), ('recovery', 'C2_newer_refused'), ('recovery', 'C2_older_snapshot_refused'),
         ('recovery', 'C3_sink_equal_after_kills'), ('recovery', 'C3_one_snapshot_only')]),
    5: ('중단·철수 시 제한된 시간 안에 원천 작업과 자원을 해제한다',
        [('inventory', 'stop_reconciler_sessions_10s'), ('inventory', 'stop_reconciler_lease_free_15s'),
         ('inventory', 'stop_collector_slot_inactive_30s'), ('inventory', 'stop_controller_sessions_10s'),
         ('inventory', 'stop_no_source_work_after'), ('inventory', 'withdrawal_steps_succeeded'),
         ('inventory', 'withdrawal_nothing_left'), ('inventory', 'restored')]),
    6: ('실행 결과로부터 원천 작업 목록을 생성한다',
        [('inventory', 'inventory_three_accounts_only'), ('inventory', 'inventory_no_write_statement'),
         ('inventory', 'inventory_reads_approved_tables_only'), ('inventory', 'inventory_monitor_reads_no_table'),
         ('inventory', 'inventory_no_owned_objects'), ('inventory', 'inventory_one_slot_by_verdandi')]),
    7: ('예산을 낮추면 원천 교란이 감소한다 (부분: 원천 읽기 속도만, 지연시간은 단계 4)',
        [('budget', 'peak_order_U_L_C')]),
}


def unit(out, engine='pgmes'):
    out.mkdir(parents=True, exist_ok=True)
    runs = [(SRC, ['go', 'test', './internal/control/', '-run', 'SourcePermit', '-count=1']),
            (SRC / 'cdc', ['go', 'test', '.', '-run', 'Permit|Paced|Gate', '-count=1'])]
    if engine == 'mysqlmes':  # the controller's MySQL capture metrics and GTID positions
        runs.append((SRC, ['go', 'test', '.', '-run', 'Freshness|SourcePosition|GTIDHead|MySQLRestartSet|IsMySQLDSN', '-count=1']))
    if engine == 'oraclemes':  # the controller's Oracle capture metrics and SCN positions
        runs.append((SRC, ['go', 'test', '.', '-run', 'Freshness|SourcePosition|SCN|OracleRedo|IsOracleDSN', '-count=1']))
    if engine == 'mssqlmes':  # the controller's SQL Server capture metrics and LSN positions
        runs.append((SRC, ['go', 'test', '.', '-run', 'Freshness|SourcePosition|PositionCmp|MSSQL', '-count=1']))
    res = []
    for cwd, cmd in runs:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
        res.append({'cmd': ' '.join(cmd), 'cwd': str(cwd.relative_to(SRC.parent)), 'exit': r.returncode,
                    'out': (r.stdout + r.stderr)[-1500:]})
    checks = {'go_test': all(x['exit'] == 0 for x in res)}
    out_res = {'runs': res, 'checks': checks, 'pass': checks['go_test']}
    (out / 'result.json').write_text(json.dumps(out_res, indent=1))
    return out_res


def derived(part, r):
    """Checks the bundle reads from a part's numbers rather than its own check list."""
    if part == 'budget' and all(k in r for k in ('U', 'L', 'C')):
        p = [r[k]['source_peak_10s_rows_per_s'] for k in ('U', 'L', 'C')]
        return {'peak_order_U_L_C': p[0] > p[1] > p[2]}
    return {}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--parts', default=','.join(PARTS))
    ap.add_argument('--summary')
    ap.add_argument('--engine', choices=('pgmes', 'mysqlmes', 'oraclemes', 'mssqlmes'), default='pgmes')
    a = ap.parse_args()
    scripts = {**SCRIPTS, **ENGINE_SCRIPTS.get(a.engine, {})}
    engine_args = [] if a.engine == 'pgmes' else ['--engine', a.engine]
    missing = [f for f in ('verdandi-fanout.exe', 'verdandi-cdc.exe', 'duckdb.exe', 'sqlite3.dll', 'frozen-limits.json')
               if not (Path(a.bin_dir) / f).exists()]
    if missing:  # consumers run duckdb.exe: without it every consumer attempt fails (exit status 15)
        sys.exit(f'missing in --bin-dir: {", ".join(missing)}')
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, VERDANDI_VS_BIN=a.bin_dir, VERDANDI_CDC_BIN=str(Path(a.bin_dir) / 'verdandi-cdc.exe'))
    env.pop('VERDANDI_ALLOW_UNBUDGETED', None)
    parts = [p for p in PARTS if p in a.parts.split(',')]
    results, timing = {}, {}
    for p in parts:
        t = time.time()
        if p == 'unit':
            results[p] = unit(out / p, a.engine)
        else:
            d = out / p
            f = d / 'result.json'
            if f.exists():  # a rerun must not read the result of an earlier run of the same part (external review 1, PR #80)
                f.replace(d / 'result.prev.json')
            with (out / f'{p}.log').open('w') as log:
                extra = engine_args if p != 'inventory' or a.engine == 'pgmes' else []  # the MySQL, Oracle and SQL Server scripts have no --engine
                r = subprocess.run([sys.executable, str(HERE / scripts[p]), str(d), '--bin-dir', a.bin_dir, *ARGS.get(p, []), *extra],
                                   cwd=HERE,
                                   env=env, stdout=log, stderr=subprocess.STDOUT)
            # a part that wrote no result.json failed (its log has why): an empty check list must not read as passing
            results[p] = json.loads(f.read_text()) if f.exists() else {'exit': r.returncode, 'error': 'no result.json', 'pass': False}
            results[p].setdefault('exit', r.returncode)
            if r.returncode != 0:  # a part that exited nonzero failed, whatever its result.json says
                results[p]['pass'] = False
        timing[p] = round(time.time() - t, 1)
        print(json.dumps({'part': p, 'seconds': timing[p], 'pass': results[p].get('pass', all(results[p].get('checks', {}).values()))}),
              flush=True)
    for p in PARTS:
        f = out / p / 'result.json'
        if p not in results and f.exists():
            results[p] = json.loads(f.read_text())
            timing[p] = 'reused'
    parts = [p for p in PARTS if p in results]

    flat = {}
    for p, r in results.items():
        c = dict(r.get('checks', {}))
        if 'pass' in r:
            c['pass'] = r['pass']
        c.update(derived(p, r))
        flat[p] = c
    promises = {}
    for n, (title, items) in PROMISES.items():
        alias = ALIASES.get(a.engine, {})
        got = [{'part': p, 'check': alias.get(k, k), 'ok': flat[p].get(alias.get(k, k))} for p, k in items if p in flat]
        promises[n] = {'promise': title, 'checks': got,
                       'verdict': None if not got else all(x['ok'] is True for x in got)}
    # a part run now that exited nonzero fails the whole check, whatever its selected checks say (external review 2, PR #80)
    failed = [p for p, r in results.items() if timing.get(p) != 'reused' and r.get('exit', 0) not in (0, None)]
    report = {'date': time.strftime('%Y-%m-%d'), 'engine': a.engine, 'parts': parts, 'seconds': timing, 'promises': promises,
              'part_checks': flat, 'failed_parts': failed,
              'pass': not failed and all(v['verdict'] is not False for v in promises.values())}
    (out / 'core-check.json').write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding='utf-8')
    (out / 'core-check.md').write_text(md(report), encoding='utf-8')
    if a.summary:
        Path(a.summary).write_text(json.dumps(report, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    print(md(report))
    sys.exit(0 if report['pass'] else 1)


def md(rep):
    mark = {True: 'PASS', False: 'FAIL', None: '-'}
    lines = [f"# Core-promise check ({rep.get('engine', 'pgmes')}, {rep['date']})", '', '| # | promise | verdict | checks |', '|---|---|---|---|']
    for n, v in rep['promises'].items():
        cs = ', '.join(f"{x['part']}:{x['check']}={mark[x['ok']] if x['ok'] in (True, False) else '-'}" for x in v['checks'])
        lines.append(f"| {n} | {v['promise']} | {mark[v['verdict']]} | {cs} |")
    lines += ['', 'Part durations (s): ' + ', '.join(f'{k} {v}' for k, v in rep['seconds'].items())]
    return '\n'.join(lines) + '\n'


if __name__ == '__main__':
    main()
