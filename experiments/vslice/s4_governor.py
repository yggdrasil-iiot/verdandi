"""S4 gate of the vertical slice: Governor integration (docs/VERTICAL-SLICE-PG-INTAKE-DESIGN-20261028.md §3.5, §5).

  python s4_governor.py <out-dir> --bin-dir <dir> [--writer-seconds 300]

The collector runs inside a Local Executor Job (verdandi-fanout collector-job, 768 MiB, JVM heap -Xmx256m); the
controller samples capture metrics in Go (VERDANDI_CAPTURE_*) and gets host and source-probe metrics from this
harness. The writer runs at 50 tx/s through all phases; a light consumer (defect_pareto over one cut) is
submitted once per phase.
  A baseline            consumers admitted
  B source latency      source probes above the hard limit (synthetic): capture stays NORMAL and keeps
                        streaming, consumers are still admitted (they never read the source), heavy source
                        reads (Credit "source") are refused
  C host pressure       host CPU 95% (synthetic): consumers rejected (HOST_PRESSURE), capture streams on
  D retained WAL        collector stopped and WAL generated until the slot retains at least 50% of
                        max_slot_wal_keep_size (real): consumers rejected (RETAINED_WAL_WARNING), the change
                        is audited and the capture state is red; the collector restarts and catches up
  E recovery            verdict cleared, consumers admitted again
At the end the sink must equal the source (verdandi-cdc verify pgmes).
"""
import argparse, json, sys, threading, time

import vslice
import cdc_matrix as cm  # on the path once vslice is imported
from vslice import Slice, Controller, CONSUMERS, api

JOB_MIB = 768  # 512 MiB: the JVM (-Xmx256m) exceeded the Job commit limit during an initial sync (s4-governor-20261028-job512)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--writer-seconds', type=int, default=300)
    ap.add_argument('--phase-seconds', type=int, default=25)
    a = ap.parse_args()
    s = Slice(a.out, a.bin_dir, 'vs_s4', job_mib=JOB_MIB)
    s.reset()
    s.note('source_before', counts=s.source_counts())
    feed = {'p99': 5.0, 'cpu': 10.0}
    stats = vslice.healthy_stats()

    def metrics():
        st = {k: dict(v, p99=feed['p99'], scheduled_p99=feed['p99']) for k, v in stats.items()}
        return {'stats': st, 'disk_free_mib': 100000, 'window_end': time.time() - .1, 'data_age_ms': 0,
                'host_cpu': feed['cpu'], 'host_memory': 50}

    timeline, phase, mem = [], {'name': 'setup'}, {'rss_max_mib': 0, 'peak_wset_mib': 0}
    stop = threading.Event()

    def sample():
        while not stop.wait(1):
            try:
                st = api('/status', timeout=2)
                cs = st.get('capture_state') or {}
                m = cs.get('metrics') or {}
                timeline.append({'t': round(time.time() - s.t0, 1), 'phase': phase['name'], 'mode': st['mode'], 'capture': st['capture'],
                                 'reason': st['reason'], 'verdict': cs.get('verdict'), 'color': cs.get('color'),
                                 'source_mode': cs.get('source_mode'), 'sink_position': m.get('sink_position'),
                                 'sink_lag_bytes': m.get('sink_lag_bytes'), 'slot_lag_bytes': m.get('slot_lag_bytes'),
                                 'retained_wal_bytes': m.get('retained_wal_bytes'), 'wal_cap_bytes': m.get('wal_cap_bytes'),
                                 'wal_status': m.get('wal_status'), 'sink_commit_age_ms': m.get('sink_commit_age_ms'), 'error': m.get('error')})
            except Exception as e:
                timeline.append({'t': round(time.time() - s.t0, 1), 'phase': phase['name'], 'error': str(e)})
            try:
                if s.p and s.p.poll() is None:
                    mi = vslice.java_child(s.p).memory_info()
                    mem['rss_max_mib'] = max(mem['rss_max_mib'], mi.rss / 2**20)
                    mem['peak_wset_mib'] = max(mem['peak_wset_mib'], getattr(mi, 'peak_wset', 0) / 2**20)
            except Exception:
                pass

    pareto = next(c for c in CONSUMERS['consumers'] if c['name'] == 'defect_pareto')
    phases, ctl = {}, None

    def consumer(tag):
        tid = f'pareto-{tag}'
        code, body, _ = ctl.submit_admitted(tid, vslice.consumer_work(pareto, snap['manifest'], s.out / 'control' / tid))
        d = body if isinstance(body, dict) else {'outcome': 'HTTP', 'reason': body}
        st = ctl.wait_task(tid)[0]['state'] if code == 200 and d.get('outcome') == 'ADMITTED' else None
        return {'id': tid, 'status': code, 'outcome': d.get('outcome'), 'reason': d.get('reason'), 'final_state': st}

    def window(name, seconds):
        """Collect the timeline of one phase while it lasts."""
        phase['name'] = name
        n = len(timeline)
        time.sleep(seconds)
        return timeline[n:]

    def advanced(rows):
        pos = [vslice_lsn(r['sink_position']) for r in rows if r.get('sink_position')]
        return len(pos) >= 2 and pos[-1] > pos[0]

    try:
        s.start()
        s.note('initial_sync_done', seconds=s.wait_started())
        job = next((json.loads(l) for l in (s.out / 'collector.jsonl').read_text().splitlines() if '"collector_job_started"' in l), None)
        s.note('collector_job', event=job)
        snap = s.cut()
        s.note('cut', **snap)
        ctl = Controller(s.out / 'control', a.bin_dir, metrics, env=vslice.capture_env(s))
        threading.Thread(target=sample, daemon=True).start()
        ctl.wait_mode('NORMAL')
        w = s.writer(a.writer_seconds)

        rows = window('A_baseline', a.phase_seconds)
        phases['A'] = {'consumer': consumer('A'), 'samples': len(rows), 'capture_normal': all(r.get('capture') == 'NORMAL' for r in rows),
                       'sink_advanced': advanced(rows)}
        s.note('phase', name='A', **phases['A'])

        feed['p99'] = 30.0
        time.sleep(3)
        credit = api('/credit', {'kind': 'source'})
        rows = window('B_source_latency', a.phase_seconds)
        phases['B'] = {'consumer': consumer('B'), 'source_credit': credit, 'samples': len(rows),
                       'source_mode': sorted({r.get('source_mode') for r in rows}), 'capture_normal': all(r.get('capture') == 'NORMAL' for r in rows),
                       'sink_advanced': advanced(rows), 'max_sink_lag_bytes': max((r.get('sink_lag_bytes') or 0) for r in rows)}
        s.note('phase', name='B', **phases['B'])
        feed['p99'] = 5.0

        feed['cpu'] = 95.0
        time.sleep(3)
        rows = window('C_host_pressure', a.phase_seconds)
        phases['C'] = {'consumer': consumer('C'), 'samples': len(rows), 'modes': sorted({r.get('mode') for r in rows}),
                       'capture_normal': all(r.get('capture') == 'NORMAL' for r in rows), 'sink_advanced': advanced(rows)}
        s.note('phase', name='C', **phases['C'])
        feed['cpu'] = 10.0
        time.sleep(4)

        phase['name'] = 'D_retained_wal'
        s.stop()
        warn_at = None
        for _ in range(30):
            cm.psql('verdandi-cdc-primary', 'verdandicdc', "INSERT INTO wal_filler SELECT g, repeat(md5(g::text), 30) FROM generate_series(1,20000) g")
            cm.psql('verdandi-cdc-primary', 'verdandicdc', 'CHECKPOINT')
            time.sleep(1.5)
            last = timeline[-1]
            if last.get('verdict') == 'RETAINED_WAL_WARNING':
                warn_at = last
                break
        cm.psql('verdandi-cdc-primary', 'verdandicdc', 'TRUNCATE wal_filler')
        rej = consumer('D')
        st = api('/status')
        s.start()
        s.wait_started()
        t1 = time.time()
        while time.time() - t1 < 300 and (timeline[-1].get('verdict') or timeline[-1].get('mode') != 'NORMAL'):
            time.sleep(1)
        cleared_after = round(time.time() - t1, 1)
        audit = [json.loads(l) for l in (s.out / 'control' / 'admission.jsonl').read_text().splitlines()]
        changes = [x['data'] for x in audit if x['type'] == 'CAPTURE_STATE_CHANGED']
        phases['D'] = {'warning_sample': warn_at, 'consumer': rej, 'status_color': (st.get('capture_state') or {}).get('color'),
                       'operating_color': st.get('operating_color'),
                       'audited': [c['verdict'] for c in changes], 'slot_status_at_warning': (warn_at or {}).get('wal_status'),
                       'cleared_after_restart_seconds': cleared_after}
        s.note('phase', name='D', **phases['D'])

        rows = window('E_recovery', 5)
        phases['E'] = {'consumer': consumer('E'), 'modes': sorted({r.get('mode') for r in rows})}
        s.note('phase', name='E', **phases['E'])

        phase['name'] = 'drain'
        s.note('writer_done', writer=s.writer_result(w))
        v, sec = s.catch_up()
        s.note('caught_up', seconds=sec, verify=v)
    finally:
        stop.set()
        if ctl:
            ctl.close()
        (s.out / 'timeline.json').write_text(json.dumps(timeline, indent=0))
        s.close()

    A, B, C, D, E = (phases[k] for k in 'ABCDE')
    checks = {
        'collector_in_job': bool(job) and job.get('memory_mib') == JOB_MIB,
        'A_consumer_succeeded': A['consumer']['final_state'] == 'SUCCEEDED',
        'B_capture_streams': B['capture_normal'] and B['sink_advanced'] and 'PAUSED' in B['source_mode'],
        'B_consumer_succeeded': B['consumer']['final_state'] == 'SUCCEEDED',
        'B_source_credit_refused': B['source_credit'].get('allowed') is False,
        'C_capture_streams': C['capture_normal'] and C['sink_advanced'],
        'C_consumer_rejected': C['consumer']['outcome'] == 'REJECTED' and C['consumer']['reason'] == 'HOST_PRESSURE',
        'D_warning_before_loss': bool(D['warning_sample']) and D['slot_status_at_warning'] != 'lost',
        'D_consumer_rejected': D['consumer']['outcome'] == 'REJECTED' and D['consumer']['reason'] == 'RETAINED_WAL_WARNING',
        'D_red_and_audited': D['status_color'] == 'RED' and 'RETAINED_WAL_WARNING' in D['audited'],
        'E_consumer_succeeded': E['consumer']['final_state'] == 'SUCCEEDED',
        'sink_equals_source': v['state_equal'] and v['audit_txns_not_in_stream'] == 0 and v['gaps'] == 0,
    }
    res = {'checks': checks, 'collector_memory': mem, 'job_mib': JOB_MIB, 'pass': all(checks.values())}
    (s.out / 'result.json').write_text(json.dumps(res, indent=1))
    s.note('result', **res)
    sys.exit(0 if res['pass'] else 1)


def vslice_lsn(x):
    hi, lo = x.split('/')
    return (int(hi, 16) << 32) + int(lo, 16)


if __name__ == '__main__':
    main()
