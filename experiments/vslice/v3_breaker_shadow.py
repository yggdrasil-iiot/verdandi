"""Shadow run of the source-read breaker (src/internal/control/breaker.go; docs/DIRECTION-CORE-CLAIMS-20261112.md
step 5). Unregistered: it shows the breaker computing, auditing and reporting its multiplier on live load without
applying it, and how its multiplier moves with the reconciler's read rate.

  python v3_breaker_shadow.py <out-dir> --bin-dir <dir> --t-ms T --boundary B --hard H
                              [--scenario scenario-mes-v1.json] [--blocks D0,DU,D3] [--budget 100000]

On the primary of the MES source (mes_env.py up first). The controller (verdandi-fanout control-only) runs with the
capture metrics and the breaker in shadow mode (VERDANDI_BREAKER_T_MS / _BOUNDARY / _HARD, key linux/db-a). Its
Governor metric feed is the harness's: every 0.2 s the scheduled p99 of linux/db-a is the latest per-second write
p99 that mes-load measured from each request's scheduled time (load/latency.jsonl; a second is written after it
ends, 1-3 s late), missing when that second ended more than 3 s ago or had a failed or dropped write; the feed is
paused while no load runs (between blocks), so the breaker sees a feed gap rather than missing samples; the stream's count and rate fields and the other streams are
the healthy constants of vslice.healthy_metrics. The collector streams the whole time. Blocks, one cycle of the
scenario's load each: D0 no reconciler; DU the reconciler (verdandi-cdc reconcile-source) under the controller's
source-read permit at --budget; D3 the same with its own cap of 3,000 rows/s. Recorded: every metrics post with
the breaker's answer (shadow.jsonl), the controller's audit journal, the reconciler's permit events.
"""
import argparse, json, os, subprocess, sys, threading, time
from pathlib import Path

os.environ.setdefault('VERDANDI_VS_BIN', next((sys.argv[i + 1] for i, x in enumerate(sys.argv) if x == '--bin-dir'), ''))
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(os.environ['VERDANDI_VS_BIN']) / 'verdandi-cdc.exe'))
import vslice  # noqa: E402
from vslice import Slice, Controller, cm, capture_env, healthy_stats  # noqa: E402
from v3_dose_response import COLUMNS, chunks  # noqa: E402

HERE = Path(__file__).resolve().parent
KEY = 'linux/db-a'
BLOCKS = {'D0': None, 'DU': 0, 'D3': 3000}  # reconciler's own cap in rows/s; None: no reconciler, 0: the permit's budget


class Feed:
    """The Governor metric body: the latest per-second write p99 of the running mes-load."""

    def __init__(self, log):
        self.path, self.fh, self.buf = None, None, ''
        self.p99, self.t = None, 0
        self.log = log.open('a')
        self.block = None

    def follow(self, path, block):
        self.path, self.fh, self.buf, self.p99, self.t, self.block = path, None, '', None, 0, block

    def _read(self):
        if self.path is None:
            return
        if self.fh is None:
            if not self.path.exists():
                return
            self.fh = self.path.open()
        self.buf += self.fh.read()
        *lines, self.buf = self.buf.split('\n')
        for l in lines:
            try:
                r = json.loads(l)
            except ValueError:
                continue
            if r['kind'] == 'write' and r['t'] >= self.t:
                self.t = r['t']
                self.p99 = r['p99'] if r['n'] and not r['failures'] and not r['dropped'] else None

    def __call__(self):
        self._read()
        stats = healthy_stats()
        p = self.p99 if time.time() - (self.t + 1) <= 3 else None
        stats[KEY] = dict(stats[KEY], scheduled_p99=p)
        self.last = p
        return {'stats': stats, 'disk_free_mib': 100000, 'window_end': time.time() - .1, 'data_age_ms': 0,
                'host_cpu': 10, 'host_memory': 50}


def reconciler(out, cap, port):
    env = dict(os.environ, VERDANDI_RECONCILE_CHUNK='1000', VERDANDI_RECONCILE_GAP_MS='1', VERDANDI_RECONCILE_TIMEOUT_MS='2000',
               VERDANDI_CONTROL_URL=vslice.CONTROL)
    for k in ('VERDANDI_RECONCILE_RATE', 'VERDANDI_ALLOW_UNBUDGETED'):
        env.pop(k, None)
    if cap:
        env['VERDANDI_RECONCILE_RATE'] = str(cap)
    src = f'postgres://verdandi_reconcile:{cm.PW}@127.0.0.1:{port}/verdandimes?application_name=verdandi-reconcile'
    return subprocess.Popen([str(cm.BIN), 'reconcile-source', src, COLUMNS, 'primary'], stdout=(out / 'reconcile.jsonl').open('w'),
                            stderr=(out / 'reconcile.err').open('w'), env=env)


def events(p, kind):
    return [e for e in (json.loads(l) for l in (p.read_text().splitlines() if p.exists() else []) if l.startswith('{'))
            if e.get('type') == kind]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--t-ms', required=True)
    ap.add_argument('--boundary', required=True)
    ap.add_argument('--hard', required=True)
    ap.add_argument('--scenario', default=str(HERE / 'scenario-mes-v1.json'))
    ap.add_argument('--blocks', default='D0,DU,D3')
    ap.add_argument('--budget', type=int, default=100000)
    ap.add_argument('--settle-s', type=int, default=20)
    a = ap.parse_args()
    scen = json.loads(Path(a.scenario).read_text(encoding='utf-8'))
    s = Slice(a.out, a.bin_dir, 'vs_shadow')
    feed = Feed(s.out / 'shadow-feed.jsonl')
    s.reset()
    orig = s.collector_env
    s.collector_env = lambda fault=None: {**orig(fault), 'VERDANDI_CONTROL_URL': vslice.CONTROL}
    res = {'scenario': scen.get('name'), 'breaker': {'t_ms': a.t_ms, 'boundary': a.boundary, 'hard': a.hard, 'key': KEY},
           'budget': a.budget, 'blocks': []}
    ctl = None
    shadow = (s.out / 'shadow.jsonl').open('w')
    stop = threading.Event()
    try:
        ctl = Controller(s.out / 'control', a.bin_dir, feed, env={
            **capture_env(s), 'VERDANDI_SOURCE_BUDGET': str(a.budget), 'VERDANDI_BREAKER_T_MS': a.t_ms,
            'VERDANDI_BREAKER_BOUNDARY': a.boundary, 'VERDANDI_BREAKER_HARD': a.hard, 'VERDANDI_BREAKER_KEY': KEY})
        ctl.feeding.clear()  # fed only while a block's load runs

        def watch():  # the breaker's answer every second, with the signal the feed last sent
            while not stop.wait(1):
                try:
                    b = vslice.api('/status')['breaker']
                    shadow.write(json.dumps({'t': time.time(), 'block': feed.block, 'signal_ms': getattr(feed, 'last', None), **b}) + '\n')
                    shadow.flush()
                except Exception as e:  # noqa: BLE001
                    shadow.write(json.dumps({'t': time.time(), 'error': str(e)[:200]}) + '\n')
        threading.Thread(target=watch, daemon=True).start()
        s.start()
        res['initial_sync_s'] = s.wait_started()
        for name in a.blocks.split(','):
            out = s.out / name
            out.mkdir(parents=True, exist_ok=True)
            cap = BLOCKS[name]
            ctl.feeding.clear()
            rec = reconciler(out, cap, s.engine.nodes['primary']) if cap is not None else None
            time.sleep(a.settle_s)
            prof = dict(scen['load'], dsn=f"postgres://postgres:{cm.PW}@127.0.0.1:{s.engine.nodes['primary']}/verdandimes"
                                          "?application_name=verdandi-test-mesload", out=str(out / 'load'))
            (out / 'profile.json').write_text(json.dumps(prof, indent=1))
            feed.follow(out / 'load' / 'latency.jsonl', name)
            ctl.feeding.set()
            t0 = time.time()
            r = subprocess.run([str(cm.BIN), 'mes-load', str(out / 'profile.json')], capture_output=True, text=True)
            t1 = time.time()
            ctl.feeding.clear()
            feed.follow(None, None)
            if rec:
                rec.kill()
                rec.wait()
            if r.returncode:
                raise RuntimeError(f'mes-load {name}: {r.stderr[-800:]}')
            rows, _ = chunks(out, t0, t1)
            rl = out / 'reconcile.jsonl'
            blk = {'block': name, 'cap': cap, 't0': t0, 't1': t1, 'reconciler_rows_per_s': round(rows / (t1 - t0)),
                   'latency': json.loads((out / 'load' / 'summary.json').read_text()),
                   'permit_granted': events(rl, 'reconcile_permit_granted')[:3],
                   'reconciler_shadow': events(rl, 'reconcile_breaker_shadow')}
            res['blocks'].append(blk)
            s.note('block', block=name, rows_per_s=blk['reconciler_rows_per_s'], shadow=len(blk['reconciler_shadow']))
        res['catch_up'], res['catch_up_s'] = s.catch_up()
    finally:
        stop.set()
        if ctl:
            ctl.close()
        s.close()
        shadow.close()
    journal = s.out / 'control' / 'admission.jsonl'
    res['audit_breaker'] = [json.loads(l) for l in journal.read_text().splitlines() if '"BREAKER_SHADOW_CHANGED"' in l]
    rows = [json.loads(l) for l in (s.out / 'shadow.jsonl').read_text().splitlines()]
    for b in res['blocks']:
        w = [r for r in rows if b['t0'] <= r['t'] <= b['t1'] and 'multiplier' in r]
        b['shadow_seconds'] = len(w)
        b['shadow_share_at'] = {str(m): round(sum(1 for r in w if r['multiplier'] == m) / len(w), 3) for m in (1, .3, 0)} if w else {}
        b['signal_missing'] = sum(1 for r in w if r['signal_ms'] is None)
        w = [r for r in w if r['t'] >= b['t0'] + 60]  # after the first window fill and one Hold
        b['shadow_share_at_after_60s'] = {str(m): round(sum(1 for r in w if r['multiplier'] == m) / len(w), 3) for m in (1, .3, 0)} if w else {}
    (s.out / 'result.json').write_text(json.dumps(res, indent=1))
    print(json.dumps([{k: b[k] for k in ('block', 'reconciler_rows_per_s', 'shadow_seconds', 'shadow_share_at', 'shadow_share_at_after_60s',
                                         'signal_missing')}
                      for b in res['blocks']] + [{'audit_breaker': len(res['audit_breaker'])}], indent=1))


if __name__ == '__main__':
    main()
