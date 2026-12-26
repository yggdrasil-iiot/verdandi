import time,threading,json,random,signal
import psycopg
stop=threading.Event();lock=threading.Lock();samples=[];errors=[]
def run(port):
 c=psycopg.connect(host='127.0.0.1',port=port,dbname='eidosbench',user='postgres',password='eidos-bench-only',application_name='isolation-host-probe',autocommit=True);rng=random.Random(port);deadline=time.monotonic()
 while not stop.is_set():
  stop.wait(max(0,deadline-time.monotonic()))
  if stop.is_set():break
  start=time.monotonic();lag=max(0,start-deadline)*1000
  try:
   c.execute('UPDATE operational SET balance=balance+1 WHERE id=%s RETURNING balance',(rng.randrange(1,100001),)).fetchone()
   with lock:samples.append([time.time(),port,(time.monotonic()-start)*1000,lag])
  except Exception as e:
   with lock:errors.append([time.time(),port,str(e)])
  deadline+=.05
  if time.monotonic()-deadline>1:
   with lock:errors.append([time.time(),port,'arrival_schedule_reset_over_1s'])
   deadline=time.monotonic()
 c.close()
def main():
 ts=[]
 for port in [55440,55441]:
  t=threading.Thread(target=run,args=(port,),daemon=True);t.start();ts.append(t)
 signal.signal(signal.SIGTERM,lambda *_:stop.set());signal.signal(signal.SIGINT,lambda *_:stop.set())
 while not stop.wait(.5):
  with lock:s=samples[:];e=errors[:];samples.clear();errors.clear()
  print(json.dumps({'type':'host_samples','utc':time.time(),'samples':s,'errors':e}),flush=True)
 for t in ts:t.join(10)
 with lock:print(json.dumps({'type':'host_samples','utc':time.time(),'samples':samples,'errors':errors}),flush=True)
if __name__=='__main__':main()

