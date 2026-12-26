import os,sys,time,json,subprocess,threading,traceback,psutil
from pathlib import Path
S=Path(r'D:\Eidos-Control-20261019\src');old=Path(r'D:\Eidos-Control-20261019\profile-final-low-guard-v5');pid=json.loads((old/'campaign.json').read_text())['observer_pid']
while psutil.pid_exists(pid):time.sleep(1)
prior=json.loads((old/'campaign.json').read_text());assert len(prior['phases'])==10 and 'failure' not in prior,prior.get('failure')
time.sleep(3)
t=(S/'guard_campaign.py').read_text(encoding='utf-8-sig').split('linux=windows=None;since=')[0]
t=t.replace("os.environ['VERDANDI_RUN_TAG']='guard-v5'","os.environ['VERDANDI_RUN_TAG']='guard-v5-direct'")
t=t.replace("if mode!='none' and not all(all(x.values()) for x in gate(pre).values()):","if False:")
t=t.replace("if ver=='v5' and mode!='none':","if False:")
exec(compile(t,str(S/'guard_campaign.py'),'exec'),globals())
REPORT['protocol']='Same v5 binary, observer and workload. Actual fixed DAG uses Go per-worker Admission (bounded retry420s); no observer-side preflight gate. All rejections and deadline failures retained.'
linux=windows=None;since=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())
try:
 linux=Stream(['docker','run','--rm','--name','eidos-candidate-load-20261019','--network','eidos-mp-20261018','--cpuset-cpus','6,7','--cpus','1','--memory','256m','--mount',f'type=bind,source={R},target=/code,readonly','verdandi-governor:20261017','/usr/bin/python3','/code/ops.py'],'linux-ops')
 windows=Stream([sys.executable,str(R/'host_probe.py')],'windows-ops');threading.Thread(target=control,daemon=True).start();threading.Thread(target=telemetry,daemon=True).start();threading.Thread(target=attribution,daemon=True).start();time.sleep(10)
 a=time.time();vm=float(subprocess.check_output(['docker','exec','eidos-candidate-load-20261019','/usr/bin/python3','-c','import time;print(time.time())']));b=time.time();VMOFFSET=vm-(a+b)/2;REPORT['clock']={'offset':VMOFFSET,'uncertainty':(b-a)/2}
 plan=[('zero-before','v5','none'),('direct-v5-1','v5','full'),('direct-v5-2','v5','full'),('direct-v5-3','v5','full'),('zero-after','v5','none')]
 (O/'protocol.json').write_text(json.dumps({'plan':plan,'same_binary_as_guard':REPORT['binaries']['v5'],'limits':LIMITS,'rows':6000,'dag_inputs_each':600000,'rounds':1,'compactions':1,'cpu_rate':1000,'memory_mib':1024,'minimum_seconds':93,'tail_seconds':30,'deadline_seconds':420,'go_admission_only':True},indent=2),encoding='utf-8')
 for name,ver,mode in plan:phase(name,ver,mode)
 qualified=[x for x in REPORT['phases'] if x['name'].startswith('direct-v5-')]
 if len(qualified)==3 and all(x['completed'] and all(x[k]['pass'] for k in ['first93','active','full','tail']) for x in qualified):phase('direct-v5-fault','v5','full',fault=True)
except BaseException as e:REPORT['failure']={'type':type(e).__name__,'message':str(e),'trace':traceback.format_exc()};print(traceback.format_exc(),flush=True)
finally:
 STOP.set()
 if windows:windows.p.kill();windows.p.wait(10)
 if linux:subprocess.run(['docker','stop','eidos-candidate-load-20261019'],stdout=subprocess.DEVNULL);linux.p.wait(20)
 for i,n in enumerate(['eidos-mp-a-20261018','eidos-mp-b-20261018']):
  p=subprocess.run(['docker','logs','--since',since,n],capture_output=True,text=True,encoding='utf-8');(O/f'source-{i}-sql.log').write_text(p.stdout+p.stderr,encoding='utf-8')
 (O/'campaign.json').write_text(json.dumps(REPORT,indent=2),encoding='utf-8');print('DIRECT CAMPAIGN COMPLETE',flush=True)
