import subprocess,sys
from pathlib import Path
R=Path(__file__).parent
for script,arg in [('bench.py','off'),('bench.py','nogc'),('recovery.py',None),('analyse.py',None)]:
 cmd=[sys.executable,str(R/script)]+([arg] if arg else [])
 result=subprocess.run(cmd,stdout=(R/(('off' if arg=='off' else 'nogc' if arg=='nogc' else script)+'.log')).open('w'),stderr=subprocess.STDOUT)
 print(script,arg,result.returncode,flush=True)
 if result.returncode:raise SystemExit(result.returncode)
