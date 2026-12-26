"""Stage 0 smoke run for the MySQL, SQL Server and Oracle protection environments: one
continuous open-loop load while each engine walks its own condition sequence, with the sampler
running throughout. Checks that switching, markers, lag logs and sampler output work; it is not
a measurement.

  python smoke_engine.py mysql|mssql|oracle RUN_NAME [SEGMENT_SECONDS]

  mysql   C0 -> C1 -> C2 (source) -> C3 (replica) -> C1
  mssql   C0 -> C1b -> C2 -> C1b
  oracle  C0 -> C1a -> C1b -> C2 -> C1b, with one archive cleanup at the end of C2
"""
import importlib, json, sys, time

import protect_env as pe
from dryrun import MARK_PORT, mark, wait_log

ENVS = {'mysql': 'protect_mysql', 'mssql': 'protect_mssql', 'oracle': 'protect_oracle'}


def main(engine, run, seg=90):
    env = importlib.import_module(ENVS[engine])
    out = pe.host_path(run)
    first = {'mysql': 'C0', 'mssql': 'C0', 'oracle': 'C0'}[engine]
    env.collector_stop()
    env.condition(first)
    env.between_blocks()
    env.sampler_start(run)
    steps = {'mysql': ['C1', 'C2', 'C3', 'C1'], 'mssql': ['C1b', 'C2', 'C1b'], 'oracle': ['C1a', 'C1b', 'C2', 'C1b']}[engine]
    total = seg * (len(steps) + 1) + 300  # [제안값] budget for switches and collector starts
    cfg = {'engine': engine, 'dsn': env.load_dsn(), 'rate': 100, 'conns': 8, 'write_frac': 0.6, 'max_ops': 5,
           'reins_frac': 0.3, 'id_space': pe.ROWS, 'queue_cap': 1000, 'timeout': 5_000_000_000, 'drain': 30_000_000_000,
           'duration': int(total * 1e9), 'heartbeat': 50_000_000, 'seed': 21, 'out': '/out', 'marker_addr': ':7070'}
    with open(f'{out}/load.json', 'w') as f:
        json.dump(cfg, f, indent=1)
    pe.sh('docker', 'rm', '-f', pe.LOAD, check=False)
    pe.sh('docker', 'run', '-d', '--name', pe.LOAD, '--network', pe.NET, '--cpuset-cpus', pe.CPUSET['load'],
          '-p', f'127.0.0.1:{MARK_PORT}:7070', '-v', f'{pe.RUNTIME}/bin:/app:ro', '-v', f'{out}:/out',
          '--entrypoint', '/app/verdandi-load', pe.PG_IMAGE, '-config', '/out/load.json')
    pe.write_containers(run, env.NODES)
    time.sleep(5)
    t0 = time.time()
    try:
        mark(first); time.sleep(seg)
        collecting = None

        def save_log():
            log = pe.sh('docker', 'logs', pe.COLLECTOR, check=False)
            with open(f'{out}/collector-{collecting}.log', 'w') as f:
                f.write(log.stdout + log.stderr)

        for c in steps:
            if c in ('C2', 'C3'):
                if collecting:
                    save_log(); mark('switch'); env.between_blocks()
                mark(f'{c}-start'); env.collector_start(c, run); collecting = c
            else:
                if collecting:
                    save_log(); mark('switch'); env.between_blocks(); collecting = None
                mark(f'{c}-switch'); env.condition(c)
            mark(c); time.sleep(seg)
            if engine == 'oracle' and c == 'C2':
                mark('archive-cleanup'); env.archive_cleanup(); mark('C2-after-cleanup')
        mark('tail')
        time.sleep(max(0, total - (time.time() - t0)))
    finally:
        pe.sh('docker', 'wait', pe.LOAD, check=False)
        logs = pe.sh('docker', 'logs', pe.LOAD, check=False)
        with open(f'{out}/load.log', 'w') as f:
            f.write(logs.stdout + logs.stderr)
        pe.sh('docker', 'rm', pe.LOAD, check=False)
        env.collector_stop()
        pe.sampler_stop()
        pe.event(action='smoke_done', engine=engine, seconds=round(time.time() - t0))


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2], *(int(x) for x in sys.argv[3:]))
