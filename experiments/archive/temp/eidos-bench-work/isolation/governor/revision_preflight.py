import subprocess,time,pathlib,json,urllib.request
g=pathlib.Path(__file__).parent;name='eidos-revision-preflight-20261017'
def req(path,body=None):
 data=json.dumps(body).encode() if body is not None else None
 with urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:55450'+path,data=data,headers={'Content-Type':'application/json'}),timeout=2) as f:return json.load(f)
def healthy():
 for cohort in ['linux','windows']:
  a=[[time.time(),db,0,1,0] for db in ['db-a','db-b']] if cohort=='linux' else [[time.time(),p,1,0] for p in [55440,55441]]
  req('/telemetry',{'cohort':cohort,'samples':a,'errors':[]})
 for db in ['db-a','db-b']:req('/source_health',{'group':db,'wal_durable_ms':3,'maintenance':False})
limits={c+'/'+g:{'hard':25,'warn':15,'scheduled':40} for c in ['linux','windows'] for g in ['db-a','db-b']}
checks=[]
try:
 subprocess.check_output(['docker','run','-d','--name',name,'--cpuset-cpus','8','--cpus','.5','--memory','192m','-p','127.0.0.1:55450:8090','--tmpfs','/ctrl:rw,size=16m','--mount',f'type=bind,source={g/"revision"},target=/code,readonly','-e','EIDOS_RUN_ID=preflight','eidos-governor:20261017','/usr/bin/python3','/code/broker.py'])
 time.sleep(1)
 req('/configure',{'limits':limits,'enabled':True,'profile':'revised'})
 s=req('/state');assert s['mode']=='PAUSED' and 'source_health_stale' in s['reason'];checks.append('missing source health fails closed')
 healthy();req('/configure',{'limits':limits,'enabled':True,'profile':'revised'})
 assert req('/permit?group=db-a&lane=0')['allow'];s=req('/state');tok=s['groups']['db-a']['active']
 req('/complete',{'group':'db-a','run':'preflight','token':tok,'commit_ms':0});checks.append('healthy source admission and durable completion ACK')
 req('/source_health',{'group':'db-a','wal_durable_ms':8,'maintenance':False})
 assert not req('/permit?group=db-a&lane=0')['allow'];assert 'wal_durable>7ms' in req('/state')['reason'];checks.append('8ms WAL feedback pauses actual permit')
 healthy();req('/configure',{'limits':limits,'enabled':True,'profile':'revised'})
 req('/source_health',{'group':'db-a','wal_durable_ms':4,'maintenance':True})
 assert req('/state')['mode']=='DEGRADED';checks.append('maintenance with WAL pressure degrades')
 healthy();req('/configure',{'limits':limits,'enabled':True,'profile':'revised'});req('/drain',{})
 assert req('/state')['mode']=='PAUSED' and req('/state')['draining'];checks.append('actual lifecycle drain closes permits')
 healthy();req('/configure',{'limits':limits,'enabled':True,'profile':'old'})
 req('/source_health',{'group':'db-a','wal_durable_ms':8,'maintenance':True})
 assert req('/state')['mode']=='NORMAL';checks.append('legacy arm ignores new feedback')
 print(json.dumps(checks))
 (g/'revision-preflight.json').write_text(json.dumps({'checks':checks,'scope':'synthetic RPC inputs; no source workload or SLA claim'},indent=2))
finally:
 subprocess.run(['docker','logs',name],stdout=open(g/'revision-preflight.log','w'),stderr=subprocess.STDOUT)
 subprocess.run(['docker','rm','-f',name],stdout=subprocess.DEVNULL)


