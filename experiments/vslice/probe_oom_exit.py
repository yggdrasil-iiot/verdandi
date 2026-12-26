"""The collector's exit on Java heap exhaustion (Main.OUT_OF_MEMORY = 78), without a source: a small probe class in
package verdandi.intake, compiled against src/intake-pg/target/classes, runs on a 32 MiB heap.

  thread     Main.exitOnOutOfMemory, then a thread fills the heap: the default handler stops the JVM with 78
             and writes collector_out_of_memory (where "thread ...")
  engine     Main.engineFailed with an OutOfMemoryError wrapped in a RuntimeException (as the Debezium engine's
             completion callback gets it): 78, collector_out_of_memory (where "engine")
  message    Main.engineFailed with no Throwable and the message text only (Main/MySqlMain pass the message): 78
  other      Main.engineFailed with an IllegalStateException: 1, no collector_out_of_memory
  plain      Main.exitOnOutOfMemory, then a thread throws IllegalStateException: the thread ends with the JVM's usual
             stack trace on stderr, the JVM goes on and the probe exits 0
  cycle      Main.engineFailed with two exceptions that are each other's cause and no OutOfMemoryError: the bounded
             cause walk ends and the probe exits 1
  blocked    another thread holds Main's lock (which Main.event takes) without end, then Main.engineFailed with an
             OutOfMemoryError: 78 after the event wait (Main.OOM_EVENT_WAIT_MS), no collector_out_of_memory
  callback   another thread holds Main's lock, then the steps of an engine completion callback with an
             OutOfMemoryError (Main.armOutOfMemoryHalt, the engine_stopped event, which blocks): the watchdog halts
             with 78 after Main.OOM_HALT_GRACE_MS, no event

  python probe_oom_exit.py <out-dir>
Writes <out-dir>/result.json and one <case>.out / <case>.err per case.
"""
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
T = HERE.parents[1] / 'src' / 'intake-pg' / 'target'
CP = f'{T / "classes"};{T / "lib" / "*"}'
PROBE = r'''
package verdandi.intake;

public class OomProbe {
    public static void main(String[] a) throws Exception {
        switch (a[0]) {
            case "thread": {
                Main.exitOnOutOfMemory();
                Thread t = new Thread(() -> {
                    java.util.List<long[]> keep = new java.util.ArrayList<>();
                    while (true) keep.add(new long[1 << 20]);
                }, "filler");
                t.start();
                t.join();
                Thread.sleep(5000);
                System.exit(9);  // not reached when the handler stops the JVM
            }
            case "engine":
                Main.engineFailed(new RuntimeException("task failed", new OutOfMemoryError("Java heap space")), "task failed");
            case "message":
                Main.engineFailed(null, "java.lang.OutOfMemoryError: Java heap space");
            case "other":
                Main.engineFailed(new IllegalStateException("not memory"), "not memory");
            case "plain": {
                Main.exitOnOutOfMemory();
                Thread t = new Thread(() -> { throw new IllegalStateException("plain failure"); }, "plain");
                t.start();
                t.join();
                System.exit(0);
            }
            case "cycle": {
                RuntimeException x = new RuntimeException("x");
                RuntimeException y = new RuntimeException("y", x);
                x.initCause(y);
                Main.engineFailed(x, "x");
            }
            case "blocked": {
                Thread h = new Thread(() -> { synchronized (Main.class) { try { Thread.sleep(600_000); } catch (InterruptedException e) { } } }, "holder");
                h.setDaemon(true);
                h.start();
                Thread.sleep(200);
                Main.engineFailed(new RuntimeException("task failed", new OutOfMemoryError("Java heap space")), "task failed");
            }
            case "callback": {
                Thread h = new Thread(() -> { synchronized (Main.class) { try { Thread.sleep(600_000); } catch (InterruptedException e) { } } }, "holder");
                h.setDaemon(true);
                h.start();
                Thread.sleep(200);
                Throwable err = new RuntimeException("task failed", new OutOfMemoryError("Java heap space"));
                Main.armOutOfMemoryHalt(err, "task failed");
                Main.event("engine_stopped", Main.kv("success", false, "message", "task failed"));
                Main.engineFailed(err, "task failed");
            }
        }
    }
}
'''
EXPECT = {'thread': 78, 'engine': 78, 'message': 78, 'other': 1, 'plain': 0, 'cycle': 1, 'blocked': 78, 'callback': 78}
NO_EVENT = {'blocked', 'callback'}


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / 'verdandi' / 'intake'
        src.mkdir(parents=True)
        (src / 'OomProbe.java').write_text(PROBE, encoding='utf-8')
        c = subprocess.run(['javac', '-cp', CP, '-d', d, str(src / 'OomProbe.java')], capture_output=True, text=True)
        if c.returncode:
            raise SystemExit(c.stderr)
        res = {}
        for case, want in EXPECT.items():
            t0 = time.monotonic()
            r = subprocess.run(['java', '-Xmx32m', '-cp', f'{d};{CP}', 'verdandi.intake.OomProbe', case],
                               capture_output=True, text=True, timeout=120)
            secs = round(time.monotonic() - t0, 1)
            (out / f'{case}.out').write_text(r.stdout, encoding='utf-8')
            (out / f'{case}.err').write_text(r.stderr, encoding='utf-8')
            ev = [json.loads(x) for x in r.stdout.splitlines() if x.startswith('{')]
            oom = [e for e in ev if e.get('type') == 'collector_out_of_memory']
            res[case] = {'exit': r.returncode, 'want': want, 'events': [e.get('type') for e in ev],
                         'where': oom[0].get('where') if oom else None, 'seconds': secs,
                         'ok': r.returncode == want and bool(oom) == (want == 78 and case not in NO_EVENT)
                         and (case != 'plain' or 'plain failure' in r.stderr)}
    res['pass'] = all(v['ok'] for v in res.values())
    (out / 'result.json').write_text(json.dumps(res, indent=1) + '\n', encoding='utf-8')
    print(json.dumps(res, indent=1))
    sys.exit(0 if res['pass'] else 1)


if __name__ == '__main__':
    main()
