import subprocess,sys,time,pathlib
root=pathlib.Path(__file__).parent;r=root/'runs'/sys.argv[1];seen=set();children=[]
try:
 while True:
  active=subprocess.check_output(['docker','ps','--filter','name=eidos-gov-'+sys.argv[1],'--format','{{.Names}}'],text=True).splitlines()
  for n in active:
   if n in seen or not n.endswith('-compute'):continue
   seen.add(n);f=open(r/(n+'-io.jsonl'),'w')
   p=subprocess.Popen(['docker','exec',n,'/usr/bin/python3','/code/io_probe.py',n],stdout=f,stderr=subprocess.DEVNULL);children.append((p,f))
  time.sleep(1)
finally:
 for p,f in children:p.terminate();f.close()

