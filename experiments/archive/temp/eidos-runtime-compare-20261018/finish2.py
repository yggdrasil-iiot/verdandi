import subprocess,sys
from pathlib import Path
R=Path(__file__).parent
for script,arg in [('bench.py','nogc'),('recovery.py',None),('clock-runs.py',None),('analyse.py',None)]:
 with (R/((arg if arg else script)+'.log')).open('w') as out:result=subprocess.run([sys.executable,str(R/script)]+([arg] if arg else []),stdout=out,stderr=subprocess.STDOUT)
 print(script,arg,result.returncode,flush=True)
 if result.returncode:raise SystemExit(result.returncode)
