import harness as h,json,sqlite3,time,os,ctypes
r=[]
for lang in ['cs','go']:
 p=h.ROOT/'runs'/f'{lang}-file-recovery.sqlite'
 db=sqlite3.connect(p);db.execute('DELETE FROM results');db.commit();db.close()
 src=h.ROOT/'input.csv';hidden=h.ROOT/'input.csv.offline';src.rename(hidden)
 try:
  t=time.perf_counter();w=h.worker(lang,p);w.p.wait(timeout=60);assert w.p.returncode==0,w.err;seconds=time.perf_counter()-t;w.close()
 finally:hidden.rename(src)
 r.append({'lang':lang,'file_source_absent':True,'replay_s':seconds,'validation':h.validate(p,'file')})
d=json.loads((h.ROOT/'measurements.json').read_text());d['file_offline_replay']=r;d['environment']['validation_sqlite']=d['environment'].pop('sqlite');d['environment']['prototype_sqlite']='3.53.1';d['environment']['sqlite_dll_sha256']=h.hashlib.sha256((h.ROOT/'sqlite3.dll').read_bytes()).hexdigest()
(h.ROOT/'measurements.json').write_text(json.dumps(d,indent=2));print(json.dumps(r))

