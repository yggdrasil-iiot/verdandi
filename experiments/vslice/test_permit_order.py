"""permit_order on synthetic controller audits (format 1 and 2). python -m pytest experiments/vslice/test_permit_order.py
or python experiments/vslice/test_permit_order.py."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import vslice  # noqa: E402


def audit(rows, v2):
    f = Path(tempfile.mkdtemp()) / 'admission.jsonl'
    out = []
    for i, (t, typ, data) in enumerate(rows, 1):
        d = dict(data, v=2) if v2 else dict(data)
        out.append(json.dumps({'sequence': i, 'utc': int((T0 + t) * 1e9), 'type': 'SOURCE_PERMIT_' + typ, 'data': d}))
    f.write_text('\n'.join(out) + '\n')
    return f


T0 = 1794600000  # audit times are epoch nanoseconds; rows give seconds after T0
R, S = {'holder': 'reconciler', 'kind': 'reconcile'}, {'holder': 'intake', 'kind': 'snapshot'}


def contended(v2, end='RELEASED'):
    rows = [(0, 'GRANTED', S), (50, 'RELEASED', S), (51, 'GRANTED', R),           # initial sync, then the reconciler
            (100, 'DENIED', dict(S, reason='SOURCE_READ_BUSY')),
            (100.5, 'DENIED', dict(R, reason='SNAPSHOT_WAITING'))]
    if v2:
        rows.append((100.5, 'REVOKED', R))
    rows += [(101, 'GRANTED', S), (190, end, dict(S, **({'expired_utc': int((T0 + 189) * 1e9)} if end == 'EXPIRED' else {}))),
             (190.4, 'GRANTED', R)]
    return rows


def test_format1_unchanged():
    r = vslice.permit_order(audit(contended(False), False))
    assert r['audit_format'] == 1 and all(r['checks'].values()), r
    assert r['snapshots'][1] == {'wait_s': 1.0, 'held_s': 89.0, 'ended_by': 'released', 'passed_by': 0,
                                 'grants_while_held': 0, 'resumed_s': 0.4, 'snapshot_waiting': 1, 'priority': 'fired'}


def test_format2_release():
    r = vslice.permit_order(audit(contended(True), True), since=T0 + 99)
    assert r['audit_format'] == 2 and all(r['checks'].values()), r
    assert r['uncertain'] == []


def test_format2_lapsed_snapshot_ends_tenure_but_is_not_completed():
    # a snapshot whose lease lapsed: the reconciler grant after it is not "while held", but the snapshot did not
    # finish by a release
    r = vslice.permit_order(audit(contended(True, 'EXPIRED'), True), since=T0 + 99)
    s = r['snapshots'][1]
    assert s['ended_by'] == 'expired' and s['held_s'] == 88.0 and s['grants_while_held'] == 0, s
    assert not r['checks']['permit_last_snapshot_completed']
    assert r['checks']['permit_no_grant_while_held']


def test_format1_lapse_is_a_grant_while_held():
    # format 1 cannot see the lapse: the next grant counts while held (the misread format 2 removes)
    rows = [x for x in contended(False) if x[1] != 'RELEASED' or x[0] < 60]
    r = vslice.permit_order(audit(rows, False))
    assert not r['checks']['permit_no_grant_while_held']
    assert r['uncertain'] == ['permit_no_grant_while_held'], r['uncertain']


def test_since_needs_an_r3_snapshot():
    rows = contended(True)[:3]  # the initial sync only
    r = vslice.permit_order(audit(rows, True), since=T0 + 99)
    assert not r['checks']['permit_last_snapshot_completed']
    assert vslice.permit_order(audit(rows, True))['checks']['permit_last_snapshot_completed']


def test_ttl_from_audit():
    rows = [(t, typ, dict(d, lease_ms=5000) if typ == 'GRANTED' else d) for t, typ, d in contended(True)]
    rows[6] = (108, 'GRANTED', dict(S, lease_ms=5000))  # waited 8 s: within 10 + 2, beyond 5 + 2
    r = vslice.permit_order(audit(rows, True))
    assert r['ttl_s'] == 5 and not r['checks']['permit_snapshot_wait_bounded'], r


def test_request_utc():
    assert abs(vslice.request_utc('{"seq":1,"utc":1794615851068028300}\n') - 1794615851.068) < 1e-3
    assert vslice.request_utc('') is None and vslice.request_utc(None) is None


if __name__ == '__main__':
    for k, f in list(globals().items()):
        if k.startswith('test_'):
            f()
            print('ok', k)
