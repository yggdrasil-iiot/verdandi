"""Classify the `DIFF supervised` lines of a props-compat.py output (the intakeConfig copy, read by Java, not naming
the trust store the preflight checked): `absent` (the copy has no ssl_truststore key, which the collectors read as no
trust store), `empty` (an empty value where the original names one) or `other-value` (a non-empty trust store other
than the checked one).

python experiments/vslice/evidence/preflight-collector-build-20261116/scripts/classify-supervised.py OUTPUT
"""
import ast
import re
import sys

counts = {'absent': 0, 'empty': 0, 'other-value': 0}
with open(sys.argv[1], encoding='utf-8') as f:
    for line in f:
        m = re.match(r'DIFF supervised (\S+): java=(.*) trust store expected=(.*)$', line.rstrip('\n'))
        if not m:
            continue
        got = re.search(r'(?:^|;)ssl_truststore=([^;]*);', m.group(2))
        want = ast.literal_eval(m.group(3))
        counts['absent' if not got else 'empty' if got.group(1) == '' else 'other-value'] += 1
        assert not got or got.group(1) != want, line
print(f'{sum(counts.values())} DIFF supervised lines: ' + ', '.join(f'{k} {v}' for k, v in counts.items()))
