import os,sys,time,json,subprocess,pathlib
out=pathlib.Path('/out');job=out/'job';job.mkdir(parents=True,exist_ok=True)
inp=pathlib.Path('/inputs')
def path(p):return str(p).replace("'","''")
scan=lambda i:f"read_csv('{path(job/f'source{i}.csv')}',header=false,columns={{'id':'BIGINT','station_id':'INTEGER','raw_value':'INTEGER'}},buffer_size=1048576,parallel=false,max_line_size=4096)"
n=int(os.getenv('JOIN_ROWS','1000000'));jm=os.getenv('JOIN_MEMORY','32MB');sm=os.getenv('SORT_MEMORY','64MB')
sql=f"""SET memory_limit='{jm}'; SET threads=2; SET preserve_insertion_order=false; SET temp_directory='{job}/spill'; SET max_temp_directory_size='2GB';
PRAGMA enable_profiling='json'; SET profiling_output='{job}/join-profile.json';
ATTACH '{job}/join.duckdb' AS work;
CREATE TABLE work.joined AS SELECT a.id,a.station_id,(a.raw_value::BIGINT+b.raw_value)*10-25 AS v,repeat(md5(b.id::VARCHAR),4) AS tag FROM {scan(1)} a JOIN {scan(2)} b ON a.id=b.id WHERE a.id<={n} AND b.id<={n};
SET memory_limit='{sm}'; SET profiling_output='{job}/sort-profile.json';
COPY (SELECT * FROM work.joined ORDER BY md5(id::VARCHAR),id) TO '{job}/output.csv.part' (HEADER false);
"""
(job/'query.sql').write_text(sql)
start=time.time();children=[]
for i in [1,2]:
 f=open(out/f'compact{i}.log','w')
 p=subprocess.Popen(['/app/eidos-cs','compact',str(inp/f'source{i}.sqlite'),str(out/f'compact{i}.gz')],stdout=f,stderr=subprocess.STDOUT);children.append((p,f))
f=open(out/'join.log','w');p=subprocess.Popen(['/app/eidos-cs','join',str(inp/'source1.sqlite'),str(inp/'source2.sqlite'),str(job),'/app/duckdb'],stdout=f,stderr=subprocess.STDOUT);children.append((p,f))
codes=[]
for p,f in children:codes.append(p.wait());f.close()
result={'started_utc':start,'ended_utc':time.time(),'exit_codes':codes,'cpu':os.sched_getaffinity(0).__repr__(),'network_database_access':False}
(out/'worker-result.json').write_text(json.dumps(result))
print(json.dumps(result),flush=True)
sys.exit(0 if all(c==0 for c in codes) else 2)

