"""Windows host probe for the protection test (plan v2.1 §5, v3.1 §2.6).

The WSL VM runs on a hybrid laptop CPU (Intel Core Ultra 5 125H: P, E and LP-E cores) whose clock
and core placement Windows decides. Every PERIOD seconds this records the host's relative
processor performance and frequency, utilisation, power source, the free space of the drive that
holds the Docker disk, and the CPU used by every process over the actual elapsed interval, so each
block can be checked against host state afterwards (join on wall clock: the load generator's
markers carry realtime_ns).

Foreign work = CPU of all processes except the WSL VM itself, the idle process, the Docker/WSL
platform processes, the harness (this probe, its PowerShell child, the Python process that started
it and that process's children) and the agent (agent_pids()). A process that exits between two
samples loses the CPU it used since the earlier sample (v3.3 §8.3). Review round 3 found the earlier version
summed only the top eight processes over a fixed 5 s, which undercounted.

  python host_probe.py OUT_JSONL [SECONDS]      (0 = until killed)
"""
import json, os, shutil, subprocess, sys, time

import psutil

PERIOD = 5  # [제안값]
DOCKER_DRIVE = os.environ.get('VERDANDI_DOCKER_DRIVE', 'C:\\')
VM_NAMES = {'vmmemWSL', 'vmmem', 'System Idle Process'}
AGENT_NAMES = {'claude.exe', 'Claude.exe'}  # the agent session; its CPU is reported per block and used in a sensitivity analysis
INFRA_NAMES = {'com.docker.backend.exe', 'com.docker.build.exe', 'Docker Desktop.exe', 'docker.exe', 'wsl.exe',
               'wslservice.exe', 'wslhost.exe', 'wslrelay.exe', 'vmcompute.exe', 'vmwp.exe'}  # the test platform
PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
while ($true) {
  $p = Get-CimInstance Win32_PerfFormattedData_Counters_ProcessorInformation -Filter "Name='_Total'"
  $b = Get-CimInstance Win32_Battery
  $o = [ordered]@{ t_ms = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds(); perf_pct = $p.PercentProcessorPerformance;
        util_pct = $p.PercentProcessorUtility; time_pct = $p.PercentProcessorTime; freq_mhz = $p.ProcessorFrequency;
        battery_status = $b.BatteryStatus; charge_pct = $b.EstimatedChargeRemaining }
  [Console]::Out.WriteLine(($o | ConvertTo-Json -Compress))
  [Console]::Out.Flush()
  Start-Sleep -Seconds __PERIOD__
}
"""


def harness_pids(ps_pid):
    """This probe, its PowerShell child, the Python parent that launched it and its descendants."""
    pids = {os.getpid(), ps_pid}
    try:
        parent = psutil.Process(os.getpid()).parent()
        if parent and parent.name().lower().startswith('python'):
            pids.add(parent.pid)
            pids.update(c.pid for c in parent.children(recursive=True))
    except psutil.Error:
        pass
    return pids


def agent_pids():
    """The processes above the harness (the shell and the agent session that started it). These count
    as the agent, and so does every process named in AGENT_NAMES: the agent's own process tree is not
    reachable from the harness's parent chain. A second, unrelated Claude session would therefore be
    counted as agent, not foreign; v3.3 §8.3 states this, and sensitivity (e) adds agent CPU back."""
    out = set()
    try:
        p = psutil.Process(os.getpid()).parent()
        while p is not None:
            p = p.parent()
            if p is not None:
                out.add(p.pid)
    except psutil.Error:
        pass
    return out


def snapshot():
    out = {}
    for p in psutil.process_iter(['pid', 'name', 'cpu_times', 'create_time']):
        try:
            ct = p.info['cpu_times']
            out[p.info['pid']] = (p.info['name'], p.info['create_time'], ct.user + ct.system)
        except (psutil.Error, TypeError, AttributeError):
            pass
    return out


def main(out, seconds=0):
    ps = subprocess.Popen(['powershell', '-NoProfile', '-Command', PS.replace('__PERIOD__', str(PERIOD))],
                          stdout=subprocess.PIPE, text=True, bufsize=1)
    end = time.time() + seconds if seconds else None
    prev, prev_t = None, None
    with open(out, 'a') as f:
        try:
            while end is None or time.time() < end:
                line = ps.stdout.readline().strip()  # paced by the PowerShell loop
                if not line:
                    break
                now_t, now = time.monotonic(), snapshot()
                rec = {'host': json.loads(line)}
                try:
                    rec['host']['disk_free_bytes'] = shutil.disk_usage(DOCKER_DRIVE).free
                except OSError:
                    pass
                if prev is not None:
                    dt = now_t - prev_t
                    ours = harness_pids(ps.pid)
                    agents = agent_pids()
                    use = {}
                    for pid, (name, created, cpu) in now.items():
                        old = prev.get(pid)
                        # A process started since the last sample is counted with all its CPU time, which it
                        # used within this interval. Work of processes that started and ended between two
                        # samples cannot be seen (stated in v3.2 §8).
                        base = old[2] if old and old[1] == created else 0.0
                        c = (cpu - base) / dt
                        if c <= 0:
                            continue
                        key = 'vm' if name in VM_NAMES else 'agent' if (pid in agents or name in AGENT_NAMES) else \
                            'infra' if name in INFRA_NAMES else 'harness' if pid in ours else 'foreign'
                        use[key] = use.get(key, 0) + c
                        if key == 'foreign':
                            rec.setdefault('_foreign', {})[name] = rec.get('_foreign', {}).get(name, 0) + c
                    rec['interval_s'] = dt  # unrounded: host_ok compares these (review round 6)
                    rec['cores'] = dict(use)
                    top = sorted(rec.pop('_foreign', {}).items(), key=lambda kv: -kv[1])[:8]
                    rec['foreign_top'] = [[n, round(c, 3)] for n, c in top]
                prev, prev_t = now, now_t
                f.write(json.dumps(rec) + '\n')
                f.flush()
        finally:
            ps.kill()


if __name__ == '__main__':
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 0)
