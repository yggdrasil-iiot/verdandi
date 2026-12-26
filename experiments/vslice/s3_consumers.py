"""S3 gate of the vertical slice: consumers (docs/VERTICAL-SLICE-PG-INTAKE-DESIGN-20261028.md §3.4, §5).

  python s3_consumers.py <out-dir> --bin-dir <dir> [--writer-seconds 60]

1. Builds a retained sink on the MES source (initial sync, writer, catch-up) and cuts one point-in-time copy,
   checked against the source.
2. Starts the controller (Admission, Governor, task service) with healthy synthetic metrics; the Governor's
   own capture metrics come in S4.
3. Submits the three consumers of consumers.json (yield, defect_pareto, lot_trace) over that copy; each must
   succeed, publish once, and equal the result computed in Python from the copy's files.
4. Resubmits each with the same ID and spec (must answer IDEMPOTENT and start no attempt) and once with the
   same ID and a changed SQL (must be refused with ID_CONFLICT).
"""
import argparse, json, sys, time
from pathlib import Path

import vslice
from vslice import Slice, Controller, CONSUMERS


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--writer-seconds', type=int, default=60)
    a = ap.parse_args()
    s = Slice(a.out, a.bin_dir, 'vs_s3')
    s.reset()
    s.note('source_before', counts=s.source_counts())
    ctl = None
    tasks = {}
    try:
        s.start()
        s.note('initial_sync_done', seconds=s.wait_started())
        s.note('writer_done', writer=s.writer_result(s.writer(a.writer_seconds)))
        v, sec = s.catch_up()
        s.note('caught_up', seconds=sec, verify=v)
        snap = s.cut()
        snap['verify'] = s.verify_cut(snap['manifest'], True)
        s.note('cut', **snap)
        if not snap['verify']['equal']:
            raise RuntimeError('snapshot does not match the source')

        ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics())
        s.note('controller_ready', **ctl.ready)
        ctl.wait_mode('NORMAL')
        for c in CONSUMERS['consumers']:
            tid = f"{c['name']}-{snap['id']}"
            work = vslice.consumer_work(c, snap['manifest'], s.out / 'control' / tid)
            code, body, retried = ctl.submit_admitted(tid, work)
            tasks[tid] = {'consumer': c, 'work': work, 'submit': [code, body], 'retried': retried}
            s.note('submitted', id=tid, status=code, decision=body, retried=retried)
        for tid, t in tasks.items():
            st, sec = ctl.wait_task(tid)
            t['state'], t['seconds'] = st, sec
            out = st.get('output') or {}
            got = vslice.read_csv(out['Path']) if out else None
            want = vslice.expected(t['consumer'], snap['manifest'])
            t['equal'] = got == want
            t['rows'] = len(want)
            s.note('finished', id=tid, state=st['state'], attempt=st['attempt'], seconds=sec, output=out,
                   rows=len(want), equal_to_python=t['equal'])

        # Resubmission: same ID and spec is idempotent; a changed spec under the same ID is refused.
        for tid, t in tasks.items():
            before = len(ctl.events('task_attempt_started', tid))
            code, body = ctl.submit(tid, t['work'])
            time.sleep(1)
            t['resubmit'] = {'status': code, 'decision': body, 'attempts_started': len(ctl.events('task_attempt_started', tid)) - before}
            changed = dict(t['work'], SQL=t['work']['SQL'] + ' LIMIT 1')
            code, body = ctl.submit(tid, changed)
            t['conflict'] = {'status': code, 'body': body}
            s.note('resubmitted', id=tid, idempotent=t['resubmit'], conflict=t['conflict'])
        pubs = vslice.publications(s.out / 'control')
        s.note('publications', rows=pubs)
    finally:
        if ctl:
            ctl.close()
        s.close()

    published = {p[0]: p for p in pubs}
    res = {'snapshot': snap['id'], 'snapshot_rows': snap['verify']['rows'], 'consumers': {}}
    ok = True
    for tid, t in tasks.items():
        r = {
            'admitted': t['submit'][0] == 200 and t['submit'][1].get('outcome') == 'ADMITTED',
            'succeeded': t['state']['state'] == 'SUCCEEDED',
            'equal_to_python': t['equal'], 'rows': t['rows'], 'seconds': t['seconds'], 'attempts': t['state']['attempt'],
            'temporary_rejections': t['retried'],
            'published_once': tid in published and Path(published[tid][1]).exists() and published[tid][2] == t['state']['output']['SHA'],
            'resubmit_idempotent': t['resubmit']['status'] == 200 and t['resubmit']['decision'].get('reason') == 'IDEMPOTENT'
                                   and t['resubmit']['attempts_started'] == 0,
            'changed_spec_refused': t['conflict']['status'] == 409 and 'ID_CONFLICT' in t['conflict']['body'],
        }
        r['pass'] = all(v for k, v in r.items() if k not in ('rows', 'seconds', 'attempts', 'temporary_rejections'))
        ok = ok and r['pass']
        res['consumers'][t['consumer']['name']] = r
    res['publications'] = len(pubs)
    res['pass'] = ok and len(pubs) == len(tasks)
    (s.out / 'result.json').write_text(json.dumps(res, indent=1))
    s.note('result', **res)
    sys.exit(0 if res['pass'] else 1)


if __name__ == '__main__':
    main()
