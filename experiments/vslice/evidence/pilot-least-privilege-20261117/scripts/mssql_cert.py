"""Rehearsal 8 (ledger I-37): the Agent status certificate after the account SQL of commit d248a89, run twice: its
private key in the database and in master, the function's signature, and the function as the capture account
(next to the server view it reads, which the account itself may not read). Read-only.
  python mssql_cert.py <repo>
"""
import subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(sys.argv[1]) / 'experiments' / 'vslice'))
import mes_env_mssql as m  # noqa: E402

out = ['# Agent status certificate after `python experiments/vslice/mes_env_mssql.py accounts` twice (commit d248a89)']
out.append('## database ' + m.DB + ': certificate, private key; signature of the function')
out.append(m.sql("""SET NOCOUNT ON;
SELECT name, pvt_key_encryption_type_desc FROM sys.certificates WHERE name = 'verdandi_agent_status_cert';
SELECT OBJECT_NAME(cp.major_id), c.name FROM sys.crypt_properties cp JOIN sys.certificates c ON c.thumbprint = cp.thumbprint
 WHERE cp.major_id = OBJECT_ID('dbo.verdandi_agent_running');""", db=m.DB))
out.append('## master: certificate, private key; certificate login and its permission')
out.append(m.sql("""SET NOCOUNT ON;
SELECT name, pvt_key_encryption_type_desc FROM sys.certificates WHERE name = 'verdandi_agent_status_cert';
SELECT p.name, sp.permission_name FROM sys.server_principals p JOIN sys.server_permissions sp ON sp.grantee_principal_id = p.principal_id
 WHERE p.name = 'verdandi_agent_status_login';""", db='master'))
cmd = list(m.SQLCMD)
cmd[cmd.index('-U') + 1] = 'verdandi_capture'
cmd[cmd.index('-P') + 1] = m.PW
r = subprocess.run(['docker', 'exec', '-i', m.NAME, *cmd, '-d', m.DB],
                   input="SET NOCOUNT ON; SELECT 'function', dbo.verdandi_agent_running(); SELECT 'direct', count(*) FROM sys.dm_server_services;",
                   capture_output=True, text=True)
out.append('## as verdandi_capture: the function, then sys.dm_server_services directly')
out.append((r.stdout.strip() + '\n' + r.stderr.strip()).replace(m.PW, '<lab-fixture>'))
Path(__file__).with_name('mssql-cert.txt').write_text('\n'.join(out) + '\n', encoding='utf-8')
print('\n'.join(out))
