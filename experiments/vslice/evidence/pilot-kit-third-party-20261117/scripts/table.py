"""Turn inventory.json into inventory.tsv with SPDX-style license ids, and print counts per license family.

Usage: python table.py <inventory.json> <out.tsv>
The mapping below only renames the declared license names; it does not judge which option of a dual license applies.
"""
import json, sys, collections

inv, out = sys.argv[1:3]
d = json.load(open(inv, encoding='utf-8'))

JAR = [  # substring of the declared name (lower case) -> id
    ('universal foss', 'GPL-2.0-only WITH Universal-FOSS-exception-1.0'),
    ('free use terms', 'Oracle-FUTC'),
    ('gpl2 w/ cpe', 'GPL-2.0-with-classpath-exception'), ('cddl/gplv2+ce', 'CDDL-1.1 OR GPL-2.0-with-classpath-exception'),
    ('gpl-2.0-with-classpath', 'GPL-2.0-with-classpath-exception'), ('with classpath exception', 'GPL-2.0-with-classpath-exception'),
    ('cddl+gpl', 'CDDL-1.1 OR GPL-2.0-with-classpath-exception'), ('cddl v1.1 and gpl v2', 'CDDL-1.1 OR GPL-2.0-with-classpath-exception'),
    ('cddl) version 1.0', 'CDDL-1.0'), ('cddl 1.1', 'CDDL-1.1'),
    ('lgpl 2.1', 'LGPL-2.1'), ('mpl 1.1', 'MPL-1.1'),
    ('epl 2.0', 'EPL-2.0'), ('epl-2.0', 'EPL-2.0'),
    ('edl 1.0', 'BSD-3-Clause (EDL-1.0)'), ('eclipse distribution license', 'BSD-3-Clause (EDL-1.0)'),
    ('mit-0', 'MIT-0'), ('mit', 'MIT'), ('jquery', 'MIT'),
    ('bsd-2-clause', 'BSD-2-Clause'), ('bsd 2-clause', 'BSD-2-Clause'),
    ('bsd-3-clause', 'BSD-3-Clause'), ('modified bsd', 'BSD-3-Clause'), ('the bsd license', 'BSD-3-Clause'),
    ('public domain', 'Public-Domain'), ('w3c', 'W3C'),
    ('apache', 'Apache-2.0'),
]


def norm(name, url=None):
    n = (name or '').lower()
    u = (url or '').lower()
    if 'copyright-documents' in u:  # W3C document license, not the W3C software license
        return 'LicenseRef-W3C-Document-19990405'
    if 'publicdomain/zero' in u:
        return 'CC0-1.0'
    for k, v in JAR:
        if k in n:
            return v
    return 'UNMAPPED:' + (name or '')


def go_id(heads):
    t = ' '.join(' '.join(v) for k, v in heads.items() if not k.startswith('NOTICE')).lower()
    if 'mozilla public license version 2.0' in t: return 'MPL-2.0'
    if 'apache license' in t: return 'Apache-2.0'
    if 'mit license' in t or 'permission is hereby granted' in t: return 'MIT'
    if 'redistribution and use in source and binary forms' in t or 'all rights reserved' in t: return 'BSD (see text)'
    return 'UNMAPPED'


rows = []
fam = collections.Counter()
for j in d['jars']:
    ids = sorted({norm(l['name'], l.get('url')) for l in j['pom_licenses']})
    lid = ' / '.join(ids)
    fam[lid] += 1
    rows.append(['jar', j['file'], j['gav'] or '', lid, '; '.join(str(l['name']) for l in j['pom_licenses']),
                 str(len(j['license_files'])), ' '.join(j['license_files'][:4])])
for g in d['go']:
    lid = go_id(g['license_heads'])
    fam['go:' + lid] += 1
    rows.append(['go', ','.join('bin/' + e for e in g['in']), g['module'] + '@' + g['version'], lid,
                 ' | '.join(v[0] for v in g['license_heads'].values() if v), '0', ' '.join(g['license_heads'])])
rows.append(['native', 'bin/duckdb.exe', 'DuckDB v1.5.6 (Variegata) 069cc9f9b5', 'MIT', 'upstream LICENSE (Stichting DuckDB Foundation)', '0', ''])
rows.append(['native', 'bin/sqlite3.dll', 'SQLite 3.53.1', 'Public-Domain', 'sqlite.org/copyright', '0', ''])
with open(out, 'w', encoding='utf-8', newline='\n') as f:
    f.write('\t'.join(['kind', 'kit_file', 'component', 'license_id', 'declared', 'license_files_in_jar', 'examples']) + '\n')
    for r in rows:
        f.write('\t'.join(r) + '\n')
for k, v in sorted(fam.items(), key=lambda x: (-x[1], x[0])):
    print(v, k)
print('jars', len(d['jars']), 'go modules', len(d['go']), 'jars without license file', sum(1 for j in d['jars'] if not j['license_files']))
