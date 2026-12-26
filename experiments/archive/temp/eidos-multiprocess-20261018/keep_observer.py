import psutil,subprocess,time
from pathlib import Path
root=Path(__file__).parent;old=[]
for p in psutil.process_iter(['name','cmdline']):
 try:
  c=p.info['cmdline'] or []
  if p.info['name'].lower()=='python.exe' and len(c)>1 and c[1]==str(root/'host_background.py'):old.append(p)
 except (psutil.Error,AttributeError):pass
for p in old:
 try:p.wait(5400)
 except psutil.Error:pass
subprocess.run([r'<home>\miniconda3\python.exe',str(root/'host_background.py')],creationflags=subprocess.CREATE_NO_WINDOW)
