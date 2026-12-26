"""preflight.py without docker or a database (the checks are stubbed): the host record (recorded, never judged) and the
Oracle consumer positions of a sink database without sink_cursor. python -m pytest experiments/vslice/test_preflight.py
or python experiments/vslice/test_preflight.py."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import preflight as pf  # noqa: E402

SMALL = {'py_lcg': (pf.cal_py, 20_000, pf.cal_py(20_000)), 'sha256_1mib': (pf.cal_sha, 5, pf.cal_sha(5))}
TYPEPERF = ('\r\n"(PDH-CSV 4.0)","\\\\H\\Processor Information(_Total)\\% Processor Performance",'
            '"\\\\H\\Processor Information(_Total)\\% Processor Time"\r\n'
            '"11/15/2026 07:08:30.413"," "," "\r\n"11/15/2026 07:08:31.418","272.46","6.74"\r\n'
            '"11/15/2026 07:08:32.439","289.41","8.02"\r\n').encode('ascii')


class Patch:
    """Set module attributes for one block and put them back."""
    def __init__(self, obj, **kw):
        self.obj, self.kw, self.old = obj, kw, {}

    def __enter__(self):
        for k, v in self.kw.items():
            self.old[k] = getattr(self.obj, k)
            setattr(self.obj, k, v)

    def __exit__(self, *_):
        for k, v in self.old.items():
            setattr(self.obj, k, v)


def fake_run(stdout=b'', rc=0, exc=None):
    def run(cmd, *a, **kw):
        if exc:
            raise exc
        return subprocess.CompletedProcess(cmd, rc, stdout, b'')
    return run


def test_calibration_fields():
    with Patch(pf, CAL_KERNELS=SMALL):
        c = pf.calibration(reps=3)
    for name in SMALL:
        k = c['kernels'][name]
        assert k['check_ok'] and len(k['runs']) == 3
        assert all(r['wall_ms'] > 0 and r['cpu_ms'] >= 0 and len(r['lp']) == 2 for r in k['runs'])
        assert k['wall_ms_min'] <= k['wall_ms_median'] <= k['wall_ms_max']


def test_check_value_mismatch_is_recorded():
    with Patch(pf, CAL_KERNELS={'py_lcg': (pf.cal_py, 1000, 'not-this')}):
        assert pf.calibration(reps=1)['kernels']['py_lcg']['check_ok'] is False


def test_counters_parse_blank_first_sample():
    with Patch(pf.subprocess, run=fake_run(TYPEPERF)):
        c = pf.perf_counters(samples=3)
    assert c['samples'][0]['processor_performance_pct'] is None
    assert c['processor_performance_pct_median'] == (272.46 + 289.41) / 2
    assert 'H' not in json.dumps(c['samples'])  # the host name of the header is not kept


def test_tools_failing_never_raise():
    for run in (fake_run(exc=FileNotFoundError('typeperf')), fake_run(exc=subprocess.TimeoutExpired('x', 1)),
                fake_run(b'garbage', rc=1)):
        with Patch(pf.subprocess, run=run), Patch(pf, CAL_KERNELS=SMALL, CAL_REPS=1):
            h = pf.host_state('t')
        assert h['calibration']['kernels']['py_lcg']['check_ok']
        assert any(e.startswith('counters:') for e in h['errors'])


def test_short_counter_series_keeps_what_came():
    with Patch(pf.subprocess, run=fake_run(TYPEPERF)), Patch(pf, CAL_KERNELS=SMALL, CAL_REPS=1, HOST_SAMPLES=5):
        h = pf.host_state('t')
    assert len(h['counters']['samples']) == 3 and any('3 of 5 samples' in e for e in h['errors'])


def stub_checks():
    return dict(up=lambda: {'verdandi-cdc-sink'}, pg_long=lambda c: [], cpu=lambda n: ({c: [1.0] * pf.SAMPLES for c in n}, []))


def test_preflight_passes_with_broken_host_record():
    broken = fake_run(exc=OSError('no tools'))
    with Patch(pf, CAL_KERNELS={}, **stub_checks()), Patch(pf.subprocess, run=broken):
        d = tempfile.mkdtemp()
        r = pf.preflight(d)
    assert r['passed'] and not r['problems'] and r['host_before']['errors']
    assert json.loads((Path(d) / 'preflight.json').read_text(encoding='utf-8'))['host_before']['label'] == 'before'
    assert pf.summary(r)['host_before']['errors']


def test_host_recorded_when_checks_skipped():
    with Patch(pf, CAL_KERNELS=SMALL, CAL_REPS=1), Patch(pf.subprocess, run=fake_run(TYPEPERF)), \
            Patch(pf.os, environ={**pf.os.environ, 'VERDANDI_PREFLIGHT': 'off'}):
        r = pf.preflight()
    assert r['passed'] and r['skipped'] and r['host_before']['calibration']['kernels']


def test_after_adds_host_after_and_keeps_the_rest():
    d = Path(tempfile.mkdtemp())
    (d / 'preflight.json').write_text(json.dumps({'type': 'preflight', 'passed': True, 'host_before': {'label': 'before'}}))
    with Patch(pf, CAL_KERNELS=SMALL, CAL_REPS=1), Patch(pf.subprocess, run=fake_run(TYPEPERF)):
        s = pf.after(d)
    got = json.loads((d / 'preflight.json').read_text(encoding='utf-8'))
    assert got['passed'] and got['host_before'] == {'label': 'before'} and got['host_after']['label'] == 'after'
    assert s['py_lcg']['check_ok']


def test_after_never_raises():
    d = Path(tempfile.mkdtemp()) / 'missing' / 'deeper'
    (d.parent).write_text('a file where the directory should be')  # writing preflight.json fails
    with Patch(pf, CAL_KERNELS={}), Patch(pf.subprocess, run=fake_run(exc=OSError('x'))):
        s = pf.after(d)
    assert any(e.startswith('preflight.json:') for e in s['errors'])



def test_sink_without_cursor_table_keeps_no_position():
    """After Slice.reset (sink_cursor dropped) and before a collector created it again: absent, not a failure."""
    def run(cmd, text=None, timeout=120):
        if cmd[:2] == ['docker', 'inspect']:
            return (0, 'true\n', '') if cmd[-1] == 'verdandi-cdc-sink' else (1, '', 'Error: No such object: ' + cmd[-1])
        q = cmd[-1]
        if 'pg_database' in q:
            return 0, '1\n', ''
        if 'to_regclass' in q:
            return 0, 'f\n', ''
        raise AssertionError(f'sink_cursor read although the table does not exist: {q}')
    with Patch(pf, run=run):
        got = pf.oracle_cursors()
    assert got['positions'] == []
    assert 'verdandi-cdc-sink/verdandivs_oracle: no sink_cursor table' in got['absent']


def test_sink_cursor_table_check_failing_refuses():
    def run(cmd, text=None, timeout=120):
        if cmd[:2] == ['docker', 'inspect']:
            return 0, 'true\n', ''
        return (0, '1\n', '') if 'pg_database' in cmd[-1] else (1, '', 'psql: error: connection refused')
    with Patch(pf, run=run):
        try:
            pf.oracle_cursors()
        except RuntimeError as e:
            assert 'connection refused' in str(e)
        else:
            raise AssertionError('a sink_cursor check that failed must refuse the cleanup')


def cursor_run(row):
    """verdandi-cdc-sink up with sink_cursor holding row; verdandi-prot-sink absent."""
    def run(cmd, text=None, timeout=120):
        if cmd[:2] == ['docker', 'inspect']:
            return (0, 'true\n', '') if cmd[-1] == 'verdandi-cdc-sink' else (1, '', 'Error: No such object: ' + cmd[-1])
        q = cmd[-1]
        if 'pg_database' in q:
            return 0, '1\n', ''
        if 'to_regclass' in q:
            return 0, 't\n', ''
        return 0, row + '\n', ''
    return run


def test_cursor_table_present_reads_positions():
    """The cases of measurement-preflight-20261114/scripts/mock-failures.py (whose stubs predate the to_regclass
    check): a restart SCN below the commit SCN bounds the position; a restart value that is not a number refuses."""
    with Patch(pf, run=cursor_run('s|2000|1500')):
        got = pf.oracle_cursors()
    assert [x['scn'] for x in got['positions']] == [1500] and got['absent'] == ['verdandi-prot-sink: no container']
    with Patch(pf, run=cursor_run('s|2000|abc')):
        try:
            pf.oracle_cursors()
        except RuntimeError as e:
            assert 'is not a number' in str(e)
        else:
            raise AssertionError('a restart SCN that is not a number must refuse the cleanup')


def test_bad_settings_are_errors_not_exceptions():
    env = {**pf.os.environ, 'VERDANDI_HOST_SAMPLES': 'invalid', 'VERDANDI_CALIBRATION_REPS': '0'}
    with Patch(pf, CAL_KERNELS=SMALL, CAL_REPS=None, HOST_SAMPLES=None), Patch(pf.os, environ=env),             Patch(pf.subprocess, run=fake_run(TYPEPERF)):
        h = pf.host_state('t')
    assert h['settings'] == {'calibration_reps': 5, 'samples': 5}
    assert sum('is not a positive integer' in e for e in h['errors']) == 2
    assert h['calibration']['reps'] == 5


def test_exit_hook_writes_host_after_once():
    d = Path(tempfile.mkdtemp())
    (d / 'preflight.json').write_text(json.dumps({'type': 'preflight', 'passed': True}))
    with Patch(pf, CAL_KERNELS=SMALL, CAL_REPS=1, AFTER_DONE=set()), Patch(pf.subprocess, run=fake_run(TYPEPERF)):
        pf.after_at_exit(d)  # the harness never reached its own after()
        first = json.loads((d / 'preflight.json').read_text(encoding='utf-8'))['host_after']
        pf.after_at_exit(d)  # already written: nothing more
        again = json.loads((d / 'preflight.json').read_text(encoding='utf-8'))['host_after']
    assert first['at_exit'] is True and again['utc'] == first['utc']
    d2 = Path(tempfile.mkdtemp())
    (d2 / 'preflight.json').write_text(json.dumps({'type': 'preflight', 'passed': True}))
    with Patch(pf, CAL_KERNELS=SMALL, CAL_REPS=1, AFTER_DONE=set()), Patch(pf.subprocess, run=fake_run(TYPEPERF)):
        pf.after(d2)
        t0 = json.loads((d2 / 'preflight.json').read_text(encoding='utf-8'))['host_after']['utc']
        pf.after_at_exit(d2)  # the harness's own call came first: the hook does nothing
        h = json.loads((d2 / 'preflight.json').read_text(encoding='utf-8'))['host_after']
    assert h['utc'] == t0 and 'at_exit' not in h


def test_require_registers_the_exit_hook_only_when_passed():
    seen = []
    with Patch(pf.atexit, register=lambda f, *a: seen.append((f, a))),             Patch(pf, preflight=lambda out, oracle=False, sample=False, collector=None: {'passed': True, 'problems': []}):
        pf.require('X')
    assert seen == [(pf.after_at_exit, ('X',))]
    seen.clear()
    with Patch(pf.atexit, register=lambda f, *a: seen.append((f, a))),             Patch(pf, preflight=lambda out, oracle=False, sample=False, collector=None: {'passed': False, 'problems': ['p']}):
        try:
            pf.require('X')
        except SystemExit as e:
            assert e.code == pf.EXIT
    assert seen == []


def test_exit_hook_matches_the_same_directory_spelled_differently():
    """oracle-hostcal-prE2-5/-6: require() got 'D:/.../run' (str), the harness called after() with the Slice's Path;
    the hook did not see the earlier call and wrote host_after a second time."""
    d = Path(tempfile.mkdtemp())
    (d / 'preflight.json').write_text(json.dumps({'type': 'preflight', 'passed': True}))
    with Patch(pf, CAL_KERNELS=SMALL, CAL_REPS=1, AFTER_DONE=set()), Patch(pf.subprocess, run=fake_run(TYPEPERF)):
        pf.after(d)  # a Path
        t0 = json.loads((d / 'preflight.json').read_text(encoding='utf-8'))['host_after']['utc']
        pf.after_at_exit(d.as_posix() + '/')  # the same directory as a str with forward slashes
        h = json.loads((d / 'preflight.json').read_text(encoding='utf-8'))['host_after']
    assert h['utc'] == t0 and 'at_exit' not in h


# --- run-wide host sampler (hostrun.py) ---
import hostrun  # noqa: E402

ME = pf.os.getpid()
HOSTRUN_CSV = (
    '\r\n"(PDH-CSV 4.0) (x)","\\\\H\\Processor(_Total)\\% Processor Time",'
    '"\\\\H\\Processor Information(_Total)\\% Processor Performance",'
    '"\\\\H\\Process(Idle)\\% Processor Time","\\\\H\\Process(_Total)\\% Processor Time",'
    '"\\\\H\\Process(vmmemWSL)\\% Processor Time","\\\\H\\Process(python#1)\\% Processor Time",'
    '"\\\\H\\Process(chrome)\\% Processor Time","\\\\H\\Process(typeperf)\\% Processor Time",'
    '"\\\\H\\Process(Idle)\\ID Process","\\\\H\\Process(_Total)\\ID Process","\\\\H\\Process(vmmemWSL)\\ID Process",'
    '"\\\\H\\Process(python#1)\\ID Process","\\\\H\\Process(chrome)\\ID Process","\\\\H\\Process(typeperf)\\ID Process"\r\n'
    '"11/15/2026 09:00:00.000"," "," "," "," "," "," "," "," ","0","0","40","{me}","50","{tp}"\r\n'
    '"11/15/2026 09:00:05.000","7.0","290.0","1600","1800","60","25","10","1","0","0","40","{me}","50","{tp}"\r\n'
    '"11/15/2026 09:00:10.000","8.0","280.0","1600","1800","70","90","20","1","0","0","40","777","50","{tp}"\r\n'
    '"11/15/2026 09:00:15.000","9.0","270.0","1600","1800","70"\r\n')  # cut by the stop: skipped


class FakeProc:
    pid = 4242

    def __init__(self, text=None, rc=None):
        self.text, self.rc, self.terminated = text, rc, False

    def __call__(self, cmd, **kw):  # POPEN
        self.cmd = cmd
        if self.text is not None:
            Path(cmd[cmd.index('-o') + 1]).write_bytes(self.text.format(me=ME, tp=self.pid).encode('ascii'))
        return self

    def poll(self):
        return self.rc

    def terminate(self):
        self.terminated = True
        self.rc = 1  # TerminateProcess's exit code

    def kill(self):
        self.killed = True
        self.rc = 1

    def wait(self, timeout=None):
        return self.rc


class StuckProc(FakeProc):
    """terminate() raises, kill() works or (stuck) the wait times out every time."""
    def __init__(self, stuck=False):
        super().__init__(HOSTRUN_CSV)
        self.stuck, self.killed = stuck, False

    def terminate(self):
        raise PermissionError('access denied')

    def kill(self):
        self.killed = True
        if not self.stuck:
            self.rc = 1

    def wait(self, timeout=None):
        if self.rc is None:
            raise subprocess.TimeoutExpired('typeperf', timeout)
        return self.rc


def test_hostrun_parse_drops_names_and_run_processes():
    s = hostrun.parse(HOSTRUN_CSV.format(me=ME, tp=4242), {ME, 4242})
    assert len(s) == 3 and s[0]['processor_time_pct'] is None and s[0]['other_processes_pct'] is None
    # 09:00:05: chrome 10 only (Idle, _Total, vmmem, the harness by pid, typeperf by pid excluded)
    assert s[1] == {'t': s[1]['t'], 'processor_time_pct': 7.0, 'processor_performance_pct': 290.0, 'other_processes_pct': 10.0}
    # 09:00:10: the python#1 column now holds another process (pid 777): counted
    assert s[2]['other_processes_pct'] == 110.0
    assert 'chrome' not in repr(s) and 'H' not in ''.join(k for x in s for k in x)


def test_hostrun_stats_like_analyze():
    assert hostrun.stats([1, 2, 3, 4, 5, 6, 7, 8, 9, 10]) == {'n': 10, 'mean': 5.5, 'median': 5.5, 'p90': 9}
    assert hostrun.stats([]) is None


def test_hostrun_quiet_is_oracle_only_and_provisional():
    assert hostrun.quiet(True, 8.33)[0] is True and hostrun.quiet(True, 8.34)[0] is False
    assert 'provisional' in hostrun.quiet(True, 7.0)[1] and 'Oracle' in hostrun.quiet(True, 7.0)[1]
    assert hostrun.quiet(False, 7.0) == (None, hostrun.NO_BAND)
    assert hostrun.quiet(True, None)[0] is None


def test_sampler_record_and_temp_dir_removed():
    fake = FakeProc(HOSTRUN_CSV)
    with Patch(hostrun, POPEN=fake), Patch(hostrun.sys, platform='win32'):
        s = hostrun.Sampler(oracle=True).start()
        assert s.started()['running'] and '-si' in fake.cmd and fake.cmd[fake.cmd.index('-si') + 1] == '5'
        r = s.stop()
    assert fake.terminated and not Path(s.dir).exists() and s not in hostrun.LIVE
    assert r['processor_time_pct'] == {'n': 2, 'mean': 7.5, 'median': 7.5, 'p90': 7.0}
    assert r['other_processes_pct']['mean'] == 60.0 and r['quiet'] is True and r['errors'] == []
    assert r['start_utc'] <= r['end_utc'] and len(r['samples']) == 3
    sh = hostrun.short(r)
    assert sh['n'] == 2 and sh['processor_time_pct_mean'] == 7.5 and sh['quiet'] is True and 'samples' not in sh


def test_sampler_failures_are_strings():
    def boom(*a, **kw):
        raise FileNotFoundError('typeperf')
    with Patch(hostrun, POPEN=boom), Patch(hostrun.sys, platform='win32'):
        r = hostrun.Sampler(oracle=True).start().stop()
    assert any(e.startswith('start: FileNotFoundError') for e in r['errors']) and r['quiet'] is None
    with Patch(hostrun, POPEN=FakeProc(None, rc=1)), Patch(hostrun.sys, platform='win32'):
        r = hostrun.Sampler().start().stop()
    assert any('ended before the stop' in e for e in r['errors']) and any('no file' in e for e in r['errors'])
    with Patch(hostrun, POPEN=FakeProc('garbage\r\n')), Patch(hostrun.sys, platform='win32'):
        r = hostrun.Sampler().start().stop()
    assert r['processor_time_pct'] is None and any('no sample' in e for e in r['errors'])
    with Patch(hostrun.sys, platform='linux'):
        r = hostrun.Sampler().start().stop()
    assert any(e.startswith('not sampled on linux') for e in r['errors'])


def test_preflight_starts_sampler_and_after_writes_host_run():
    d = Path(tempfile.mkdtemp())
    fake = FakeProc(HOSTRUN_CSV)
    env = {**pf.os.environ, 'VERDANDI_PREFLIGHT': 'off'}
    with Patch(pf, CAL_KERNELS=SMALL, CAL_REPS=1, SAMPLERS={}, HOST_RUN={}, AFTER_DONE=set()), \
            Patch(pf.subprocess, run=fake_run(TYPEPERF)), Patch(pf.os, environ=env), Patch(hostrun, POPEN=fake), \
            Patch(hostrun.sys, platform='win32'):
        r = pf.preflight(d, oracle=True, sample=True)
        assert r['host_run']['running'] and pf.summary(r)['host_run']['running']
        on_disk = json.loads((d / 'preflight.json').read_text(encoding='utf-8'))
        assert on_disk['host_run']['running']
        pf.after(d)
        got = json.loads((d / 'preflight.json').read_text(encoding='utf-8'))
        assert fake.terminated and got['host_run']['processor_time_pct']['mean'] == 7.5 and got['host_after']
        assert pf.host_run(d.as_posix())['quiet'] is True  # the same directory spelled differently
        assert not pf.SAMPLERS


def test_no_sampler_without_sample_or_when_failed():
    d = Path(tempfile.mkdtemp())
    started = []
    with Patch(pf, CAL_KERNELS={}, SAMPLERS={}, **stub_checks()), Patch(pf.subprocess, run=fake_run(exc=OSError('x'))), \
            Patch(hostrun, POPEN=lambda *a, **kw: started.append(a)):
        assert 'host_run' not in pf.preflight(d)  # by hand: no sampler
        with Patch(pf, up=lambda: set()):
            r = pf.preflight(d, sample=True)  # failed preflight: no sampler
        assert not r['passed'] and 'host_run' not in r
    assert started == [] and pf.host_run(d) is None


def test_sampler_error_never_fails_preflight_or_after():
    d = Path(tempfile.mkdtemp())

    class Broken:
        def __init__(self, **kw):
            raise RuntimeError('broken sampler')
    with Patch(pf, CAL_KERNELS={}, SAMPLERS={}, HOST_RUN={}, **stub_checks()), \
            Patch(pf.subprocess, run=fake_run(exc=OSError('x'))), Patch(hostrun, Sampler=Broken):
        r = pf.preflight(d, sample=True)
    assert r['passed'] and r['host_run']['errors'] == ['RuntimeError: broken sampler']

    class BadStop:
        def stop(self):
            raise ValueError('bad stop')
    with Patch(pf, CAL_KERNELS={}, SAMPLERS={pf.out_key(d): BadStop()}, HOST_RUN={}, AFTER_DONE=set()), \
            Patch(pf.subprocess, run=fake_run(exc=OSError('x'))):
        pf.after(d)
        assert pf.host_run(d)['errors'] == ['stop: ValueError: bad stop']


def test_sampler_kill_falls_back_and_keeps_a_stuck_one_for_the_exit_hook():
    for stuck in (False, True):
        fake = StuckProc(stuck)
        with Patch(hostrun, POPEN=fake), Patch(hostrun.sys, platform='win32'):
            s = hostrun.Sampler(oracle=True).start()
            r = s.stop()
        assert fake.killed and any(e.startswith('stop (terminate): PermissionError') for e in r['errors'])
        assert not Path(s.dir).exists() or stuck  # the file of a still running typeperf may stay locked on Windows
        if stuck:
            assert s in hostrun.LIVE and 'typeperf may still be running' in r['errors']
            fake.stuck, fake.rc = False, 1  # the exit hook's later try succeeds
            hostrun._kill_live()
            assert s not in hostrun.LIVE and not Path(s.dir).exists()
        else:
            assert s not in hostrun.LIVE and r['processor_time_pct']['n'] == 2


def test_exit_hook_removes_the_raw_file():
    fake = FakeProc(HOSTRUN_CSV)
    with Patch(hostrun, POPEN=fake), Patch(hostrun.sys, platform='win32'):
        s = hostrun.Sampler().start()
    assert (Path(s.dir) / 'host_run.csv').exists() and s in hostrun.LIVE
    hostrun._kill_live()  # the harness never stopped it
    assert fake.terminated and not Path(s.dir).exists() and s not in hostrun.LIVE


def test_preflight_write_failure_closes_the_sampler():
    d = Path(tempfile.mkdtemp()) / 'out'
    d.write_text('a file where the run directory should be')
    fake = FakeProc(HOSTRUN_CSV)
    env = {**pf.os.environ, 'VERDANDI_PREFLIGHT': 'off'}
    with Patch(pf, CAL_KERNELS={}, SAMPLERS={}), Patch(pf.subprocess, run=fake_run(exc=OSError('x'))),             Patch(pf.os, environ=env), Patch(hostrun, POPEN=fake), Patch(hostrun.sys, platform='win32'):
        try:
            pf.preflight(d, sample=True)
        except OSError:
            pass
        else:
            raise AssertionError('preflight.json could not be written: the error stays visible')
        assert fake.terminated and not pf.SAMPLERS and not hostrun.LIVE


POM = """<project xmlns="http://maven.apache.org/POM/4.0.0">
  <properties><debezium.version>3.7.0.Final</debezium.version></properties>
  <dependencies>
    <dependency><groupId>io.debezium</groupId><artifactId>debezium-embedded</artifactId><version>${debezium.version}</version></dependency>
    <dependency><groupId>x</groupId><artifactId>ojdbc11</artifactId><version>23.26.1.0.0</version></dependency>
    <dependency><groupId>x</groupId><artifactId>junit</artifactId><version>5</version><scope>test</scope></dependency>
  </dependencies>
</project>
"""


def intake_tree(classes=True, jars=True, truststore=True, ts_line=True):
    """A src/intake-pg look-alike under <tmp>/src/intake-pg: two sources, their classes (optional), the two runtime jars
    of POM (optional) and a configuration naming ../../experiments/vslice/tls/oracle-truststore.p12 (optional file)."""
    repo = Path(tempfile.mkdtemp())
    intake = repo / 'src' / 'intake-pg'
    src = intake / 'src' / 'main' / 'java' / 'verdandi' / 'intake'
    src.mkdir(parents=True)
    for n in ('Main', 'OracleMain'):
        (src / f'{n}.java').write_text('class X {}')
    (intake / 'pom.xml').write_text(POM)
    if classes:
        c = intake / 'target' / 'classes' / 'verdandi' / 'intake'
        c.mkdir(parents=True)
        for n in ('Main', 'OracleMain', 'Main$1'):
            (c / f'{n}.class').write_bytes(n.encode())
        st = intake / 'target' / 'maven-status' / 'maven-compiler-plugin' / 'compile' / 'default-compile'
        st.mkdir(parents=True)  # as maven-compiler-plugin writes it on Windows
        (st / 'createdFiles.lst').write_text('verdandi\\intake\\Main$1.class\nverdandi\\intake\\Main.class\n'
                                             'verdandi\\intake\\OracleMain.class\n')
    if jars:
        lib = intake / 'target' / 'lib'
        lib.mkdir(parents=True)
        for j in ('debezium-embedded-3.7.0.Final.jar', 'ojdbc11-23.26.1.0.0.jar', 'other-1.jar'):
            (lib / j).write_bytes(b'j')
    tls = repo / 'experiments' / 'vslice' / 'tls'
    tls.mkdir(parents=True)
    if truststore:
        (tls / 'oracle-truststore.p12').write_bytes(b'trust')
    line = 'ssl_truststore=../../experiments/vslice/tls/oracle-truststore.p12\n' if ts_line else ''
    (intake / 'mes-oracle.properties').write_text('database.hostname=x\n' + line)
    return intake


def test_collector_build_ready():
    intake = intake_tree()
    rec, problems = pf.collector_build('verdandi.intake.OracleMain', 'mes-oracle.properties', intake)
    assert problems == [], problems
    assert rec['classes_files'] == 3 and rec['sources'] == 2 and rec['created_files'] == 3 and rec['declared_jars'] == 2 and rec['lib_files'] == 3
    assert rec['truststore'] == 'experiments/vslice/tls/oracle-truststore.p12'
    assert rec['truststore_sha256'] == pf.hashlib.sha256(b'trust').hexdigest()
    lines = ''.join(f'{pf.hashlib.sha256(n.encode()).hexdigest()} *./verdandi/intake/{n}.class\n'
                    for n in ('Main$1', 'Main', 'OracleMain'))  # the order of `find | sort` ('$' before '.')
    assert rec['classes_tree_sha256'] == pf.hashlib.sha256(lines.encode()).hexdigest()


def test_collector_not_built_is_a_problem():
    """oracle-hostcal-prE2-1 (PR #67): no target/ in a new worktree, ClassNotFoundException after the RMAN cleanup."""
    rec, problems = pf.collector_build('verdandi.intake.OracleMain', 'mes-oracle.properties', intake_tree(classes=False, jars=False))
    assert any(p.startswith('not built: 2 class file(s) missing') and 'mvn package' in p for p in problems), problems
    assert any(p.startswith('target/lib lacks 2 declared jar(s)') for p in problems), problems
    assert 'classes_tree_sha256' not in rec


def test_collector_main_class_without_source_is_missing():
    rec, problems = pf.collector_build('verdandi.intake.SqlServerMain', 'mes-oracle.properties', intake_tree())
    assert problems == ['not built: 1 class file(s) missing (verdandi/intake/SqlServerMain.class); ' + pf.BUILD_HINT]


def test_collector_class_older_than_source_is_stale():
    intake = intake_tree()
    j = intake / 'src' / 'main' / 'java' / 'verdandi' / 'intake' / 'OracleMain.java'
    c = intake / 'target' / 'classes' / 'verdandi' / 'intake' / 'OracleMain.class'
    pf.os.utime(c, (c.stat().st_mtime - 100, c.stat().st_mtime - 100))
    pf.os.utime(j, (c.stat().st_mtime + 50, c.stat().st_mtime + 50))
    _, problems = pf.collector_build('verdandi.intake.OracleMain', 'mes-oracle.properties', intake)
    assert problems == ['stale build: 1 class file(s) older than the source (verdandi/intake/OracleMain.class); ' + pf.BUILD_HINT]


def test_collector_missing_declared_jar():
    """A pom.xml that gained a dependency after the last package (this worktree on 2026-11-16: target/lib without the
    two SQL Server jars of observations/collector-build.txt); a test-scope dependency is not asked for."""
    intake = intake_tree()
    (intake / 'target' / 'lib' / 'ojdbc11-23.26.1.0.0.jar').unlink()
    _, problems = pf.collector_build('verdandi.intake.OracleMain', 'mes-oracle.properties', intake)
    assert problems == ['target/lib lacks 1 declared jar(s) (ojdbc11-23.26.1.0.0.jar); ' + pf.BUILD_HINT]


def test_collector_truststore_missing_or_not_named():
    """oracle-hostcal-prE2-3 (PR #67): the trust store is not in git; a configuration without ssl_truststore asks none."""
    rec, problems = pf.collector_build('verdandi.intake.OracleMain', 'mes-oracle.properties', intake_tree(truststore=False))
    assert len(problems) == 1 and problems[0].startswith(
        'ssl_truststore experiments/vslice/tls/oracle-truststore.p12 not readable'), problems
    assert 'truststore_sha256' not in rec
    rec, problems = pf.collector_build('verdandi.intake.OracleMain', 'mes-oracle.properties',
                                       intake_tree(truststore=False, ts_line=False))
    assert problems == [] and 'truststore' not in rec


def test_collector_missing_inner_class_is_not_built():
    """An inner class has no source file of its own: maven-status createdFiles.lst names it (external review of PR #75)."""
    intake = intake_tree()
    (intake / 'target' / 'classes' / 'verdandi' / 'intake' / 'Main$1.class').unlink()
    _, problems = pf.collector_build('verdandi.intake.OracleMain', 'mes-oracle.properties', intake)
    assert problems == ['not built: 1 class file(s) missing (verdandi/intake/Main$1.class); ' + pf.BUILD_HINT], problems


def test_collector_without_maven_status_is_a_problem():
    intake = intake_tree()
    (intake / 'target' / 'maven-status' / 'maven-compiler-plugin' / 'compile' / 'default-compile' / 'createdFiles.lst').unlink()
    _, problems = pf.collector_build('verdandi.intake.OracleMain', 'mes-oracle.properties', intake)
    assert problems == ['no maven-status createdFiles.lst (not built by maven?); ' + pf.BUILD_HINT], problems


def test_package_info_needs_no_class():
    intake = intake_tree()
    (intake / 'src' / 'main' / 'java' / 'verdandi' / 'intake' / 'package-info.java').write_text('package verdandi.intake;')
    rec, problems = pf.collector_build('verdandi.intake.OracleMain', 'mes-oracle.properties', intake)
    assert problems == [] and rec['sources'] == 2


def test_java_properties_like_properties_load():
    """Separators '=', ':' and whitespace, comments, continuation lines, escapes, and the last value winning."""
    got = pf.java_properties('a=1\n  # c\nssl_truststore = x.p12\nb\\\n  c : 2\nk\\ ey:v\\u0041\\t\n'
                             'ssl_truststore:y.p12\n! z\nw  three words\n')
    assert got == {'a': '1', 'ssl_truststore': 'y.p12', 'bc': '2', 'k ey': 'vA\t', 'w': 'three words'}, got


def test_java_properties_line_ends_and_malformed_escape():
    """External review of PR #75, round 2: a form feed is not a line end (Properties.load splits at CR, LF, CRLF only), and a
    malformed \\uXXXX escape raises as Properties.load does, so the preflight reports a check failure."""
    got = pf.java_properties('ssl_truststore=missing.p12\fssl_truststore=\r\na=1\rb=2\n')
    assert got == {'ssl_truststore': 'missing.p12\fssl_truststore=', 'a': '1', 'b': '2'}, got
    for bad in ('other=\\uZZZZ\n', 'other=\\u12\n'):
        try:
            pf.java_properties(bad)
        except ValueError as e:
            assert 'malformed' in str(e)
        else:
            raise AssertionError(f'{bad!r} must raise')
    intake = intake_tree()
    (intake / 'mes-oracle.properties').write_text('other=\\uZZZZ\n')
    with Patch(pf, CAL_KERNELS={}, INTAKE=intake, **stub_checks()), Patch(pf.subprocess, run=fake_run(exc=OSError('x'))):
        r = pf.preflight(collector=('verdandi.intake.OracleMain', 'mes-oracle.properties'))
    assert not r['passed'] and r['problems'][0].startswith('collector: check failed: ValueError'), r['problems']


def test_java_properties_round3_cases():
    """External review of PR #75, round 3, and the Java comparison of scripts/props-compat.py: a comment after a continuation
    that added nothing is a comment; a text ending right after a continuation gives an empty key (not after CRLF)."""
    got = pf.java_properties('\\\n# ignored \\\nssl_truststore=missing.p12\n')
    assert got == {'ssl_truststore': 'missing.p12'}, got
    assert pf.java_properties('\\\n') == {'': ''} and pf.java_properties('\\\r') == {'': ''}
    assert pf.java_properties('\\\r\n') == {} and pf.java_properties('\\\n  ') == {}


def test_collector_truststore_value_trimmed_like_java():
    """OracleMain trims with String.trim (characters up to U+0020): an em space stays, so the value is checked."""
    intake = intake_tree()
    (intake / 'mes-oracle.properties').write_text('ssl_truststore= \n', encoding='utf-8')
    _, problems = pf.collector_build('verdandi.intake.OracleMain', 'mes-oracle.properties', intake)
    assert len(problems) == 1 and 'not readable' in problems[0], problems
    assert pf.jtrim(' \t\x00a  ') == 'a '


def test_collector_truststore_round4_cases():
    """External review of PR #75, round 4: the trust store is resolved against the configuration file's directory (as
    OracleMain does), and the file is read with its line ends kept (a backslash + CRLF at the end gives no key)."""
    intake = intake_tree()
    (intake / 'configs').mkdir()
    (intake / 'trust.p12').write_bytes(b'trust')  # next to src/intake-pg, not next to the configuration
    (intake / 'configs' / 'oracle.properties').write_text('ssl_truststore=trust.p12\n')
    _, problems = pf.collector_build('verdandi.intake.OracleMain', 'configs/oracle.properties', intake)
    assert len(problems) == 1 and 'configs/trust.p12 not readable' in problems[0], problems
    (intake / 'configs' / 'oracle.properties').write_text('ssl_truststore=../trust.p12\n')
    rec, problems = pf.collector_build('verdandi.intake.OracleMain', 'configs/oracle.properties', intake)
    assert problems == [] and rec['truststore'] == 'src/intake-pg/trust.p12', (rec, problems)
    cfg = intake / 'mes-oracle.properties'
    cfg.write_bytes(b'ssl_truststore=../../experiments/vslice/tls/oracle-truststore.p12\r\n\\\r\n')
    rec, problems = pf.collector_build('verdandi.intake.OracleMain', 'mes-oracle.properties', intake)
    assert problems == [], problems
    cfg.write_bytes(b'ssl_truststore=\xff\n')  # not UTF-8: Java's reader fails too; check() makes it a problem
    try:
        pf.collector_build('verdandi.intake.OracleMain', 'mes-oracle.properties', intake)
        raise AssertionError('no error')
    except UnicodeDecodeError:
        pass


def rebase(text, edited=None):
    """rebase_truststore as a harness uses it: the original file text, its copy edited (default: unchanged)."""
    d = Path(tempfile.mkdtemp())
    (d / 'mes-oracle.properties').write_bytes(text.encode('utf-8'))
    return d, pf.rebase_truststore(text if edited is None else edited, d / 'mes-oracle.properties')


def supervise(text):
    """src/schema_check.go intakeConfig on a copy: every line matching columnsLine removed (Go's \\s is [\\t\\n\\f\\r ]),
    each kept line's trailing CRs dropped, the approved version and columns appended."""
    line = '^[\\t\\n\\f\\r ]*(columns|approval_version)[\\t\\n\\f\\r ]*[=:\\t\\n\\f\\r ]'  # columnsLine
    kept = [ln.rstrip('\r') + '\n' for ln in text.rstrip('\r\n').split('\n') if not pf.re.match(line, ln)]
    return ''.join(kept) + '# Approval version 1 (schema-intake-config)\napproval_version=1\ncolumns=VERDANDIMES.LOT.ID\n'


def test_rebase_truststore_keeps_the_checked_trust_store():
    """External review of PR #75, rounds 5 and 6: a harness reads the configuration, edits it and writes the copy into its
    out-dir; the trust store preflight checked (the original's, against its directory) must be the one the copy names,
    whatever the spelling of the line and whatever the harness's edits did to it."""
    for text in ('ssl_truststore=../../experiments/vslice/tls/oracle-truststore.p12\n',
                 'ssl_truststore = ../../experiments/vslice/tls/oracle-truststore.p12\n',
                 'ssl_truststore:../../experiments/vslice/tls/oracle-truststore.p12',
                 '  ssl_truststore\t../../experiments/vslice/tls/\\\n    oracle-truststore.p12\nk=v\\'):
        d, out = rebase(text)
        want = Path(pf.os.path.normpath(d / '../../experiments/vslice/tls/oracle-truststore.p12')).as_posix()
        got = pf.java_properties(out)
        assert got['ssl_truststore'] == want, (text, got)
    # round 7: an empty value is written too, so the copy always ends in the checked (here: no) trust store
    assert pf.java_properties(rebase('a=1\n')[1]) == {'a': '1', 'ssl_truststore': ''}
    assert pf.java_properties(rebase('ssl_truststore=  \n')[1]) == {'ssl_truststore': ''}
    text = ('tables=VERDANDIMES.LOT\nssl_mode=disabled\nssl_truststore=\ncolumns : \\\nssl_mode=verify_identity\n'
            'approval_version : \\\nssl_truststore=other.p12\n')
    d, out = rebase(text, pf.re.sub(r'(?m)^columns=.*\n?', '', text))
    assert pf.java_properties(supervise(text))['ssl_truststore'] == 'other.p12'  # what intakeConfig alone brings out
    supervised = pf.java_properties(supervise(out))
    assert supervised['ssl_truststore'] == '' and pf.java_properties(text)['ssl_truststore'] == '', supervised
    # the lines the harnesses add after rebasing start after the copy's last line, which is never continued
    for text in ('ssl_truststore=x.p12\nk=v\\', 'ssl_truststore=x.p12\n\\'):
        d, out = rebase(text)
        for added in ('columns=VERDANDIMES.LOT.ID\napproval_version=1\n', 'source_read_rate=20000\n'):
            got = pf.java_properties(out + added)
            assert got['ssl_truststore'] == (d / 'x.p12').as_posix() and set(added.split('=')[0:1]) <= set(got), out
    # a text ending in an empty continued line gives the empty key; the copy keeps it (found by scripts/props-compat.py)
    d, out = rebase('ssl_truststore=x.p12\n\\')
    assert pf.java_properties(out) == {'ssl_truststore': Path(pf.os.path.normpath(d / 'x.p12')).as_posix(), '': ''}
    # round 6: the harnesses remove columns= lines before rebasing; the value comes from the original
    text = 'ssl_truststore=trust\\\ncolumns=.p12\n'
    edited = pf.re.sub(r'(?m)^columns=.*\n?', '', text)
    d, out = rebase(text, edited)
    assert pf.java_properties(out)['ssl_truststore'] == (d / 'trustcolumns=.p12').as_posix(), out
    # ... and a copy naming a trust store the original does not name is overridden with the original's empty value
    d, out = rebase('a=1\n', 'a=1\nssl_truststore=x.p12\n')
    assert pf.java_properties(out)['ssl_truststore'] == '', out
    # round 6: non-ASCII written as \uXXXX, a character above U+FFFF as its UTF-16 surrogate pair (as Java reads it)
    for name in ('trust store \u00e9.p12', 'trust\U0001F600.p12'):
        absolute = (Path(tempfile.mkdtemp()) / name).as_posix()
        _, out = rebase(f'ssl_truststore={absolute}\n')
        assert out.splitlines()[-1].isascii() and pf.java_properties(out)['ssl_truststore'] == absolute, out
    assert '\\ud83d\\ude00' in out and pf.java_properties('k=\\ud83d\\ude00') == {'k': '\U0001F600'}


def test_harnesses_rebase_with_preflight():
    """Every harness that copies a collector configuration writes the copy with preflight.collector_config from the
    original file (the file the preflight checks), which keeps its trust store (rebase_truststore) and replaces whole
    logical lines; none keeps a rewrite of one physical line (^ssl_truststore=, ^columns=, ^tables=, ...)."""
    here = Path(pf.__file__).resolve().parent
    for name in ('v1_reconcile_oracle.py', 'v1_approval_apply_oracle.py', 'v1_resync_lifecycle_oracle.py',
                 'v1_supervise_oracle.py', 'v2_inventory_withdraw_oracle.py', 'v1_reconcile_mssql.py',
                 'v1_reconcile_mysql.py', 'v1_resync_approval_mysql.py', 'v2_inventory_withdraw_mysql.py'):
        assert (here / name).read_text(encoding='utf-8').count('preflight.collector_config(s.config, s.out / ') == 1, name
    assert ("preflight.collector_config(cm.INTAKE / getattr(s.engine, 'intake_config', 'mes.properties'),"
            in (here / 'v2_source_budget.py').read_text(encoding='utf-8'))
    m2 = (here / 'm2_oracle_tls.py').read_text(encoding='utf-8')  # its ssl_* keys removed by logical lines too
    assert "preflight.collector_config(cm.INTAKE / 'mes-oracle.properties'" in m2 and "startswith('ssl_')]" not in m2
    line_rewrite = pf.re.compile(r"re\.sub\(r'\(\?m\)\^\(?(ssl_truststore|columns|approval_version|tables|source_read_rate)")
    assert not [p.name for p in here.glob('*.py') if p.name != 'test_preflight.py' and line_rewrite.search(
        p.read_text(encoding='utf-8'))]
    assert not [p.name for p in here.glob('*.py') if p.name not in ('test_preflight.py', 'preflight.py')
                and 'rebase_truststore(' in p.read_text(encoding='utf-8')]


def test_collector_config_replaces_logical_lines():
    """preflight.collector_config: whole logical lines replaced, the other bytes kept (CRLF included), the trust store of
    the original kept, the written file read back (the line-by-line removals it replaces could bring out the line a
    removed line continued into)."""
    d = Path(tempfile.mkdtemp())
    orig = d / 'mes-oracle.properties'
    orig.write_bytes(b'tables=S.T\r\nssl_mode=disabled\r\ncolumns : \\\r\nssl_mode=verify_identity\r\n'
                     b'approval_version : \\\nssl_truststore=other.p12\nk=v\\')
    out = pf.collector_config(orig, d / 'copy.properties', columns='S.T.C', approval_version=1)
    raw = out.read_bytes()
    assert raw.startswith(b'tables=S.T\r\nssl_mode=disabled\r\nk=v\\\n\n') and b'\r\r' not in raw, raw
    assert pf.read_config(out) == {'tables': 'S.T', 'ssl_mode': 'disabled', 'k': 'v', 'ssl_truststore': '',
                                   'columns': 'S.T.C', 'approval_version': '1'}
    orig.write_text('tables=S.T\nssl_truststore=t.p12\ncolumns=A,\\\n B\nnote=x\\\ncolumns=a value of note\n', encoding='utf-8')
    out = pf.collector_config(orig, d / 'base.properties', columns=None, approval_version=None)
    assert pf.read_config(out) == {'tables': 'S.T', 'note': 'xcolumns=a value of note',
                                   'ssl_truststore': (d / 't.p12').as_posix()}
    orig.write_text('tables=S.T\nk=\\uZZZZ\n', encoding='utf-8')
    try:
        pf.collector_config(orig, d / 'bad.properties', columns='S.T.C')
        raise AssertionError('a malformed escape was written')
    except ValueError:
        pass


def test_collector_truststore_spellings_and_last_value():
    """External review of PR #75: a spaced separator, and a readable first value followed by a missing last one."""
    intake = intake_tree()
    cfg = intake / 'mes-oracle.properties'
    cfg.write_text('ssl_truststore = ../../experiments/vslice/tls/missing.p12\n')
    _, problems = pf.collector_build('verdandi.intake.OracleMain', 'mes-oracle.properties', intake)
    assert len(problems) == 1 and 'missing.p12 not readable' in problems[0], problems
    cfg.write_text('ssl_truststore=../../experiments/vslice/tls/oracle-truststore.p12\n'
                   'ssl_truststore=../../experiments/vslice/tls/missing.p12\n')
    _, problems = pf.collector_build('verdandi.intake.OracleMain', 'mes-oracle.properties', intake)
    assert len(problems) == 1 and 'missing.p12 not readable' in problems[0], problems


def test_collector_truststore_on_another_drive():
    """os.path.relpath raises ValueError across Windows drives: the record keeps the absolute path, no problem."""
    def relpath(*a):
        raise ValueError('path is on mount C:, start on mount D:')
    with Patch(pf.os.path, relpath=relpath):
        rec, problems = pf.collector_build('verdandi.intake.OracleMain', 'mes-oracle.properties', intake_tree())
    assert problems == [] and rec['truststore'].endswith('experiments/vslice/tls/oracle-truststore.p12')
    assert Path(rec['truststore']).is_absolute()


def test_pom_nested_and_scope_properties_or_unresolved():
    d = Path(tempfile.mkdtemp())
    (d / 'pom.xml').write_text(POM.replace('<scope>test</scope>', '<scope>${s}</scope>').replace(
        '<properties>', '<properties><s>runtime</s><base>3.7.0</base>').replace(
        '<debezium.version>3.7.0.Final</debezium.version>', '<debezium.version>${base}.Final</debezium.version>'))
    assert pf.pom_jars(d / 'pom.xml') == ['debezium-embedded-3.7.0.Final.jar', 'ojdbc11-23.26.1.0.0.jar', 'junit-5.jar']
    (d / 'pom.xml').write_text(POM.replace('23.26.1.0.0', '${nope}'))
    try:
        pf.pom_jars(d / 'pom.xml')
    except RuntimeError as e:
        assert 'unresolved property' in str(e)
    else:
        raise AssertionError('an unresolved version must make the check fail')


def oracle_checks(cleaned):
    """Oracle preflight checks stubbed to pass; cleaned collects archive_cleanup calls."""
    return dict(up=lambda: {pf.ORACLE}, oracle_long=lambda: [], cpu=lambda n: ({c: [1.0] * pf.SAMPLES for c in n}, []),
                fra=lambda: {'limit_mb': 8192, 'used_mb': 100}, oracle_others=lambda: [],
                oracle_cursors=lambda: {'positions': [], 'absent': []},
                archive_cleanup=lambda cur: cleaned.append(cur) or {'deleted': 0})


def test_collector_problem_skips_the_archive_cleanup():
    """The order of PR #67's oracle-hostcal-prE2-1 (cleanup, then a collector that could not start) cannot recur."""
    cleaned = []
    with Patch(pf, CAL_KERNELS={}, INTAKE=intake_tree(classes=False), **oracle_checks(cleaned)), \
            Patch(pf.subprocess, run=fake_run(exc=OSError('x'))):
        r = pf.preflight(oracle=True, collector=('verdandi.intake.OracleMain', 'mes-oracle.properties'))
    assert not r['passed'] and r['problems'][0].startswith('collector: not built')
    assert r['oracle_fra']['cleanup'] == 'skipped: other checks failed' and cleaned == []
    assert pf.summary(r)['collector_build']['main_class'] == 'verdandi.intake.OracleMain'
    cleaned = []
    with Patch(pf, CAL_KERNELS={}, INTAKE=intake_tree(), **oracle_checks(cleaned)), \
            Patch(pf.subprocess, run=fake_run(exc=OSError('x'))):
        r = pf.preflight(oracle=True, collector=('verdandi.intake.OracleMain', 'mes-oracle.properties'))
    assert r['passed'] and r['oracle_fra']['cleanup'] == {'deleted': 0} and len(cleaned) == 1
    assert r['collector_build']['truststore_sha256']


def test_collector_check_error_is_a_problem():
    with Patch(pf, CAL_KERNELS={}, **stub_checks()), Patch(pf.subprocess, run=fake_run(exc=OSError('x'))):
        r = pf.preflight(collector=('verdandi.intake.Main', 'no-such.properties'))
    assert not r['passed'] and r['problems'][0].startswith('collector: check failed: FileNotFoundError'), r['problems']


def test_harness_collectors_match_the_engines():
    """Each harness names the collector its Slice starts (vslice.Slice.collector_cmd: engine.collector_class, default
    verdandi.intake.Main; engine.intake_config, default mes.properties), read from the sources without importing them."""
    cdc = Path(__file__).resolve().parent.parent / 'cdc'
    engines = {'v1_reconcile.py': ('verdandi.intake.Main', 'mes.properties')}
    for h, e in (('v1_reconcile_mysql.py', 'engine_mysqlmes.py'), ('v1_reconcile_mssql.py', 'engine_mssqlmes.py'),
                 ('v1_reconcile_oracle.py', 'engine_oraclemes.py')):
        m = pf.re.search(r"collector_class, intake_config = '([^']+)', '([^']+)'", (cdc / e).read_text(encoding='utf-8'))
        engines[h] = m.groups()
    for h, want in engines.items():
        m = pf.re.search(r"preflight\.require\(a\.out(?:, oracle=True)?, collector=\('([^']+)', '([^']+)'\)\)",
                         (Path(__file__).parent / h).read_text(encoding='utf-8'))
        assert m and m.groups() == want, (h, m and m.groups(), want)
    assert 'collector_class' not in (cdc / 'engine_pgmes.py').read_text(encoding='utf-8')


def test_stopped_protect_sink_refuses():
    """The third Oracle case of measurement-preflight-20261114/scripts/mock-failures.py, whose stubs predate the
    to_regclass check (there it now fails earlier, on the cdc sink): a consumer sink that exists but is stopped refuses."""
    def run(cmd, text=None, timeout=120):
        if cmd[:2] == ['docker', 'inspect']:
            return 0, ('true' if cmd[-1] == 'verdandi-cdc-sink' else 'false') + '\n', ''
        q = cmd[-1]
        if 'pg_database' in q:
            return 0, '1\n', ''
        return (0, 't\n', '') if 'to_regclass' in q else (0, 's|2000|1500\n', '')
    with Patch(pf, run=run):
        try:
            pf.oracle_cursors()
        except RuntimeError as e:
            assert 'verdandi-prot-sink: position not checkable (running=false)' in str(e), e
        else:
            raise AssertionError('a stopped consumer sink must refuse the cleanup')


if __name__ == '__main__':
    for n, f in list(globals().items()):
        if n.startswith('test_'):
            f()
            print('ok', n)
