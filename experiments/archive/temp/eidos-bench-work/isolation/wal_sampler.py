import time,json,psycopg,sys,os
from pathlib import Path
root=Path(sys.argv[1]);(root/'wal-sampler.pid').write_text(str(os.getpid()))
cs={}
for port in [55440,55441]:cs[port]=psycopg.connect(host='127.0.0.1',port=port,dbname='eidosbench',user='postgres',password='eidos-bench-only',autocommit=True,application_name='isolation-wal-sampler')
with open(root/'wal-timeline.jsonl','a') as f:
 while True:
  for port,c in cs.items():
   v=c.execute("SELECT json_build_object('wal',(SELECT row_to_json(w) FROM pg_stat_wal w),'db',(SELECT row_to_json(d) FROM pg_stat_database d WHERE datname=current_database()),'bg',(SELECT row_to_json(b) FROM pg_stat_bgwriter b))").fetchone()[0]
   f.write(json.dumps({'utc':time.time(),'port':port,'stats':v})+'\n');f.flush()
  time.sleep(1)

