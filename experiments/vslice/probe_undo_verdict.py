"""OracleMain.undoVerdict without a source: a small probe class in package verdandi.intake, compiled against
src/intake-pg/target/classes. Each case gives rows, statistics missing, rate, UNDO_RETENTION and the tuned retention
(0: none in V$UNDOSTAT) and the expected {estimate_s, retention_compared_s, warning}.

Two more cases run OracleMain.undoCheck against a local port instead of a source:
  stall     a listener that accepts the connection and never answers: snapshot_undo_check_failed "no answer within
            10000 ms" after OracleMain.UNDO_CHECK_WAIT_MS, and undoCheck returns (the snapshot would go on)
  refused   a closed port: snapshot_undo_check_failed with the driver's error, at once

  python probe_undo_verdict.py <out-dir>
Writes <out-dir>/result.json.
"""
import json
import socket
import subprocess
import threading
import time
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
T = HERE.parents[1] / 'src' / 'intake-pg' / 'target'
CP = f'{T / "classes"};{T / "lib" / "*"}'
CASES = {  # name: (rows, stats_missing, rate, undo_retention, tuned, expected)
    'fits': (1117733, False, 20000.0, 900, 0, [56, 900, '']),
    'over': (1117733, False, 500.0, 900, 0, [2236, 900, 'estimate_over_retention']),
    'equal': (900000, False, 1000.0, 900, 0, [900, 900, '']),
    'tuned_lower': (1117733, False, 1000.0, 3600, 600, [1118, 600, 'estimate_over_retention']),
    'tuned_higher': (1117733, False, 1000.0, 900, 4000, [1118, 900, 'estimate_over_retention']),
    'no_statistics': (0, True, 20000.0, 900, 0, [-1, 900, 'no_statistics']),
    'unbudgeted': (1117733, False, 0.0, 900, 0, [-1, 900, '']),
}
PROBE = r'''
package verdandi.intake;

public class UndoProbe {
    public static void main(String[] a) {
        Object[] v = OracleMain.undoVerdict(Long.parseLong(a[0]), Boolean.parseBoolean(a[1]), Double.parseDouble(a[2]),
                Long.parseLong(a[3]), Long.parseLong(a[4]));
        System.out.println("[" + v[0] + "," + v[1] + ",\"" + v[2] + "\"]");
    }
}
'''
CHECK = r'''
package verdandi.intake;

public class UndoCheckProbe {
    public static void main(String[] a) {
        OracleMain.sslMode = "disabled";
        long t = System.nanoTime();
        OracleMain.undoCheck(OracleMain.Dsn.parse("oracle://u:p@127.0.0.1:" + a[0] + "/FREE?pdb=FREEPDB1"),
                java.util.List.of("S.T"), 100.0);
        System.out.println("{\"returned_ms\":" + (System.nanoTime() - t) / 1_000_000 + "}");
        System.exit(0);
    }
}
'''


def silent_listener():
    srv = socket.socket()
    srv.bind(('127.0.0.1', 0))
    srv.listen(4)
    held = []
    def serve():
        try:
            for _ in range(4):
                held.append(srv.accept())
        except OSError:  # closed after the cases
            pass
    threading.Thread(target=serve, daemon=True).start()
    return srv, srv.getsockname()[1]


def free_port():
    x = socket.socket()
    x.bind(('127.0.0.1', 0))
    port = x.getsockname()[1]
    x.close()
    return port


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / 'verdandi' / 'intake'
        src.mkdir(parents=True)
        (src / 'UndoProbe.java').write_text(PROBE, encoding='utf-8')
        (src / 'UndoCheckProbe.java').write_text(CHECK, encoding='utf-8')
        c = subprocess.run(['javac', '-cp', CP, '-d', d, str(src / 'UndoProbe.java'), str(src / 'UndoCheckProbe.java')],
                           capture_output=True, text=True)
        if c.returncode:
            raise SystemExit(c.stderr)
        res = {}
        for name, (*args, want) in CASES.items():
            r = subprocess.run(['java', '-cp', f'{d};{CP}', 'verdandi.intake.UndoProbe', *map(str, args)],
                               capture_output=True, text=True, timeout=60)
            got = json.loads(r.stdout.strip()) if r.returncode == 0 else r.stderr[-300:]
            res[name] = {'args': args, 'got': got, 'want': want, 'ok': got == want}
        srv, port = silent_listener()
        for name, p in (('stall', port), ('refused', free_port())):
            t = time.monotonic()
            r = subprocess.run(['java', '-Duser.language=en', '-cp', f'{d};{CP}', 'verdandi.intake.UndoCheckProbe', str(p)],
                               capture_output=True, text=True, timeout=120)
            ev = [json.loads(x) for x in r.stdout.splitlines() if x.startswith('{')]
            failed = [e for e in ev if e.get('type') == 'snapshot_undo_check_failed']
            other = [e.get('type') for e in ev if e.get('type', '').startswith('snapshot_undo') and e not in failed]
            back = [e['returned_ms'] for e in ev if 'returned_ms' in e]
            err = failed[0].get('error', '') if failed else ''
            res[name] = {'exit': r.returncode, 'seconds': round(time.monotonic() - t, 1), 'returned_ms': back,
                         'failed_error': err[:200], 'other_undo_events': other,
                         'ok': r.returncode == 0 and len(failed) == 1 and not other and bool(back)
                         and (('no answer within' in err and 9000 <= back[0] <= 12000) if name == 'stall'
                              else ('no answer' not in err and back[0] < 9000))}
        srv.close()
    res['pass'] = all(v['ok'] for v in res.values())
    (out / 'result.json').write_text(json.dumps(res, indent=1) + '\n', encoding='utf-8', newline='\n')
    print(json.dumps(res, indent=1))
    sys.exit(0 if res['pass'] else 1)


if __name__ == '__main__':
    main()
