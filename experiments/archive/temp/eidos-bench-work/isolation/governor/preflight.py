import pathlib,subprocess,json,time,urllib.request,urllib.error
root=pathlib.Path(__file__).parent;name='eidos-gov-preflight';volume='eidos-gov-preflight-control'
def call(a):return subprocess.check_output(a,text=True).strip()
call(['docker','volume','create',volume]);log=open(root/'preflight-broker.log','w')
p=subprocess.Popen(['docker','run','--name',name,'--network','eidos-isolation-20261017','--cpuset-cpus','8','--cpus','.5','--memory','192m','-p','127.0.0.1:55449:8090','--mount',f'type=volume,source={volume},target=/ctrl','--mount',f'type=bind,source={root},target=/code,readonly','-e','EIDOS_RUN_ID=preflight','eidos-governor:20261017','/usr/bin/python3','/code/broker.py'],stdout=log,stderr=subprocess.STDOUT)
def req(path,data=None):
 body=json.dumps(data).encode() if data is not None else None
 try:
  with urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:55449'+path,data=body,headers={'Content-Type':'application/json'}),timeout=1) as r:return r.status,json.load(r)
 except urllib.error.HTTPError as e:return e.code,json.load(e)
try:
 for _ in range(100):
  try:req('/state');break
  except OSError:time.sleep(.1)
 else:raise RuntimeError('broker startup')
 results={}
 results['disarmed_denies']=not req('/permit?group=db-a&lane=0')[1]['allow']
 lim={f'{c}/{g}':{'hard':20,'warn':10} for c in ['linux','windows'] for g in ['db-a','db-b']}
 req('/configure',{'limits':lim,'enabled':False})
 a=req('/permit?group=db-a&lane=0')[1];assert a['allow']
 results['single_slot']=not req('/permit?group=db-a&lane=0')[1]['allow']
 results['wrong_token_fenced']=req('/complete',{'run':'preflight','group':'db-a','token':'wrong','error':False})[0]==409
 b={'run':'preflight','group':'db-a','token':a['token'],'error':False,'commit_ms':1}
 results['release']=req('/complete',b)[0]==200;results['duplicate_release']=req('/complete',b)[1].get('duplicate') is True
 req('/configure',{'limits':lim,'enabled':True})
 results['stale_denies']=not req('/permit?group=db-a&lane=0')[1]['allow']
 # A server-unknown completion deliberately keeps its source slot closed.
 req('/configure',{'limits':lim,'enabled':False});time.sleep(.21);a=req('/permit?group=db-b&lane=0')[1]
 req('/complete',{'run':'preflight','group':'db-b','token':a['token'],'error':True})
 results['unconfirmed_slot_kept']=not req('/permit?group=db-b&lane=0')[1]['allow']
 assert all(results.values()),results
 (root/'preflight.json').write_text(json.dumps(results,indent=2));print(json.dumps(results))
finally:
 subprocess.run(['docker','rm','-f',name],stdout=subprocess.DEVNULL);p.wait(timeout=20);log.close()

