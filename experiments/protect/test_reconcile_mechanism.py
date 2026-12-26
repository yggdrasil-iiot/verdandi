"""Unit tests for the post-hoc reconciler panel (analyze_reconcile_mechanism.py).

  python -m pytest experiments/protect/test_reconcile_mechanism.py -q
"""
import json

import analyze_reconcile_mechanism as m

MS = 1_000_000


def test_classify_during_after_other():
    chunks = [(100 * MS, 130 * MS), (400 * MS, 420 * MS)]
    ws = [(90 * MS, 1), (100 * MS, 2), (130 * MS, 3), (131 * MS, 4), (330 * MS, 5), (331 * MS, 6), (410 * MS, 7)]
    during, after, other = m.classify(ws, chunks)
    assert during == [2, 3, 7]  # both ends of a read count as during
    assert after == [4, 5]  # up to 200 ms after the read's end
    assert other == [1, 6]


def test_duty_clips_to_window():
    chunks = [(-50, 50), (200, 300), (950, 1100)]
    assert m.duty(chunks, 0, 1000) == (50 + 100 + 50) / 1000


def test_chunk_intervals_from_log(tmp_path):
    ev = [{'type': 'reconcile_chunk', 'utc': 5_000 * MS, 'read_ms': 30},
          {'type': 'reconcile_pass', 'utc': 6_000 * MS},
          {'type': 'reconcile_chunk', 'utc': 2_000 * MS, 'read_ms': 10}]
    (tmp_path / 'reconciler.log').write_text('starting\n' + '\n'.join(map(json.dumps, ev)) + '\n{broken\n')
    assert m.chunk_intervals(str(tmp_path), 1_000 * MS) == [(990 * MS, 1_000 * MS), (3_970 * MS, 4_000 * MS)]


def test_paired_differences():
    pu = {f'R{i:02}': {'C1': {'x': {'v': 1.0}}, 'C2DR': {'x': {'v': 1.0 + i}}} for i in range(6)}
    r = m.paired(pu, 'C1', 'x.v', 'C2DR', 'x.v')
    assert r['n'] == 6 and r['min'] == 0 and r['max'] == 5 and r['hl'] == 2.5
