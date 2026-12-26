"""Stage 0 dry runs (plan v2.1 §10): one continuous open-loop load while the condition switches,
with the sampler running throughout. They check that switching, markers, lag logs, traces and
sampler output line up; they are not measurements.

  python dryrun.py switch RUN_NAME [SEGMENT_SECONDS]   C1 -> C2 -> C3 -> C1
  python dryrun.py sham RUN_NAME [SEGMENT_SECONDS]     C1 -> C2 (trace recorded) -> C2s (replay) -> C1
"""
import json, sys, time, urllib.request

import protect_env as pe

MARK_PORT = 57070  # host port for the load generator's marker endpoint


def mark(label):
    urllib.request.urlopen(f'http://127.0.0.1:{MARK_PORT}/mark?label={label}', timeout=5).read()
    pe.event(action='mark', label=label)


def start(run, total, seed=11):
    """Reset to C1 with no collector, start the sampler and a load of `total` seconds."""
    out = pe.host_path(run)
    if pe.psql('primary', 'SHOW wal_level') != 'logical':
        pe.condition('C1')
    pe.between_blocks()
    pe.sampler_start(run)
    cfg = {'engine': 'pg', 'dsn': f"postgres://postgres:{pe.PW}@{pe.NODES['primary']['name']}:5432/verdandicdc",
           'rate': 100, 'conns': 8, 'write_frac': 0.6, 'max_ops': 5, 'reins_frac': 0.3, 'id_space': pe.ROWS,
           'queue_cap': 1000, 'timeout': 5_000_000_000, 'drain': 30_000_000_000, 'duration': int(total * 1e9),
           'heartbeat': 50_000_000, 'seed': seed, 'out': '/out', 'marker_addr': ':7070'}
    with open(f'{out}/load.json', 'w') as f:
        json.dump(cfg, f, indent=1)
    pe.sh('docker', 'rm', '-f', pe.LOAD, check=False)
    pe.sh('docker', 'run', '-d', '--name', pe.LOAD, '--network', pe.NET, '--cpuset-cpus', pe.CPUSET['load'],
          '-p', f'127.0.0.1:{MARK_PORT}:7070', '-v', f'{pe.RUNTIME}/bin:/app:ro', '-v', f'{out}:/out',
          '--entrypoint', '/app/verdandi-load', pe.PG_IMAGE, '-config', '/out/load.json')
    pe.write_containers(run)
    time.sleep(5)
    return time.time()


def finish(run, t0):
    out = pe.host_path(run)
    pe.sh('docker', 'wait', pe.LOAD, check=False)  # the generator drains and exits on its own
    logs = pe.sh('docker', 'logs', pe.LOAD, check=False)
    with open(f'{out}/load.log', 'w') as f:
        f.write(logs.stdout + logs.stderr)
    pe.sh('docker', 'rm', pe.LOAD, check=False)
    pe.collector_stop(drop=True)
    pe.sampler_stop()
    pe.event(action='dryrun_done', seconds=round(time.time() - t0))


def switch(run, seg=120):
    switches = 2 * 60  # [제안값] budget per collector start, initial snapshot included
    total = seg * 4 + 2 * switches + 60
    t0 = start(run, total)
    try:
        mark('C1-a'); time.sleep(seg)
        mark('C2-start'); pe.collector_start('C2', run); mark('C2'); time.sleep(seg)
        mark('switch'); pe.between_blocks()
        mark('C3-start'); pe.collector_start('C3', run); mark('C3'); time.sleep(seg)
        mark('switch'); pe.between_blocks(); mark('C1-b')
        time.sleep(max(0, total - (time.time() - t0)))
    finally:
        finish(run, t0)


def wait_log(text, timeout=600):
    end = time.time() + timeout
    while time.time() < end:
        logs = pe.sh('docker', 'logs', pe.COLLECTOR, check=False)
        if text in logs.stdout + logs.stderr:
            return
        time.sleep(1)
    raise RuntimeError(f'collector never logged {text}')


def sham(run, seg=120):
    """The C2 trace covers the whole C2 block, catch-up after the initial snapshot included;
    the replay reproduces all of it, so the C2 and C2s segments are compared over the same span."""
    total = seg * 4 + 4 * 60
    t0 = start(run, total)
    try:
        mark('C1-a'); time.sleep(seg)
        mark('C2-start'); pe.collector_start('C2', run, trace=True); mark('C2'); time.sleep(seg)
        mark('switch'); pe.between_blocks()
        mark('C2s-start'); pe.sham_start(f'{pe.host_path(run)}/trace-C2.jsonl', run)
        wait_log('"replay_seeded"'); mark('C2s')
        wait_log('"replay_done"', timeout=seg * 3)
        mark('switch'); pe.between_blocks(); mark('C1-b')
        time.sleep(max(0, total - (time.time() - t0)))
    finally:
        finish(run, t0)


if __name__ == '__main__':
    {'switch': switch, 'sham': sham}[sys.argv[1]](sys.argv[2], *(int(x) for x in sys.argv[3:]))
