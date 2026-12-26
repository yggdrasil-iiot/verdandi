"""A/A baseline: the frozen operating gate with zero Verdandi work, repeated in back-to-back windows.

The load generators (ops.py, host_probe.py), the gate formula and frozen-limits.json are reused
unchanged, so each window answers: "how often does the gate fail when Verdandi does nothing?"
A gate whose A/A failure rate is not near zero cannot attribute an A/B failure to Verdandi.
No Verdandi binary is started. Source containers are restored to their prior running state.
"""
import os, sys, json, time, threading, subprocess, collections, datetime, argparse
from pathlib import Path
import psutil, psycopg
from disk_pdh import DiskProbe

R = Path(__file__).parent
LIMITS = json.loads((R / 'frozen-limits.json').read_text())
SOURCES = [('eidos-mp-a-20261018', 58080, 'db-a'), ('eidos-mp-b-20261018', 58081, 'db-b')]
LOAD_NAME = 'verdandi-aa-load'
NETWORK = 'eidos-mp-20261018'
p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--windows', type=int, default=24)
p.add_argument('--window-seconds', type=float, default=93)
p.add_argument('--warmup-seconds', type=float, default=180)
p.add_argument('--out', default=None)
args = p.parse_args()
tag = os.environ.get('VERDANDI_RUN_TAG') or datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
O = Path(args.out) if args.out else R.parent / ('baseline-aa-' + tag)
O.mkdir(parents=True)
STOP = threading.Event()
VMOFFSET = 0.0
CURRENT = {'window': 'setup'}


class Stream:
    def __init__(self, cmd, name):
        self.rows = []
        self.lock = threading.Lock()
        self.f = (O / (name + '.jsonl')).open('w')
        self.p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=(O / (name + '-stderr.txt')).open('w'), text=True, encoding='utf8')
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        for line in self.p.stdout:
            try:
                v = json.loads(line)
            except ValueError:
                continue
            v['host_received'] = time.time()
            self.f.write(json.dumps(v) + '\n')
            self.f.flush()
            with self.lock:
                self.rows.append(v)


# Identical to ramp_final.py so the A/A verdict uses the A/B gate unchanged.
def pct(a, q):
    return sorted(a)[int((len(a) - 1) * q)] if a else None


def stats(a, b):
    out = {}
    for cohort, stream, typ in [('linux', linux, 'samples'), ('windows', windows, 'host_samples')]:
        with stream.lock:
            rr = list(stream.rows)
        for i, g in enumerate(['db-a', 'db-b']):
            dest = g if cohort == 'linux' else 58080 + i
            li, gi = (3, 4) if cohort == 'linux' else (2, 3)
            off = VMOFFSET if cohort == 'linux' else 0
            ss = [x for r in rr if r.get('type') == typ for x in r['samples'] if x[1] == dest and a + off <= x[0] < b + off]
            es = [x for r in rr if r.get('type') == typ for x in r['errors'] if x[1] == dest and a + off <= x[0] < b + off]
            out[cohort + '/' + g] = {'n': len(ss), 'tps': len(ss) / (b - a), 'p99': pct([x[li] for x in ss], .99),
                                     'scheduled_p99': pct([x[li] + x[gi] for x in ss], .99),
                                     'max': max([x[li] for x in ss], default=None), 'errors': es}
    return out


def gate(s):
    return {key: {'rtt': v['p99'] is not None and v['p99'] <= LIMITS[key]['hard'],
                  'scheduled': v['scheduled_p99'] is not None and v['scheduled_p99'] <= LIMITS[key]['scheduled'],
                  'rate': v['tps'] >= (180 if key.startswith('linux') else 20) * .95,
                  'no_errors': not v['errors']} for key, v in s.items()}


def heartbeat(a, b):
    # Probe timer lateness: separates probe/VM scheduling from source latency.
    out = {}
    for cohort, stream in [('linux', linux), ('windows', windows)]:
        off = VMOFFSET if cohort == 'linux' else 0
        with stream.lock:
            v = [t[1] for r in stream.rows if r.get('type') == 'heartbeat_tick' for t in r['samples'] if a + off <= t[0] < b + off]
        out[cohort] = {'n': len(v), 'p50': pct(v, .5), 'p99': pct(v, .99), 'max': max(v, default=None)}
    return out


def pg_state():
    out = {}
    for _, port, db in SOURCES:
        try:
            with psycopg.connect(host='127.0.0.1', port=port, dbname='verdandibench', user='postgres', password='verdandi-bench-only',
                                 application_name='verdandi-aa-observer', autocommit=True, connect_timeout=3) as c:
                t = c.execute("SELECT n_live_tup,n_dead_tup,n_tup_hot_upd,autovacuum_count,autoanalyze_count FROM pg_stat_user_tables WHERE relname='operational'").fetchone()
                bg = c.execute('SELECT checkpoints_timed,checkpoints_req,checkpoint_write_time,checkpoint_sync_time FROM pg_stat_bgwriter').fetchone()
                wal = c.execute('SELECT wal_records,wal_bytes,wal_write,wal_sync,wal_write_time,wal_sync_time FROM pg_stat_wal').fetchone()
                size = c.execute("SELECT pg_total_relation_size('operational')").fetchone()[0]
            out[db] = {'operational': dict(zip(['live', 'dead', 'hot_updates', 'autovacuum', 'autoanalyze'], t)),
                       'bgwriter': dict(zip(['timed', 'req', 'write_ms', 'sync_ms'], bg)),
                       'wal': dict(zip(['records', 'bytes', 'write', 'sync', 'write_ms', 'sync_ms'], [float(x) for x in wal])),
                       'operational_bytes': size}
        except Exception as e:
            out[db] = {'error': str(e)}
    return out


def attribution():
    # Per-process CPU/IO per second, labelled by window, as in guard_campaign.py.
    f = (O / 'process-disk-telemetry.jsonl').open('w')
    prev = {}
    last = time.time()
    probe = DiskProbe()
    while not STOP.wait(1):
        now = time.time()
        out = []
        cur = {}
        for proc in psutil.process_iter(['pid', 'name', 'create_time', 'cpu_times', 'io_counters']):
            try:
                x = proc.info
                c = x['cpu_times']
                io = x['io_counters']
                key = (x['pid'], x['create_time'])
                v = (c.user + c.system, io.read_bytes if io else 0, io.write_bytes if io else 0)
                cur[key] = v
                if key in prev:
                    d = [max(0, v[i] - prev[key][i]) for i in range(3)]
                    if any(d):
                        out.append({'pid': x['pid'], 'name': x['name'], 'cpu_s': d[0], 'read_bytes': d[1], 'write_bytes': d[2]})
            except (psutil.Error, AttributeError, TypeError):
                pass
        f.write(json.dumps({'utc': now, 'interval_s': now - last, 'window': CURRENT['window'], 'cpu_percent': psutil.cpu_percent(),
                            'memory_percent': psutil.virtual_memory().percent, 'processes': out, 'disk': probe.sample()}) + '\n')
        f.flush()
        prev = cur
        last = now
    probe.close()
    f.close()


def top_processes(window):
    cpu = collections.Counter()
    secs = 0.0
    try:
        for line in (O / 'process-disk-telemetry.jsonl').open():
            r = json.loads(line)
            if r['window'] != window:
                continue
            secs += r['interval_s']
            for x in r['processes']:
                cpu[x['name']] += x['cpu_s']
    except (OSError, ValueError):
        return {}
    return {n: round(c / secs * 100, 1) for n, c in cpu.most_common(10)} if secs else {}


def running(name):
    return subprocess.run(['docker', 'inspect', '-f', '{{.State.Running}}', name], capture_output=True, text=True).stdout.strip() == 'true'


def wait_ready(port, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        try:
            with psycopg.connect(host='127.0.0.1', port=port, dbname='verdandibench', user='postgres', password='verdandi-bench-only', connect_timeout=2):
                return
        except Exception:
            time.sleep(1)
    raise RuntimeError(f'source on {port} not ready')


report = {'protocol': {'purpose': 'A/A false-failure rate of the frozen operating gate with zero Verdandi work',
                       'windows': args.windows, 'window_seconds': args.window_seconds, 'warmup_seconds': args.warmup_seconds,
                       'gate': 'ramp_final.py gate() unchanged; frozen-limits.json unchanged', 'verdandi_processes': 0,
                       'no_baseline_retry': True},
          'limits': LIMITS, 'host': {'logical_cpus': psutil.cpu_count(), 'start_top': None}, 'windows': []}
prior = {name: running(name) for name, _, _ in SOURCES}
report['sources_prior_running'] = prior
linux = windows = None
since = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
try:
    subprocess.run(['docker', 'rm', '-f', LOAD_NAME], capture_output=True)
    for name, port, _ in SOURCES:
        if not prior[name]:
            subprocess.run(['docker', 'start', name], check=True, capture_output=True)
        wait_ready(port)
    threading.Thread(target=attribution, daemon=True).start()
    linux = Stream(['docker', 'run', '--rm', '--name', LOAD_NAME, '--network', NETWORK, '--cpuset-cpus', '6,7', '--cpus', '1', '--memory', '256m',
                    '--mount', f'type=bind,source={R},target=/code,readonly', 'verdandi-governor:20261017', '/usr/bin/python3', '/code/ops.py'], 'linux-ops')
    windows = Stream([sys.executable, str(R / 'host_probe.py')], 'windows-ops')
    time.sleep(10)
    a = time.time()
    vm = float(subprocess.check_output(['docker', 'exec', LOAD_NAME, '/usr/bin/python3', '-c', 'import time;print(time.time())']))
    b = time.time()
    VMOFFSET = vm - (a + b) / 2
    report['clock'] = {'offset': VMOFFSET, 'uncertainty': (b - a) / 2}
    CURRENT['window'] = 'warmup'
    report['pg_start'] = pg_state()
    time.sleep(args.warmup_seconds)
    report['host']['warmup_top'] = top_processes('warmup')
    for i in range(1, args.windows + 1):
        name = f'w{i:02d}'
        CURRENT['window'] = name
        before = pg_state()
        start = time.time()
        time.sleep(args.window_seconds)
        end = time.time()
        time.sleep(1.5)  # let the last samples arrive before slicing
        st = stats(start, end)
        g = gate(st)
        w = {'name': name, 'start': start, 'end': end, 'pass': all(all(v.values()) for v in g.values()), 'stats': st, 'gates': g,
             'heartbeat': heartbeat(start, end), 'pg_before': before, 'top_processes': top_processes(name)}
        report['windows'].append(w)
        (O / 'results.json').write_text(json.dumps(report, indent=2))
        fails = [f'{k}:{m}' for k, v in g.items() for m, ok in v.items() if not ok]
        print(json.dumps({'window': name, 'pass': w['pass'], 'fails': fails,
                          'win_p99': max(st[k]['p99'] or 0 for k in st if k.startswith('windows')),
                          'linux_sched_p99': max(st[k]['scheduled_p99'] or 0 for k in st if k.startswith('linux')),
                          'vm_hb_max': w['heartbeat']['linux']['max']}), flush=True)
    report['pg_end'] = pg_state()
    n = len(report['windows'])
    k = sum(not w['pass'] for w in report['windows'])
    report['summary'] = {'windows': n, 'failed': k, 'false_failure_rate': k / n if n else None}
except BaseException as exc:
    report['failure'] = {'type': type(exc).__name__, 'message': str(exc)}
    raise
finally:
    STOP.set()
    if windows:
        windows.p.kill()
        windows.p.wait(10)
    if linux:
        subprocess.run(['docker', 'stop', LOAD_NAME], stdout=subprocess.DEVNULL)
        linux.p.wait(20)
    for i, (name, _, _) in enumerate(SOURCES):
        r = subprocess.run(['docker', 'logs', '--since', since, name], capture_output=True, text=True, encoding='utf-8', errors='replace')
        (O / f'source-{i}-sql.log').write_text(r.stdout + r.stderr, encoding='utf-8')
        if not prior[name]:
            subprocess.run(['docker', 'stop', name], capture_output=True)
    (O / 'results.json').write_text(json.dumps(report, indent=2))
    print('AA COMPLETE ' + json.dumps(report.get('summary')), flush=True)
