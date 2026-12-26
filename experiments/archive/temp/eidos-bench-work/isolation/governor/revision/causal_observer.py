import time,json,psycopg2,pathlib,urllib.request
prev={};maint_seen={}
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
   stats=cur.fetchone()[0]
   print(json.dumps({'type':'source','utc':time.time(),'group':g,'stats':stats},default=str),flush=True)
   old=prev.get(g);wal=stats['wal'];ms=None
   if old:
    dw=wal['wal_write']-old['wal_write'];ds=wal['wal_sync']-old['wal_sync']
    # Combined durable boundary: open_datasync includes sync in write time.
    if dw>0:ms=((wal['wal_write_time']-old['wal_write_time'])+(wal['wal_sync_time']-old['wal_sync_time']))/dw
   if n%5==0:prev[g]=wal
   maint=any(x['backend_type']=='autovacuum worker' or (x['backend_type']=='checkpointer' and x['wait_event']!='CheckpointerMain') for x in stats.get('active') or [])
   maint_seen[g]=maint_seen.get(g,False) or maint
   if n%5==0:
    maint=maint_seen[g];maint_seen[g]=False
    body=json.dumps({'group':g,'wal_durable_ms':ms,'maintenance':maint and ms is not None and ms>3.5,'maintenance_observed':maint,'sample_utc':time.time()}).encode()
    try:urllib.request.urlopen(urllib.request.Request('http://control:8090/source_health',data=body,headers={'Content-Type':'application/json'}),timeout=.25).close()
    except Exception:pass
 if n%5==0:
  vm={x.split()[0]:int(x.split()[1]) for x in pathlib.Path('/proc/vmstat').read_text().splitlines() if x.startswith(('nr_dirty ','nr_writeback ','nr_writeback_temp ','nr_dirtied ','nr_written '))}
  pr={x:(pathlib.Path('/proc/pressure/'+x).read_text() if pathlib.Path('/proc/pressure/'+x).exists() else None) for x in ['cpu','io','memory']}
  print(json.dumps({'type':'vm','utc':time.time(),'vmstat':vm,'pressure':pr}),flush=True)
 n+=1;time.sleep(.2)





