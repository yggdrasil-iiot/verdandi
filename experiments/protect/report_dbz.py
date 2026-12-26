"""Markdown tables of the Debezium source-protection comparison for the result report
(docs/PROTECTION-TEST-PLAN-DBZ-PG-20261028.md §4, §7). Only formats analyze_dbz.py output; computes no verdict.

  python report_dbz.py ANALYSIS.json [CAMPAIGN_DIR]

CAMPAIGN_DIR (the dbz_campaign.py OUT_DIR) adds the Debezium start times from its logs/ and the campaign
steps from campaign.jsonl.
"""
import glob, json, os, statistics, sys


def num(v, nd=3):
    return '-' if v is None else f'{v:.{nd}f}' if isinstance(v, float) else str(v)


def ci(r, nd=3):
    lo, hi = (r.get('ci95') or [None, None])
    return '-' if lo is None else f'[{num(lo, nd)}, {num(hi, nd)}]'


def table(head, rows):
    out = ['| ' + ' | '.join(head) + ' |', '|' + ' --- |' * len(head)]
    out += ['| ' + ' | '.join(str(c) for c in r) + ' |' for r in rows]
    return '\n'.join(out)


def comparison_rows(c, verdicts):
    rows = []
    for m, label, lim in (('write_p50_ms', '쓰기 p50 (ms)', 'delta'), ('write_p99_ms', '쓰기 p99 (ms)', 'delta'),
                          ('err_pp', '오류 비율 (%p)', 'allowance'), ('late250_pp', '데드라인 초과율 (%p)', 'allowance')):
        r = c.get(m) or {}
        rows.append([label, r.get('n', '-'), num(r.get('hl')), ci(r), num(r.get(lim)), r.get('verdict', '-') if verdicts else '-'])
    st = c.get('stall') or {}
    rows.append(['정지 시간 (단측 부호 순위)', st.get('n', '-'), f"p = {num(st.get('p'))}", '-', 'α 0.05',
                 st.get('verdict', '-') if verdicts else '-'])
    return rows


def debezium_starts(camp):
    secs = []
    for p in sorted(glob.glob(os.path.join(camp, 'logs', 'session*.log'))):
        for line in open(p, encoding='utf-8', errors='replace'):
            if '"collector_started"' in line and '"debezium"' in line:
                try:
                    secs.append(json.loads(line)['seconds'])
                except (ValueError, KeyError):
                    pass
    return secs


def main(path, camp=None):
    a = json.load(open(path, encoding='utf-8'))
    overall = a.get('overall', a.get('selftest_overall'))
    conf, ax2 = a['confirmatory'], a['axis2']
    status = a['unit_status']
    counts = {s: sum(1 for v in status.values() if v == s) for s in sorted(set(status.values()))}
    print(f"## 판정 요약 ({a['mode']})\n")
    print(table(['항목', '값'], [
        ['종합 판정', overall], ['축 1 (C2D−C1)', conf.get('axis1', '-')], ['축 2', ax2['status']],
        ['분석 세트 수', a['units_analysed']], ['세트 상태', ', '.join(f'{k} {v}' for k, v in counts.items())],
        ['스케줄 해시', f"`{a['schedule_sha256'][:16]}…` (동결 일치: {a['schedule_frozen']})"],
        ['자원 상한 실패 블록 (C2D, 모든 시도)', len(a['resource_failed_blocks_any_attempt'].get('C2D') or [])]]))
    print(f"\n## 확증적 비교 C2D−C1 (n = {conf['n']})\n")
    print(table(['지표', 'n', 'HL 추정', '95% 신뢰구간', 'δ / 허용치', '판정'], comparison_rows(conf, True)))
    for d in a['descriptive']:
        print(f"\n## 기술 비교 {d['comparison']} (n = {d['n']}, 판정 없음)\n")
        print(table(['지표', 'n', 'HL 추정', '95% 신뢰구간', 'δ / 허용치', '판정'], comparison_rows(d, False)))
    print('\n## 조건별 오류·데드라인 초과 비율 (400/s 분석 블록)\n')
    print(table(['조건', '블록', '쓰기', '오류 %', '데드라인 초과 %'],
                [[k, v['blocks'], v['writes'], num(v['err_pct'], 4), num(v['late250_pct'], 4)]
                 for k, v in sorted(a['rates_by_condition'].items())]))
    led = ax2['ledger']
    print(f"\n## 축 2와 수집 지연 (C2·C2D 블록 {len(led)}개)\n")
    print(table(['블록', '조건', '유효', '지연 p50 (ms)', '지연 p99 (ms)', '웜업 (s)', '축 2 실패 항목', '자원'],
                [[f"`{os.path.relpath(r['dir'], os.path.dirname(os.path.dirname(r['dir'])))}`".replace('\\', '/'),
                  r['condition'], r['block_valid'], num(r['lag_p50_ms'], 1), num(r['lag_p99_ms'], 1), num(r['warmup_s'], 0),
                  ', '.join(r['axis2_failed']) or '-', 'PASS' if r['resources'].get('pass') else 'FAIL'] for r in led]))
    for cond in ('C2', 'C2D'):
        p99 = [r['lag_p99_ms'] for r in led if r['condition'] == cond and r['block_valid'] and r['lag_p99_ms'] is not None]
        if p99:
            print(f"\n- {cond} 유효 블록 {len(p99)}개의 수집 지연 p99: 중앙값 {statistics.median(p99):.1f} ms, "
                  f"최소 {min(p99):.1f} ms, 최대 {max(p99):.1f} ms")
    cap = a['capture_reconciliation']
    print('\n## 대사 (C2·C2D 블록)\n')
    print(table(['조건', '블록', '원천 토큰', '싱크 토큰', '불일치 토큰'],
                [[c, sum(1 for r in cap if r['condition'] == c), sum(r['source_tokens'] or 0 for r in cap if r['condition'] == c),
                  sum(r['sink_tokens'] or 0 for r in cap if r['condition'] == c),
                  sum(r['unmatched'] or 0 for r in cap if r['condition'] == c)] for c in ('C2', 'C2D')]))
    if camp:
        print()
        secs = debezium_starts(camp)
        if secs:
            print(f"\n- Debezium 시작부터 `capture_started`까지 (블록 {len(secs)}개): 중앙값 {statistics.median(secs):.1f} s, "
                  f"최소 {min(secs):.1f} s, 최대 {max(secs):.1f} s")
        steps = [json.loads(l) for l in open(os.path.join(camp, 'campaign.jsonl'), encoding='utf-8')]
        poll = next((s for s in steps if s['step'] == 'poll_choice'), None)
        if poll:
            print(f"- Debezium `poll.interval.ms`: {poll['poll_interval_ms'] or '기본값 (500)'} "
                  f"(기본값 사전 점검 블록 지연 p99 {num((poll.get('default_block') or {}).get('lag_p99_ms'), 1)} ms)")


if __name__ == '__main__':
    main(*sys.argv[1:3])
