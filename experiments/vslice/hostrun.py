"""Run-wide host load, recorded by the harness itself (docs/HOST-RUN-SAMPLER-20261115.md).

PR #68 (docs/CALIBRATED-R3-REPEAT-20261115.md) found that the point calibration before and after a run does not separate
fast from slow Oracle R3 runs, while the mean of \\Processor(_Total)\\% Processor Time over the whole run does
(7.07-8.33 % against 9.23-11.88 %). That mean came from a host.csv written by external run scripts. preflight.py now
starts a Sampler at the end of a passed preflight (the harness's require()) and stops it in after(), before the
host_after calibration loads the host:

- one typeperf process (stopped by its own handle, never by image name), every INTERVAL_S (5) seconds:
  \\Processor(_Total)\\% Processor Time, \\Processor Information(_Total)\\% Processor Performance, and
  \\Process(*)\\% Processor Time with \\Process(*)\\ID Process;
- other_processes_pct per sample: the summed % Processor Time (100 = one logical processor) of every process instance
  except the harness itself and the sampler (by process ID in the same sample), _Total, Idle, the Docker VM (vmmem*)
  and Docker Desktop (docker*, com.docker*), which carry the run's databases and containers. typeperf fixes its
  process instances when it starts: processes started later, the run's own collectors among them, are not columns.
  Process names are not kept: the raw file lives in a temporary directory that is removed after parsing;
- host_run in <out>/preflight.json: n / mean / median / p90 per series (p90 as in PR #68's analyze.py), start / end
  (time.time_ns()), the samples (epoch seconds and the three values), errors, and quiet;
- quiet: provisional and Oracle-only. True when the run-wide % Processor Time mean is at most QUIET_MAX_PCT (8.33, the
  top of the fast-group band of PR #68 §6, chosen after the results were seen). The band came from host.csv windows
  that also covered the preflight and host_after; this window does not (docs/HOST-RUN-SAMPLER-20261115.md §3 measures
  the difference). None for the other harnesses (no band) and when there is no mean.

Nothing here raises into the preflight or the run: what fails is recorded under errors as a string.
"""
import atexit
import csv
import datetime
import io
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

INTERVAL_S = 5
SERIES = (('processor_time_pct', r'\Processor(_Total)\% Processor Time'),
          ('processor_performance_pct', r'\Processor Information(_Total)\% Processor Performance'))
PROC_TIME, PROC_ID = r'\Process(*)\% Processor Time', r'\Process(*)\ID Process'
RUN_NAMES = re.compile(r'^(_total|idle|vmmem.*|docker.*|com\.docker.*)$', re.I)  # instance base names (without #n)
QUIET_BAND_PCT = (7.07, 8.33)  # PR #68 §6: the eight fast Oracle R2+R3 runs, run-wide % Processor Time mean
QUIET_MAX_PCT = QUIET_BAND_PCT[1]
QUIET_BASIS = ('provisional, Oracle R2+R3 only: run-wide % Processor Time mean <= 8.33, the top of the fast-group band '
               '7.07-8.33 % of docs/CALIBRATED-R3-REPEAT-20261115.md §6, chosen after the results were seen; '
               'that band came from host.csv windows that also covered the preflight and host_after')
NO_BAND = 'not defined: the only band (PR #68 §6) is provisional and Oracle R2+R3 only'
POPEN = subprocess.Popen  # replaced by the tests
LIVE = []  # samplers started and not stopped: killed at interpreter exit


def stats(v):
    """n / mean / median / p90, as experiments/vslice/evidence/calibrated-r3-repeat-20261115/scripts/analyze.py."""
    if not v:
        return None
    s = sorted(v)
    return {'n': len(v), 'mean': round(statistics.mean(v), 2), 'median': round(statistics.median(v), 2),
            'p90': round(s[int(0.9 * (len(s) - 1))], 2)}


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def epoch(cell):
    """typeperf's local time stamp as epoch seconds."""
    return datetime.datetime.strptime(cell.strip(), '%m/%d/%Y %H:%M:%S.%f').timestamp()


def parse(text, exclude_pids):
    """typeperf CSV -> samples [{t, processor_time_pct, processor_performance_pct, other_processes_pct}]. The header's
    \\\\<machine> prefix and the process names are dropped. Rows of another length (the cut last row of a stopped
    typeperf) are skipped; a sample whose cells are blank (typeperf's first, for rate counters) has None values."""
    rows = list(csv.reader(io.StringIO(text)))
    rows = [r for r in rows if r]
    if not rows:
        return []
    head = [re.sub(r'^\\\\[^\\]*', '', h) for h in rows[0]]
    col = {key: head.index(c) if c in head else None for key, c in SERIES}
    inst = {}  # instance name -> [time column, id column]
    for i, h in enumerate(head):
        m = re.match(r'^\\Process\((.*)\)\\(% Processor Time|ID Process)$', h)
        if m:
            inst.setdefault(m.group(1), [None, None])[0 if m.group(2) == '% Processor Time' else 1] = i
    procs = [(n, t, p) for n, (t, p) in inst.items() if t is not None and not RUN_NAMES.match(n.split('#')[0])]
    out = []
    for r in rows[1:]:
        if len(r) != len(head):
            continue
        try:
            t = round(epoch(r[0]), 3)
        except ValueError:
            continue
        s = {'t': t}
        for key, _ in SERIES:
            s[key] = None if col[key] is None else num(r[col[key]])
        vals = []
        for _, tc, pc in procs:
            v, pid = num(r[tc]), num(r[pc]) if pc is not None else None
            if v is None or (pid is not None and int(pid) in exclude_pids):
                continue
            vals.append(v)
        s['other_processes_pct'] = round(sum(vals), 3) if vals else None
        for key in [k for k, _ in SERIES]:
            if s[key] is not None:
                s[key] = round(s[key], 3)
        out.append(s)
    return out


def quiet(oracle, time_mean):
    if not oracle:
        return None, NO_BAND
    if time_mean is None:
        return None, 'no % Processor Time mean'
    return time_mean <= QUIET_MAX_PCT, QUIET_BASIS


class Sampler:
    def __init__(self, oracle=False, interval=INTERVAL_S):
        self.oracle, self.interval = oracle, interval
        self.proc, self.dir, self.errors = None, None, []
        self.start_utc = self.end_utc = None

    def start(self):
        """Start typeperf. Never raises."""
        self.start_utc = time.time_ns()
        if sys.platform != 'win32':
            self.errors.append(f'not sampled on {sys.platform}: the counters are read with typeperf')
            return self
        try:
            self.dir = tempfile.mkdtemp(prefix='verdandi-hostrun-')
            f = Path(self.dir) / 'host_run.csv'
            self.proc = POPEN(['typeperf', *[c for _, c in SERIES], PROC_TIME, PROC_ID, '-si', str(self.interval),
                               '-o', str(f), '-f', 'CSV', '-y'],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            LIVE.append(self)
        except Exception as e:  # noqa: BLE001
            self.errors.append(f'start: {type(e).__name__}: {e}')
        return self

    def started(self):
        """What preflight.json holds until after() replaces it."""
        return {'start_utc': self.start_utc, 'interval_s': self.interval, 'running': self.proc is not None,
                'errors': list(self.errors)}

    def kill(self):
        """End typeperf: terminate, then kill if it has not ended within 15 s. True when it has ended (or never ran);
        a sampler whose process may still run stays in LIVE, so the exit hook tries again."""
        if self.proc is None:
            ended = True
        else:
            for how, wait in (('terminate', 15), ('kill', 5)):
                try:
                    if self.proc.poll() is not None:
                        break
                    getattr(self.proc, how)()
                    self.proc.wait(timeout=wait)
                    break
                except Exception as e:  # noqa: BLE001
                    self.errors.append(f'stop ({how}): {type(e).__name__}: {e}')
            try:
                ended = self.proc.poll() is not None
            except Exception as e:  # noqa: BLE001
                self.errors.append(f'stop (poll): {type(e).__name__}: {e}')
                ended = False
            if not ended:
                self.errors.append('typeperf may still be running')
        if ended and self in LIVE:
            LIVE.remove(self)
        return ended

    def remove_dir(self):
        """Remove the temporary directory (it holds process names). A failure is recorded, never raised."""
        if self.dir and Path(self.dir).exists():
            shutil.rmtree(self.dir, ignore_errors=True)
            if Path(self.dir).exists():
                self.errors.append('temporary directory not removed')

    def close(self):
        """Kill and remove the temporary directory without a record (exit hook, failed preflight write)."""
        try:
            self.kill()
        finally:
            self.remove_dir()

    def stop(self):
        """Stop typeperf, parse its file, remove the temporary directory; the host_run record. Never raises."""
        self.end_utc = time.time_ns()
        rec = {'start_utc': self.start_utc, 'end_utc': self.end_utc, 'interval_s': self.interval,
               'counters': [c for _, c in SERIES] + [PROC_TIME, PROC_ID], 'errors': self.errors}
        samples = []
        try:
            if self.proc is not None:
                rc = self.proc.poll()
                if rc is not None:
                    self.errors.append(f'typeperf ended before the stop (exit {rc})')
                self.kill()
                f = Path(self.dir) / 'host_run.csv'
                if not f.exists():
                    self.errors.append('typeperf wrote no file')
                else:
                    samples = parse(f.read_bytes().decode('oem' if sys.platform == 'win32' else 'utf-8',
                                                          errors='replace'), {os.getpid(), self.proc.pid})
        except Exception as e:  # noqa: BLE001
            self.errors.append(f'parse: {type(e).__name__}: {e}')
        finally:
            self.remove_dir()
        for key in [k for k, _ in SERIES] + ['other_processes_pct']:
            rec[key] = stats([s[key] for s in samples if s.get(key) is not None])
        rec['samples_total'] = len(samples)
        if samples and not rec['processor_time_pct']:
            self.errors.append('no % Processor Time value in any sample')
        elif not samples and self.proc is not None:
            self.errors.append('no sample')
        rec['quiet'], rec['quiet_basis'] = quiet(self.oracle, (rec['processor_time_pct'] or {}).get('mean'))
        rec['samples'] = samples
        return rec


def short(rec):
    """The part of a host_run record that goes into a harness summary."""
    if not isinstance(rec, dict):
        return None
    g = lambda k, f: (rec.get(k) or {}).get(f)  # noqa: E731
    return {'start_utc': rec.get('start_utc'), 'end_utc': rec.get('end_utc'), 'n': g('processor_time_pct', 'n'),
            'processor_time_pct_mean': g('processor_time_pct', 'mean'),
            'processor_time_pct_p90': g('processor_time_pct', 'p90'),
            'processor_performance_pct_mean': g('processor_performance_pct', 'mean'),
            'other_processes_pct_mean': g('other_processes_pct', 'mean'),
            'quiet': rec.get('quiet'), 'quiet_basis': rec.get('quiet_basis'), 'errors': rec.get('errors', [])}


@atexit.register
def _kill_live():
    for s in list(LIVE):
        try:
            s.close()
        except Exception:  # noqa: BLE001  (interpreter exit: nothing left to record into)
            pass
