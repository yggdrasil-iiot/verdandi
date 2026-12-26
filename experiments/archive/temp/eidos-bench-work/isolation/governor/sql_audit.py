import psycopg2,time,json,signal,threading
stop=threading.Event();signal.signal(signal.SIGTERM,lambda *_:stop.set())
cs={g:psycopg2.connect(host=g,dbname='eidosbench',user='postgres',password='eidos-bench-only',application_name='eidos-governor-sql-audit') for g in ['db-a','db-b']}
for c in cs.values():c.autocommit=True
seen=set()
while not stop.wait(.1):
 for g,c in cs.items():
  with c.cursor() as cur:
   cur.execute("SELECT pid,query_start,state,query FROM pg_stat_activity WHERE application_name='isolation-capture' AND query LIKE 'SELECT id,station_id,raw_value FROM %'")
   rows=cur.fetchall()
  now=time.time()
  print(json.dumps({'type':'sql_audit_tick','utc':now,'group':g,'backends':len(rows)}),flush=True)
  for pid,start,state,query in rows:
   key=(g,pid,start)
   if key in seen:continue
   seen.add(key);print(json.dumps({'type':'server_query_start','utc':now,'group':g,'pid':pid,'query_start_utc':start.timestamp(),'state':state,'historical':'historical_records' in query}),flush=True)

