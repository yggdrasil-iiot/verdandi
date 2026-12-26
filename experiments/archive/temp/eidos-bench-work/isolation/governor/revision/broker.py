import os,time,json,threading,collections,uuid,pathlib
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
RUN=os.environ['EIDOS_RUN_ID'];ROOT=pathlib.Path(os.environ.get('EIDOS_CTRL_PATH','/ctrl'));ROOT.mkdir(exist_ok=True)
lock=threading.RLock();stop=threading.Event()
state={'run':RUN,'epoch':0,'mode':'PAUSED','reason':'not_configured','enabled':False,'configured':False}
limits={};samples=collections.defaultdict(lambda:collections.deque(maxlen=2000));last={};groups={g:{'active':None,'next':0,'poison':False,'last_release':None} for g in ['db-a','db-b']}
last_bad=time.monotonic();last_warn=last_bad;commit_events=collections.deque(maxlen=100);fault_until=0
source_health={};drain_until=0
def emit(v):print(json.dumps(dict(utc=time.time(),**v)),flush=True)
def pct(a,p):return sorted(a)[int((len(a)-1)*p)] if a else 0
def switch(mode,reason):
 if state['mode']!=mode or state['reason']!=reason:
  state['epoch']+=1;state['mode']=mode;state['reason']=reason;emit(dict(type='transition',**state))
def evaluate():
 global last_bad,last_warn
 now=time.monotonic()
 if not state['configured']:return
 if not state['enabled']:switch('NORMAL','fixed_control');return
 metrics={};severe=[];warn=[]
 if state.get('profile')=='revised':
  for g in groups:
   h=source_health.get(g)
   if h is None or now-h['received_mono']>2:severe.append('source_health_stale:'+g);continue
   if h.get('maintenance'):warn.append('source_maintenance:'+g)
   ms=h.get('wal_durable_ms')
   if ms is not None:
    if ms>7:severe.append('wal_durable>7ms:'+g)
    elif ms>4.5:warn.append('wal_durable>4.5ms:'+g)
  if now<drain_until:severe.append('post_work_drain')

 for key,lim in limits.items():
  a=[v for t,v in samples[key] if now-t<=1]
  age=now-last.get(key,-1e9)
  metrics[key]={'n':len(a),'age_ms':age*1000,'p95':pct(a,.95),'p99':pct(a,.99)}
  if age>.5 or not a:severe.append('stale:'+key);continue
  if pct(a,.99)>lim['hard'] or max(a)>lim['hard']*2:severe.append('latency:'+key)
  elif pct(a,.95)>lim['warn']:warn.append('latency:'+key)
 recent=[v for t,v in commit_events if now-t<=.5]
 if recent and max(recent)>75:severe.append('commit>75ms')
 elif recent and max(recent)>25:warn.append('commit>25ms')
 
 if any(v['poison'] for v in groups.values()):severe.append('cancel_or_completion_unconfirmed')
 if severe:last_bad=now;last_warn=now;switch('PAUSED',','.join(severe))
 elif warn:
  last_warn=now
  if state['mode']!='PAUSED':switch('DEGRADED',','.join(warn))
 elif state['mode']=='PAUSED':
  if now-last_warn>=2:switch('DEGRADED','healthy_2s')
 elif state['mode']=='DEGRADED':
  if now-last_warn>=4:switch('RECOVERING','healthy_4s')
 elif state['mode']=='RECOVERING':
  if now-last_warn>=6:switch('NORMAL','healthy_6s')
 state['metrics']=metrics
 state['operational_health']='VIOLATED' if any(x.startswith(('latency:','stale:','source_health_stale:')) for x in severe) else ('UNKNOWN' if not metrics else 'HEALTHY')
 state['source_health']={g:{k:v for k,v in h.items() if k!='received_mono'} for g,h in source_health.items()}
 state['draining']=now<drain_until
def heartbeat():
 while not stop.wait(.05):
  with lock:
   evaluate();v={**state,'utc_ms':int(time.time()*1000),'expires_ms':int(time.time()*1000)+500,'expires_mono_ns':time.monotonic_ns()+500000000}
  part=ROOT/'state.part';part.write_text(json.dumps(v));os.replace(part,ROOT/'state.json')
class Handler(BaseHTTPRequestHandler):
 def log_message(self,*a):pass
 def send(self,v,status=200):
  b=json.dumps(v).encode();self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
 def do_GET(self):
  from urllib.parse import urlparse,parse_qs
  q=urlparse(self.path)
  with lock:
   evaluate()
   if q.path=='/state':self.send({**state,'groups':groups});return
   if q.path!='/permit':self.send({'error':'unknown'},404);return
   args=parse_qs(q.query);g=args.get('group',[''])[0];lane=int(args.get('lane',['0'])[0]);now=time.monotonic()
   if g not in groups:self.send({'error':'group'},400);return
   gs=groups[g];mode=state['mode']
   allow=state['configured'] and mode!='PAUSED' and not gs['poison'] and gs['active'] is None and now>=gs['next'] and (lane==0 or mode=='NORMAL')
   result={'allow':allow,'run':RUN,'epoch':state['epoch'],'mode':mode}
   if allow:
    batch,period=(100,200) if mode=='NORMAL' else ((50,500) if mode=='RECOVERING' else (25,1000))
    token=uuid.uuid4().hex;gs['active']=token;gs['next']=now+period/1000
    result.update(token=token,batch=batch,period_ms=period,expires_ms=int(time.time()*1000)+500)
    emit({'type':'grant','group':g,'lane':lane,**result})
   self.send(result)
 def do_POST(self):
  global limits,last_bad,last_warn,fault_until,drain_until
  try:v=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
  except Exception:self.send({'error':'json'},400);return
  with lock:
   now=time.monotonic()
   if self.path=='/source_health':
    source_health[v['group']]={**v,'received_mono':now};evaluate();self.send({'ok':True});return
   if self.path=='/drain':
    drain_until=max(drain_until,now+15);last_warn=now;last_bad=now;switch('PAUSED','post_work_drain');self.send({'ok':True});return
   if self.path=='/telemetry':
    if now<fault_until:self.send({'ok':True,'discarded_for_fault':True});return
    cohort=v['cohort']
    for row in v['samples']:
     g=row[1] if cohort=='linux' else ('db-a' if row[1]==55440 else 'db-b');li=3 if cohort=='linux' else 2
     samples[cohort+'/'+g].append((now,row[li]));last[cohort+'/'+g]=now
    if v.get('errors'):last_bad=now;last_warn=now;switch('PAUSED','operational_error')
    self.send({'ok':True});return
   if self.path=='/configure':
    limits=v['limits'];state['profile']=v.get('profile','old');state['enabled']=v['enabled'];state['configured']=True;last_warn=now-10;last_bad=now-10
    switch('NORMAL','configured');self.send({'ok':True});return
   if self.path=='/fault':
    fault_until=now+v.get('seconds',2);evaluate();self.send({'ok':True});return
   if self.path=='/complete':
    g=v['group'];gs=groups[g]
    if v.get('run')!=RUN:self.send({'error':'run_fence'},409);return
    if gs['last_release']==v['token']:self.send({'ok':True,'duplicate':True});return
    if gs['active']!=v['token']:self.send({'error':'token_fence'},409);return
    if v.get('error'):gs['poison']=True;switch('PAUSED','cancel_or_completion_unconfirmed');self.send({'ok':True});return
    gs['active']=None;gs['last_release']=v['token'];commit_events.append((now,v.get('commit_ms',0)))
    emit({'type':'complete',**v});evaluate();self.send({'ok':True});return
   self.send({'error':'unknown'},404)
threading.Thread(target=heartbeat,daemon=True).start()
emit({'type':'broker_ready','run':RUN})
ThreadingHTTPServer(('0.0.0.0',8090),Handler).serve_forever()



