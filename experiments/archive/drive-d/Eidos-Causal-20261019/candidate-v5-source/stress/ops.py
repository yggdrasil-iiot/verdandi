import os,urllib.request
import os,time,json,threading,random,signal
import psycopg2,psutil
stop=threading.Event();lock=threading.Lock();samples=[];errors=[]
def conn(db,app):return psycopg2.connect(host=db,dbname='eidosbench',user='postgres',password='eidos-bench-only',application_name=app,connect_timeout=5)
def load(db,client):
 rng=random.Random(client+(1 if db=='db-a' else 100));c=conn(db,'isolation-operational');c.autocommit=True;cur=c.cursor();deadline=time.monotonic();n=0
 while not stop.is_set():
  stop.wait(max(0,deadline-time.monotonic()))
  if stop.is_set():break
  start=time.monotonic();lag=max(0,start-deadline)*1000;server=None;planning=None
  try:
   row=rng.randrange(1,100001);n+=1
   if n%10==0:
    cur.execute('EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON,TIMING OFF) UPDATE operational SET balance=balance+1 WHERE id=%s RETURNING balance',(row,));p=cur.fetchone()[0][0];server=p['Execution Time'];planning=p['Planning Time']
   else:cur.execute('UPDATE operational SET balance=balance+1 WHERE id=%s RETURNING balance',(row,));cur.fetchone()
   ms=(time.monotonic()-start)*1000
   with lock:samples.append([time.time(),db,client,ms,lag,server,planning])
  except Exception as e:
   with lock:errors.append([time.time(),db,str(e)])
  deadline+=1/45
  if time.monotonic()-deadline>1:
   with lock:errors.append([time.time(),db,'arrival_schedule_reset_over_1s'])
   deadline=time.monotonic()
 cur.close();c.close()
def telemetry(db):
 c=conn(db,'isolation-monitor');c.autocommit=True;cur=c.cursor()
 while not stop.wait(.2):
  try:
   cur.execute("SELECT application_name,state,wait_event_type,wait_event,count(*) FROM pg_stat_activity WHERE datname='eidosbench' AND (application_name IN ('isolation-operational','isolation-capture') OR application_name LIKE 'eidos-mp-%') GROUP BY 1,2,3,4")
   rows=cur.fetchall()
   cur.execute('SELECT checkpoints_timed,checkpoints_req,checkpoint_write_time,checkpoint_sync_time,buffers_checkpoint,buffers_backend,buffers_backend_fsync FROM pg_stat_bgwriter');bg=cur.fetchone()
   cur.execute("SELECT relname,autovacuum_count,autoanalyze_count FROM pg_stat_user_tables WHERE relname IN ('operational','source_records')");maint=cur.fetchall()
   cur.execute("SELECT wait_event_type,wait_event FROM pg_stat_activity WHERE backend_type='checkpointer'");checkpointer=cur.fetchall()
   print(json.dumps({'type':'wait','utc':time.time(),'db':db,'rows':rows,'bgwriter':bg,'maintenance':maint,'checkpointer':checkpointer}),flush=True)
  except Exception as e:print(json.dumps({'type':'monitor_error','db':db,'error':str(e)}),flush=True)
 c.close()

ticks=[]
def heartbeat_ticks():
 deadline=time.monotonic()
 while not stop.is_set():
  stop.wait(max(0,deadline-time.monotonic()))
  now=time.monotonic()
  with lock:ticks.append([time.time(),max(0,now-deadline)*1000])
  deadline+=.05
  if now-deadline>.5:deadline=now+.05

def main():
 threading.Thread(target=heartbeat_ticks,daemon=True).start()
 threads=[]
 for db in ['db-a','db-b']:
  for client in range(4):
   t=threading.Thread(target=load,args=(db,client),daemon=True);t.start();threads.append(t)
  t=threading.Thread(target=telemetry,args=(db,),daemon=True);t.start();threads.append(t)
 signal.signal(signal.SIGTERM,lambda *_:stop.set())
 signal.signal(signal.SIGINT,lambda *_:stop.set())
 print(json.dumps({'type':'ready','utc':time.time(),'psycopg2':psycopg2.__version__,'cpus':psutil.cpu_count()}),flush=True)
 last_meter=0
 while not stop.wait(.1):
  with lock:s=samples[:];e=errors[:];tt=ticks[:];samples.clear();errors.clear();ticks.clear()
  if time.monotonic()-last_meter>=1:
   last_meter=time.monotonic();cg={k:int(v) for k,v in (l.split() for l in open('/sys/fs/cgroup/cpu/cpu.stat'))};cg['usage_ns']=int(open('/sys/fs/cgroup/cpuacct/cpuacct.usage').read());print(json.dumps({'type':'vm_resources','utc':time.time(),'cgroup':cg,'disks':{k:v._asdict() for k,v in psutil.disk_io_counters(perdisk=True).items()},'memory':psutil.virtual_memory()._asdict(),'swap':psutil.swap_memory()._asdict()}),flush=True)
  print(json.dumps({'type':'samples','utc':time.time(),'samples':s,'errors':e}),flush=True)
  print(json.dumps({'type':'heartbeat_tick','cohort':'linux','samples':tt}),flush=True)
  print(json.dumps({'type':'vm_cpu','utc':time.time(),'percpu':psutil.cpu_percent(percpu=True)}),flush=True)
 for t in threads:t.join(10)
 with lock:print(json.dumps({'type':'samples','utc':time.time(),'samples':samples,'errors':errors}),flush=True)
if __name__=='__main__':main()

