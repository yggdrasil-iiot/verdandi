import time,json,psycopg2,pathlib
cs={g:psycopg2.connect(host=g,dbname='eidosbench',user='postgres',password='eidos-bench-only',application_name='eidos-causal-observer') for g in ['db-a','db-b']}
for c in cs.values():c.autocommit=True
n=0
while True:
 now=time.time()
 for g,c in cs.items():
  with c.cursor() as cur:
   cur.execute("""SELECT json_build_object(
   'wal',(SELECT row_to_json(w) FROM pg_stat_wal w),
   'bg',(SELECT row_to_json(b) FROM pg_stat_bgwriter b),
   'active',(SELECT json_agg(x) FROM (SELECT backend_type,application_name,state,wait_event_type,wait_event,query_start,query FROM pg_stat_activity WHERE backend_type IN ('autovacuum worker','checkpointer','background writer') OR (datname=current_database() AND application_name IN ('isolation-operational','isolation-capture','eidos-causal-maintenance')))x),
   'tables',(SELECT json_agg(x) FROM (SELECT relname,n_tup_upd,n_dead_tup,vacuum_count,autovacuum_count,analyze_count,autoanalyze_count,last_autovacuum,last_autoanalyze FROM pg_stat_user_tables)x),
   'progress',(SELECT json_agg(x) FROM pg_stat_progress_vacuum x))""")
   print(json.dumps({'type':'source','utc':time.time(),'group':g,'stats':cur.fetchone()[0]},default=str),flush=True)
 if n%5==0:
  vm={x.split()[0]:int(x.split()[1]) for x in pathlib.Path('/proc/vmstat').read_text().splitlines() if x.startswith(('nr_dirty ','nr_writeback ','nr_writeback_temp ','nr_dirtied ','nr_written '))}
  pr={x:(pathlib.Path('/proc/pressure/'+x).read_text() if pathlib.Path('/proc/pressure/'+x).exists() else None) for x in ['cpu','io','memory']}
  print(json.dumps({'type':'vm','utc':time.time(),'vmstat':vm,'pressure':pr}),flush=True)
 n+=1;time.sleep(.2)


