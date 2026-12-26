import os,sys,time,json,sqlite3,hashlib,subprocess,ctypes,statistics,threading
from pathlib import Path
import psutil
from winjob import Child,k,EXT,W,IO,CPU
R=Path(__file__).parent;D=Path(r'D:\Eidos-Admission-20261019\cause');N=600000
k.QueryInformationJobObject.argtypes=[W.HANDLE,ctypes.c_int,ctypes.c_void_p,W.DWORD,ctypes.c_void_p]
class ACCOUNT(ctypes.Structure):
 _fields_=[(n,ctypes.c_longlong) for n in ['user','kernel','pu','pk']]+[(n,W.DWORD) for n in ['faults','total','active','terminated']]
class ACCIO(ctypes.Structure):_fields_=[('account',ACCOUNT),('io',IO)]
def acct(c):
 a=ACCIO();x=EXT();assert k.QueryInformationJobObject(c.job,8,ctypes.byref(a),ctypes.sizeof(a),None);assert k.QueryInformationJobObject(c.job,9,ctypes.byref(x),ctypes.sizeof(x),None)
 return dict(cpu_s=(a.account.user+a.account.kernel)/1e7,peak_commit_mib=x.peakjob/2**20,total_processes=a.account.total,active=a.account.active,logical_read_bytes=a.io.rb,logical_write_bytes=a.io.wb)
def pad(i):return f'{i:012d}'*8
def fixture():
 src=D/'source';raw=D/'raw';src.mkdir(exist_ok=True);raw.mkdir(exist_ok=True)
 with (src/'A.csv').open('w',newline='') as f:
  for i in range(1,N+1):f.write(f'{i},{i%10000},{pad(i)}\n')
 for name,delta in [('B',1),('C',2)]:
  db=sqlite3.connect(src/(name+'.sqlite'));db.execute('CREATE TABLE records(id INTEGER PRIMARY KEY,v INTEGER NOT NULL,pad TEXT NOT NULL)')
  for lo in range(1,N+1,20000):db.executemany('INSERT INTO records VALUES(?,?,?)',((i,i%10000+delta,pad(i)) for i in range(lo,min(lo+20000,N+1))))
  db.commit();db.close()
 result=subprocess.run([str(R/'eidos-fanout.exe'),'capture',str(raw),str(src)],capture_output=True,text=True)
 (D/'capture-stdout.jsonl').write_text(result.stdout);(D/'capture-stderr.txt').write_text(result.stderr);assert result.returncode==0,result.stderr
 # Make every original source unavailable during all transform and fault trials.
 for name in ['A.csv','B.sqlite','C.sqlite']:(src/name).rename(src/(name+'.offline'))
 print('capture complete; original sources offline',flush=True)
def validate(path):
 objs=json.loads((path/'outputs.json').read_text());ans={}
 for name in ['A','B','C','AB','BC','A1','A2','M']:
  seen=bytearray(N+1);n=0;total=0;h=hashlib.sha256()
  with open(objs[name]['Path'],'rb') as f:
   for line in f:
    h.update(line);a,b,p=line.rstrip(b'\r\n').split(b',');i=int(a);v=int(b);x=i%10000
    expected={'A':x,'B':x+1,'C':x+2,'AB':2*x+1,'BC':3*x+4,'A1':7*x,'A2':x*x,'M':9*x+7}[name]
    assert 1<=i<=N and seen[i]==0 and v==expected and p.decode()==pad(i),(name,i,v,expected)
    seen[i]=1;n+=1;total+=v
  assert n==N and sum(seen)==N and h.hexdigest()==objs[name]['SHA']
  ans[name]={'rows':n,'sum_v':total,'sha_verified':True,'each_key_once':True}
 db=sqlite3.connect(path/'catalog.sqlite');assert db.execute('SELECT count(*) FROM published').fetchone()[0]==5;db.close()
 return ans
def snapshot():
 rows=[]
 for p in psutil.process_iter(['pid','name','cpu_times','memory_info']):
  try:
   x=p.info;t=x.pop('cpu_times');m=x.pop('memory_info');x['cpu_s']=t.user+t.system;x['rss']=m.rss;rows.append(x)
  except psutil.Error:pass
 return rows
def trial(mode,rep,fault=''):
 path=D/f'{rep}-{mode}-{fault or "normal"}';path.mkdir();env=os.environ.copy();env.update(GOMAXPROCS='2',GOMEMLIMIT='128MiB')
 audit=(D/'raw'/'source-audit.json').read_bytes();t=time.monotonic();c=Child([str(R/'eidos-fanout.exe'),'run',str(path),str(D/'raw'),mode,fault],env,True,1024,1000);c.proc.cpu_affinity([16,17]);samples=[];inj=None;seen=0;done=False
 limits=CPU();assert k.QueryInformationJobObject(c.job,15,ctypes.byref(limits),ctypes.sizeof(limits),None);assert limits.flags==5 and limits.rate==1000
 ext=EXT();assert k.QueryInformationJobObject(c.job,9,ctypes.byref(ext),ctypes.sizeof(ext),None);assert ext.jobmem==1024*2**20
 try:
  while c.p.poll() is None:
   pending=c.events[seen:]
   for ev in pending:
    if fault and not inj and ev.get('name')==fault and ev.get('attempt')==1 and ev['type']==('engine_started' if fault=='AB' else 'staging_ready'):
     if fault=='AB':time.sleep(.35)
     pid=ev['worker_pid'];victim=psutil.Process(pid);children=victim.children(recursive=True)
     for ch in children:
      try:ch.kill()
      except psutil.Error:pass
     victim.kill();inj={'at':time.time(),'seconds_from_launch':time.monotonic()-t,'worker_pid':pid,'killed_descendants':[p.pid for p in children],'trigger':ev}
    if ev['type']=='done':done=True
   seen+=len(pending)
   rss=priv=0;pids=[];per_process=[]
   try: processes=[c.proc]+c.proc.children(recursive=True)
   except psutil.NoSuchProcess: processes=[]
   for p in processes:
    try:m=p.memory_info();rss+=m.rss;priv+=m.private;pids.append(p.pid);per_process.append({'pid':p.pid,'name':p.name(),'private_mib':m.private/2**20,'rss_mib':m.rss/2**20})
    except psutil.Error:pass
   samples.append({'t':time.monotonic()-t,'rss_mib':rss/2**20,'private_mib':priv/2**20,'pids':pids,'processes':per_process,'policy':os.getenv('EIDOS_POLICY','natural'),'host_cpu_percent':psutil.cpu_percent(),**acct(c)})
   if time.monotonic()-t>240:raise TimeoutError('trial')
   time.sleep(.05)
  time.sleep(.1);account=acct(c);assert c.p.returncode==0,(c.p.returncode,c.err)
  summary=json.loads((path/'summary.json').read_text());assert not fault or inj
  (path/'events.jsonl').write_text('\n'.join(json.dumps(x) for x in c.events));(path/'stderr.txt').write_text(''.join(c.err));(path/'resources.json').write_text(json.dumps(samples))
  assert (D/'raw'/'source-audit.json').read_bytes()==audit
  result={**summary,**account,'peak_sum_rss_mib':max(x['rss_mib'] for x in samples),'peak_sum_private_mib':max(x['private_mib'] for x in samples),'max_active':max(x['active'] for x in samples),'host_cpu_median_percent':statistics.median(x['host_cpu_percent'] for x in samples),'cpu_rate_applied':limits.rate,'cpu_flags_applied':limits.flags,'job_memory_bytes_applied':ext.jobmem,'policy':os.getenv('EIDOS_POLICY','natural'),'path':str(path),'validation':validate(path),'injection':inj,'source_queries_after_capture':0,'source_files_remained_offline':all(not (D/'source'/f).exists() for f in ['A.csv','B.sqlite','C.sqlite'])}
  profiles=[]
  for f in path.rglob('profile.json'):
   try:p=json.loads(f.read_text());profiles.append({'path':str(f),'peak_buffer':p.get('system_peak_buffer_memory'),'peak_spill':p.get('system_peak_temp_dir_size'),'latency':p.get('latency')})
   except Exception:pass
  result['engine_profiles']=profiles
  (path/'result.json').write_text(json.dumps(result,indent=2));print(json.dumps({x:result[x] for x in ['mode','fault','wall_s','cpu_s','peak_commit_mib','peak_sum_rss_mib','payload_http_bytes','control_json_bytes']}),flush=True);return result
 finally:
  (path/'events.jsonl').write_text('\n'.join(json.dumps(x) for x in c.events));(path/'stderr.txt').write_text(''.join(c.err));c.close()
if __name__=='__main__':
 D.mkdir(exist_ok=True);results=[]
 cases=[(p,m,r) for r in [1,2] for p in ['natural','barrier','serial'] for m in (['copy','ref'] if r==1 else ['ref','copy'])]+[('bounded','ref',3),('bounded','ref',4)]
 for policy,mode,rep in cases:
  os.environ['EIDOS_POLICY']=policy
  results.append(trial(mode,f'{policy}-{rep}'))
  (D/'results.json').write_text(json.dumps(results,indent=2))
 print('CAUSE COMPLETE',flush=True)
