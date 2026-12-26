"""Resource use of one collector under a steady write load (docs/CDC-DEBEZIUM-COMPARISON-PLAN-20261027.md §4).

  python collector_resources.py <out-dir> --collector go|dbz [--node primary] [--rates 50,400] [--seconds 600]

Per rate: fresh slot and empty sink, start the collector, wait for capture_started (startup time),
run the writer for --seconds, and sample the collector process tree once per second with psutil:
RSS (sum over the tree) and CPU (cores). Steady values are medians over the last 80% of the window;
peaks are maxima. The collector then catches up and the run is verified like a matrix run.
"""
import argparse, json, statistics, subprocess, sys, threading, time
from pathlib import Path

import psutil

import cdc_matrix as cm


def tree(p):
    try:
        return [p] + p.children(recursive=True)
    except psutil.Error:
        return [p]


def measure(engine, out, node, rate, seconds, seed):
    name = f'res-{cm.COLLECTOR}-{node}-{rate}'
    slot = name.replace('-', '_')
    engine.reset(node, slot)
    cm.psql('verdandi-cdc-sink', engine.sink_db, 'DROP TABLE IF EXISTS sink_rows, sink_audit, sink_txns, sink_cursor, sink_coverage')
    logpath = out / f'{name}.capture.jsonl'
    cmd = engine.capture_cmd(node, slot, cm.sink_dsn(engine))
    env = dict(cm.os.environ)
    if cm.COLLECTOR == 'dbz':
        env['VERDANDI_DBZ_STATE'] = str(out / 'dbz-state')
        cmd = [cm.JAVA, *cm.JAVA_OPTS, '-cp', f'{cm.DBZ / "classes"};{cm.DBZ / "lib" / "*"}', 'verdandi.dbz.Main'] + cmd[1:]
    else:
        cmd = [str(cm.BIN)] + cmd
    t0 = time.time()
    p = subprocess.Popen(cmd, stdout=logpath.open('w'), stderr=(out / f'{name}.capture.err').open('w'), env=env)
    proc = psutil.Process(p.pid)
    while '"capture_started"' not in logpath.read_text():
        if p.poll() is not None or time.time() - t0 > 900:
            p.kill()
            p.wait()
            raise RuntimeError(f'{name}: collector did not start')
        time.sleep(.2)
    startup_s = time.time() - t0
    samples, stop = [], threading.Event()

    def sampler():
        last = None
        while not stop.wait(1.0):
            procs = tree(proc)
            try:
                rss = sum(q.memory_info().rss for q in procs)
                cpu = sum(q.cpu_times().user + q.cpu_times().system for q in procs)
            except psutil.Error:
                continue
            now = time.time()
            if last:
                samples.append({'t': now - t0, 'rss_mib': rss / 2**20, 'cpu_cores': (cpu - last[1]) / (now - last[0])})
            last = (now, cpu)

    th = threading.Thread(target=sampler, daemon=True)
    th.start()
    w = subprocess.run([str(cm.BIN), 'writer', engine.name, engine.writer_dsn, str(seconds), str(rate), '5', str(seed)],
                       capture_output=True, text=True)
    stop.set()
    th.join()
    writer = json.loads(w.stdout.strip().splitlines()[-1])
    t1, v = time.time(), None
    while time.time() - t1 < 300:
        v = cm.verify(engine, slot)
        if v['state_equal'] and v['audit_txns_not_in_stream'] == 0:
            break
        time.sleep(3)
    catch_up_s = time.time() - t1
    p.kill()
    p.wait()
    steady = samples[len(samples) // 5:]
    res = {'collector': cm.COLLECTOR, 'java_opts': cm.JAVA_OPTS, 'node': node, 'rate': rate, 'seconds': seconds, 'startup_s': startup_s, 'writer': writer,
           'rss_mib_steady': statistics.median(s['rss_mib'] for s in steady), 'rss_mib_peak': max(s['rss_mib'] for s in samples),
           'cpu_cores_steady': statistics.median(s['cpu_cores'] for s in steady), 'cpu_cores_peak': max(s['cpu_cores'] for s in samples),
           'catch_up_s': catch_up_s, 'verify': v, 'pass': v['state_equal'] and v['audit_txns_not_in_stream'] == 0}
    (out / f'{name}.samples.json').write_text(json.dumps(samples))
    engine.cleanup(node, slot)
    print(json.dumps({k: res[k] for k in res if k not in ('verify', 'writer')}), flush=True)
    return res


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--collector', choices=('go', 'dbz'), required=True)
    ap.add_argument('--node', default='primary')
    ap.add_argument('--rates', default='50,400')
    ap.add_argument('--seconds', type=int, default=600)
    a = ap.parse_args()
    cm.COLLECTOR = a.collector
    cm.JAVA = cm.java_exe() if a.collector == 'dbz' else None
    out = Path(a.out)
    out.mkdir(parents=True)
    engine = cm.PG()
    results = [measure(engine, out, a.node, int(r), a.seconds, 100 + i) for i, r in enumerate(a.rates.split(','))]
    (out / 'resources.json').write_text(json.dumps(results, indent=2))
