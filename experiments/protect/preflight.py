"""Host preflight for a controlled measurement window (plan v2.1 §5, §14; pilot decision A).

Checks, read-only, that the host is in the agreed state before a run, and prints what is off:
  - AC power (Win32_Battery.BatteryStatus = 2)
  - Windows power mode "Best performance" on AC (overlay ded574b5-45a0-4f42-8737-46345c09c238)
  - no other Docker containers running besides verdandi-prot-*
  - no listed foreground workloads (Codex runtimes, dev servers) using CPU
  - host CPU outside the WSL VM below a limit over a short sample

  python preflight.py [--wait MINUTES]   exit 0 when every check passes
"""
import argparse, json, os, subprocess, sys, time

import psutil

import host_probe

BEST_PERFORMANCE = 'ded574b5-45a0-4f42-8737-46345c09c238'
FOREIGN_CPU_LIMIT = 0.5  # [제안값] host cores used outside the WSL VM, Claude and the probe itself
SAMPLE_S = 20
WATCH = ('node.exe', 'codex', 'vite', 'ollama', 'msedge', 'chrome', 'firefox', 'chatgpt')  # other work by name
WATCH_MIN_CORES = 0.01  # a listed program counts as running when it used more than this (v3.2 §2.3)


def ps(cmd):
    return subprocess.run(['powershell', '-NoProfile', '-Command', cmd], capture_output=True, text=True).stdout.strip()


def checks():
    out = {}
    out['ac_power'] = ps('(Get-CimInstance Win32_Battery).BatteryStatus') == '2'
    overlay = ps("(Get-ItemProperty 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Power\\User\\PowerSchemes').ActiveOverlayAcPowerScheme")
    out['best_performance'] = overlay.lower() == BEST_PERFORMANCE
    dp = subprocess.run(['docker', 'ps', '--format', '{{.Names}}'], capture_output=True, text=True)
    out['docker_ok'] = dp.returncode == 0  # a failed query must not look like an empty container list
    names = dp.stdout.split()
    others = [n for n in names if not n.startswith('verdandi-prot-')]
    out['other_containers'] = others
    # Same accounting as host_probe.py: every process, actual elapsed time, only the VM, the Docker/WSL
    # platform, the agent and this process tree excluded; no per-process floor before summing.
    t0, first = time.monotonic(), host_probe.snapshot()
    time.sleep(SAMPLE_S)
    dt, last = time.monotonic() - t0, host_probe.snapshot()
    me = {os.getpid()} | {c.pid for c in psutil.Process(os.getpid()).children(recursive=True)}
    # Same exemption as host_probe.py: this check's own tree, the harness that started it, and the agent
    # (its parent chain and processes named in AGENT_NAMES).
    try:
        parent = psutil.Process(os.getpid()).parent()
        me |= {parent.pid} if parent else set()
    except psutil.Error:
        pass
    me |= host_probe.agent_pids()
    use = {}
    for pid, (name, created, cpu) in last.items():
        old = first.get(pid)
        if pid in me or name in host_probe.VM_NAMES | host_probe.INFRA_NAMES | host_probe.AGENT_NAMES:
            continue
        base = old[2] if old and old[1] == created else 0.0  # a new process counts with all its CPU time
        c = (cpu - base) / dt
        if c > 0:
            use[name] = use.get(name, 0) + c
    out['foreign_cpu_cores'] = sum(use.values())  # compared unrounded
    out['foreign_top'] = {n: round(c, 2) for n, c in sorted(use.items(), key=lambda kv: -kv[1])[:8]}
    out['watched_running'] = sorted({n for n, c in use.items() if c > WATCH_MIN_CORES and any(w in n.lower() for w in WATCH)})
    out['ok'] = (out['docker_ok'] and out['ac_power'] and out['best_performance'] and not others and not out['watched_running']
                 and out['foreign_cpu_cores'] <= FOREIGN_CPU_LIMIT)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--wait', type=float, default=0, help='keep re-checking for this many minutes')
    a = ap.parse_args()
    end = time.time() + a.wait * 60
    while True:
        r = checks()
        print(json.dumps(r, ensure_ascii=False), flush=True)
        if r['ok'] or time.time() > end:
            sys.exit(0 if r['ok'] else 1)


if __name__ == '__main__':
    main()
