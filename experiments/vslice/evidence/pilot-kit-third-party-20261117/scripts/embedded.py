"""Record the license files embedded in the Oracle JDBC family and MySQL Connector/J jars (name, size, SHA-256, title line).
Usage: python embedded.py <kit-dir>"""
import hashlib, os, sys, zipfile
lib = os.path.join(sys.argv[1], 'collector', 'lib')
for jar, entry in [('ojdbc11-23.26.1.0.0.jar', 'META-INF/license.txt'), ('orai18n-23.26.1.0.0.jar', 'META-INF/license.txt'),
                   ('xdb-23.26.1.0.0.jar', 'META-INF/license.txt'), ('xmlparserv2-23.26.1.0.0.jar', 'META-INF/license.txt'),
                   ('mysql-connector-j-26.10.0.jar', 'LICENSE')]:
    b = zipfile.ZipFile(os.path.join(lib, jar)).read(entry)
    t = b.decode('utf-8', 'replace')
    title = next(l.strip() for l in t.splitlines()[1:] if 'Terms and Conditions' in l or 'MySQL Connector/J' in l)
    print(f'{jar}\t{entry}\t{len(b)}\t{hashlib.sha256(b).hexdigest()}\t{title}')
