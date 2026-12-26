"""Oracle collector TLS check (step 4 of docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md §2): verdandi.intake.OracleMain
connects to the source only over TCPS with the listener's certificate checked, and does not fall back to plain TCP.
Unregistered.

  python m2_oracle_tls.py <out-dir> --state <dbz-state dir of a finished m2_oracle_collector.py run>

Needs mes_env_oracle.py tls (TCPS listener, relay 127.0.0.1:58241, trust store) and the sink slot oraclemes_m2 of that
run, so a start streams from its offsets (capture_started) instead of taking a new snapshot. Cases, each a fresh
collector process with its own copy of the state:
  no_truststore   ssl_mode unset (verify_identity) and no ssl_truststore: refused before any connection (exit 2)
  plain_port      ssl_mode unset, DSN to the plain TCP listener (127.0.0.1:58240): no start
  name_mismatch   verify_identity, DSN host 127.0.0.1 (the certificate names localhost): no start
  other_ca        verify_identity, a trust store holding another self-signed certificate: no start
  verify_ca       verify_ca, DSN host 127.0.0.1: starts (the name is not checked, the certificate is)
  verify_identity verify_identity, DSN host localhost: starts
  disabled        ssl_mode=disabled, plain listener: starts (the explicit choice for a local container)
Around each case the listener's log (alert/log.xml) is read: the collector's new connections (PROGRAM=OracleMain)
by protocol.
"""
import argparse, json, os, re, shutil, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'cdc'))
import cdc_matrix as cm  # noqa: E402
import preflight  # noqa: E402
import mes_env_oracle as env  # noqa: E402
from engine_oraclemes import CAPTURE, PW, PORT, TLS_PORT  # noqa: E402

SLOT = 'oraclemes_m2'
BASE = (cm.INTAKE / 'mes-oracle.properties').read_text(encoding='utf-8')
USER = CAPTURE.lower().replace('#', '%23')


def dsn(host, port):
    return f'oracle://{USER}:{PW}@{host}:{port}/FREE?pdb=FREEPDB1'


def config(out, name, **kv):
    """mes-oracle.properties without its ssl_* keys (an empty ssl_truststore: no trust store), then kv. The logical
    lines of the ssl_* keys are removed and the copy is read back (preflight.collector_config)."""
    drop = {k: None for k in preflight.java_properties(BASE) if k.startswith('ssl_')}
    return preflight.collector_config(cm.INTAKE / 'mes-oracle.properties', out / f'{name}.properties',
                                      **{**drop, 'ssl_truststore': '', **kv})


def listener_log():
    return subprocess.run(['docker', 'exec', env.NAME, 'bash', '-c', 'cat /opt/oracle/diag/tnslsnr/*/listener/alert/log.xml'],
                          capture_output=True, text=True, errors='replace').stdout.splitlines()


def establish(lines):
    est = [l for l in lines if 'PROGRAM=OracleMain' in l and '* establish *' in l]
    return {'tcps': sum('(PROTOCOL=tcps)' in l for l in est), 'tcp': sum('(PROTOCOL=tcp)' in l for l in est)}


def run(out, name, cfg, source, state, wait=90):
    n0 = len(listener_log())
    st = out / f'state-{name}'
    shutil.copytree(state, st)
    env_ = dict(os.environ, VERDANDI_INTAKE_CONFIG=str(cfg), VERDANDI_DBZ_STATE=str(st))
    t = cm.INTAKE / 'target'
    log, err = (out / f'{name}.jsonl').open('w'), (out / f'{name}.err').open('w')
    p = subprocess.Popen([cm.java_exe(), '-cp', f'{t / "classes"};{t / "lib" / "*"}', 'verdandi.intake.OracleMain', source,
                          cm.sink_dsn(type('E', (), {'sink_db': 'verdandivs_oracle'})), SLOT, '0'],
                         stdout=log, stderr=err, env=env_)
    t0, started = time.time(), False
    while time.time() - t0 < wait and p.poll() is None:
        time.sleep(1)
        if '"capture_started"' in (out / f'{name}.jsonl').read_text():
            started = True
            break
    if p.poll() is None:
        p.kill()
        p.wait()
    log.close(), err.close()
    e = (out / f'{name}.err').read_text(errors='replace')
    reason = next((l.strip() for l in e.splitlines() if re.search(r'ORA-\d+|SSLHandshake|PKIX|needs ssl_truststore|'
                                                                     r'ssl_server_dn|DN|IO Error|refused', l)), '')
    time.sleep(1)
    return {'started': started, 'exit': p.returncode, 'seconds': round(time.time() - t0, 1), 'reason': reason[:300],
            'listener_establish': establish(listener_log()[n0:])}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--state', required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    ts = env.TRUSTSTORE.as_posix()  # forward slashes: a properties file reads a backslash as an escape
    other = out / 'other-truststore.p12'
    if not other.exists():
        keytool = shutil.which('keytool') or 'keytool'
        subprocess.run([keytool, '-genkeypair', '-alias', 'other', '-dname', 'CN=localhost', '-keyalg', 'RSA', '-keysize',
                        '2048', '-validity', '30', '-keystore', str(other), '-storetype', 'PKCS12', '-storepass', PW],
                       check=True, capture_output=True)
    trust = {'ssl_truststore': ts, 'ssl_truststore_password': PW}
    cases = {
        'no_truststore': (config(out, 'no_truststore'), dsn('localhost', TLS_PORT)),
        'plain_port': (config(out, 'plain_port', **trust), dsn('127.0.0.1', PORT)),
        'name_mismatch': (config(out, 'name_mismatch', ssl_mode='verify_identity', **trust), dsn('127.0.0.1', TLS_PORT)),
        'other_ca': (config(out, 'other_ca', ssl_mode='verify_identity', ssl_truststore=other.as_posix(),
                            ssl_truststore_password=PW), dsn('localhost', TLS_PORT)),
        'verify_ca': (config(out, 'verify_ca', ssl_mode='verify_ca', **trust), dsn('127.0.0.1', TLS_PORT)),
        'verify_identity': (config(out, 'verify_identity', ssl_mode='verify_identity', **trust), dsn('localhost', TLS_PORT)),
        'disabled': (config(out, 'disabled', ssl_mode='disabled'), dsn('127.0.0.1', PORT)),
    }
    res = {}
    for name, (cfg, source) in cases.items():
        res[name] = run(out, name, cfg, source, a.state)
        print(name, json.dumps(res[name]), flush=True)
    res['checks'] = {
        'default_needs_truststore': res['no_truststore']['exit'] == 2 and not res['no_truststore']['started'],
        'no_plain_fallback': not res['plain_port']['started'],
        'name_checked': not res['name_mismatch']['started'],
        'certificate_checked': not res['other_ca']['started'],
        'verify_ca_starts': res['verify_ca']['started'],
        'verify_identity_starts': res['verify_identity']['started'],
        'disabled_starts': res['disabled']['started'],
        # a TLS case never opens a plain TCP session; only the explicit disabled case does
        'tls_cases_no_tcp': all(res[k]['listener_establish']['tcp'] == 0 for k in cases if k != 'disabled'),
        'verify_identity_tcps': res['verify_identity']['listener_establish']['tcps'] > 0,
    }
    res['pass'] = all(res['checks'].values())
    (out / 'result.json').write_text(json.dumps(res, indent=1))
    print(json.dumps(res['checks']), res['pass'])


if __name__ == '__main__':
    main()
